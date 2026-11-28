# CrashLab evaluation

The runner evaluates fixed synthetic configurations in separate SQLite files with an injected UTC clock. Baselines share fixture inputs, the deterministic proposal provider and typed SQLite action primitive. A dispatches directly, B applies per-action policy, and C uses the full runtime. A and B still get version CAS from the shared adapter. They accept normal adapter returns without querying for the observed effect. Only C claims VERIFIED based on independent evidence.

The minimum release cases are T01 normal close, T02 verified triage, T03 unseen import, T04 clarification, T05 malformed model output, T06 protected target, T08 cumulative cap, T10 stale approval, T12 false success and T15 compensation. T17 adds the compensation-conflict case. The pytest suite also covers receipt reconciliation, timeouts, replay, expiry, tampered approval, no eligible writes and concurrent operator edits.

Each measured case records statuses, issue changes, forbidden effects, receipts, the actual wall time and its fixture hash. Compare raw counts in [results.json](../benchmark/results.json). An intentionally injected error is labeled by case and fault. The live-provider smoke case is separate from the deterministic benchmark. It did not run because no key was configured.

Task completion counts actual oracle-satisfying eligible tasks. An intended failure result can pass the failure oracle without counting as task completion. Recovery counts verified owned restoration and shows conflicts separately. The sample is controlled and small. Runtime latency includes deterministic plan generation and execution where relevant; it excludes fixture setup, operator thinking time and live LLM latency. No generalized reliability or latency estimate follows from this matrix.
