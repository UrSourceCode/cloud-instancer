"""Alibaba integration contract. No network, CLI profile or cloud resources required."""

import copy
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from instancer import Conflict, EventConfig, Service, State
from instancer.provisioning.alibaba import AlibabaDriver
from instancer.provisioning.modules import DirectoryModule
from instancer.provisioning.parcel_challenge import ParcelChallenge
from instancer.provisioning.terraform import Command, TerraformExecutor, bundle_digest


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples/alibaba"
ACCOUNT = "1234567890123456"
BUCKET = "example-instancer-puzzles"
HOST = BUCKET + ".oss-ap-southeast-1.aliyuncs.com"
FLAG = "rctf{sample_dynamic_value}"
FLAGS = [{"provider": "flags/dynamic", "flag": FLAG}]


class StubAlibaba:
    def __init__(self):
        self.calls = []
        self.account = ACCOUNT
        self.backend = {}
        self.state = {}
        self.objects = {}
        self.orphan = False
        self.signed_host = HOST
        self.stat_error = False

    def run(self, command, *args, missing_object=False):
        path = command.path
        gen = path.name
        self.calls.append((gen, args, command.env))
        if args[:3] == ("aliyun", "sts", "GetCallerIdentity"):
            return json.dumps({"AccountId": self.account})
        if args[:2] == ("aliyun", "oss"):
            assert args[3] == f"oss://{BUCKET}/parcels/{gen}.txt"
            if args[2] == "stat":
                assert missing_object
                if self.stat_error:
                    raise RuntimeError("lookup failed")
                return b"private object" if gen in self.objects else None
            if args[2] == "sign":
                return (f"https://{self.signed_host}/parcels/{gen}.txt"
                        "?Expires=4102444800&Signature=synthetic\n").encode()
        assert args[0] == "terraform"
        action = args[1]
        if action == "init":
            config = (path / "backend.config").read_text().splitlines()
            self.backend[gen] = {k: json.loads(v) for k, v in (s.split(" = ", 1) for s in config)}
            (path / ".terraform").mkdir(exist_ok=True)
            (path / ".terraform/terraform.tfstate").write_text(json.dumps(
                {"backend": {"type": "oss", "config": self.backend[gen]}}))
        elif action == "state":
            if gen not in self.state:
                return b""
            return json.dumps({"lineage": gen, "resources": self.state[gen]})
        elif action == "apply":
            self.objects[gen] = (path / "parcel.txt").read_text()
            self.state[gen] = [{
                "mode": "managed", "type": "alicloud_oss_bucket_object", "name": "parcel",
                "instances": [{"attributes": {"key": f"parcels/{gen}.txt", "bucket": BUCKET}}],
            }]
        elif action == "output":
            return b"{}"
        elif action == "destroy":
            self.state[gen] = []
            if not self.orphan:
                self.objects.pop(gen, None)
        else:
            raise AssertionError(action)
        return b""


class ObjectLookupTests(unittest.TestCase):
    def test_only_missing_key_on_stat_confirms_absence(self):
        with tempfile.TemporaryFile() as lock, patch("subprocess.Popen") as popen:
            command = Command(Path.cwd(), lock, {}, 1)
            process = popen.return_value.__enter__.return_value
            process.returncode = 1
            missing = b"StatusCode=404, ErrorCode=NoSuchKey"
            process.communicate.return_value = (b"", missing)
            self.assertIsNone(command.run("aliyun", "oss", "stat", missing_object=True))
            with self.assertRaises(RuntimeError):
                command.run("aliyun", "oss", "sign", missing_object=True)
            for diagnostic in (b"StatusCode=403, ErrorCode=AccessDenied",
                               b"StatusCode=404, ErrorCode=NoSuchBucket",
                               b"StatusCode=404", b"ErrorCode=NoSuchKey"):
                process.communicate.return_value = (diagnostic, b"")
                with self.subTest(diagnostic=diagnostic), self.assertRaises(RuntimeError):
                    command.run("aliyun", "oss", "stat", missing_object=True)


class AlibabaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.event = yaml.safe_load((EXAMPLES / "event.yaml").read_text())
        self.challenge = yaml.safe_load((EXAMPLES / "challenge.yaml").read_text())
        self.driver = AlibabaDriver({("parcel", "v1"): ParcelChallenge(ROOT / "terraform/alibaba/parcel")})
        self.cloud = StubAlibaba()
        self.enterContext(patch.object(Command, "run", autospec=True, side_effect=self.cloud.run))
        self.service = None
        self.addCleanup(self.close)
        self.open()

    def close(self):
        if self.service:
            self.service.close()
            self.service = None

    def open(self):
        self.close()
        self.config = EventConfig(self.event, [self.challenge], driver=self.driver)
        self.service = Service(self.root, self.config, workers=0, retry_ms=0,
                               executor=TerraformExecutor(self.driver))
        self.slot = self.config.resolve("rctf", "parcel", "one")
        self.ctfd = self.config.resolve("ctfd", "42", "one")

    def drain(self):
        for _ in range(40):
            if not self.service.orch.step():
                return
        self.fail("queue did not settle")

    def ready(self):
        gen = self.service.start(self.slot, FLAGS).generation
        self.drain()
        self.assertEqual(self.service.status(self.slot).state, State.READY)
        return gen

    def commands(self, action):
        return [args for _, args, _ in self.cloud.calls if args[:2] == ("terraform", action)]

    def test_locked_oss_and_private_download(self):
        with patch.dict(os.environ, ALICLOUD_SECRET_KEY="ignored", TF_CLI_ARGS="-lock=false"):
            gen = self.ready()
        self.assertEqual(self.cloud.backend[gen], {
            "bucket": "example-instancer-state", "key": "terraform.tfstate",
            "prefix": f"events/workshop/rctf/parcel/{gen}", "region": "ap-southeast-1",
            "profile": "instancer-sandbox", "acl": "private", "encrypt": True,
            "tablestore_endpoint": "https://example-locks.ap-southeast-1.ots.aliyuncs.com",
            "tablestore_table": "instancer_locks",
        })
        for _, args, env in self.cloud.calls:
            self.assertEqual(env["ALIBABA_CLOUD_PROFILE"], "instancer-sandbox")
            self.assertNotIn("ALICLOUD_SECRET_KEY", env)
            self.assertNotIn("TF_CLI_ARGS", env)
            if args[0] == "aliyun":
                self.assertEqual(args[args.index("--profile") + 1], "instancer-sandbox")
        self.assertIn("-lockfile=readonly", self.commands("init")[0])
        self.assertIn("-lock-timeout=30s", self.commands("apply")[0])
        self.assertFalse(self.commands("output"))
        view = self.service.status(self.slot)
        self.assertEqual(view.endpoints, ())
        url = self.service.credentials(self.slot, gen)["values"]["download_url"]
        self.assertTrue(url.startswith(f"https://{HOST}/parcels/{gen}.txt?"))
        with self.assertRaises(LookupError):
            self.service.credentials(self.ctfd, gen)
        work = self.root / "workspaces" / gen
        self.assertFalse((work / "parcel.txt").exists())
        for value in (FLAG, url):
            self.assertNotIn(value, (work / "inputs.json").read_text())
            self.assertNotIn(value, " ".join(self.service.store.db.iterdump()))
            self.assertNotIn(value, repr(self.cloud.calls))
            self.assertNotIn(value, repr(view))
        rows = self.cloud.objects[gen].splitlines()
        self.assertEqual("".join(json.loads(row.split(" ", 1)[1]) for row in sorted(rows)), FLAG)
        self.service.stop(self.slot, gen)
        with self.assertRaises(Conflict):
            self.service.credentials(self.slot, gen)
        self.drain()
        self.assertFalse(self.service.held())
        self.assertFalse(self.cloud.objects)
        self.assertFalse(list(self.service.secrets.iterdir()))

    def test_two_platforms_and_pinned_restart(self):
        first = self.ready()
        second = self.service.start(self.ctfd).generation
        self.drain()
        self.assertNotEqual(self.cloud.backend[first]["prefix"], self.cloud.backend[second]["prefix"])
        self.assertTrue(self.service.verify(self.ctfd, (self.service.secrets / second).read_text()))
        self.event["profiles"]["sandbox"]["state"]["bucket"] = "replacement-bucket"
        self.open()
        self.service.stop(self.slot, first)
        self.drain()
        self.assertEqual(set(self.cloud.objects), {second})
        self.assertEqual(self.service.status(self.ctfd).state, State.READY)

    def test_wrong_account_blocks_init(self):
        self.cloud.account = "99999"
        self.service.start(self.slot, FLAGS)
        self.drain()
        self.assertTrue(self.service.held())
        self.assertFalse(self.commands("init"))

    def test_lock_table_drift_holds_without_destroy(self):
        gen = self.ready()
        path = self.root / "workspaces" / gen / ".terraform/terraform.tfstate"
        path.write_text(path.read_text().replace("instancer_locks", "other_table"))
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertTrue(self.service.held())
        self.assertFalse(self.commands("destroy"))

    def test_wrong_object_never_destroyed(self):
        gen = self.ready()
        self.cloud.state[gen][0]["instances"][0]["attributes"]["key"] = "another-team.txt"
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertTrue(self.service.held())
        self.assertFalse(self.commands("destroy"))

    def test_unexpected_signed_url_causes_cleanup(self):
        self.cloud.signed_host = "unrelated.example.invalid"
        self.service.start(self.slot, FLAGS)
        self.drain()
        self.assertIsNone(self.service.status(self.slot).state)
        self.assertFalse(self.cloud.objects)
        self.assertFalse(list(self.service.secrets.iterdir()))

    def test_lookup_error_blocks_release(self):
        gen = self.ready()
        self.cloud.stat_error = True
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertEqual(self.service.held()[0]["last_error"], "inspection uncertain")

    def test_untracked_object_blocks_release(self):
        gen = self.ready()
        self.cloud.orphan = True
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertTrue(self.service.held())
        self.assertEqual(len(self.commands("destroy")), 1)

    def test_invalid_profiles_and_shared_state_bucket(self):
        for field, value in (("tablestore_endpoint", "https://elsewhere.invalid"),
                             ("tablestore_table", ""), ("bucket", BUCKET),
                             ("backend", "s3"), ("bucket", "../unsafe")):
            with self.subTest(field=field):
                event = copy.deepcopy(self.event)
                event["profiles"]["sandbox"]["state"][field] = value
                with self.assertRaises(ValueError):
                    EventConfig(event, [self.challenge], driver=self.driver)
        self.assertFalse(self.cloud.calls)

    def test_generic_directory_module_support(self):
        path = self.root / "generic"
        shutil.copytree(EXAMPLES.parent / "starter", path)
        spec = yaml.safe_load((path / "module.yaml").read_text())
        spec.update(cloud="alibaba", ownership={"alicloud_oss_bucket_object": "key"})
        (path / "module.yaml").write_text(yaml.safe_dump(spec))
        lock = ROOT / "terraform/alibaba/parcel/.terraform.lock.hcl"
        shutil.copyfile(lock, path / "terraform/.terraform.lock.hcl")
        # Catalog registration only. Never run the local fixture against a cloud.
        module = DirectoryModule(path, bundle_digest(DirectoryModule.files(path)))
        driver = AlibabaDriver({("generic", "v1"): module})
        self.challenge["targets"]["alibaba"] = {
            "module": "generic", "revision": "v1", "inputs": {"greeting": "Hello"}}
        config = EventConfig(self.event, [self.challenge], driver=driver)
        plan = config.snapshot(self.slot, "a" * 32)
        self.assertEqual(plan["executor"], "terraform-alibaba")
        self.assertEqual(plan["module_digest"], module.digest)
