"""In-process lifecycle service for trusted platform adapters and local tests."""

import hmac
import json
import os
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from ..config import EventConfig
from ..provisioning.fake import FakeExecutor
from .orchestrator import Orchestrator
from .states import CREATING, Conflict, Endpoint, Slot, State, View
from .store import Store


def utc_ms():
    return time.time_ns() // 1_000_000


def _view(row):
    if not row:
        return View()
    generation = row["generation"]
    state = State(row["state"])
    if row["stopping"] and state in CREATING:
        state = State.STOPPING
    if state != State.READY:
        return View(generation, state)
    endpoints = tuple(Endpoint(**ep) for ep in json.loads(row["endpoints"]))
    return View(generation, state, row["expires_at"], endpoints,
                json.loads(row["snapshot"]).get("instructions"))


def _flag_payload(source, selection):
    """Resolve concrete rCTF values without minting a replacement on this side."""
    if isinstance(source, str) and selection == "one":
        if source.strip() and "\x00" not in source:
            return source
    if not isinstance(source, list) or not source:
        raise ValueError("missing concrete flag entries")
    for item in source:
        if (not isinstance(item, dict) or item.keys() != {"provider", "flag"}
                or not isinstance(item["provider"], str) or not item["provider"].strip()
                or not isinstance(item["flag"], str) or not item["flag"].strip()
                or "\x00" in item["flag"]):
            raise ValueError("invalid concrete flag entry")
    if selection == "all":
        return json.dumps(source, separators=(",", ":"))
    matches = [item["flag"] for item in source
               if selection == "one" or item["provider"] == selection]
    if len(matches) != 1:
        raise ValueError("expected exactly one matching flag")
    return matches[0]


class WorkerPool:
    """One consumer per thread. The durable queue is the only source of jobs."""

    def __init__(self, orch, size):
        self.orch = orch
        self.stop_event = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=size, thread_name_prefix="instancer")
        self.tasks = [self.pool.submit(self._loop) for _ in range(size)]

    def _loop(self):
        while not self.stop_event.is_set():
            if not self.orch.step():
                self.stop_event.wait(0.05)

    def check(self):
        for task in self.tasks:
            if task.done():
                task.result()

    def close(self):
        self.stop_event.set()
        self.pool.shutdown(wait=True)
        self.check()


class Service:
    def __init__(self, directory, config: EventConfig, *, workers=2, clock=utc_ms,
                 executor=None, **retry_options):
        if config.executor_kind != getattr(executor, "kind", "fake"):
            raise ValueError("explicit matching executor required")
        if type(workers) is not int or workers < 0:
            raise ValueError("invalid worker count")
        root = Path(directory).resolve()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.stat().st_mode & 0o077 or root.stat().st_uid != os.getuid():
            raise PermissionError("use a private runtime directory owned by this user (0700)")
        self.config = config
        self.clock = clock
        self.secrets = root / "secrets" / "local-instancer"
        self.secrets.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.executor = executor if executor is not None else FakeExecutor(root / "resources")
        self.store = Store(root)
        try:
            # A local demo must never claim or release an existing cloud generation.
            rows = self.store.db.execute(
                "SELECT snapshot FROM instances WHERE released_at IS NULL"
            )
            if any(json.loads(row["snapshot"])["executor"] != config.executor_kind
                   for row in rows):
                raise ValueError("runtime contains another executor's active generations")
            self.orch = Orchestrator(self.store, self.executor, self.secrets, clock,
                                     **retry_options)
            self.orch.recover()
            self._reconcile_secrets()
            self.pool = WorkerPool(self.orch, workers) if workers else None
        except BaseException:
            self.store.close()
            raise

    def _reconcile_secrets(self):
        # A crash between writing a new flag and committing the reservation
        # can leave an unreferenced generation in this private directory.
        with self.store.transaction():
            for path in self.secrets.iterdir():
                if len(path.name) == 32 and all(c in "0123456789abcdef" for c in path.name):
                    if self.store.get(path.name) is None:
                        path.unlink()
            rows = self.store.db.execute(
                "SELECT * FROM instances WHERE released_at IS NULL AND stopping=0"
            ).fetchall()
            for row in rows:
                if not (self.secrets / row["generation"]).is_file():
                    self.store.stop(row, self.clock(), "missing local secret")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        try:
            if self.pool:
                self.pool.close()
        finally:
            self.store.close()

    def start(self, slot: Slot, flag_source: str | list[dict] | None = None):
        return self.start_or_get(slot, flag_source)[0]

    def start_or_get(self, slot: Slot, flag_source: str | list[dict] | None = None):
        """Return the reservation and whether this caller created it atomically."""
        generation = uuid4().hex
        snapshot = self.config.snapshot(slot, generation)
        if snapshot["flag_mode"] == "supplied":
            flag_source = _flag_payload(flag_source, snapshot["flag_selection"])
        with self.store.transaction():
            now = self.clock()
            current = self.store.current(slot)
            if current:
                return _view(self.store.expire(current, now)), False
            if snapshot["flag_mode"] == "generated":
                if flag_source is not None:
                    raise ValueError("generated flags cannot be supplied")
                flag_source = "flag{" + secrets.token_hex(24) + "}"
            row = self.store.insert(slot, generation, snapshot, self.config.max_active, now)
            # The worker cannot claim this generation until the transaction commits.
            path = self.secrets / generation
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(flag_source.encode())
                    stream.flush()
                    os.fsync(stream.fileno())
            except BaseException:
                path.unlink(missing_ok=True)
                raise
            return _view(row), True

    def controls(self, slot, generation):
        """Use the original lease settings even after an operator configuration change."""
        with self.store.transaction():
            row = self.store.expire(self._owned(slot, generation), self.clock())
            if not row or row["state"] != State.READY or row["stopping"]:
                raise Conflict("controls unavailable")
            lifetime = json.loads(row["snapshot"])["lifetime"]
            return {
                "can_renew": lifetime["extendable"] and row["expires_at"] < row["hard_deadline"],
                "has_credentials": (self.secrets / (generation + ".credentials")).is_file(),
            }

    def status(self, slot):
        if self.pool:
            self.pool.check()
        with self.store.transaction():
            return _view(self.store.expire(self.store.current(slot), self.clock()))

    def _owned(self, slot, generation):
        current = self.store.current(slot)
        if current and current["generation"] == generation:
            return current
        old = self.store.get(generation)
        if not old or tuple(old[k] for k in ("event", "platform", "challenge", "team")) != slot.key:
            raise LookupError("generation unavailable")
        if current:
            raise Conflict("generation replaced")
        return None

    def stop(self, slot, generation):
        with self.store.transaction():
            row = self._owned(slot, generation)
            return _view(self.store.stop(row, self.clock(), "stop requested") if row else None)

    def stop_current(self, slot):
        """rCTF supplies a slot only. Select and stop it under the same lock."""
        if slot.platform != "rctf":
            raise ValueError("generation required")
        with self.store.transaction():
            row = self.store.current(slot)
            return _view(self.store.stop(row, self.clock(), "stop requested") if row else None)

    def credentials(self, slot, generation):
        """Separate team-only delivery. Never include credentials in a status view."""
        with self.store.transaction():
            row = self.store.expire(self._owned(slot, generation), self.clock())
            if row and row["state"] == State.READY and not row["stopping"]:
                path = self.secrets / (generation + ".credentials")
                if not path.exists():
                    return {}
                data = json.loads(path.read_bytes())
                data["expires_at_ms"] = min(row["expires_at"], data["expires_at_ms"])
                if self.clock() < data["expires_at_ms"]:
                    return data
        raise Conflict("credentials unavailable")

    def renew(self, slot, generation):
        with self.store.transaction():
            view = self._renew(self._owned(slot, generation))
        # Commit any expiry transition before reporting a conflict.
        if view is None:
            raise Conflict("lease cannot be renewed")
        return view

    def renew_current(self, slot, timeout_ms):
        """Renew the selected rCTF generation using its pinned lifetime."""
        if slot.platform != "rctf" or type(timeout_ms) is not int:
            raise ValueError("invalid renewal")
        with self.store.transaction():
            view = self._renew(self.store.current(slot), timeout_ms)
        if view is None:
            raise Conflict("lease cannot be renewed")
        return view

    def _renew(self, row, timeout_ms=None):
        now = self.clock()
        row = self.store.expire(row, now)
        if row and row["state"] == State.READY and not row["stopping"]:
            limits = json.loads(row["snapshot"])["lifetime"]
            duration = limits["ttl_seconds"] * 1000
            if limits["extendable"] and timeout_ms in (None, duration):
                expiry = min(now + duration, row["hard_deadline"])
                return _view(self.store.change(row, now, "renewed", expires_at=expiry))

    def verify(self, slot, submission):
        if slot.platform != "ctfd" or not isinstance(submission, str):
            return False
        with self.store.transaction():
            view = _view(self.store.expire(self.store.current(slot), self.clock()))
            if view.state != State.READY:
                return False
            expected = (self.secrets / view.generation).read_bytes()
            return bool(expected) and hmac.compare_digest(expected, submission.strip().encode())

    def held(self):
        """Operator-only list. No raw executor responses or team credentials."""
        with self.store.transaction():
            return [dict(row) for row in self.store.db.execute(
                "SELECT generation, action, last_error, updated_at FROM instances WHERE held=1"
            )]

    def retry_cleanup(self, generation):
        """Operator-only. Inspect before resuming and never force a release."""
        with self.store.transaction():
            row = self.store.get(generation)
            if not row or not row["held"]:
                raise Conflict("generation is not held")
            self.store.change(row, self.clock(), "operator retry", state=State.STOPPING,
                              held=0, recovering=1, stopping=1)
