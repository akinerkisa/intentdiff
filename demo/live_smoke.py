"""Opt-in live-provider smoke test using fresh, local synthetic issue data."""
from datetime import timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from intentdiff.compiler import Compiler, OpenAIProvider
from intentdiff.domain import Issue
from intentdiff.runtime import Runtime
from intentdiff.store import LocalIssues, Store, utcnow


def main():
    key, model = os.getenv("OPENAI_API_KEY"), os.getenv("INTENTDIFF_OPENAI_MODEL")
    if not key or not model:
        print("SKIPPED: configure OPENAI_API_KEY and INTENTDIFF_OPENAI_MODEL to run the live test.")
        return 77
    provider = OpenAIProvider(key, model, os.getenv("INTENTDIFF_OPENAI_BASE_URL"))
    with TemporaryDirectory(prefix="intentdiff-live-") as directory:
        store = Store(Path(directory) / "live.sqlite")
        adapter = LocalIssues(store)
        runtime = Runtime(store, adapter)
        start = utcnow() - timedelta(days=32)
        adapter.import_issues([Issue(id="fresh-scratch-workbook", title="Spreadsheet import crashes on an empty column header",
                                     created_at=start, last_activity_at=start, updated_at=start)])
        plan = Compiler(runtime, provider).build("Triage issues")
        if plan["status"] != "READY_FOR_APPROVAL":
            print("Live smoke failed:", plan["status"], plan["decisions"])
            return 1
        print("Live structured plan is ready for review.")
        print("Action:", plan["actions"][0]["op"], plan["actions"][0]["issue_id"],
              plan["actions"][0]["label_id"])
        print("Provider:", provider.mode, "Model:", model)
        print("Digest:", plan["digest"])
        classification = plan["classifications"][0]
        print("Classification:", classification["category"], classification["confidence_band"],
              "Evidence:", classification["evidence"])
        print("Type approve to authorize this synthetic local plan.")
        try:
            if input().strip() != "approve":
                return 1
        except EOFError:
            return 1
        grant = runtime.approve(plan["plan_id"], plan["revision"], plan["digest"], "smoke-operator")
        run = runtime.start(grant["approval_id"], "live-smoke", "smoke-operator")
        observed = adapter.read_scope()
        passed = run["status"] == "VERIFIED" and observed[0].labels == ["bug"] and observed[0].version == 2
        print("Live run status:", run["status"], "oracle passed:", passed)
        print("Observed labels:", observed[0].labels, "version:", observed[0].version,
              "journal:", [row["phase"] for row in run["journal"]])
        return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
