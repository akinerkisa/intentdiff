# IntentDiff

IntentDiff previews the combined effect of an issue-maintenance plan, binds operator approval to that preview, and checks what actually changed in SQLite. The workspace shows the plan, authorization, execution receipts and recovery evidence.

## Run locally

Python 3.12 is the recommended target. Python 3.14.1 was used for the recorded verification. From the repository root in PowerShell:

```powershell
python -m pip install -r requirements.txt
$env:INTENTDIFF_OPERATOR_SECRET = python -c "import secrets; print(secrets.token_urlsafe(32))"
python -m intentdiff --demo-faults
```

Open http://127.0.0.1:8000/ and enter the configured operator secret. PowerShell can show the value locally with `$env:INTENTDIFF_OPERATOR_SECRET` before you start the server. The bearer secret is held in browser memory for the session. The default SQLite file is `intentdiff.sqlite`. Set `INTENTDIFF_DB` to use another local file. Start one server process on loopback.

Load the synthetic dataset or import a JSON object with an `issues` array. Each issue requires `id`, `title`, `created_at`, `last_activity_at` and `updated_at`. Use timezone-aware ISO 8601 timestamps. The Examples section in [demo notes](docs/demo.md) has an import payload. The import is append-only with a 200-issue limit. Use a new SQLite filename for an isolated workspace.

### Supported requests

| Request | Meaning |
| --- | --- |
| `Close at most 3 open issues that have had no activity for 30 days and have zero comments; preserve security and protected issues.` | Close up to three eligible open issues, based on last activity. |
| `Close issues inactive for 30 days with at most 2 comments` | Close eligible issues within the explicit comment ceiling. |
| `Triage at most 4 issues` | Add an evidence-backed bug, feature or question label. |
| `Add labels bug,feature to issues a,b` | Add exact allowed labels to explicit issue IDs. |
| `Remove label bug from issue a` | Remove an exact allowed, non-reserved label. |
| `Reopen issues a,b` | Reopen the explicitly named closed issues. |

Comma-separated IDs are case-sensitive. Unsupported wording and ambiguous terms such as “old” produce clarification. Scope defaults to `local`. Protected issues and reserved `security` and `protected` labels are guarded server-side. Review the exact revision, then approve and execute.

### Live model

The default workspace is visibly labeled **Deterministic test/demo (no live LLM)**. To use a live model, set `OPENAI_API_KEY` in your environment and set `INTENTDIFF_OPENAI_MODEL` to a configured model that supports Responses API Structured Outputs. Start `python -m intentdiff --live`. This mode sends the task text and issue title/body to OpenAI. Use synthetic data for the hackathon. The operator secret never leaves the local app. Fault controls run only in deterministic mode.

To run the separate synthetic live smoke case, explicitly opt in with `python -m demo.live_smoke`. A missing key or model exits with code 77. For an OpenAI-compatible gateway on the same host, set `INTENTDIFF_OPENAI_BASE_URL` to its loopback base ending in `/v1` or `/api/v1` and use its key and model ID. A live OmniRoute smoke test on synthetic data reached `VERIFIED`. See the [live smoke evidence](benchmark/live-gateway-smoke.json).

## Reproduce the evidence

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
python -m pytest -q --disable-warnings
python -m benchmark.run
```

[CrashLab raw results](benchmark/results.json) contain measured timings, fixture fingerprints, per-case oracles and A/B/C baseline counts. The same artifact is available in the workspace. [Evaluation method](docs/evaluation.md) maps the release-gate cases and comparison. [Demo notes](docs/demo.md) include the visible workflow and recording commands.

- [Architecture and decision map](docs/architecture.md)
- [Limitations](docs/limitations.md)
- [Development log](devlog.md)

## Submission metadata

Track: Agent Infrastructure, Accountable Agents. The team roster, final repository access method and license have not been supplied. The local repository has no remote. See the engineering specification for the initial references and related work.
