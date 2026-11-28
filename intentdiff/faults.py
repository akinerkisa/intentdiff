from threading import Lock
from typing import Literal

from .store import DeliveryUnknown, LocalIssues, ObservationUnavailable, Rejected


Fault = Literal[
    "false_success", "fail_second", "conflict_second", "timeout_before", "timeout_after",
    "verification_unavailable", "crash_after_commit",
]


class SimulatedCrash(BaseException):
    """Test-only interruption at the adapter boundary."""


class FaultIssues(LocalIssues):
    def __init__(self, store):
        super().__init__(store)
        self._lock = Lock()
        self._armed = None
        self._skip = 0
        self._miss_read = False
        self._preceding_issue = None
        self._run_id = None

    def arm(self, fault):
        with self._lock:
            if self._armed:
                raise Rejected("fault_already_armed")
            self._armed = fault
            self._skip = int(fault in {"fail_second", "conflict_second"})
            self._run_id = None

    def finish_run(self, run_id):
        with self._lock:
            if self._run_id == run_id:
                self._armed = None
                self._skip = 0
                self._miss_read = False
                self._run_id = None

    def read_verification(self):
        with self._lock:
            if self._miss_read:
                self._miss_read = False
                raise ObservationUnavailable("controlled_read_failure")
        return super().read_verification()

    def apply(self, run_id, action, expected_scope, deadline):
        with self._lock:
            if self._armed:
                self._run_id = run_id
            fault = self._armed if not self._skip else None
            if self._skip:
                self._skip -= 1
                self._preceding_issue = action.issue_id
            else:
                self._armed = None
        if fault == "false_success":
            return
        if fault == "timeout_before":
            raise DeliveryUnknown("controlled_before_commit")
        if fault == "fail_second":
            raise Rejected("controlled_failure")
        if fault == "conflict_second":
            self.operator_comment(self._preceding_issue)
            raise Rejected("scope_conflict")
        super().apply(run_id, action, expected_scope, deadline)
        if fault == "timeout_after":
            raise DeliveryUnknown("controlled_after_commit")
        if fault == "crash_after_commit":
            raise SimulatedCrash()
        if fault == "verification_unavailable":
            with self._lock:
                self._miss_read = True
