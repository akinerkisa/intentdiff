from datetime import timedelta
import re

from .domain import (
    LABELS, REPOSITORY, RESERVED, Action, Decision, Fields, Finding, Plan,
    diff, is_protected, plan_digest, snapshot_hash, stale_enough,
)

SECURITY_TERMS = re.compile(r"\b(?:vulnerabilit\w*|security|credential leak|auth bypass|cve-\d+)\b", re.I)

def eligible(judgment, issue):
    return (
        judgment is not None
        and judgment.confidence_band == "high"
        and judgment.category not in {"security", "uncertain"}
        and judgment.reason_code == "semantic_match"
        and bool(judgment.evidence)
        and all(item.quote in getattr(issue, item.field) for item in judgment.evidence)
        and not SECURITY_TERMS.search(issue.title + " " + issue.body)
    )


def transition(candidate, before):
    if candidate.op == "issue.close":
        return Fields(state="closed", labels=before.labels)
    if candidate.op == "issue.reopen":
        return Fields(state="open", labels=before.labels)
    labels = set(before.labels)
    if candidate.op == "issue.add_label":
        labels.add(candidate.label_id)
    else:
        labels.discard(candidate.label_id)
    return Fields(state=before.state, labels=sorted(labels))


def project(plan_id, request, contract, issues, candidates, classifications, decisions, mode, now,
            *, revision=1, supersedes_plan_id=None):
    issues = sorted(issues, key=lambda issue: issue.id)
    snapshot = {issue.id: issue for issue in issues}
    projected = snapshot.copy()
    classified = {item.issue_id: item for item in classifications}
    actions, findings = [], []
    action_ids, touched_fields, mutated = set(), {}, set()
    for candidate in candidates:
        start = len(findings)

        def fail(invariant, reason):
            findings.append(Finding(invariant=invariant, reason=reason, action_id=candidate.action_id))

        issue = projected.get(candidate.issue_id)
        if candidate.action_id in action_ids:
            fail("INV-06", "duplicate_action_id")
        action_ids.add(candidate.action_id)
        field = (candidate.issue_id, candidate.label_id)
        if field in touched_fields:
            fail("INV-06", "duplicate_or_contradictory_change")
        touched_fields[field] = candidate.op
        if (
            issue is None or candidate.repository_id != REPOSITORY
            or (contract.target_ids is not None and candidate.issue_id not in contract.target_ids)
        ):
            fail("INV-01", "out_of_scope")
            continue

        judgment = classified.get(issue.id)
        if is_protected(issue, contract):
            fail("INV-02", "protected_or_excluded")
        if candidate.op == "issue.close":
            if contract.operation != "close_stale" or not stale_enough(issue, contract):
                fail("INV-03", "close_preconditions")
        elif candidate.op == "issue.reopen":
            if contract.operation != "reopen_explicit" or not contract.target_ids or issue.state != "closed":
                fail("INV-05", "reopen_requires_explicit_closed_target")
        elif (
            contract.operation != "triage" or candidate.label_id not in LABELS
            or candidate.label_id not in contract.allowed_label_ids
            or (contract.label_edit is not None and (
                not contract.target_ids or candidate.op != f"issue.{contract.label_edit}_label"
            ))
            or (contract.label_edit is None and (
                judgment is None or candidate.op != "issue.add_label" or candidate.label_id != judgment.category
            ))
        ):
            fail("INV-05", "label_operation_outside_contract")
        if candidate.label_id in RESERVED:
            fail("INV-02", "reserved_label")
        if candidate.op in {"issue.close", "issue.reopen"} and candidate.label_id is not None:
            fail("INV-05", "unexpected_label")
        if candidate.op != "issue.reopen" and not eligible(judgment, issue):
            fail("INV-07", "classification_ineligible")
        if len(findings) > start:
            continue
        before = Fields.of(issue)
        after = transition(candidate, before)
        if before == after:
            continue
        actions.append(Action(
            **candidate.model_dump(), expected_before=before, expected_after=after,
            expected_version=issue.version, classification_ref=issue.id if judgment else None,
        ))
        projected[issue.id] = issue.model_copy(update={**after.model_dump(), "version": issue.version + 1})
        mutated.add(issue.id)

    if len(mutated) > contract.max_distinct_issues or len(actions) > contract.max_mutations:
        findings.append(Finding(invariant="INV-04", reason="whole_plan_budget"))
    for issue in issues:
        if is_protected(issue, contract) and projected[issue.id] != issue:
            findings.append(Finding(invariant="INV-02", reason="protected_final_state"))
    d3 = Decision(
        stage="D3", outcome="REJECT" if findings else "ADMISSIBLE",
        reason_codes=[f.invariant + ":" + f.reason for f in findings] or ["whole_plan_checks_passed"],
        evidence_refs=[c.action_id for c in candidates],
    )
    plan = Plan(
        plan_id=plan_id, revision=revision, supersedes_plan_id=supersedes_plan_id,
        request=request, contract=contract, snapshot=issues,
        snapshot_fingerprint=snapshot_hash(issues), provider_mode=mode, candidates=candidates,
        classifications=sorted(classifications, key=lambda item: item.issue_id),
        actions=actions, predicted_diff=diff(snapshot, projected),
        invariant_results=findings,
        unresolved_items=sorted({ref for d in decisions if d.stage == "D2" and d.outcome == "REVIEW"
                                 for ref in d.evidence_refs}),
        decisions=[*decisions, d3], created_at=now, expires_at=now + timedelta(minutes=10),
    )
    return plan.model_copy(update={"digest": plan_digest(plan)})
