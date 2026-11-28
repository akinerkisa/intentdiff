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
