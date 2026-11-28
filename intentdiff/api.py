from contextlib import asynccontextmanager
from hmac import compare_digest
import os
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .domain import ID, Issue, Strict, Text
from .compiler import Compiler, FakeProvider
from .faults import Fault, FaultIssues
from .runtime import Runtime
from .store import LocalIssues, Rejected, Store


class Dataset(Strict):
    issues: list[Issue] = Field(min_length=1, max_length=200)


class ApprovalRequest(Strict):
    revision: int = Field(ge=1)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class RunRequest(Strict):
    approval_id: ID
    request_id: ID


class Task(Strict):
    request: Text
    repository_id: Literal["local"] = "local"
    supersedes_plan_id: ID | None = None


class FaultRequest(Strict):
    fault: Fault


class DemoComment(Strict):
    issue_id: ID


def create_app(path=None, operator_secret=None, *, provider=None, clock=None, demo_faults=False):
    secret = operator_secret if operator_secret is not None else os.getenv("INTENTDIFF_OPERATOR_SECRET", "")
    if len(secret) < 24:
        raise RuntimeError("Set INTENTDIFF_OPERATOR_SECRET to at least 24 characters")
    store = Store(path or os.getenv("INTENTDIFF_DB", "intentdiff.sqlite"), **({"clock": clock} if clock else {}))
    if demo_faults and not isinstance(provider, FakeProvider):
        raise RuntimeError("Fault controls require deterministic demo mode")
    adapter = FaultIssues(store) if demo_faults else LocalIssues(store)
    runtime = Runtime(store, adapter)

    @asynccontextmanager
    async def lifespan(_app):
        runtime.recover_after_restart()
        yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])
    app.state.runtime = runtime

    @app.exception_handler(Rejected)
    async def rejected(_request, error):
        return JSONResponse({"reason": error.code}, status_code=error.status)

    @app.middleware("http")
    async def protect_response(request, next_handler):
        response = await next_handler(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        return response

    def operator(request: Request):
        given = request.headers.get("authorization", "")
        if not compare_digest(given.encode(), ("Bearer " + secret).encode()):
            raise Rejected("operator_authentication_required", 401)
        return "local-operator"

    def body(schema, limit=8192):
        async def parse(request: Request, _operator=Depends(operator)):
            if request.headers.get("content-type", "").split(";")[0].lower() != "application/json":
                raise Rejected("json_required", 415)
            data = bytearray()
            async for chunk in request.stream():
                if len(data) + len(chunk) > limit:
                    raise Rejected("body_too_large", 413)
                data.extend(chunk)
            try:
                return schema.model_validate_json(data)
            except ValidationError as error:
                raise Rejected("invalid_schema", 422) from error
        return parse

    prefix = "/api/v1"
    web = Path(__file__).with_name("web")

    @app.get("/")
    def workspace():
        return FileResponse(web / "index.html", media_type="text/html")

    @app.get("/workspace.css")
    def workspace_css():
        return FileResponse(web / "workspace.css", media_type="text/css")

    @app.get("/workspace.js")
    def workspace_js():
        return FileResponse(web / "workspace.js", media_type="text/javascript")

    @app.get(prefix + "/benchmark")
    def benchmark(_operator=Depends(operator)):
        path = Path(__file__).resolve().parents[1] / "benchmark" / "results.json"
        if not path.is_file():
            raise Rejected("benchmark_not_run", 404)
        return FileResponse(path, media_type="application/json")

    @app.get(prefix + "/capabilities")
    def capabilities(_operator=Depends(operator)):
        return {"repository_id": "local", "adapter": "sqlite", "conditional_write": True,
                "ownership_receipt": True, "demo_faults": demo_faults,
                "provider_mode": provider.mode if provider else "unconfigured"}

    @app.get(prefix + "/issues")
    def list_issues(repository_id: Literal["local"] = "local", offset: int = 0, limit: int = 50,
                    _operator=Depends(operator)):
        if not 0 <= offset <= 200 or not 1 <= limit <= 100:
            raise Rejected("pagination_bounds", 422)
        issues = adapter.read_scope()
        return {"items": issues[offset:offset + limit], "total": len(issues)}

    @app.post(prefix + "/datasets/import", status_code=201)
    def import_dataset(dataset=Depends(body(Dataset, 1_200_000))):
        adapter.import_issues(dataset.issues)
        return {"imported": len(dataset.issues)}

    @app.get(prefix + "/plans/{plan_id}")
    def view_plan(plan_id: ID, _operator=Depends(operator)):
        return runtime.plan_view(plan_id)

    @app.post(prefix + "/plans")
    def build_plan(task=Depends(body(Task))):
        if provider is None:
            raise Rejected("provider_unconfigured", 503)
        return Compiler(runtime, provider).build(task.request, supersedes_plan_id=task.supersedes_plan_id)

    @app.post(prefix + "/plans/{plan_id}/approve")
    def approve(plan_id: ID, approval=Depends(body(ApprovalRequest)), principal=Depends(operator)):
        return runtime.approve(plan_id, approval.revision, approval.digest, principal)

    @app.post(prefix + "/plans/{plan_id}/reject")
    def reject_plan(plan_id: ID, _operator=Depends(operator)):
        runtime.reject(plan_id)
        return {"status": "REJECTED"}

    @app.post(prefix + "/runs")
    def execute_run(spec=Depends(body(RunRequest)), principal=Depends(operator)):
        return runtime.start(spec.approval_id, spec.request_id, principal)

    @app.get(prefix + "/runs/{run_id}")
    def view_run(run_id: ID, _operator=Depends(operator)):
        return runtime.run_view(run_id)

    @app.get(prefix + "/runs/{run_id}/events")
    def view_events(run_id: ID, _operator=Depends(operator)):
        runtime.run_view(run_id)
        return store.events(run_id=run_id)

    @app.get(prefix + "/runs/{run_id}/report")
    def report(run_id: ID, _operator=Depends(operator)):
        run = runtime.run_view(run_id)
        plan = runtime.plan_view(run["plan_id"])
        return {"run_id": run_id, "status": run["status"], "intent": plan["contract"],
                "digest": plan["digest"], "predicted_diff": plan["predicted_diff"],
                "result": run["result"], "events": run["events"],
                "journal": [
                    {"action_id": row["action_id"], "phase": row["phase"], "error": row["error"],
                     "ownership_receipt": bool(row["observed"] and row["observed"].get("receipt"))}
                    for row in run["journal"]
                ]}

    @app.post(prefix + "/runs/{run_id}/reconcile")
    def reconcile(run_id: ID, _operator=Depends(operator)):
        return runtime.reconcile(run_id)

    if demo_faults:
        @app.post(prefix + "/demo/faults")
        def arm_fault(spec=Depends(body(FaultRequest))):
            if spec.fault == "crash_after_commit":
                raise Rejected("test_only_fault", 422)
            with store.connection(write=True) as db:
                if db.execute("SELECT 1 FROM runs WHERE active=1").fetchone():
                    raise Rejected("repository_busy")
                adapter.arm(spec.fault)
            return {"armed": spec.fault}

        @app.post(prefix + "/demo/comments")
        def operator_comment(spec=Depends(body(DemoComment))):
            adapter.operator_comment(spec.issue_id)
            return {"status": "COMMENT_ADDED"}

        @app.post(prefix + "/demo/incorrect-plan")
        def incorrect_plan(_operator=Depends(operator)):
            return Compiler(runtime, provider).build(
                "Close at most 3 issues inactive for 30 days with zero comments", controlled_overflow=True
            )

    return app
