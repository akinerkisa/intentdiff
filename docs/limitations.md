# Limitations

- The security judgment is heuristic. A high confidence band and verbatim evidence show what the model used. A security report phrased without recognized clues can still be misclassified. Trusted protection flags and reserved labels are enforced separately.
- The planner accepts documented English request forms. Existing text outside those forms requires clarification. The planner limits semantic classifications to 24 per plan and exposes any items left for review.
- Local SQLite is the only connector. The repository is limited to 200 issues and one active run. The app is designed for one local operator and one server process. Host checks and explicit bearer authentication are in place. Public deployment and multi-tenant identity were outside this implementation.
- A scope-wide fingerprint means activity on an unselected scoped issue can require reapproval. There is no distributed transaction. Verification records what was observed at its read point.
- Compensation restores only owned state/label fields under CAS. Version increments and journal history remain. A changed target can require manual review. Restart reconciliation is read-only and preserves uncertain outcomes.
- The database and its audit log are writable by the trusted host administrator. The plan digest binds content and its approval. It does not protect against a host administrator rewriting the database.
- A separate live smoke test passed through OmniRoute with one synthetic issue and a pinned model. An earlier live proposal omitted the issue limit and required clarification. Direct OpenAI access was not tested. The browser recordings and CrashLab use the labeled deterministic provider on local synthetic data.
- No GitHub connector, public deployment, publication or external submission was performed. Team roster, organizer access and licensing remain user decisions.
