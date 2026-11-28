from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sqlite3

from .domain import MAX_ISSUES, REPOSITORY, Fields, Issue, canonical


SCHEMA = """
CREATE TABLE IF NOT EXISTS issues (
    repository_id TEXT NOT NULL, id TEXT PRIMARY KEY, version INTEGER NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS receipts (
    action_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, issue_id TEXT NOT NULL,
    before TEXT NOT NULL, after TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY, status TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS frozen_plan BEFORE UPDATE OF data ON plans
BEGIN SELECT RAISE(ABORT, 'immutable_plan'); END;
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY, plan_id TEXT NOT NULL UNIQUE, revision INTEGER NOT NULL,
    digest TEXT NOT NULL, operator TEXT NOT NULL, created TEXT NOT NULL,
    expires TEXT NOT NULL, consumed_by_run_id TEXT UNIQUE, revoked_at TEXT
);
CREATE TRIGGER IF NOT EXISTS frozen_approval
BEFORE UPDATE OF id, plan_id, revision, digest, operator, created, expires ON approvals
BEGIN SELECT RAISE(ABORT, 'immutable_approval'); END;
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE, approval_id TEXT NOT NULL UNIQUE,
    plan_id TEXT NOT NULL, repository_id TEXT NOT NULL, status TEXT NOT NULL,
    active INTEGER NOT NULL, created TEXT NOT NULL, deadline TEXT NOT NULL,
    result TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_run ON runs(repository_id) WHERE active=1;
CREATE TABLE IF NOT EXISTS journal (
    run_id TEXT NOT NULL, action_id TEXT NOT NULL, phase TEXT NOT NULL,
    intent TEXT NOT NULL, observed TEXT, error TEXT,
    PRIMARY KEY(run_id, action_id)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, plan_id TEXT, run_id TEXT, at TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS requests (
    id TEXT PRIMARY KEY, data TEXT NOT NULL
);
PRAGMA user_version=1;
"""


class Rejected(Exception):
    def __init__(self, code, status=409):
        self.code = code
        self.status = status
        super().__init__(code)


class ObservationUnavailable(Exception):
    pass


class DeliveryUnknown(Exception):
    pass


def utcnow():
    return datetime.now(timezone.utc)


def timestamp(at):
    return at.astimezone(timezone.utc).isoformat()


def issue_json(issue):
    return canonical(issue.model_dump(mode="json"))


class Store:
    def __init__(self, path, clock=utcnow):
        self.path = path
        self.clock = clock
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            if db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
                raise RuntimeError("unsupported_database_version")
            db.executescript(SCHEMA)

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def event(self, db, decision, plan_id=None, run_id=None):
        db.execute(
            "INSERT INTO events(plan_id,run_id,at,data) VALUES(?,?,?,?)",
            (plan_id, run_id, timestamp(self.clock()), decision.model_dump_json()),
        )

    def events(self, *, plan_id=None, run_id=None):
        field, value = ("run_id", run_id) if run_id else ("plan_id", plan_id)
        with self.connection() as db:
            rows = db.execute(f"SELECT * FROM events WHERE {field}=? ORDER BY id", (value,)).fetchall()
        return [{"decision_id": row["id"], "timestamp": row["at"], "policy_version": "1",
                 **json.loads(row["data"])} for row in rows]


class LocalIssues:
    conditional_write = True
    ownership_receipt = True

    def __init__(self, store):
        self.store = store

    def import_issues(self, issues):
        ids = {issue.id for issue in issues}
        if not issues or len(ids) != len(issues) or any(issue.version != 1 for issue in issues):
            raise Rejected("invalid_import", 422)
        with self.store.connection(write=True) as db:
            count = db.execute("SELECT count(*) FROM issues").fetchone()[0]
            if count + len(issues) > MAX_ISSUES:
                raise Rejected("repository_capacity", 422)
            try:
                db.executemany(
                    "INSERT INTO issues(repository_id,id,version,data) VALUES(?,?,?,?)",
                    [(REPOSITORY, issue.id, 1, issue_json(issue)) for issue in issues],
                )
            except sqlite3.IntegrityError as error:
                raise Rejected("duplicate_issue") from error

    def _list(self, db):
        return [Issue.model_validate_json(row["data"]) for row in db.execute(
            "SELECT data FROM issues WHERE repository_id=? ORDER BY id", (REPOSITORY,)
        )]

    def read_scope(self):
        with self.store.connection() as db:
            return self._list(db)

    def read_verification(self):
        return self.read_scope()

    def finish_run(self, run_id):
        pass

    def receipt(self, action_id):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM receipts WHERE action_id=?", (action_id,)).fetchone()
        return dict(row) if row else None

    def _update(self, db, issue, after):
        result = db.execute(
            "UPDATE issues SET data=?,version=version+1 WHERE repository_id=? AND id=? AND version=?",
            (issue_json(after), REPOSITORY, issue.id, issue.version),
        )
        if result.rowcount != 1:
            raise Rejected("cas_conflict")

    def apply(self, run_id, action, expected_scope, deadline):
        with self.store.connection(write=True) as db:
            previous = db.execute("SELECT 1 FROM receipts WHERE action_id=?", (action.action_id,)).fetchone()
            if previous:
                raise Rejected("duplicate_action")
            actual = {issue.id: issue for issue in self._list(db)}
            now = self.store.clock()
            if now >= deadline:
                raise Rejected("run_deadline")
            if actual != expected_scope:
                raise Rejected("scope_conflict")
            issue = actual.get(action.issue_id)
            if issue is None or issue.version != action.expected_version or Fields.of(issue) != action.expected_before:
                raise Rejected("cas_conflict")
            after = issue.model_copy(update={
                **action.expected_after.model_dump(), "version": issue.version + 1, "updated_at": now,
            })
            self._update(db, issue, after)
            db.execute(
                "INSERT INTO receipts VALUES(?,?,?,?,?)",
                (action.action_id, run_id, issue.id, issue_json(issue), issue_json(after)),
            )

    def operator_comment(self, issue_id):
        with self.store.connection(write=True) as db:
            issue = next((item for item in self._list(db) if item.id == issue_id), None)
            if issue is None:
                raise Rejected("unknown_issue", 404)
            now = self.store.clock()
            self._update(db, issue, issue.model_copy(update={
                "comment_count": issue.comment_count + 1, "last_activity_at": now,
                "updated_at": now, "version": issue.version + 1,
            }))
