"""Print sanitized lifecycle progress even while the foreground operation waits on I/O."""

from contextvars import ContextVar
import sys
from threading import Event, Lock, Thread
import time


_CURRENT = ContextVar("datarig_lifecycle_heartbeat", default=None)
_IDS = {"pipeline_id": "Pipeline", "job_id": "Job", "candidate_job_id": "构建 Job", "merge_request_iid": "MR !"}
_COUNTS = ("completed", "failed", "blocked", "total")
_STATES = frozenset({
    "created", "waiting_for_resource", "preparing", "pending", "running", "success", "failed", "canceled",
    "skipped", "manual", "scheduled", "opened", "merged", "closed", "not_found", "PASS", "FAIL", "BLOCKED",
    "PARTIAL", "IN_PROGRESS", "RUNNING", "NOT_EXECUTED", "READY",
    "AWAITING_LOCAL_ACCEPTANCE", "AWAITING_BUSINESS_DECISION", "LOCAL_BUSINESS_VALIDATION_DEFERRED", "AWAITING_CLEAN_SOURCE", "APPROVED",
})


def render_ids(facts):
    identifiers = []
    for key, label in _IDS.items():
        value = facts.get(key)
        if type(value) is int and value > 0:
            identifiers.append(f"{label}{value}" if key == "merge_request_iid" else f"{label} #{value}")
    return tuple(identifiers)


class LifecycleHeartbeat:
    """Only pass fixed operator text for phase/activity and allowlisted observed facts."""

    def __init__(self, phase, *, activity="开始核对输入", interval_seconds=60, stream=None, clock=time.monotonic,
                 emit_start=True):
        if interval_seconds <= 0:
            raise ValueError("progress interval must be positive")
        self.phase = phase
        self.activity = activity
        self.interval = interval_seconds
        self.stream = stream if stream is not None else sys.stderr
        self.clock = clock
        self.emit_start = emit_start
        self._started_at = None
        self._observed_at = None
        self._facts = ()
        self._targets = ()
        self._lock = Lock()
        self._stop = Event()

    def __enter__(self):
        self._started_at = self.clock()
        self._token = _CURRENT.set(self)
        if self.emit_start:
            self._print()
        self._thread = Thread(target=self._tick, name="datarig-lifecycle-heartbeat", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, traceback):
        self._stop.set()
        self._thread.join(timeout=0.25)
        _CURRENT.reset(self._token)

    def set_activity(self, activity, **target_ids):
        with self._lock:
            self.activity = activity
            self._targets = render_ids(target_ids)

    def observe(self, activity=None, **facts):
        values = list(render_ids(facts))
        counts = tuple(facts.get(key) for key in _COUNTS)
        completed, failed, blocked, total = counts
        if all(type(count) is int and count >= 0 for count in counts) and failed <= completed <= total - blocked:
            values.append("已完成 / 失败 / 阻塞 / 总项数 " + " / ".join(map(str, counts)))
        state = facts.get("status")
        if isinstance(state, str) and state in _STATES:
            values.append(f"状态 {state}")
        with self._lock:
            if activity is not None:
                self.activity = activity
                self._targets = ()
            self._observed_at = self.clock()
            self._facts = tuple(values)

    def _print(self):
        with self._lock:
            now = self.clock()
            age = "暂无成功观测" if self._observed_at is None else f"上次成功观测 {int(now - self._observed_at)} 秒前"
            line = "｜".join((f"[发布进度] 阶段 {self.phase}", f"当前 {self.activity}",
                             *(f"目标 {identifier}" for identifier in self._targets),
                             f"已耗时 {int(now - self._started_at)} 秒", age, *self._facts))
        try:
            print(line, file=self.stream, flush=True)
        except (OSError, ValueError):
            # A closed progress stream must not change the outcome of the foreground operation.
            pass

    def _tick(self):
        while not self._stop.wait(self.interval):
            self._print()


def report_activity(activity, **target_ids):
    heartbeat = _CURRENT.get()
    if heartbeat is not None:
        heartbeat.set_activity(activity, **target_ids)


def report_observation(activity=None, **facts):
    heartbeat = _CURRENT.get()
    if heartbeat is not None:
        heartbeat.observe(activity, **facts)
