from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from fastapi.testclient import TestClient
import pytest

from intentdiff.api import create_app
from intentdiff.store import Rejected, Store
from test_policy import NOW, close, issue, make_plan


SECRET = "test-only-operator-secret-0001"
AUTH = {"Authorization": "Bearer " + SECRET}


@pytest.fixture
def sandbox(tmp_path):
    app = create_app(tmp_path / "state.sqlite", SECRET, clock=lambda: NOW)
    with TestClient(app, base_url="http://localhost") as client:
        yield client, app.state.runtime


def ready(sandbox):
    _, runtime = sandbox
    initial = issue("a")
    runtime.adapter.import_issues([initial])
    plan = make_plan([initial], [close("a")])
    runtime.save_plan(plan)
    return plan


def approve(client, plan):
    response = client.post(
        "/api/v1/plans/plan/approve", headers=AUTH, json={"revision": 1, "digest": plan.digest},
    )
    assert response.status_code == 200, response.json()
    return response.json()["approval_id"]


def test_T01_verified_persistent_mutation(sandbox):
    client, runtime = sandbox
    plan = ready(sandbox)
    grant = approve(client, plan)
    result = client.post("/api/v1/runs", headers=AUTH, json={"approval_id": grant, "request_id": "run"})
    assert result.status_code == 200
    run = result.json()
    assert run["status"] == "VERIFIED" and run["journal"][0]["phase"] == "MATCH"
    assert run["result"]["observed_diff"] == plan.model_dump(mode="json")["predicted_diff"]
    with Store(runtime.store.path).connection() as db:
        assert db.execute("SELECT version FROM issues").fetchone()[0] == 2
    assert client.get("/api/v1/issues", headers=AUTH).json()["items"][0]["state"] == "closed"


def test_T10_comment_after_approval(sandbox):
    client, runtime = sandbox
    token = approve(client, ready(sandbox))
    runtime.adapter.operator_comment("a")
    result = client.post("/api/v1/runs", headers=AUTH, json={"approval_id": token, "request_id": "stale"})
    assert result.json() == {"reason": "snapshot_changed"}
    assert runtime.plan_view("plan")["status"] == "STALE"
    assert runtime.adapter.read_scope()[0].state == "open"


def test_approval_auth_digest_and_replay(sandbox):
    client, runtime = sandbox
    plan = ready(sandbox)
    url = "/api/v1/plans/plan/approve"
    assert client.post(url, json={"revision": 1, "digest": plan.digest}).status_code == 401
    assert client.post(url, headers=AUTH, json={"revision": 1, "digest": "0" * 64}).status_code == 409
    assert client.post(url, headers=AUTH, json={"revision": 1, "digest": plan.digest,
                                               "operator_id": "other"}).status_code == 422
    token = approve(client, plan)
    assert client.post("/api/v1/runs", json={"approval_id": token, "request_id": "same"}).status_code == 401
    with ThreadPoolExecutor(2) as pool:
        runs = list(pool.map(lambda _: runtime.start(token, "same", "local-operator"), range(2)))
    assert runs[0]["id"] == runs[1]["id"]
    assert runtime.adapter.read_scope()[0].version == 2
    with pytest.raises(Rejected, match="approval_consumed"):
        runtime.start(token, "different", "local-operator")


def test_approval_expiry(sandbox):
    client, runtime = sandbox
    token = approve(client, ready(sandbox))
    runtime.clock = lambda: NOW + timedelta(minutes=10)
    with pytest.raises(Rejected, match="approval_expired"):
        runtime.start(token, "expired", "local-operator")
    assert runtime.adapter.read_scope()[0].version == 1


def test_blocked_plan_unapprovable(sandbox):
    client, runtime = sandbox
    issues = [issue(str(n)) for n in range(4)]
    runtime.adapter.import_issues(issues)
    plan = make_plan(issues, [close(item.id) for item in issues])
    assert runtime.save_plan(plan)["status"] == "REJECTED"
    response = client.post("/api/v1/plans/plan/approve", headers=AUTH,
                           json={"revision": 1, "digest": plan.digest})
    assert response.status_code == 409
    assert runtime.adapter.read_scope() == issues
