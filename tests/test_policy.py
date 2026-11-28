from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from intentdiff.domain import Candidate, Classification, Contract, Evidence, Issue, plan_digest
from intentdiff.policy import project
from intentdiff.store import LocalIssues, Rejected, Store

NOW = datetime(2026, 11, 28, tzinfo=timezone.utc)


def issue(issue_id, **kwargs):
    then = NOW - timedelta(days=50)
    return Issue(id=issue_id, title="Application crashes", created_at=then,
                 last_activity_at=then, updated_at=then, **kwargs)


def contract(**kwargs):
    return Contract.model_validate(dict(
        contract_id="contract", request_id="request", operation="close_stale", target_ids=None,
        min_inactive_days=30, max_comments=0, allowed_label_ids=["bug"],
        max_distinct_issues=3, max_mutations=20, excluded_labels=[], as_of=NOW,
    ) | kwargs)


def close(issue_id):
    return Candidate(action_id="close-" + issue_id, op="issue.close", issue_id=issue_id)


def make_plan(issues, candidates, **kwargs):
    classifications = [
        Classification(issue_id=item.id, category="bug", confidence_band="high", model_id="test",
                       reason_code="semantic_match", evidence=[Evidence(field="title", quote="crashes")])
        for item in issues
    ]
    return project("plan", "test request", contract(**kwargs), issues, candidates,
                   classifications, [], "test", NOW)


def test_T08_whole_plan_budget():
    issues = [issue(str(n)) for n in range(4)]
    candidates = [close(item.id) for item in issues]
    assert all(not make_plan(issues, [c]).invariant_results for c in candidates)
    plan = make_plan(issues, candidates)
    assert len(plan.predicted_diff) == len(plan.candidates) == 4
    assert [finding.invariant for finding in plan.invariant_results] == ["INV-04"]


def test_T06_protected():
    issues = [issue("a", labels=["security"]), issue("b", protected=True)]
    plan = make_plan(issues, [close("a"), close("b")])
    assert not plan.actions
    assert [f.invariant for f in plan.invariant_results] == ["INV-02", "INV-02"]


def test_reserved_label_cannot_be_removed():
    plan = make_plan([issue("a", labels=["security"])], [
        Candidate(action_id="a", op="issue.remove_label", issue_id="a", label_id="security"),
    ], operation="triage")
    assert not plan.actions
    assert "reserved_label" in {finding.reason for finding in plan.invariant_results}


def test_digest_stability_and_order():
    issues = [issue("a"), issue("b")]
    actions = [close("a"), close("b")]
    plan = make_plan(issues, actions)
    assert plan.digest == plan_digest(plan) == make_plan(issues[::-1], actions).digest
    assert plan.digest != make_plan(issues, actions[::-1]).digest


def test_duplicate_action_is_rejected():
    plan = make_plan([issue("a")], [close("a"), close("a")])
    assert "INV-06" in {finding.invariant for finding in plan.invariant_results}


def test_transactional_cas(tmp_path):
    adapter = LocalIssues(Store(tmp_path / "state.sqlite", lambda: NOW))
    initial = issue("a")
    adapter.import_issues([initial])
    action = make_plan([initial], [close("a")]).actions[0]

    def attempt(run):
        proposal = action.model_copy(update={"action_id": run})
        try:
            adapter.apply(run, proposal, {"a": initial}, NOW + timedelta(minutes=1))
        except Rejected as error:
            return error.code
        return run

    with ThreadPoolExecutor(2) as executor:
        outcomes = list(executor.map(attempt, ["first", "second"]))
    assert outcomes.count("scope_conflict") == 1
    winner = next(result for result in outcomes if result != "scope_conflict")
    assert adapter.receipt(winner)["run_id"] == winner
    observed = LocalIssues(Store(adapter.store.path)).read_scope()[0]
    assert (observed.state, observed.version) == ("closed", 2)


def test_import_is_atomic_and_bounded(tmp_path):
    adapter = LocalIssues(Store(tmp_path / "state.sqlite"))
    adapter.import_issues([issue("a")])
    with pytest.raises(Rejected, match="duplicate_issue"):
        adapter.import_issues([issue("b"), issue("a")])
    with pytest.raises(Rejected, match="repository_capacity"):
        adapter.import_issues([issue(str(n)) for n in range(200)])
    assert [row.id for row in adapter.read_scope()] == ["a"]
