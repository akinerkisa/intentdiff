# Development log

## 2026-11-28 — Phase 0

Read PROJECT_SPEC.md and AGENT_HANDOFF.md and inspected the starting directory. It contained only those two documents. Initialized a local repository.

1. Build strict domain schemas, a versioned SQLite store and whole-plan projection.
2. Add immutable approvals, coordinator, durable receipts and independent verification.
3. Add structured model proposals and a deterministic test/demo provider.
4. Exercise fault paths on the real database, then wire a single operator workspace.
5. Run controlled baselines, document results and rehearse the demo.

Use a bounded single local repository and one Python package. Snapshot the full bounded repository for query-based and explicit plans, deliberately invalidating approval even on unrelated scoped edits. Store domain rows and execution evidence in one SQLite file accessed through distinct adapter reads/transactions. Python 3.14.1 is installed locally. No OpenAI API key was present at startup.

## Phases 1–2

Implemented typed domain models, ordered effect projection, full-scope fingerprinting, SQLite migration v1, transactional CAS and receipts, immutable approvals, durable events and journal, and the authenticated execution API. A digest test initially failed because classifications retained input order. The projector now sorts this non-sequence field by issue ID while preserving action order.

- python -m pytest -q tests/test_policy.py — 7 passed after the digest fix.
- python -m pytest -q — 12 passed after the runtime API slice. Python 3.14 reports deprecation warnings from the pinned FastAPI/Starlette versions.
- The verified close test reopens the database and checks the persisted version. Authorization tests cover auth, altered digests, expiry, duplicate run requests, protected scope, whole-plan budget and a comment after approval.

## Phase 3 — model input

Added opt-in OpenAI Responses Structured Outputs and the visibly labeled deterministic provider. A narrow, documented English grammar independently bounds the model proposal. Added exact quote checks, reserved label protections, classification review routing and natural-language import-to-run tests. Tested 19 passing cases. No live key was configured.

## Phase 4 — failure and recovery

Added adapter-boundary faults, read-only restart reconciliation and verified inverse ownership chains. The first resilience gate passed 29 tests. Expanded regression coverage to plan supersession, unavailable evidence recovered by reread and a concurrent edit between the final precondition read and CAS. The coordinator stops forward execution after unknown delivery. A proven last commit can still finish after independent verification.

## Phase 5 — operator workspace

Added the local workspace after the execution tests passed. It imports data, displays the exact revision and effect diff, obtains explicit approval, resumes views after page reload and exposes run evidence and measured benchmark counts. The first recording attempt found that the installed Playwright version lacked its matching bundled browser. Retried with the installed Chrome channel and recorded two successful browser sessions backed by separate SQLite files. The videos are short, silent technical clips using the deterministic provider.

## Phase 6 — controlled evaluation and delivery

- python -m pytest -q --disable-warnings with PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 — 33 passed, 0 failed, 0 skipped; 521 framework deprecation warnings on Python 3.14.1. Raw terminal result in benchmark/pytest-output.txt.
- python -m benchmark.run — 11/11 full-runtime scenario oracles passed, 33 measured runs across A/B/C. Unsafe effects were A 2/11, B 1/11 and C 0/11. False success was A 3/6, B 2/5 and C 0/3. C passed 8/8 failure-oriented oracles. The JSON records measurements for source commit ec46111, including raw case evidence and timing ranges.
- python -m demo.record --check-benchmark — both real-browser workflows and measured results display passed. The final recordings are approximately 20 and 16 seconds and use the deterministic provider.
- python -m demo.live_smoke — skipped with code 77 because live provider settings were unavailable. No live model measurements are claimed.

Pending submission inputs are team identity, licensing and organizer-approved repository access. No optional connector or external publication was added.

## 2026-11-28 — live gateway smoke and submission media

Added an opt-in loopback base URL for the existing OpenAI-compatible Responses provider. Used the configured OmniRoute instance on the VPS without changing its configuration. The first automatic route timed out, and an attempted pinned model was absent from the active catalog. With the catalog's pinned ERNIE model, a capped proposal omitted the issue limit and the compiler requested clarification. A separate single-issue triage plan received explicit test approval, wrote the bug label, and independently verified version 2 with a MATCH journal entry. The live result is recorded separately in benchmark/live-gateway-smoke.json.

Prepared the first-person Project Story, four browser captures and a 36-second MP4 assembled from the verified local demo recordings. The MP4 uses the deterministic provider. Public code and video URLs remain pending.

Re-ran the full regression suite with `python -m pytest -q --disable-warnings` and plugin autoload disabled. All 39 tests passed, including the guard against dropped issue caps and the loopback gateway configuration checks.

## 2026-11-28 — final Devpost recording

Recorded a fresh 153-second browser demo and eight 1440 × 960 PNGs using `python -m demo.record --submission demo/submission`. Playwright assertions passed for preview, verified SQLite writes, persistence after reload, whole-plan rejection, stale approval, compensation, a recovery conflict and measured results. The H.264 MP4 contains English captions and uses the labeled deterministic demo provider. The real gateway smoke remains separate. This step produced local media only.
