"""AWS contract tests. Replace the CLI and HTTPS transports before any AWS calls."""

import copy
import fcntl
import json
import os
import runpy
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from instancer import EventConfig, LocalConfig, Service, State
from instancer.provisioning.aws import AWSDriver
from instancer.provisioning.sum_challenge import SumChallenge
from instancer.provisioning.terraform import Command, TerraformExecutor


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples/aws"
ACCOUNT = "123456789012"
HOST = "demo.lambda-url.ap-southeast-1.on.aws"
FLAG = "synthetic-flag-for-sum"


class StubAWS:
    def __init__(self):
        self.calls = []
        self.state = {}
        self.account = ACCOUNT
        self.sensitive = False
        self.host = HOST
        self.orphan = False
        self.metadata = {}
        self.archives = {}

    def run(self, command, *args, missing_function=False):
        path = command.path
        self.calls.append((path.name, args, command.env))
        if args[:2] == ("aws", "sts"):
            return json.dumps({"Account": self.account})
        if args[:2] == ("aws", "lambda") and missing_function:
            return b'"leftover"' if self.orphan else None
        if args[0] != "terraform":
            raise AssertionError(args[:2])
        action = args[1]
        if action == "init":
            entries = (path / "backend.config").read_text().splitlines()
            values = {k: json.loads(v) for k, v in (line.split(" = ", 1) for line in entries)}
            self.metadata[path.name] = values
            (path / ".terraform").mkdir(exist_ok=True)
            (path / ".terraform/terraform.tfstate").write_text(
                json.dumps({"backend": {"type": "s3", "config": values}}))
        elif action == "apply":
            with zipfile.ZipFile(path / "puzzle.zip") as archive:
                self.archives[path.name] = archive.read("flag.txt")
            self.state[path.name] = [{
                "mode": "managed", "type": "aws_lambda_function",
                "instances": [{"attributes": {"function_name": "instancer-" + path.name}}],
            }]
        elif action == "output":
            return json.dumps({"public_web": {"sensitive": self.sensitive,
                                               "value": {"host": self.host, "port": 443}},
                               "private": {"sensitive": True, "value": FLAG}})
        elif action == "state":
            if path.name not in self.state:
                return b""
            return json.dumps({"lineage": path.name, "resources": self.state[path.name]})
        elif action == "destroy":
            self.state[path.name] = []
        else:
            raise AssertionError(action)
        return b""


class AwsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.driver = AWSDriver({("sum", "v1.0.0"): SumChallenge(ROOT / "terraform/aws/sum")})
        self.event = yaml.safe_load((EXAMPLES / "event.yaml").read_text())
        self.challenge = yaml.safe_load((EXAMPLES / "challenge.yaml").read_text())
        self.aws = StubAWS()
        self.enterContext(patch.object(Command, "run", autospec=True, side_effect=self.aws.run))
        self.https = self.enterContext(patch("instancer.provisioning.sum_challenge.http.client.HTTPSConnection"))
        response = self.https.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b"ready"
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
        self.slot = self.config.resolve("rctf", "sum-web", "one")
        self.service = Service(self.path, self.config, workers=0, retry_ms=0,
                               executor=TerraformExecutor(self.driver))

    def drain(self):
        for _ in range(40):
            if not self.service.orch.step():
                return
        self.fail("jobs did not settle")

    def ready(self):
        gen = self.service.start(self.slot, FLAG).generation
        self.drain()
        self.assertEqual(self.service.status(self.slot).state, State.READY)
        return gen

    def commands(self, action):
        return [args for _, args, _ in self.aws.calls if args[:2] == ("terraform", action)]

    def test_aws_lifecycle_and_no_credentials_or_flag_in_inputs(self):
        with patch.dict(os.environ, TF_CLI_ARGS="-lock=false", AWS_SECRET_ACCESS_KEY="ignored"):
            gen = self.ready()
        work = self.path / "workspaces" / gen
        self.assertEqual(self.aws.archives[gen], FLAG.encode())
        self.assertFalse((work / "puzzle.zip").exists())
        self.assertNotIn(FLAG, (work / "inputs.json").read_text())
        self.assertNotIn(FLAG, repr(self.aws.calls))
        self.assertNotIn(FLAG, repr(self.service.status(self.slot)))
        self.assertEqual(self.service.status(self.slot).endpoints[0].host, HOST)
        self.https.assert_called_with(HOST, timeout=4)
        for _, _, env in self.aws.calls:
            self.assertNotIn("TF_CLI_ARGS", env)
            self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
            self.assertEqual(env["AWS_PROFILE"], "instancer-sandbox")
        self.assertEqual(self.aws.metadata[gen], {
            "bucket": "example-instancer-sandbox-state",
            "key": f"events/workshop/rctf/sum/{gen}/terraform.tfstate",
            "region": "ap-southeast-1", "profile": "instancer-sandbox",
            "allowed_account_ids": [ACCOUNT], "use_lockfile": True, "encrypt": True,
        })
        self.assertIn("-lockfile=readonly", self.commands("init")[0])
        self.event["profiles"]["sandbox"]["state"]["bucket"] = "some-other-example"
        self.open()
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertEqual(len(self.commands("destroy")), 1)
        self.assertEqual(self.service.status(self.slot).state, None)
        self.assertFalse(self.service.held())
        self.assertFalse(list(self.service.secrets.iterdir()))

    def test_generation_and_platform_isolation(self):
        first = self.ready()
        other = self.config.resolve("ctfd", "42", "one")
        second = self.service.start(other).generation
        self.drain()
        self.assertNotEqual(self.aws.metadata[first]["key"], self.aws.metadata[second]["key"])
        self.assertNotEqual(self.aws.archives[first], self.aws.archives[second])
        self.service.stop(self.slot, first)
        self.drain()
        self.assertTrue(self.aws.state[second])
        self.assertEqual(self.service.status(other).state, State.READY)

    def test_unknown_account_blocks_before_terraform(self):
        self.aws.account = "000000000000"
        self.service.start(self.slot, FLAG)
        self.drain()
        self.assertFalse(self.commands("init"))
        self.assertTrue(self.service.held())

    def test_backend_or_source_drift_never_destroys(self):
        gen = self.ready()
        work = self.path / "workspaces" / gen
        backend = work / ".terraform/terraform.tfstate"
        saved = backend.read_text()
        backend.write_text(saved.replace("example-instancer-sandbox-state", "wrong"))
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertTrue(self.service.held())
        backend.write_text(saved)
        (work / "main.tf").write_text("# drift")
        self.service.retry_cleanup(gen)
        self.drain()
        self.assertTrue(self.service.held())
        self.assertFalse(self.commands("destroy"))

    def test_state_loss_preserves_generation(self):
        gen = self.ready()
        self.aws.state.clear()
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertEqual(self.service.held()[0]["generation"], gen)
        self.assertFalse(self.commands("destroy"))

    def test_wrong_generation_in_state_never_destroyed(self):
        gen = self.ready()
        self.aws.state[gen][0]["instances"][0]["attributes"]["function_name"] = "other"
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertTrue(self.service.held())
        self.assertFalse(self.commands("destroy"))

    def test_detects_out_of_state_function(self):
        gen = self.ready()
        self.aws.orphan = True
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertTrue(self.service.held())
        self.assertEqual(len(self.commands("destroy")), 1)

    def test_unsafe_output_never_contacted(self):
        self.aws.host = "example.invalid"
        self.service.start(self.slot, FLAG)
        self.drain()
        self.https.assert_not_called()
        self.assertEqual(self.service.status(self.slot).state, None)

    def test_sensitive_output_never_returned(self):
        self.aws.sensitive = True
        self.service.start(self.slot, FLAG)
        self.drain()
        self.https.assert_not_called()
        self.assertEqual(self.service.status(self.slot).state, None)

    def test_existing_cli_lock_blocks_recovery(self):
        gen = self.ready()
        with (self.path / "workspaces" / (gen + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.service.stop(self.slot, gen)
            self.drain()
            self.assertTrue(self.service.held())
            self.assertFalse(self.commands("destroy"))
        self.service.retry_cleanup(gen)
        self.drain()
        self.assertFalse(self.service.held())

    def test_no_fake_fallback_for_aws(self):
        self.ready()
        self.close()
        with self.assertRaises(ValueError):
            Service(self.path, self.config)
        local = LocalConfig.load(EXAMPLES.parent / "event.yaml", EXAMPLES.parent / "challenge.yaml")
        with self.assertRaises(ValueError):
            Service(self.path, local)

    def test_rejects_untrusted_settings(self):
        for field, value in [("account", 123), ("region", "invalid"), ("credentials_ref", "--foo")]:
            event = copy.deepcopy(self.event)
            event["profiles"]["sandbox"][field] = value
            with self.assertRaises(ValueError):
                EventConfig(event, [self.challenge], driver=self.driver)
        for field in ["module", "revision"]:
            c = copy.deepcopy(self.challenge)
            c["targets"]["aws"][field] = "../../unexpected"
            with self.assertRaises(ValueError):
                EventConfig(self.event, [c], driver=self.driver)
        self.event["profiles"]["sandbox"]["account"] = "999999999999"
        with self.assertRaises(ValueError):
            self.open()

    def test_catalog_rejects_changed_bundle_before_dispatch(self):
        module = self.driver.catalog["sum", "v1.0.0"]
        changed = module.bundle()
        changed["main.tf"] += b"\n# local modification"
        with patch.object(module, "bundle", return_value=changed):
            with self.assertRaisesRegex(ValueError, "module changed"):
                EventConfig(self.event, [self.challenge], driver=self.driver)
        self.assertFalse(self.aws.calls)

    def test_failed_apply_removes_artifact_and_holds_if_state_is_unknown(self):
        with patch.object(TerraformExecutor, "_mutate", side_effect=RuntimeError(FLAG)):
            gen = self.service.start(self.slot, FLAG).generation
            self.drain()
        self.assertFalse((self.path / "workspaces" / gen / "puzzle.zip").exists())
        self.assertEqual(self.service.held()[0]["generation"], gen)
        self.assertNotIn(FLAG, repr(self.service.held()))
        self.assertFalse(self.commands("destroy"))

    def test_puzzle_package_runs_locally(self):
        gen = self.ready()
        source = self.path / "workspaces" / gen / "puzzle.py"
        (source.parent / "flag.txt").write_text(FLAG)
        handler = runpy.run_path(str(source))["handler"]
        context = SimpleNamespace(function_name="instancer-" + gen)
        with patch.dict(os.environ, GREETING="Hello"):
            self.assertEqual(handler({"rawPath": "/health"}, context)["body"], "ready")
            body = handler({}, context)["body"]
            self.assertNotIn(FLAG, body)
            question = body.split("is ")[1].split("?")[0]
            answer = sum(int(n) for n in question.split(" + "))
            event = {"queryStringParameters": {"answer": str(answer)}}
            self.assertEqual(handler(event, context)["body"], FLAG)
