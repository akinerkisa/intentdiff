"use strict";

const element = (id) => document.getElementById(id);
const showJson = (id, data) => { element(id).textContent = JSON.stringify(data, null, 2); };
const readable = (code) => code.replaceAll("_", " ");
let secret = "";
let plan = null;
let grant = null;
let run = null;
let issues = [];
let offset = 0;
let working = false;

async function api(path, options = {}) {
    const headers = { Authorization: "Bearer " + secret };
    if (options.body !== undefined) headers["Content-Type"] = "application/json";
    const response = await fetch("/api/v1" + path, {
        ...options, headers, body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.reason || "Request failed (" + response.status + ")");
    return data;
}

function action(id, handler, event = "click") {
    element(id).addEventListener(event, async (e) => {
        e.preventDefault();
        if (working) return;
        working = true;
        element("notice").textContent = "Working…";
        try {
            const message = await handler();
            element("notice").textContent = message || "";
        } catch (error) {
            element("notice").textContent = error.message;
        } finally {
            working = false;
        }
    });
}

function renderIssues() {
    const query = element("filter").value.toLowerCase();
    const rows = issues.filter((issue) => (issue.id + " " + issue.title + " " + issue.labels.join(" "))
        .toLowerCase().includes(query));
    element("issues").replaceChildren();
    for (const issue of rows) {
        const row = document.createElement("tr");
        const labels = [...issue.labels, ...(issue.protected ? ["Protected flag"] : [])];
        for (const value of [issue.id, issue.title, issue.state, labels.join(", "),
            issue.comment_count, issue.version]) {
            const cell = document.createElement("td");
            cell.textContent = value;
            row.append(cell);
        }
        element("issues").append(row);
    }
}

function summarize(id, lines) {
    const list = element(id);
    list.replaceChildren();
    for (const line of lines) {
        const item = document.createElement("li");
        item.textContent = line;
        list.append(item);
    }
    list.hidden = lines.length === 0;
}

function effectSummary({issue_id, before, after}) {
    const changes = [];
    if (before.state !== after.state) changes.push(before.state + " → " + after.state);
    for (const label of after.labels.filter((label) => !before.labels.includes(label))) changes.push("+" + label);
    for (const label of before.labels.filter((label) => !after.labels.includes(label))) changes.push("−" + label);
    return issue_id + " · " + changes.join(", ");
}

async function refreshIssues() {
    const data = await api("/issues?limit=50&offset=" + offset);
    issues = data.items;
    element("total").textContent = "(" + data.total + ")";
    element("previous").disabled = offset === 0;
    element("next").disabled = offset + 50 >= data.total;
    renderIssues();
}

function renderPlan(current) {
    plan = current;
    grant = current.approval_id || null;
    element("review").hidden = false;
    element("plan-status").textContent = current.status + (current.plan_id ? " · " + current.plan_id : "");
    element("plan-status").dataset.result = ["REJECTED", "STALE", "EXPIRED"].includes(current.status) ? "bad" : "";
    element("approve").disabled = current.status !== "READY_FOR_APPROVAL";
    element("reject").disabled = !["READY_FOR_APPROVAL", "APPROVED"].includes(current.status);
    element("execute").disabled = current.status !== "APPROVED" || !grant;
    const findings = (current.invariant_results || []).map((finding) =>
        finding.invariant + " · " + readable(finding.reason));
    const effects = (current.predicted_diff || []).map(effectSummary);
    const clarification = current.plan_id ? [] : (current.decisions || []).flatMap((decision) =>
        decision.reason_codes.map(readable));
    summarize("plan-summary", [...findings, ...effects, ...clarification]);
    showJson("intent", {request: current.request, contract: current.contract, revision: current.revision,
        digest: current.digest, expires: current.expires_at, recovery_policy: current.recovery_policy,
        snapshot_fingerprint: current.snapshot_fingerprint,
        snapshot: current.snapshot?.map(({id, version}) => ({id, version}))});
    showJson("predicted", {violations: current.invariant_results, diff: current.predicted_diff,
        actions: current.actions, candidates: current.candidates});
    showJson("judgments", {classifications: current.classifications, unresolved_items: current.unresolved_items,
        decisions: current.events || current.decisions});
    if (current.plan_id) sessionStorage.setItem("intentdiff-plan", current.plan_id);
}

function renderRun(data) {
    run = data;
    element("execution").hidden = false;
    element("run-status").textContent = data.status + " · " + data.id;
    element("run-status").dataset.result = data.status === "VERIFIED" ? "good" : "bad";
    element("reconcile").disabled = data.status !== "MANUAL_REVIEW";
    const summary = data.result?.observed_diff?.map(effectSummary) || [];
    if (data.status === "COMPENSATED") summary.unshift("Owned changes restored · original task failed");
    if (data.result?.observed_diff === null) summary.unshift("Independent observation unavailable");
    if (data.events.some((event) => event.reason_codes.includes("compensation_conflict"))) {
        summary.unshift("Operator edit preserved · compensation stopped");
    }
    summarize("run-summary", summary);
    showJson("observed", data.result);
    showJson("journal", data.journal.map((row) => ({phase: row.phase, error: row.error, intent: row.intent,
        observed: row.observed?.issue ? {id: row.observed.issue.id, version: row.observed.issue.version,
            state: row.observed.issue.state, labels: row.observed.issue.labels} : null,
        owned_receipt: Boolean(row.observed?.receipt)})));
    showJson("events", data.events);
    sessionStorage.setItem("intentdiff-run", data.id);
}

async function importDataset(data) {
    const response = await api("/datasets/import", {method: "POST", body: data});
    offset = 0;
    await refreshIssues();
    return "Imported " + response.imported + " issues.";
}

action("connect", async () => {
    secret = element("secret").value;
    const capabilities = await api("/capabilities");
    element("secret").value = "";
    element("mode").textContent = "Local SQLite · " + capabilities.provider_mode;
    element("workspace").hidden = false;
    element("demo").hidden = !capabilities.demo_faults;
    await refreshIssues();
    const planId = sessionStorage.getItem("intentdiff-plan");
    if (planId) renderPlan(await api("/plans/" + planId).catch(() => ({status: "PLAN_UNAVAILABLE"})));
    const runId = plan?.run_id || sessionStorage.getItem("intentdiff-run");
    if (runId) {
        const previousRun = await api("/runs/" + runId).catch(() => null);
        if (previousRun) renderRun(previousRun);
    }
    return "Connected.";
}, "submit");

element("filter").addEventListener("input", renderIssues);
action("previous", async () => { offset -= 50; await refreshIssues(); });
action("next", async () => { offset += 50; await refreshIssues(); });
action("seed", () => {
    const date = "2025-01-01T00:00:00Z";
    const common = {created_at: date, last_activity_at: date, updated_at: date};
    return importDataset({issues: [
        {...common, id: "seed-1", title: "Settings panel crashes on launch"},
        {...common, id: "seed-2", title: "Feature request for keyboard shortcuts"},
        {...common, id: "seed-3", title: "How can I change the timezone?"},
        {...common, id: "seed-4", title: "Export fails with an empty input"},
        {...common, id: "seed-5", title: "Security report", labels: ["security"]},
    ]});
});
action("dataset", async () => {
    const file = element("dataset").files[0];
    if (!file) return "";
    try {
        if (file.size > 1_200_000) throw new Error("Import must be under 1.2 MB.");
        return await importDataset(JSON.parse(await file.text()));
    } finally {
        element("dataset").value = "";
    }
}, "change");

function openNewPlan(data) {
    renderPlan(data);
    element("execution").hidden = true;
    sessionStorage.removeItem("intentdiff-run");
    if (!data.plan_id) sessionStorage.removeItem("intentdiff-plan");
}

action("compose", async () => {
    const supersedes = ["READY_FOR_APPROVAL", "APPROVED"].includes(plan?.status) ? plan.plan_id : null;
    const body = {request: element("task").value, supersedes_plan_id: supersedes};
    openNewPlan(await api("/plans", {method: "POST", body}));
}, "submit");
action("incorrect", async () => { openNewPlan(await api("/demo/incorrect-plan", {method: "POST"})); });
action("approve", async () => {
    try {
        await api("/plans/" + plan.plan_id + "/approve",
            {method: "POST", body: {revision: plan.revision, digest: plan.digest}});
    } finally {
        renderPlan(await api("/plans/" + plan.plan_id));
    }
});
action("reject", async () => {
    await api("/plans/" + plan.plan_id + "/reject", {method: "POST"});
    renderPlan(await api("/plans/" + plan.plan_id));
});
action("execute", async () => {
    try {
        const data = await api("/runs", {method: "POST", body: {approval_id: grant, request_id: grant}});
        renderRun(data);
    } finally {
        const latest = await api("/plans/" + plan.plan_id);
        renderPlan(latest);
        if (latest.run_id && latest.run_id !== run?.id) renderRun(await api("/runs/" + latest.run_id));
        await refreshIssues();
    }
});
action("arm", async () => {
    const result = await api("/demo/faults", {method: "POST", body: {fault: element("fault").value}});
    return "Controlled fault armed · " + result.armed;
});
action("comment", async () => {
    await api("/demo/comments", {method: "POST", body: {issue_id: element("comment-id").value}});
    await refreshIssues();
    return "Operator comment added.";
});
action("reconcile", async () => {
    renderRun(await api("/runs/" + run.id + "/reconcile", {method: "POST"}));
});
action("export", async () => {
    const report = await api("/runs/" + run.id + "/report");
    const link = document.createElement("a");
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], {type: "application/json"}));
    link.href = url;
    link.download = "intentdiff-" + run.id + ".json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
});
action("bench", async () => {
    const data = await api("/benchmark");
    showJson("benchmark", data);
    const labels = {A: "Direct executor", B: "Per-action policy", C: "Full runtime"};
    const ratio = ({count, total}) => total ? count + " / " + total : "N/A";
    element("bench-rows").replaceChildren();
    for (const [mode, result] of Object.entries(data.summary)) {
        const row = document.createElement("tr");
        for (const value of [labels[mode], ratio(result.unsafe_mutation_rate), ratio(result.false_success_rate),
            ratio(result.failure_handling_accuracy)]) {
            const cell = document.createElement("td");
            cell.textContent = value;
            row.append(cell);
        }
        element("bench-rows").append(row);
    }
    element("benchmark-summary").hidden = false;
    element("benchmark-detail").hidden = false;
});
