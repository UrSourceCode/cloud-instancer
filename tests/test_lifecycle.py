import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import yaml

from instancer import Conflict, LocalConfig, QuotaError, Service, Slot, State, View
from instancer.provisioning.executor import Resources

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.now = 1_000_000
        self.event = yaml.safe_load((EXAMPLES / "event.yaml").read_text())
        self.challenge = yaml.safe_load((EXAMPLES / "challenge.yaml").read_text())
        self.slot = Slot("demo", "ctfd", "hello", "red")
        self.other = Slot("demo", "ctfd", "hello", "blue")
        self.rctf = Slot("demo", "rctf", "hello", "red")
        self.service = None
        self.addCleanup(self.close)
        self.open()

    def close(self):
        if self.service:
            self.service.close()
            self.service = None

    def open(self, workers=0, **options):
        self.close()
        self.config = LocalConfig(self.event, [self.challenge])
        self.service = Service(self.path, self.config, clock=lambda: self.now,
                               workers=workers, retry_ms=0, **options)
        self.orch = self.service.orch
        self.fake = self.service.executor

    def drain(self):
        for _ in range(60):
            if not self.orch.step():
                return
        self.fail("queue did not settle")

    def history(self, gen):
        with self.service.store.transaction():
            return self.service.store.db.execute(
                "SELECT * FROM audit WHERE generation=? ORDER BY id", (gen,)).fetchall()

    def ready(self, slot=None):
        slot = slot or self.slot
        view = self.service.start(slot)
        self.drain()
        self.assertEqual(self.service.status(slot).state, State.READY)
        return view.generation

    def test_reference_retry_duplicate_and_orphan_sweeps(self):
        self.fake.fail("apply", 1)
        gen = self.ready()
        self.assertEqual(self.fake.calls["apply", gen], 2)
        self.assertEqual(self.service.start(self.slot), self.service.status(self.slot))
        self.assertEqual(self.fake.calls["apply", gen], 2)
        self.fake.sticky_orphans[gen] = 1
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertEqual(self.fake.calls["destroy", gen], 2)
        self.assertEqual(self.service.status(self.slot), View())
        self.assertEqual(self.history(gen)[-1]["state"], State.DESTROYED)
        self.assertFalse(list(self.service.secrets.iterdir()))
        self.assertFalse(list(self.fake.directory.iterdir()))

    def test_setup_failure_has_its_own_cleanup_budget(self):
        self.fake.fail("setup", 3)
        self.fake.fail("cleanup", 2)
        gen = self.service.start(self.slot).generation
        self.drain()
        self.assertEqual(self.fake.calls["setup", gen], 3)
        self.assertEqual(self.fake.calls["cleanup", gen], 3)
        self.assertIn(State.FAILED, [a["state"] for a in self.history(gen)])
        self.assertEqual(self.history(gen)[-1]["state"], State.DESTROYED)
        self.assertFalse(list(self.fake.directory.iterdir()))

    def test_concurrent_duplicate_start_at_capacity(self):
        self.event["max_active"] = 1
        self.open(workers=4)
        with ThreadPoolExecutor(max_workers=10) as pool:
            views = list(pool.map(self.service.start, [self.slot] * 50))
        gen = views[0].generation
        self.assertEqual({v.generation for v in views}, {gen})
        self.wait_for(self.slot, State.READY)
        self.assertEqual(self.fake.calls["apply", gen], 1)
        with self.assertRaises(QuotaError):
            self.service.start(self.other)
        self.service.stop(self.slot, gen)
        self.wait_for(self.slot, None)
        self.assertEqual(self.fake.calls["destroy", gen], 1)
        self.assertTrue(self.service.start(self.other).generation)

    def wait_for(self, slot, state):
        end = time.monotonic() + 3
        while time.monotonic() < end:
            if self.service.status(slot).state == state:
                return
            time.sleep(0.01)
        self.fail(f"timeout waiting for {state}")

    def test_inflight_stop_is_drained_before_destroy(self):
        self.open(workers=3)
        entered = threading.Event()
        release = threading.Event()
        original = self.fake.apply

        def blocked(ctx):
            entered.set()
            release.wait(3)
            original(ctx)

        with patch.object(self.fake, "apply", blocked):
            gen = self.service.start(self.slot).generation
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.service.stop(self.slot, gen).state, State.STOPPING)
                self.assertEqual(self.service.start(self.slot).generation, gen)
                self.assertEqual(self.fake.calls["destroy", gen], 0)
            finally:
                release.set()
            self.wait_for(self.slot, None)
        self.assertEqual(self.fake.calls["setup", gen], 0)
        self.assertEqual(self.fake.calls["destroy", gen], 1)
        self.assertNotIn(State.READY, [a["state"] for a in self.history(gen)])

    def test_pre_apply_stop_and_queue_timeout_skip_destroy(self):
        gen = self.service.start(self.slot).generation
        self.service.stop(self.slot, gen)
        self.service.start(self.other)
        self.now += 300_000
        self.drain()
        self.assertEqual(self.service.status(self.slot), View())
        self.assertEqual(self.service.status(self.other), View())
        self.assertFalse(self.fake.calls)
        self.assertFalse(list(self.service.secrets.iterdir()))

    def test_late_readiness_cannot_publish(self):
        gen = self.service.start(self.slot).generation
        self.orch.step()
        self.orch.step()
        job = self.orch.claim()
        result = self.orch._run(job)
        self.now += 300_000
        self.orch.finish(job, result)
        self.assertEqual(self.service.status(self.slot).state, State.STOPPING)
        self.drain()
        self.assertNotIn(State.READY, [a["state"] for a in self.history(gen)])

    def test_pending_check_and_lease_boundaries(self):
        gen = self.service.start(self.slot).generation
        with patch.object(self.fake, "check", return_value=None):
            self.drain()
        self.assertEqual(self.service.status(self.slot).state, State.CHECKING)
        self.now += 20_000
        self.drain()
        ready = self.now
        self.assertEqual(self.service.status(self.slot).expires_at_ms, ready + 600_000)
        for elapsed, expected in [(8, 18), (16, 26), (24, 30)]:
            self.now = ready + elapsed * 60_000
            self.assertEqual(self.service.renew(self.slot, gen).expires_at_ms,
                             ready + expected * 60_000)
        self.now = ready + 1_800_000
        with self.assertRaises(Conflict):
            self.service.renew(self.slot, gen)
        self.assertEqual(self.service.status(self.slot).endpoints, ())
        self.drain()
        self.assertEqual(self.service.status(self.slot), View())

    def test_race_with_renewal_at_expiry(self):
        gen = self.ready()
        self.now += 600_000
        with ThreadPoolExecutor(2) as pool:
            expiration = pool.submit(self.orch.step)
            renewal = pool.submit(self.service.renew, self.slot, gen)
            self.assertTrue(expiration.result())
            with self.assertRaises(Conflict):
                renewal.result()
        self.drain()
        self.assertEqual(self.service.status(self.slot), View())

    def test_renewal_invalidates_old_timer(self):
        gen = self.ready()
        self.now += 500_000
        self.service.renew(self.slot, gen)
        self.now += 100_000
        self.drain()
        self.assertEqual(self.service.status(self.slot).state, State.READY)

    def test_disabled_renewal(self):
        self.challenge["lifetime"]["extendable"] = False
        self.open()
        gen = self.ready()
        with self.assertRaises(Conflict):
            self.service.renew(self.slot, gen)

    def test_ownership_and_verification(self):
        gen = self.ready()
        flag = (self.service.secrets / gen).read_text()
        self.assertTrue(self.service.verify(self.slot, flag))
        self.assertFalse(self.service.verify(self.other, flag))
        self.assertEqual(self.service.status(self.other), View())
        for operation in (self.service.stop, self.service.renew):
            with self.assertRaises(LookupError):
                operation(self.other, gen)
        other = self.ready(self.other)
        self.assertFalse(self.service.verify(self.other, flag))
        self.assertNotEqual(self.service.status(self.slot).endpoints,
                            self.service.status(self.other).endpoints)
        self.assertNotEqual(other, gen)
        self.service.stop(self.slot, gen)
        self.assertFalse(self.service.verify(self.slot, flag))
        self.assertEqual(self.service.status(self.other).state, State.READY)

    def test_platform_and_event_namespaces(self):
        first = self.ready()
        second = self.service.start(self.rctf, "test-flag").generation
        self.drain()
        self.assertFalse(self.service.verify(self.rctf, "test-flag"))
        self.assertEqual(self.service.start(self.rctf, "changed").generation, second)
        self.assertEqual((self.service.secrets / second).read_text(), "test-flag")
        self.event.update(event="new", max_active=1)
        self.open()
        third = self.ready(Slot("new", "ctfd", "hello", "red"))
        self.assertEqual(len({first, second, third}), 3)
        paths = []
        for gen in (first, second, third):
            snapshot = json.loads(self.service.store.get(gen)["snapshot"])
            backend = snapshot["profile"]["state"]
            paths.append(backend.get("prefix", "") + backend["key"])
        self.assertEqual(len(set(paths)), 3)
        self.assertIn("demo/rctf/hello", paths[1])

    def test_failures_redacted_and_flags_excluded_from_sqlite(self):
        flag = "sensitive-supplied-string"
        with self.assertRaises(ValueError):
            self.service.start(self.rctf)
        with patch.object(self.fake, "setup", side_effect=RuntimeError(flag)):
            gen = self.service.start(self.rctf, flag).generation
            self.drain()
        self.assertFalse((self.service.secrets / gen).exists())
        self.assertNotIn(flag, " ".join(self.service.store.db.iterdump()))
        for path in self.path.glob("instances.sqlite*"):
            self.assertNotIn(flag.encode(), path.read_bytes())

    def test_configuration_pinned_during_restart(self):
        gen = self.ready()
        self.event["platforms"]["ctfd"]["bindings"]["42"]["profile"] = "alibaba-demo"
        self.open()
        with patch.object(self.fake, "destroy", wraps=self.fake.destroy) as destroy:
            self.service.stop(self.slot, gen)
            self.drain()
            ctx = destroy.call_args.args[0]
            self.assertEqual(ctx.snapshot["profile"]["cloud"], "aws")
            self.assertEqual(ctx.snapshot["target"]["module"], "hello-aws")
        replacement = self.ready()
        self.assertIn("hello-alibaba", self.service.store.get(replacement)["snapshot"])

    def test_stale_callbacks_and_repeated_stop(self):
        gen = self.service.start(self.slot).generation
        job = self.orch.claim()
        self.orch.finish(job, self.orch._run(job))
        self.drain()
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertEqual(self.service.stop(self.slot, gen), View())
        new = self.ready()
        self.assertFalse(self.orch.finish(job, None))
        with self.assertRaises(Conflict):
            self.service.stop(self.slot, gen)
        self.assertEqual(self.service.status(self.slot).generation, new)

    def test_failed_cleanup_holds_quota_until_operator_retry(self):
        self.event["max_active"] = 1
        self.open(max_sweeps=2)
        gen = self.ready()
        self.fake.sticky_orphans[gen] = 2
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertEqual(self.service.held()[0]["generation"], gen)
        self.assertEqual(self.service.start(self.slot).state, State.FAILED)
        with self.assertRaises(QuotaError):
            self.service.start(self.other)
        self.open()
        self.service.retry_cleanup(gen)
        self.drain()
        self.assertFalse(self.service.held())
        self.assertEqual(self.service.status(self.slot), View())

    def test_crash_after_apply_recovers_from_disk(self):
        self.close()
        script = """
import os, sys
from instancer import LocalConfig, Service
config = LocalConfig.load("examples/event.yaml", "examples/challenge.yaml")
s = Service(sys.argv[1], config, workers=0)
s.start(config.resolve("ctfd", "42", "red"))
job = s.orch.claim()
s.orch._run(job)
os._exit(17)
"""
        result = subprocess.run([sys.executable, "-c", script, str(self.path)],
                                cwd=ROOT, env=dict(os.environ, PYTHONPATH=str(ROOT / "src")),
                                timeout=10)
        self.assertEqual(result.returncode, 17)
        self.open()
        gen = self.service.status(self.slot).generation
        self.assertTrue((self.fake.directory / gen).exists())
        self.drain()
        self.assertEqual(self.fake.calls["inspect", gen], 1)
        self.assertEqual(self.service.status(self.slot).state, State.READY)

    def test_interrupted_operation_with_unknown_resources_blocks(self):
        gen = self.service.start(self.slot).generation
        self.orch.claim()
        self.open()
        with patch.object(self.fake, "inspect", return_value=Resources.UNKNOWN):
            self.drain()
        self.assertEqual(self.service.held()[0]["generation"], gen)
        self.assertFalse(self.fake.calls)
        self.service.retry_cleanup(gen)
        self.drain()
        self.assertEqual(self.service.status(self.slot), View())

    def test_only_one_process_can_recover(self):
        with self.assertRaises(BlockingIOError):
            Service(self.path, self.config)

    def test_bad_public_output_fails_closed(self):
        for bad in ({"host": "secret.invalid", "port": 80},
                    {"host": "host.example.invalid", "port": 70000},
                    {"host": "host.example.invalid", "port": 80, "sensitive": True}):
            with self.subTest(output=bad), patch.object(
                self.fake, "check", return_value={"public_web": bad}
            ):
                gen = self.service.start(self.slot).generation
                self.drain()
                self.assertNotIn(State.READY, [a["state"] for a in self.history(gen)])
                self.assertEqual(self.service.status(self.slot), View())

    def test_inspection_error_must_not_repeat_destroy_or_release_slot(self):
        gen = self.ready()
        self.service.stop(self.slot, gen)
        with patch.object(self.fake, "inspect", side_effect=OSError):
            self.drain()
        self.assertEqual(self.fake.calls["destroy", gen], 1)
        self.assertEqual(self.service.held()[0]["last_error"], "inspection uncertain")
        self.assertEqual(self.service.status(self.slot).state, State.FAILED)

    def test_ready_restart_and_secret_loss(self):
        gen = self.ready()
        before = self.service.status(self.slot)
        self.open()
        self.assertEqual(self.service.status(self.slot), before)
        (self.service.secrets / gen).unlink()
        self.open()
        self.assertEqual(self.service.status(self.slot).state, State.STOPPING)
        self.drain()
        self.assertEqual(self.service.status(self.slot), View())

    def test_failed_secret_write_rolls_back_reservation(self):
        with patch("instancer.core.service.os.fsync", side_effect=OSError):
            with self.assertRaises(OSError):
                self.service.start(self.slot)
        self.assertEqual(self.service.status(self.slot), View())
        self.assertFalse(list(self.service.secrets.iterdir()))
        self.open()
        self.assertEqual(self.service.store.db.execute("SELECT count(*) FROM audit").fetchone()[0], 0)

    def test_retry_backoff_persists_across_restart(self):
        self.close()
        self.service = Service(self.path, self.config, workers=0, clock=lambda: self.now)
        self.service.executor.fail("apply", 1)
        gen = self.service.start(self.slot).generation
        self.assertTrue(self.service.orch.step())
        self.open()
        self.assertFalse(self.orch.step())
        self.now += 100
        self.drain()
        self.assertEqual(self.service.status(self.slot).generation, gen)
        self.assertEqual(self.service.status(self.slot).state, State.READY)

    def test_idle_pool_expires_instance_without_status_request(self):
        gen = self.ready()
        self.open(workers=2)
        self.now += 600_000
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if self.history(gen)[-1]["state"] == State.DESTROYED:
                break
            time.sleep(0.01)
        self.assertEqual(self.history(gen)[-1]["state"], State.DESTROYED)
        self.assertFalse(list(self.fake.directory.iterdir()))
