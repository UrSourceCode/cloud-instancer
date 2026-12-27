"""Offline executor. Marker files stand in for resources across restarts."""

from collections import Counter
from pathlib import Path
from threading import Lock

from .executor import Context, Resources


class FakeExecutor:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.calls = Counter()
        self.fail_times = Counter()
        self.sticky_orphans = Counter()
        self._lock = Lock()

    def fail(self, method: str, times: int):
        with self._lock:
            self.fail_times[method] = times

    def _record(self, method: str, ctx: Context):
        with self._lock:
            self.calls[method, ctx.generation] += 1
            if self.fail_times[method] > 0:
                self.fail_times[method] -= 1
                raise RuntimeError("injected failure")

    def apply(self, ctx):
        self._record("apply", ctx)
        (self.directory / ctx.generation).touch()

    def setup(self, ctx):
        self._record("setup", ctx)
        if not ctx.secret_ref.stat().st_size:
            raise RuntimeError("missing flag")
        (self.directory / (ctx.generation + ".app")).touch()

    def check(self, ctx):
        self._record("check", ctx)
        if not all((self.directory / (ctx.generation + ext)).exists()
                   for ext in ("", ".app")):
            raise RuntimeError("resource missing")
        return {
            ep["output"]: {
                "host": ctx.generation + ".example.invalid",
                "port": 443 if ep["kind"] == "https" else 8080,
            }
            for ep in ctx.snapshot["endpoints"]
        }

    def cleanup(self, ctx):
        self._record("cleanup", ctx)
        (self.directory / (ctx.generation + ".app")).unlink(missing_ok=True)

    def destroy(self, ctx):
        self._record("destroy", ctx)
        if self.sticky_orphans[ctx.generation] > 0:
            self.sticky_orphans[ctx.generation] -= 1
            return
        (self.directory / ctx.generation).unlink(missing_ok=True)

    def inspect(self, ctx):
        self._record("inspect", ctx)
        if any((self.directory / (ctx.generation + ext)).exists()
               for ext in ("", ".app")):
            return Resources.PRESENT
        return Resources.ABSENT
