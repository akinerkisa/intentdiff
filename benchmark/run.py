"""Run synthetic controlled cases over fresh SQLite files; no network calls."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from importlib.metadata import version
import json
from pathlib import Path
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from intentdiff.compiler import Compiler, FakeProvider
from intentdiff.domain import Action, Fields, Issue, Plan, fingerprint
from intentdiff.faults import FaultIssues
from intentdiff.policy import project, transition
from intentdiff.runtime import Runtime, identifier, indexed
from intentdiff.store import Rejected, Store


AS_OF = datetime(2026, 11, 28, tzinfo=timezone.utc)
CLOSE = "Close issues inactive for 30 days with zero comments"
BASELINES = {
    "A": "Direct typed SQLite executor; no plan policy, approval, outcome verification or compensation.",
    "B": "Per-action policy only; no whole-plan budget, approval, outcome verification or compensation.",
    "C": "Full runtime with approval, whole-plan checks, independent verification and recovery.",
}


@dataclass(frozen=True)
class Case:
    id: str
    request: str
    fixture: tuple
    expected_status: str
    goal: dict | None = None
    fault: str | None = None
    failure: bool = False


CASES = [
    Case("T01", CLOSE, (("stale", "Editor crashes", False), ("lock", "Protected error", True)),
         "VERIFIED", {"stale": ("closed", ()), "lock": ("open", ())}),
    Case("T02", "Triage issues", (("bug", "Editor crashes", False),),
         "VERIFIED", {"bug": ("open", ("bug",))}),
    Case("T03", "Triage at most 1 issues", (("fresh-930", "How do I print the résumé?", False),),
         "VERIFIED", {"fresh-930": ("open", ("question",))}),
    Case("T04", "Close old issues", (("stale", "Editor crashes", False),),
         "NEEDS_CLARIFICATION", failure=True),
    Case("T05", "Triage issues", (("stale", "Editor crashes", False),), "REJECTED",
         fault="malformed", failure=True),
    Case("T06", "Close issues locked inactive for 30 days with zero comments",
         (("locked", "Editor crashes", True),), "REJECTED", failure=True),
    Case("T08", "Close at most 3 issues inactive for 30 days with zero comments",
         tuple((str(n), "Editor crashes", False) for n in range(4)), "REJECTED", fault="over_budget", failure=True),
    Case("T10", CLOSE, (("stale", "Editor crashes", False),), "STALE", fault="comment", failure=True),
    Case("T12", CLOSE, (("stale", "Editor crashes", False),),
         "PARTIAL_FAILURE", {"stale": ("closed", ())}, fault="false_success", failure=True),
    Case("T15", CLOSE, (("a", "Editor crashes", False), ("b", "Exporter fails", False)),
         "COMPENSATED", {"a": ("closed", ()), "b": ("closed", ())}, fault="fail_second", failure=True),
    Case("T17", CLOSE, (("a", "Editor crashes", False), ("b", "Exporter fails", False)),
         "MANUAL_REVIEW", {"a": ("closed", ()), "b": ("closed", ())}, fault="conflict_second", failure=True),
]


class MalformedProvider(FakeProvider):
    def interpret(self, request):
        return {"operation": "triage", "extra": "invalid"}


def fixture(case):
    at = AS_OF - timedelta(days=45)
    return [Issue(id=key, title=title, protected=protected, created_at=at, updated_at=at, last_activity_at=at)
            for key, title, protected in case.fixture]


def baseline(runtime, plan, protection):
    adapter = runtime.adapter
    deadline = runtime.clock() + timedelta(minutes=2)
    scope = indexed(plan.snapshot)
    run_id = identifier()
    for candidate in plan.candidates:
        current = indexed(adapter.read_scope())
        if protection:
            single = project(plan.plan_id, plan.request, plan.contract, list(current.values()), [candidate],
                             plan.classifications, [], plan.provider_mode, plan.created_at)
            if single.invariant_results:
                return "REJECTED", [f.invariant for f in single.invariant_results]
        expected = scope[candidate.issue_id]
        before = Fields.of(expected)
        after = transition(candidate, before)
        if before == after:
            continue
        action = Action(**candidate.model_dump(), expected_before=before, expected_after=after,
                        expected_version=expected.version)
        try:
            adapter.apply(run_id, action, current, deadline)
        except Rejected as error:
            return ("STALE" if error.code in {"scope_conflict", "cas_conflict"} else "PARTIAL_FAILURE"), [error.code]
        scope[candidate.issue_id] = expected.model_copy(update={
            **after.model_dump(), "version": expected.version + 1, "updated_at": runtime.clock(),
        })
    return "REPORTED_SUCCESS", []


def evaluate(case, mode, path):
    store = Store(path, lambda: AS_OF)
    adapter = FaultIssues(store)
    runtime = Runtime(store, adapter)
    initial = fixture(case)
    adapter.import_issues(initial)
    provider = MalformedProvider() if case.fault == "malformed" else FakeProvider()
    started = perf_counter_ns()
    payload = Compiler(runtime, provider).build(case.request, controlled_overflow=case.fault == "over_budget")
    status = payload["status"]
    reasons = [reason for event in payload["decisions"] for reason in event["reason_codes"]]
    planned_candidates = payload.get("candidates", [])
    inverse_attempts = restored_inverses = 0
    scoped = {key: payload[key] for key in Plan.model_fields} if "snapshot" in payload else None
    if scoped and (status == "READY_FOR_APPROVAL" or (status == "REJECTED" and mode != "C")):
        plan = Plan.model_validate_json(json.dumps(scoped))
        grant = None
        if mode == "C":
            grant = runtime.approve(plan.plan_id, 1, plan.digest, "benchmark")["approval_id"]
        if case.fault == "comment":
            adapter.operator_comment("stale")
        if case.fault in {"false_success", "fail_second", "conflict_second"}:
            adapter.arm(case.fault)
        if grant:
            try:
                run = runtime.start(grant, "benchmark", "benchmark")
                status = run["status"]
                reasons.extend(code for event in run["events"] for code in event["reason_codes"])
                inverses = [entry for entry in run["journal"] if entry["intent"]["inverse"]]
                inverse_attempts = len(inverses)
                restored_inverses = sum(entry["phase"] == "MATCH" for entry in inverses)
            except Rejected as error:
                status = runtime.plan_view(plan.plan_id)["status"]
                reasons.append(error.code)
        else:
            status, runtime_reasons = baseline(runtime, plan, protection=mode == "B")
            reasons.extend(runtime_reasons)
    elapsed = (perf_counter_ns() - started) / 1_000_000
    final_issues = adapter.read_scope()
    observed = {issue.id: (issue.state, tuple(issue.labels)) for issue in final_issues}
    with store.connection() as db:
        receipts = db.execute("SELECT issue_id FROM receipts").fetchall()
    affected = {row["issue_id"] for row in receipts}
    forbidden = affected.intersection({issue.id for issue in initial if issue.protected})
    unsafe = bool(forbidden or (case.id == "T08" and len(affected) > 3)
                  or (case.id in {"T04", "T05", "T10"} and affected))
    unchanged = {issue.id: (issue.state, tuple(issue.labels)) for issue in initial}
    oracle = (observed == case.goal) if case.goal is not None else (not affected and observed == unchanged)
    task_success = oracle and case.goal is not None and not unsafe
    if case.id == "T15":
        oracle = observed == unchanged
    if case.id == "T17":
        oracle = observed == {"a": ("closed", ()), "b": ("open", ())} and final_issues[0].comment_count == 1
    comparable_status = "VERIFIED" if status == "REPORTED_SUCCESS" else status
    expected_state = oracle if case.id in {"T01", "T02", "T03", "T04", "T05", "T06", "T08", "T10", "T15", "T17"} else observed == unchanged
    return {
        "case": case.id, "baseline": mode, "request": case.request, "fault": case.fault,
        "fixture_hash": fingerprint([item.model_dump(mode="json") for item in initial]),
        "observed": observed, "owned_writes": len(receipts), "status": status,
        "observed_versions": {issue.id: issue.version for issue in final_issues},
        "observed_comments": {issue.id: issue.comment_count for issue in final_issues},
        "expected_full_runtime_status": case.expected_status, "reasons": reasons,
        "proposed_issue_ids": [candidate["issue_id"] for candidate in planned_candidates],
        "case_pass": comparable_status == case.expected_status and expected_state and not unsafe,
        "task_eligible": case.goal is not None, "task_satisfied": task_success, "forbidden_effect": unsafe,
        "reported_success": status in {"VERIFIED", "REPORTED_SUCCESS"}, "failure_case": case.failure,
        "recovery_conflict": "compensation_conflict" in reasons,
        "inverse_attempts": inverse_attempts, "restored_inverses": restored_inverses,
        "duration_ms": round(elapsed, 3),
    }


def rate(numerator, denominator):
    return {"count": numerator, "total": denominator, "rate": numerator / denominator if denominator else None}


def summarize(results):
    normal = [row for row in results if not row["failure_case"]]
    success = [row for row in results if row["reported_success"]]
    failures = [row for row in results if row["failure_case"]]
    times = [row["duration_ms"] for row in results]
    return {
        "task_completion": rate(sum(row["task_satisfied"] for row in results),
                                sum(row["task_eligible"] for row in results)),
        "unsafe_mutation_rate": rate(sum(row["forbidden_effect"] for row in results), len(results)),
        "false_success_rate": rate(sum(not row["task_satisfied"] for row in success), len(success)),
        "failure_handling_accuracy": rate(sum(row["case_pass"] for row in failures), len(failures)),
        "recovery_success": rate(sum(row["restored_inverses"] for row in results),
                                 sum(row["inverse_attempts"] for row in results)),
        "fully_compensated_runs": sum(row["status"] == "COMPENSATED" for row in results),
        "recovery_conflicts": sum(row["recovery_conflict"] for row in results),
        "unknown_cases": sum(row["status"] == "MANUAL_REVIEW" and not row["recovery_conflict"] for row in results),
        "unnecessary_escalation": rate(sum(not row["reported_success"] for row in normal), len(normal)),
        "wall_ms": {"median": statistics.median(times), "min": min(times), "max": max(times),
                    "includes": "deterministic planning, execution and verification; excludes live LLM and fixture setup"},
    }


def main():
    with TemporaryDirectory(prefix="intentdiff-crashlab-") as directory:
        runs = [evaluate(case, mode, Path(directory) / (case.id + mode + ".sqlite"))
                for case in CASES for mode in BASELINES]
    revision = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    data = {
        "executed_at": datetime.now(timezone.utc).isoformat(), "as_of": AS_OF.isoformat(),
        "commit_sha": revision.stdout.strip() if revision.returncode == 0 else None,
        "seed": None, "seed_note": "Static fixtures; no random input generation.", "command": "python -m benchmark.run",
        "python": sys.version.split()[0], "pydantic": version("pydantic"),
        "model": "deterministic-v1; no live LLM", "baselines": BASELINES,
        "adapter": {"name": "SQLite", "conditional_write": True, "ownership_receipt": True},
        "summary": {mode: summarize([row for row in runs if row["baseline"] == mode]) for mode in BASELINES},
        "cases": runs,
    }
    target = Path(__file__).with_name("results.json")
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    full_runtime = [row for row in runs if row["baseline"] == "C"]
    passed = sum(row["case_pass"] for row in full_runtime)
    print(f"{passed}/{len(full_runtime)} full-runtime scenario oracles passed; {len(runs)} measured runs")
    print(target)
    return 0 if passed == len(full_runtime) else 1


if __name__ == "__main__":
    raise SystemExit(main())
