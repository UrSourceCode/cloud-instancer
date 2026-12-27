"""Reusable modules, native rCTF values and generation-scoped delivery."""

import json
import runpy
import shutil
import tempfile
import time
import unittest
from pathlib import Path

import yaml

from instancer import Conflict, EventConfig, LocalConfig, Service, State
from instancer.provisioning.aws import AWSDriver
from instancer.provisioning.modules import DirectoryModule, LocalTerraformDriver
from instancer.provisioning.terraform import TerraformExecutor, bundle_digest


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
STARTER = EXAMPLES / "starter"
STATIC = {"provider": "flags/static", "flag": "reference-static"}
DYNAMIC = {"provider": "flags/dynamic", "flag": "reference-dynamic"}


class FlagTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.event = yaml.safe_load((EXAMPLES / "event.yaml").read_text())
        self.challenge = yaml.safe_load((EXAMPLES / "challenge.yaml").read_text())
        self.binding = self.event["platforms"]["rctf"]["bindings"]["hello-web"]

    def test_only_explicit_provider_disambiguates(self):
        config = LocalConfig(self.event, [self.challenge])
        slot = config.resolve("rctf", "hello-web", "a")
        with Service(self.root, config, workers=0) as service:
            for entries in ([], [STATIC, DYNAMIC], [{}], [dict(DYNAMIC, flag="")]):
                with self.assertRaises(ValueError):
                    service.start(slot, entries)
            self.assertIsNone(service.status(slot).generation)
            self.assertFalse(list(service.secrets.iterdir()))
        self.binding["flag_selection"] = "flags/dynamic"
        with Service(self.root, LocalConfig(self.event, [self.challenge]), workers=0) as service:
            for entries in ([STATIC], [DYNAMIC, DYNAMIC], "plain"):
                with self.assertRaises(ValueError):
                    service.start(slot, entries)
            view = service.start(slot, [STATIC, DYNAMIC])
            self.assertEqual(service.start(slot, [dict(DYNAMIC, flag="changed")]), view)
            self.assertEqual((service.secrets / view.generation).read_text(), DYNAMIC["flag"])
            self.assertFalse(service.verify(slot, DYNAMIC["flag"]))

    def test_all_requires_a_capable_module(self):
        self.binding["flag_selection"] = "all"
        with self.assertRaises(ValueError):
            LocalConfig(self.event, [self.challenge])

    def test_aws_directory_registration_needs_no_python_challenge_class(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "challenge"
            shutil.copytree(STARTER, path)
            spec = yaml.safe_load((path / "module.yaml").read_text())
            spec.update(cloud="aws", ownership={"aws_instance": "tags.InstancerGeneration"})
            (path / "module.yaml").write_text(yaml.safe_dump(spec))
            lock = EXAMPLES.parent / "terraform/aws/sum/.terraform.lock.hcl"
            shutil.copyfile(lock, path / "terraform/.terraform.lock.hcl")
            # Configuration test only. Never run the local fixture against AWS.
            module = DirectoryModule(path, bundle_digest(DirectoryModule.files(path)))
            driver = AWSDriver({("other-service", "v1"): module})
            c = yaml.safe_load((EXAMPLES / "aws/challenge.yaml").read_text())
            c["targets"]["aws"] = {"module": "other-service", "revision": "v1",
                                    "inputs": {"greeting": "hello"}}
            event = yaml.safe_load((EXAMPLES / "aws/event.yaml").read_text())
            config = EventConfig(event, [c], driver=driver)
            slot = config.resolve("ctfd", "42", "team")
            self.assertEqual(config.snapshot(slot, "generation")["module_digest"], module.digest)


@unittest.skipUnless(shutil.which("terraform"), "requires Terraform CLI")
class StarterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "challenge"
        shutil.copytree(STARTER, self.source)
        self.runtime = self.root / "runtime"
        self.now = time.time_ns() // 1_000_000
        self.event = yaml.safe_load((self.source / "event.yaml").read_text())
        self.spec = yaml.safe_load((self.source / "module.yaml").read_text())
        self.challenge = yaml.safe_load((self.source / "challenge.yaml").read_text())

    def open(self, *, unchanged=False):
        if unchanged:
            digest = runpy.run_path(str(STARTER / "demo.py"))["DIGEST"]
        else:
            (self.source / "module.yaml").write_text(yaml.safe_dump(self.spec))
            digest = bundle_digest(DirectoryModule.files(self.source))
        module = DirectoryModule(self.source, digest)
        driver = LocalTerraformDriver({("starter", "v1"): module})
        config = EventConfig(self.event, [self.challenge], driver=driver)
        self.slot = config.resolve("rctf", "starter-web", "team")
        self.other = config.resolve("rctf", "starter-web", "other")
        self.service = self.enterContext(Service(
            self.runtime, config, workers=0, clock=lambda: self.now,
            executor=TerraformExecutor(driver), retry_ms=0,
        ))

    def drain(self):
        for _ in range(20):
            if not self.service.orch.step():
                return
        self.fail("queue did not settle")

    def start(self):
        v = self.service.start(self.slot, [STATIC, DYNAMIC])
        self.drain()
        self.assertEqual(self.service.status(self.slot).state, State.READY)
        return v.generation

    def release(self, generation):
        self.service.stop(self.slot, generation)
        self.drain()
        self.assertFalse(self.service.held())
        self.assertIsNone(self.service.status(self.slot).generation)
        self.assertFalse(list(self.service.secrets.iterdir()))

    def test_delivery_expiry_and_recreation(self):
        self.open(unchanged=True)
        gen = self.start()
        view = self.service.status(self.slot)
        self.assertEqual(view.endpoints[0].url, "https://web-" + gen + ".example.invalid")
        self.assertTrue(view.endpoints[1].url.startswith("tcp://"))
        self.assertEqual(view.instructions, self.challenge["instructions"])
        with self.assertRaises(LookupError):
            self.service.credentials(self.other, gen)
        credentials = self.service.credentials(self.slot, gen)
        db = " ".join(self.service.store.db.iterdump())
        for value in (DYNAMIC["flag"], STATIC["flag"], credentials["values"]["access_code"]):
            self.assertNotIn(value, repr(view))
            self.assertNotIn(value, db)
            self.assertNotIn(value, (self.runtime / "workspaces" / gen / "instance.tfstate").read_text())
        self.now = credentials["expires_at_ms"]
        with self.assertRaises(Conflict):
            self.service.credentials(self.slot, gen)
        self.assertEqual(self.service.status(self.slot).state, State.READY)
        self.release(gen)
        new = self.start()
        self.assertNotEqual(new, gen)
        self.assertEqual((self.service.secrets / new).read_text(), DYNAMIC["flag"])
        with self.assertRaises(Conflict):
            self.service.credentials(self.slot, gen)
        self.release(new)

    def test_environment_delivery_of_multiple_entries(self):
        self.spec.update(delivery="environment", credentials=[])
        self.event["platforms"]["rctf"]["bindings"]["starter-web"]["flag_selection"] = "all"
        (self.source / "hooks/setup.sh").write_text(
            'test "$INSTANCER_FLAG_FORMAT" = json\n'
            'test "$INSTANCER_FLAGS" = \'' + json.dumps([STATIC, DYNAMIC], separators=(",", ":")) +
            '\'\ntouch .app-ready\n'
        )
        self.open()
        gen = self.start()
        self.assertEqual(self.service.credentials(self.slot, gen), {})
        self.release(gen)

    def test_secret_reference_only_reaches_setup_and_cleanup(self):
        self.spec.update(delivery="reference", credentials=[])
        hooks = self.source / "hooks"
        (hooks / "publish.sh").write_text(
            'test -s "$INSTANCER_FLAG_FILE"\nprintf %s "$INSTANCER_SECRET_REF" > .published\n')
        (hooks / "setup.sh").write_text(
            'test "$(cat .published)" = "$INSTANCER_SECRET_REF"\n'
            'test -z "${INSTANCER_FLAG_FILE-}${INSTANCER_FLAG-}"\ntouch .app-ready\n')
        (hooks / "cleanup.sh").write_text('rm -f .published .app-ready\n')
        self.open()
        gen = self.start()
        marker = self.runtime / "workspaces" / gen / ".published"
        self.assertEqual(marker.read_text(), "instancer/" + gen)
        self.release(gen)
        self.assertFalse(marker.exists())

    def test_invalid_setup_result_fails_and_drains(self):
        (self.source / "hooks/setup.sh").write_text("echo 'sensitive error message'\n")
        self.open()
        self.service.start(self.slot, [DYNAMIC])
        self.drain()
        self.assertIsNone(self.service.status(self.slot).generation)
        self.assertFalse(list(self.service.secrets.iterdir()))
        self.assertNotIn("sensitive error", " ".join(self.service.store.db.iterdump()))

    def test_hook_drift_prevents_execution(self):
        self.open()
        view = self.service.start(self.slot, [DYNAMIC])
        self.service.orch.step()
        work = self.runtime / "workspaces" / view.generation
        (work / "setup.sh").write_text("touch .unexpected\n")
        self.drain()
        self.assertFalse((work / ".unexpected").exists())
        self.assertTrue(self.service.held())
