# Runtime architecture

The FastAPI process has a single operator identity, one bounded repository and one SQLite file. The model only produces a typed intent interpretation and per-issue semantic judgments. The compiler compares the model interpretation to a server-owned supported request grammar. The projector applies the typed candidates in order using versioned issue copies. Duplicate and contradictory changes, reserved labels, protection, scope, preconditions and cumulative budgets are enforced before an approval can be created.

A write plan freezes the contract, ordered actions, predicted fields, classification evidence and sorted read set. It binds these to the repository, adapter, expiry, revision and recovery policy in canonical JSON and a SHA-256 digest. SQLite guards updates to plan content and approval binding columns. Creating a successor invalidates the previous unconsumed approval in the same transaction. Starting a run reprojects the frozen plan, checks the current repository snapshot, and consumes the operator-bound approval atomically. The repository has at most one active run. Identical run keys return the previously started run.

The coordinator persists an action intention before dispatch. The adapter rechecks the scoped state and compares the version in a short write transaction. The issue update and uniquely keyed ownership receipt commit together. Separate SQLite connections independently read provider state and receipts. The verifier checks expected fields, versions and scoped invariants, then reads the whole scope again before reporting success. Run reports include the observed field diff, version and metadata changes and unavailable evidence.

A local timeout stops forward progress. The coordinator checks the durable receipt and current state. A proven final committed step can finish verified. After an incomplete run, verified owned writes may be undone in reverse order. The original version chain and the latest independently observed state constrain every inverse. A conflicting user edit leaves the run in manual review. Restart collects pending receipt evidence and stops for manual review. Read-only reconciliation can refresh evidence without replaying writes.

## Decision map

| Stage | Evidence | Route |
| --- | --- | --- |
| D1 Intent extraction | Request, supported form, strict interpretation | VALID, CLARIFY, UNSUPPORTED |
| D2 Issue assessment | Category, confidence band, exact quotes and trusted protection | ELIGIBLE, EXCLUDE, REVIEW |
| D3 Plan validation | Candidate IDs, predicted effects, invariant findings | ADMISSIBLE, REJECT |
| D4 Execution gate | Revision and digest check, expiry, fingerprint, consumed grant | ALLOW, STALE, DENY, EXPIRED |
| D5 Outcome verification | Independent full-scope read and local receipt | MATCH, MISMATCH, UNKNOWN |
| D6 Recovery | Verified ownership, inverse version chain, conflict and replay evidence | COMPENSATE, RECONCILE, MANUAL_REVIEW, NONE |

## Decisions and tradeoffs

1. Use a single SQLite file with separate adapter and coordinator connections. Transactional snapshots, CAS and receipts are inspectable and reproducible in the prototype.
2. Freeze the entire bounded repository. Query membership is deterministic and new records or intervening edits stale the approval. This is deliberately conservative for explicit scopes.
3. Use fixed-schema model output and independently bound supported language. This keeps a model's interpretation from expanding the explicitly supported request, at the cost of accepting fewer formulations.
4. Use an authenticated loopback API and one browser workspace. Every read of operator data and every write requires the operator bearer secret. A browser request cannot automatically attach this credential via cookies. Exact approval uses the reviewed revision and digest.
5. Keep restart recovery read-only. Verified ownership evidence is preserved but an interrupted sequence requires a human to decide what to do.
