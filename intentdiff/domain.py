from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator


ID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
Text = Annotated[str, StringConstraints(min_length=1, max_length=2000)]
State = Literal["open", "closed"]
Op = Literal["issue.add_label", "issue.remove_label", "issue.close", "issue.reopen"]
Operation = Literal["triage", "close_stale", "reopen_explicit"]
LABELS = ("bug", "feature", "question")
RESERVED = ("protected", "security")
REPOSITORY = "local"
POLICY = "1"
MAX_ISSUES = 200


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    @field_validator("*", mode="after")
    @classmethod
    def normalized_time(cls, value):
        return value.astimezone(timezone.utc) if isinstance(value, datetime) else value


class Issue(Strict):
    id: ID
    repository_id: Literal["local"] = REPOSITORY
    title: Annotated[str, StringConstraints(min_length=1, max_length=240)]
    body: Annotated[str, StringConstraints(max_length=4000)] = ""
    state: State = "open"
    labels: list[ID] = Field(default_factory=list, max_length=32)
    created_at: AwareDatetime
    last_activity_at: AwareDatetime
    updated_at: AwareDatetime
    comment_count: int = Field(default=0, ge=0)
    protected: bool = False
    version: int = Field(default=1, ge=1)

    @field_validator("labels")
    @classmethod
    def canonical_labels(cls, labels):
        return sorted(set(labels))


class Interpretation(Strict):
    operation: Operation | None = None
    target_ids: list[ID] | None = Field(default=None, max_length=MAX_ISSUES)
    min_inactive_days: int | None = Field(default=None, ge=1, le=36500)
    max_comments: int | None = Field(default=None, ge=0)
    allowed_label_ids: list[ID] | None = Field(default=None, max_length=32)
    label_edit: Literal["add", "remove"] | None = None
    excluded_labels: list[ID] = Field(default_factory=list, max_length=32)
    max_distinct_issues: int | None = Field(default=None, ge=1)
    max_mutations: int | None = Field(default=None, ge=1)
    ambiguities: list[Annotated[str, StringConstraints(max_length=160)]] = Field(
        default_factory=list, max_length=12
    )


class Contract(Strict):
    contract_id: ID
    schema_version: Literal[1] = 1
    request_id: ID
    repository_id: Literal["local"] = REPOSITORY
    operation: Operation
    target_ids: list[ID] | None
    min_inactive_days: int | None
    max_comments: int | None
    allowed_label_ids: list[ID]
    label_edit: Literal["add", "remove"] | None = None
    max_distinct_issues: int = Field(ge=1, le=10)
    max_mutations: int = Field(ge=1, le=20)
    require_approval: Literal[True] = True
    excluded_labels: list[ID]
    protect_security: Literal[True] = True
    policy_version: Literal["1"] = POLICY
    as_of: AwareDatetime
    ambiguities: list[str] = Field(default_factory=list, max_length=0)

    @field_validator("allowed_label_ids", "excluded_labels", "target_ids")
    @classmethod
    def canonical_ids(cls, value):
        return sorted(set(value)) if value is not None else None


class Evidence(Strict):
    field: Literal["title", "body"]
    quote: Annotated[str, StringConstraints(min_length=1, max_length=120)]


class Judgment(Strict):
    category: Literal["bug", "feature", "question", "security", "other", "uncertain"]
    confidence_band: Literal["high", "medium", "low"]
    evidence: list[Evidence] = Field(max_length=5)
    reason_code: Literal["semantic_match", "insufficient_evidence", "conflicting_signals"]


class Classification(Judgment):
    issue_id: ID
    model_id: str
    prompt_version: Literal["1"] = "1"


class Candidate(Strict):
    action_id: ID
    op: Op
    repository_id: ID = REPOSITORY
    issue_id: ID
    label_id: ID | None = None


class Fields(Strict):
    state: State
    labels: list[ID]

    @classmethod
    def of(cls, issue):
        return cls(state=issue.state, labels=issue.labels)


class Action(Candidate):
    expected_before: Fields
    expected_after: Fields
    expected_version: int
    classification_ref: ID | None = None
    reason_code: str = "eligible"


class Effect(Strict):
    issue_id: ID
    before: Fields
    after: Fields


class Finding(Strict):
    invariant: str
    action_id: ID | None = None
    reason: str


class Decision(Strict):
    stage: Literal["D1", "D2", "D3", "D4", "D5", "D6"]
    outcome: Literal[
        "VALID", "CLARIFY", "UNSUPPORTED", "ELIGIBLE", "EXCLUDE", "REVIEW",
        "ADMISSIBLE", "REJECT", "REVISE", "ALLOW", "STALE", "DENY", "EXPIRED",
        "MATCH", "MISMATCH", "UNKNOWN", "COMPENSATE", "RECONCILE", "MANUAL_REVIEW", "NONE",
    ]
    reason_codes: list[str]
    evidence_refs: list[str] = Field(default_factory=list)


class Plan(Strict):
    plan_id: ID
    revision: int = Field(default=1, ge=1)
    supersedes_plan_id: ID | None = None
    request: Text
    contract: Contract
    snapshot: list[Issue]
    snapshot_fingerprint: str
    policy_version: Literal["1"] = POLICY
    connector: Literal["sqlite"] = "sqlite"
    provider_mode: str
    candidates: list[Candidate]
    classifications: list[Classification]
    actions: list[Action]
    predicted_diff: list[Effect]
    invariant_results: list[Finding]
    unresolved_items: list[ID]
    decisions: list[Decision]
    created_at: AwareDatetime
    expires_at: AwareDatetime
    recovery_policy: Literal["reverse_owned_fields"] = "reverse_owned_fields"
    digest: str = ""


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(value):
    return sha256(canonical(value).encode("utf-8")).hexdigest()


def snapshot_hash(issues):
    return fingerprint([i.model_dump(mode="json") for i in sorted(issues, key=lambda i: i.id)])


def plan_digest(plan):
    return fingerprint(plan.model_dump(mode="json", exclude={"digest"}))


def diff(before, after):
    return [
        Effect(issue_id=issue_id, before=Fields.of(before[issue_id]), after=Fields.of(after[issue_id]))
        for issue_id in sorted(before.keys() & after.keys())
        if Fields.of(before[issue_id]) != Fields.of(after[issue_id])
    ]


def is_protected(issue, contract):
    return issue.protected or bool(set(issue.labels).intersection(RESERVED + tuple(contract.excluded_labels)))


def stale_enough(issue, contract):
    return (
        issue.state == "open"
        and contract.min_inactive_days is not None
        and issue.last_activity_at <= contract.as_of - timedelta(days=contract.min_inactive_days)
        and (contract.max_comments is None or issue.comment_count <= contract.max_comments)
    )
