"""Drive one persistent lifecycle phase per claim. No executor call holds SQLite."""

import json
import re
from uuid import uuid4

from ..provisioning.executor import Context, Executor, Resources, Uncertain
from .states import CREATING, State
from .store import Store


_ACTIONS = {
    State.APPLYING: "apply",
    State.PROVISIONING: "setup",
    State.CHECKING: "check",
    State.STOPPING: "cleanup",
    State.DESTROYING: "destroy",
}


def public_endpoints(snapshot, outputs):
    result = []
    for spec in snapshot["endpoints"]:
        output = outputs[spec["output"]]
        if not isinstance(output, dict) or output.keys() != {"host", "port"}:
            raise ValueError("invalid output fields")
        host, port = output["host"], output["port"]
        if not (isinstance(host, str) and len(host) <= 253
                and host.endswith(snapshot["dns_suffix"])
                and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                        for label in host.split("."))):
            raise ValueError("invalid endpoint host")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("invalid endpoint port")
        result.append(dict(kind=spec["kind"], host=host, port=port))
    return json.dumps(result)


class Orchestrator:
    def __init__(self, store: Store, executor: Executor, secrets, clock, *,
                 max_attempts=3, max_sweeps=5, retry_ms=100):
        if min(max_attempts, max_sweeps) < 1 or retry_ms < 0:
            raise ValueError("invalid retry limits")
        self.store = store
        self.ex = executor
        self.secrets = secrets
        self.clock = clock
        self.max_attempts = max_attempts
        self.max_sweeps = max_sweeps
        self.retry_ms = retry_ms

    def recover(self):
        # The service holds the exclusive runtime lock before entering here.
        with self.store.transaction():
            rows = self.store.db.execute(
                "SELECT * FROM instances WHERE claim IS NOT NULL"
            ).fetchall()
            for row in rows:
                self.store.change(row, self.clock(), "interrupted " + row["action"],
                                  claim=None, recovering=1, due=0)

    def claim(self):
        with self.store.transaction():
            now = self.clock()
            self.store.reconcile(now)
            row = self.store.next_job(now)
            if row is None:
                return None
            if row["state"] == State.REQUESTED:
                row = self.store.change(row, now, "begin", state=State.APPLYING)
            elif row["state"] == State.FAILED:
                row = self.store.change(row, now, "drain", state=State.STOPPING, stopping=1)
            action = "recover" if row["recovering"] else _ACTIONS[row["state"]]
            return self.store.change(
                row, now, "claim " + action, claim=uuid4().hex, action=action,
                applied_intent=int(row["applied_intent"] or action == "apply"),
            )

    def _run(self, job):
        action = job["action"]
        ctx = Context(job["generation"], json.loads(job["snapshot"]),
                      self.secrets / job["generation"],
                      self.store.directory / "workspaces" / job["generation"])
        if action == "recover":
            return self.ex.inspect(ctx)
        if action == "apply":
            self.ex.apply(ctx)
        elif action == "setup":
            self.ex.setup(ctx)
        elif action == "check":
            outputs = self.ex.check(ctx)
            if outputs is not None:
                return public_endpoints(json.loads(job["snapshot"]), outputs)
        elif action == "cleanup":
            if job["applied_intent"]:
                self.ex.cleanup(ctx)
        elif action == "destroy":
            if job["applied_intent"]:
                self.ex.destroy(ctx)
                try:
                    resources = self.ex.inspect(ctx)
                except Exception:
                    # A lookup failure is not evidence that destroy should run again.
                    return Resources.UNKNOWN
                if resources is not Resources.ABSENT:
                    return resources
            ctx.secret_ref.with_suffix(".credentials").unlink(missing_ok=True)
            ctx.secret_ref.unlink(missing_ok=True)
            return Resources.ABSENT
        else:
            raise ValueError("unknown action")
        return None

    def _failure(self, row, now, error, *, uncertain=False):
        creation = row["state"] in CREATING
        limit = self.max_attempts if creation else self.max_sweeps
        attempt = row["attempt"] + 1
        fields = dict(claim=None, last_error=error, attempt=attempt)
        if uncertain or attempt >= limit:
            self.store.change(row, now, error, state=State.FAILED, stopping=1,
                              held=int(uncertain or not creation), **fields)
        else:
            delay = min(30_000, self.retry_ms * 2 ** min(attempt - 1, 12))
            self.store.change(row, now, error, due=now + delay, **fields)

    def finish(self, job, result, *, failed=False, uncertain=False):
        with self.store.transaction():
            now = self.clock()
            row = self.store.get(job["generation"])
            if row is None or row["claim"] != job["claim"] or not job["claim"]:
                return False
            row = self.store.expire(row, now)
            action = job["action"]
            if uncertain:
                self._failure(row, now, action + " uncertain", uncertain=True)
            elif action == "recover":
                if failed or result not in (Resources.ABSENT, Resources.PRESENT):
                    self._failure(row, now, "recovery uncertain", uncertain=True)
                    return True
                cancel = row["state"] in CREATING and (
                    row["stopping"] or (result is Resources.ABSENT and
                                        row["state"] != State.APPLYING))
                self.store.change(row, now, "inspected", recovering=0, claim=None,
                                  state=State.STOPPING if cancel else None,
                                  stopping=1 if cancel else row["stopping"])
            elif row["stopping"] and row["state"] in CREATING:
                self.store.change(row, now, "drained", claim=None, state=State.STOPPING)
            elif failed:
                self._failure(row, now, action + " failed")
            elif action == "destroy" and result is not Resources.ABSENT:
                self._failure(row, now, "resources remain" if result is Resources.PRESENT
                              else "inspection uncertain", uncertain=result is not Resources.PRESENT)
            else:
                self._success(row, now, result)
            return True

    def _success(self, row, now, result):
        action = row["action"]
        fields = {"claim": None}
        if action == "check":
            if result is None:
                self.store.change(row, now, "pending", due=now + 250, claim=None)
                return
            limits = json.loads(row["snapshot"])["lifetime"]
            fields.update(ready_at=now, endpoints=result,
                          expires_at=now + limits["ttl_seconds"] * 1000,
                          hard_deadline=now + limits["max_seconds"] * 1000)
        if action == "destroy":
            fields.update(released_at=now, endpoints=None)
        target = {"apply": State.PROVISIONING, "setup": State.CHECKING,
                  "check": State.READY, "cleanup": State.DESTROYING,
                  "destroy": State.DESTROYED}[action]
        self.store.change(row, now, action + " complete", state=target, **fields)

    def step(self):
        job = self.claim()
        if job is None:
            return False
        try:
            result = self._run(job)
        except Uncertain:
            self.finish(job, None, uncertain=True)
        except Exception:
            # Executor exceptions may contain credentials or raw Terraform output.
            self.finish(job, None, failed=True)
        else:
            self.finish(job, result)
        return True
