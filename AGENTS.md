# IntentDiff
- Use Python, FastAPI, Pydantic and SQLite. Read PROJECT_SPEC.md and AGENT_HANDOFF.md first.
- Keep all writes behind the typed coordinator. Validate against persisted state, prove ownership and independently verify the result.
- Run python -m pytest after changes. Record actual results and deviations in devlog.md.
- Use synthetic issue data. Keep credentials, database files and live provider traces with private data outside version control.
