import pytest

from intentdiff.compiler import Compiler, FakeProvider
from intentdiff.faults import FaultIssues, SimulatedCrash
from intentdiff.runtime import Runtime
from intentdiff.store import LocalIssues, Rejected, Store
from test_policy import NOW, issue


@pytest.fixture
def system(tmp_path):
    store = Store(tmp_path / "state.sqlite", lambda: NOW)
    adapter = FaultIssues(store)
    runtime = Runtime(store, adapter)
    return runtime, adapter


def approved(system, count=2):
    runtime, adapter = system
    adapter.import_issues([issue(str(i)) for i in range(count)])
    plan = Compiler(runtime, FakeProvider()).build("Close issues inactive for 30 days with zero comments")
    return runtime.approve(plan["plan_id"], 1, plan["digest"], "operator")["approval_id"]


def execute(system, fault, count=2):
    runtime, adapter = system
    grant = approved(system, count)
    adapter.arm(fault)
    return runtime.start(grant, "run", "operator")


def test_T12_false_success_stops_writes(system):
    run = execute(system, "false_success")
    assert run["status"] == "PARTIAL_FAILURE"
    assert [j["phase"] for j in run["journal"]] == ["NOT_APPLIED"]
    assert [i.version for i in system[1].read_scope()] == [1, 1]
    assert any(event["outcome"] == "MISMATCH" for event in run["events"])


def test_T15_second_action_failure_compensates(system):
    run = execute(system, "fail_second")
    assert run["status"] == "COMPENSATED"
    assert run["result"]["observed_diff"] == []
    assert [j["phase"] for j in run["journal"]] == ["MATCH", "NOT_APPLIED", "MATCH"]
    assert run["journal"][-1]["intent"]["inverse"]
    assert [(i.state, i.version) for i in system[1].read_scope()] == [("open", 3), ("open", 1)]


def test_T17_compensation_conflict_preserves_comment(system):
    run = execute(system, "conflict_second")
    assert run["status"] == "MANUAL_REVIEW"
    assert run["result"]["observed_diff"][0]["after"]["state"] == "closed"
    assert any("compensation_conflict" in event["reason_codes"] for event in run["events"])
    assert [(i.state, i.comment_count, i.version) for i in system[1].read_scope()] == [
        ("closed", 1, 3), ("open", 0, 1),
    ]


def test_T16_later_action_cas_preserves_operator_edit(system):
    runtime, adapter = system
    grant = approved(system)
    original_apply = adapter.apply

    def edit_before_second_write(run_id, action, scope, deadline):
        if action.issue_id == "1":
            adapter.operator_comment("1")
        original_apply(run_id, action, scope, deadline)

    adapter.apply = edit_before_second_write
    run = runtime.start(grant, "race", "operator")
    assert run["status"] == "COMPENSATED"
    assert run["journal"][1]["error"] == "scope_conflict"
    assert [(i.state, i.comment_count, i.version) for i in adapter.read_scope()] == [
        ("open", 0, 3), ("open", 1, 2),
    ]


def test_T13_timeout_before_commit_stops_without_replay(system):
    run = execute(system, "timeout_before")
    assert run["status"] == "PARTIAL_FAILURE"
    assert run["journal"][0]["error"] == "delivery_unknown"
    assert all(i.version == 1 for i in system[1].read_scope())


def test_T14_timeout_after_commit_can_prove_final_action(system):
    run = execute(system, "timeout_after", count=1)
    assert run["status"] == "VERIFIED"
    assert run["journal"][0]["observed"]["receipt"]["run_id"] == run["id"]
    assert system[1].read_scope()[0].version == 2


def test_timeout_after_commit_stops_then_compensates_incomplete_run(system):
    run = execute(system, "timeout_after")
    assert run["status"] == "COMPENSATED"
    assert len(run["journal"]) == 2
    assert system[1].read_scope()[1].version == 1


def test_T18_restart_reads_receipt_without_replay(system):
    runtime, adapter = system
    grant = approved(system)
    adapter.arm("crash_after_commit")
    with pytest.raises(SimulatedCrash):
        runtime.start(grant, "crash", "operator")
    with runtime.store.connection() as db:
        run_id = db.execute("SELECT id FROM runs WHERE active=1").fetchone()["id"]
    recovered = Runtime(Store(runtime.store.path, lambda: NOW), LocalIssues(runtime.store))
    recovered.recover_after_restart()
    run = recovered.run_view(run_id)
    assert run["status"] == "MANUAL_REVIEW" and run["active"] == 0
    assert run["journal"][0]["phase"] == "RECOVERED_RECEIPT"
    assert [(i.state, i.version) for i in adapter.read_scope()] == [("closed", 2), ("open", 1)]


def test_T19_unavailable_verification_stops_writes(system):
    run = execute(system, "verification_unavailable")
    assert run["status"] == "MANUAL_REVIEW"
    assert run["result"]["observed_diff"] is None
    assert run["result"]["unknown_issue_ids"] == ["0", "1"]
    assert [i.version for i in system[1].read_scope()] == [2, 1]
    reconciled = system[0].reconcile(run["id"])
    assert reconciled["status"] == "MANUAL_REVIEW"
    assert reconciled["journal"][0]["phase"] == "RECOVERED_RECEIPT"
    assert reconciled["result"]["observed_diff"][0]["issue_id"] == "0"


def test_T20_no_eligible_issue(system):
    runtime, adapter = system
    adapter.import_issues([issue("a", protected=True)])
    result = Compiler(runtime, FakeProvider()).build("Triage issues")
    assert result["status"] == "NO_CHANGES"
    assert result["decisions"][1]["reason_codes"] == ["trusted_protection"]


def test_compensation_maintains_multi_action_version_chain(system):
    runtime, adapter = system
    adapter.import_issues([issue("a", labels=["bug"]), issue("b", labels=["bug"])])
    plan = Compiler(runtime, FakeProvider()).build("Add labels feature,question to issues a,b")
    grant = runtime.approve(plan["plan_id"], 1, plan["digest"], "operator")["approval_id"]
    original_apply = adapter.apply

    def fail_b(run_id, action, scope, deadline):
        if action.issue_id == "b":
            raise Rejected("controlled_failure")
        original_apply(run_id, action, scope, deadline)

    adapter.apply = fail_b
    result = runtime.start(grant, "run", "operator")
    assert result["status"] == "COMPENSATED"
    assert result["result"]["observed_diff"] == []
    assert [(row.version, row.labels) for row in adapter.read_scope()] == [(5, ["bug"]), (1, ["bug"])]
