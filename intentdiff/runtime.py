from datetime import datetime, timedelta
import json
import sqlite3
from uuid import uuid4

from .domain import Action, Decision, Fields, Issue, Plan, REPOSITORY, diff, plan_digest, snapshot_hash
from .policy import project
from .store import DeliveryUnknown, ObservationUnavailable, Rejected, timestamp


def identifier():
    return uuid4().hex


def indexed(issues):
    return {item.id: item for item in issues}


def decision(stage, outcome, reason, *refs):
    return Decision(stage=stage, outcome=outcome, reason_codes=[reason], evidence_refs=list(refs))


class Runtime:
    def __init__(self, store, adapter):
        self.store = store
        self.adapter = adapter
        self.clock = store.clock

    def save_plan(self, plan):
        status = "READY_FOR_APPROVAL"
        if plan.invariant_results:
            status = "REJECTED"
        elif not plan.actions:
            status = "NO_CHANGES"
        with self.store.connection(write=True) as db:
            if plan.supersedes_plan_id:
                prior, prior_status = self._plan(db, plan.supersedes_plan_id)
                if prior_status not in {"READY_FOR_APPROVAL", "APPROVED"} or prior.revision + 1 != plan.revision:
                    raise Rejected("revision_conflict")
                db.execute("UPDATE plans SET status='STALE' WHERE id=?", (prior.plan_id,))
                db.execute("UPDATE approvals SET revoked_at=? WHERE plan_id=? AND consumed_by_run_id IS NULL",
                           (timestamp(self.clock()), prior.plan_id))
                self.store.event(db, decision("D4", "STALE", "superseded_revision", plan.plan_id),
                                 plan_id=prior.plan_id)
            db.execute("INSERT INTO plans VALUES(?,?,?)", (plan.plan_id, status, plan.model_dump_json()))
            for event in plan.decisions:
                self.store.event(db, event, plan_id=plan.plan_id)
        return self.plan_view(plan.plan_id)

    def _plan(self, db, plan_id):
        row = db.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
        if row is None:
            raise Rejected("unknown_plan", 404)
        return Plan.model_validate_json(row["data"]), row["status"]

    def plan_view(self, plan_id):
        with self.store.connection() as db:
            plan, status = self._plan(db, plan_id)
            grant = db.execute(
                "SELECT id,consumed_by_run_id FROM approvals WHERE plan_id=? AND revoked_at IS NULL",
                (plan_id,),
            ).fetchone()
        return {**plan.model_dump(mode="json"), "status": status,
                "approval_id": grant["id"] if grant and status == "APPROVED" else None,
                "run_id": grant["consumed_by_run_id"] if grant else None,
                "events": self.store.events(plan_id=plan_id)}

    def reject(self, plan_id):
        with self.store.connection(write=True) as db:
            _, status = self._plan(db, plan_id)
            if status not in {"READY_FOR_APPROVAL", "APPROVED"}:
                raise Rejected("plan_not_reviewable")
            db.execute("UPDATE plans SET status='REJECTED' WHERE id=?", (plan_id,))
            db.execute("UPDATE approvals SET revoked_at=? WHERE plan_id=? AND consumed_by_run_id IS NULL",
                       (timestamp(self.clock()), plan_id))
            self.store.event(db, decision("D4", "DENY", "operator_rejected"), plan_id=plan_id)

    def _gate(self, db, plan, revision, digest, now):
        if revision != plan.revision or digest != plan.digest or plan_digest(plan) != plan.digest:
            return "DENY", "digest_or_revision_mismatch"
        if now >= plan.expires_at:
            return "EXPIRED", "approval_expired"
        if plan.snapshot_fingerprint != snapshot_hash(self.adapter._list(db)):
            return "STALE", "snapshot_changed"
        rebuilt = project(
            plan.plan_id, plan.request, plan.contract, plan.snapshot, plan.candidates,
            plan.classifications, [d for d in plan.decisions if d.stage != "D3"],
            plan.provider_mode, plan.created_at, revision=plan.revision,
            supersedes_plan_id=plan.supersedes_plan_id,
        )
        if rebuilt != plan or rebuilt.invariant_results or not rebuilt.actions:
            return "DENY", "policy_recheck_failed"
        return "ALLOW", "state_and_policy_match"

    def _record_gate(self, db, plan_id, outcome, reason, run_id=None):
        if outcome in {"STALE", "EXPIRED"}:
            db.execute("UPDATE plans SET status=? WHERE id=?", (outcome, plan_id))
        self.store.event(db, decision("D4", outcome, reason), plan_id=plan_id, run_id=run_id)

    def approve(self, plan_id, revision, digest, operator):
        grant = identifier()
        with self.store.connection(write=True) as db:
            now = self.clock()
            plan, status = self._plan(db, plan_id)
            if status != "READY_FOR_APPROVAL":
                raise Rejected("plan_not_approvable")
            outcome, reason = self._gate(db, plan, revision, digest, now)
            self._record_gate(db, plan_id, outcome, reason)
            if outcome == "ALLOW":
                db.execute(
                    "INSERT INTO approvals(id,plan_id,revision,digest,operator,created,expires) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (grant, plan_id, revision, digest, operator, timestamp(now), timestamp(plan.expires_at)),
                )
                db.execute("UPDATE plans SET status='APPROVED' WHERE id=?", (plan_id,))
        if outcome != "ALLOW":
            raise Rejected(reason)
        return {"approval_id": grant, "plan_id": plan_id, "revision": revision, "digest": digest,
                "operator_id": operator, "expires_at": timestamp(plan.expires_at)}

    def start(self, approval_id, request_id, operator):
        run_id = identifier()
        existing = None
        with self.store.connection(write=True) as db:
            now = self.clock()
            deadline = now + timedelta(minutes=2)
            grant = db.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
            if grant is None or grant["operator"] != operator or grant["revoked_at"]:
                raise Rejected("invalid_approval", 403)
            previous = db.execute("SELECT * FROM runs WHERE request_id=?", (request_id,)).fetchone()
            if previous:
                if previous["approval_id"] != approval_id:
                    raise Rejected("idempotency_key_conflict")
                existing = previous["id"]
            else:
                if grant["consumed_by_run_id"]:
                    raise Rejected("approval_consumed")
                plan, status = self._plan(db, grant["plan_id"])
                if status != "APPROVED":
                    raise Rejected("plan_not_approved")
                if db.execute("SELECT 1 FROM runs WHERE repository_id=? AND active=1", (REPOSITORY,)).fetchone():
                    raise Rejected("repository_busy")
                outcome, reason = self._gate(db, plan, grant["revision"], grant["digest"], now)
                if now >= datetime.fromisoformat(grant["expires"]):
                    outcome, reason = "EXPIRED", "approval_expired"
                if outcome == "ALLOW":
                    db.execute(
                        "INSERT INTO runs VALUES(?,?,?,?,?,'EXECUTING',1,?,?,NULL)",
                        (run_id, request_id, approval_id, plan.plan_id, REPOSITORY,
                         timestamp(now), timestamp(deadline)),
                    )
                    updated = db.execute(
                        "UPDATE approvals SET consumed_by_run_id=? WHERE id=? AND consumed_by_run_id IS NULL",
                        (run_id, approval_id),
                    )
                    if updated.rowcount != 1:
                        raise Rejected("approval_consumed")
                    db.execute("UPDATE plans SET status='EXECUTING' WHERE id=?", (plan.plan_id,))
                self._record_gate(db, plan.plan_id, outcome, reason, run_id if outcome == "ALLOW" else None)
        if existing:
            return self.run_view(existing)
        if outcome != "ALLOW":
            raise Rejected(reason)
        return self._execute(run_id, plan, deadline)

    def _pending(self, run_id, action, recovery):
        intent = {**action.model_dump(mode="json"), "timestamp": timestamp(self.clock()), "inverse": recovery}
        with self.store.connection(write=True) as db:
            db.execute(
                "INSERT INTO journal(run_id,action_id,phase,intent) VALUES(?,?,'PENDING',?)",
                (run_id, action.action_id, json.dumps(intent)),
            )

    def _event(self, run_id, plan, stage, outcome, reason, *refs, status=None):
        with self.store.connection(write=True) as db:
            if status:
                db.execute("UPDATE runs SET status=? WHERE id=? AND active=1", (status, run_id))
            self.store.event(db, decision(stage, outcome, reason, *refs), plan.plan_id, run_id)

    def _verify(self, run_id, action, scope):
        observed = indexed(self.adapter.read_verification())
        receipt = self.adapter.receipt(action.action_id)
        if receipt is None:
            return ("NOT_APPLIED" if observed == scope else "UNKNOWN"), observed, receipt
        if receipt["run_id"] != run_id or receipt["issue_id"] != action.issue_id:
            return "UNKNOWN", observed, receipt
        before, after = (Issue.model_validate_json(receipt[field]) for field in ("before", "after"))
        expected = scope[action.issue_id].model_copy(update={
            **action.expected_after.model_dump(),
            "version": action.expected_version + 1, "updated_at": after.updated_at,
        })
        if before != scope[action.issue_id] or after != expected or observed.get(action.issue_id) != expected:
            return "UNKNOWN", observed, receipt
        return ("MATCH" if observed == (scope | {action.issue_id: expected}) else "CONFLICT"), observed, receipt

    def _step(self, run_id, plan, action, scope, deadline, recovery=False):
        self._pending(run_id, action, recovery)
        error = None
        try:
            self.adapter.apply(run_id, action, scope, deadline)
        except Rejected as rejected:
            error = rejected.code
        except (DeliveryUnknown, sqlite3.Error):
            error = "delivery_unknown"
            self._event(run_id, plan, "D6", "RECONCILE", error, action.action_id, status="RECONCILING")
        try:
            outcome, observed, receipt = self._verify(run_id, action, scope)
        except (ObservationUnavailable, sqlite3.Error):
            outcome, observed, receipt = "UNKNOWN", None, None
        evidence = {
            "issue": observed[action.issue_id].model_dump(mode="json")
            if observed is not None and action.issue_id in observed else None,
            "receipt": receipt,
            "timestamp": timestamp(self.clock()),
        }
        with self.store.connection(write=True) as db:
            db.execute("UPDATE journal SET phase=?,observed=?,error=? WHERE run_id=? AND action_id=?",
                       (outcome, json.dumps(evidence), error, run_id, action.action_id))
            self.store.event(db, decision(
                "D5", {"MATCH": "MATCH", "UNKNOWN": "UNKNOWN"}.get(outcome, "MISMATCH"),
                outcome.lower(), action.action_id,
            ), plan.plan_id, run_id)
        return outcome, observed, error

    def _execute(self, run_id, plan, deadline):
        scope = indexed(plan.snapshot)
        owned = []
        for action in plan.actions:
            try:
                current = indexed(self.adapter.read_scope())
            except (ObservationUnavailable, sqlite3.Error):
                self._event(run_id, plan, "D5", "UNKNOWN", "precondition_read_unavailable", action.action_id)
                return self._finish(run_id, plan, "MANUAL_REVIEW", None)
            if current != scope or self.clock() >= deadline:
                self._event(run_id, plan, "D4", "STALE", "step_preconditions_changed", action.action_id)
                return self._recover(run_id, plan, owned, scope, current)
            outcome, observed, error = self._step(run_id, plan, action, scope, deadline)
            if outcome == "UNKNOWN":
                # A definitively rejected CAS can have an unrelated state difference but no owned effect.
                if error in {"scope_conflict", "cas_conflict", "run_deadline"} and observed is not None:
                    return self._recover(run_id, plan, owned, scope, observed)
                return self._finish(run_id, plan, "MANUAL_REVIEW", observed)
            if outcome == "NOT_APPLIED":
                return self._recover(run_id, plan, owned, scope, observed)
            scope = scope | {action.issue_id: observed[action.issue_id]}
            owned.append(action)
            if outcome == "CONFLICT":
                return self._recover(run_id, plan, owned, scope, observed)
            if error == "delivery_unknown" and len(owned) < len(plan.actions):
                return self._recover(run_id, plan, owned, scope, observed)

        try:
            observed = indexed(self.adapter.read_scope())
        except (ObservationUnavailable, sqlite3.Error):
            self._event(run_id, plan, "D5", "UNKNOWN", "final_read_unavailable")
            return self._finish(run_id, plan, "MANUAL_REVIEW", None)
        if scope != observed or diff(indexed(plan.snapshot), observed) != plan.predicted_diff:
            self._event(run_id, plan, "D5", "MISMATCH", "final_postconditions")
            return self._recover(run_id, plan, owned, scope, observed)
        self._event(run_id, plan, "D5", "MATCH", "final_postconditions")
        return self._finish(run_id, plan, "VERIFIED", observed)

    def _recover(self, run_id, plan, owned, owned_scope, observed):
        if not owned:
            self._event(run_id, plan, "D6", "NONE", "no_verified_owned_changes")
            return self._finish(run_id, plan, "PARTIAL_FAILURE", observed)
        self._event(run_id, plan, "D6", "COMPENSATE", "reverse_verified_owned_changes",
                    status="PARTIAL_FAILURE")
        self._event(run_id, plan, "D6", "COMPENSATE", "start_inverse_actions", status="COMPENSATING")
        deadline = self.clock() + timedelta(minutes=1)
        for action in reversed(owned):
            issue = observed.get(action.issue_id)
            if issue != owned_scope[action.issue_id] or Fields.of(issue) != action.expected_after:
                self._event(run_id, plan, "D6", "MANUAL_REVIEW", "compensation_conflict", action.action_id)
                return self._finish(run_id, plan, "MANUAL_REVIEW", observed)
            inverse_ops = {"issue.close": "issue.reopen", "issue.reopen": "issue.close",
                           "issue.add_label": "issue.remove_label", "issue.remove_label": "issue.add_label"}
            inverse = Action(
                action_id=identifier(), issue_id=action.issue_id, op=inverse_ops[action.op],
                label_id=action.label_id, expected_before=action.expected_after,
                expected_after=action.expected_before, expected_version=issue.version,
                reason_code="inverse_of:" + action.action_id,
            )
            outcome, observed, _ = self._step(run_id, plan, inverse, observed, deadline, recovery=True)
            if outcome != "MATCH":
                self._event(run_id, plan, "D6", "MANUAL_REVIEW", "inverse_unverified", inverse.action_id)
                return self._finish(run_id, plan, "MANUAL_REVIEW", observed)
            owned_scope[action.issue_id] = observed[action.issue_id]
        try:
            observed = indexed(self.adapter.read_scope())
        except (ObservationUnavailable, sqlite3.Error):
            return self._finish(run_id, plan, "MANUAL_REVIEW", None)
        if any(observed.get(action.issue_id) != owned_scope[action.issue_id] for action in owned):
            return self._finish(run_id, plan, "MANUAL_REVIEW", observed)
        return self._finish(run_id, plan, "COMPENSATED", observed)

    def _finish(self, run_id, plan, status, observed):
        result = self._result(plan, status, observed)
        with self.store.connection(write=True) as db:
            db.execute("UPDATE runs SET status=?,active=0,result=? WHERE id=? AND active=1",
                       (status, json.dumps(result), run_id))
            db.execute("UPDATE plans SET status=? WHERE id=?", (status, plan.plan_id))
            if status == "MANUAL_REVIEW":
                self.store.event(db, decision("D6", "MANUAL_REVIEW", "operator_review_required"),
                                 plan.plan_id, run_id)
        self.adapter.finish_run(run_id)
        return self.run_view(run_id)

    def _result(self, plan, status, observed):
        baseline = indexed(plan.snapshot)
        metadata_changes = None
        if observed is not None:
            metadata_changes = []
            for issue_id in sorted(baseline.keys() & observed.keys()):
                before = baseline[issue_id].model_dump(mode="json")
                after = observed[issue_id].model_dump(mode="json")
                changed_fields = sorted(key for key in before if key not in {"state", "labels"}
                                        and before[key] != after[key])
                if changed_fields:
                    metadata_changes.append({"issue_id": issue_id, "changed_fields": changed_fields,
                                             "before_version": before["version"], "after_version": after["version"]})
        return {
            "status": status,
            "observed_diff": None if observed is None else [
                effect.model_dump(mode="json") for effect in diff(baseline, observed)
            ],
            "snapshot_fingerprint": plan.snapshot_fingerprint,
            "observed_fingerprint": None if observed is None else snapshot_hash(observed.values()),
            "unknown_issue_ids": sorted(baseline if observed is None else baseline.keys() - observed.keys()),
            "new_issue_ids": [] if observed is None else sorted(observed.keys() - baseline.keys()),
            "metadata_changes": metadata_changes,
            "observed_at": None if observed is None else timestamp(self.clock()),
            "scope": "local repository only",
            "recovery_limit": "Owned issue fields only; journal and version increments remain.",
        }

    def run_view(self, run_id):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise Rejected("unknown_run", 404)
            journal = db.execute("SELECT * FROM journal WHERE run_id=? ORDER BY rowid", (run_id,)).fetchall()
        result = dict(row)
        result["result"] = json.loads(row["result"]) if row["result"] else None
        result["journal"] = [
            {**dict(entry), "intent": json.loads(entry["intent"]),
             "observed": json.loads(entry["observed"]) if entry["observed"] else None} for entry in journal
        ]
        result["events"] = self.store.events(run_id=run_id)
        return result

    def reconcile(self, run_id, *, startup=False):
        run = self.run_view(run_id)
        if run["active"] and not startup:
            raise Rejected("run_active")
        if not run["active"] and run["status"] != "MANUAL_REVIEW":
            return run
        with self.store.connection() as db:
            plan, _ = self._plan(db, run["plan_id"])
        try:
            observed = indexed(self.adapter.read_scope())
        except (ObservationUnavailable, sqlite3.Error):
            observed = None
        for entry in run["journal"]:
            if entry["phase"] not in {"PENDING", "UNKNOWN"}:
                continue
            action_id = entry["action_id"]
            try:
                receipt = self.adapter.receipt(action_id)
            except sqlite3.Error:
                receipt = None
            current = observed.get(entry["intent"]["issue_id"]) if observed is not None else None
            matches = (receipt is not None and receipt["run_id"] == run_id and current is not None
                       and current == Issue.model_validate_json(receipt["after"]))
            with self.store.connection(write=True) as db:
                db.execute("UPDATE journal SET phase=?,observed=? WHERE run_id=? AND action_id=?", (
                    "RECOVERED_RECEIPT" if matches else "UNKNOWN",
                    json.dumps({"receipt": receipt, "issue": current.model_dump(mode="json") if current else None}),
                    run_id, action_id,
                ))
        self._event(run_id, plan, "D6", "RECONCILE", "read_only_reconciliation")
        if run["active"]:
            return self._finish(run_id, plan, "MANUAL_REVIEW", observed)
        if observed is not None:
            result = self._result(plan, "MANUAL_REVIEW", observed)
            with self.store.connection(write=True) as db:
                db.execute("UPDATE runs SET result=? WHERE id=? AND status='MANUAL_REVIEW'",
                           (json.dumps(result), run_id))
        return self.run_view(run_id)

    def recover_after_restart(self):
        with self.store.connection() as db:
            active = [row["id"] for row in db.execute("SELECT id FROM runs WHERE active=1")]
        for run_id in active:
            self.reconcile(run_id, startup=True)
