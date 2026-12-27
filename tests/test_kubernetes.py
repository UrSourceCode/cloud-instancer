"""Two backend contracts and a simulated cluster. Never use a default context."""

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from instancer import EventConfig, Service, State
from instancer.provisioning.alibaba import AlibabaDriver
from instancer.provisioning.aws import AWSDriver
from instancer.provisioning.kubernetes import KubernetesChallenge
from instancer.provisioning.terraform import Command, TerraformExecutor

ROOT = Path(__file__).resolve().parents[1]
UID = "00000000-0000-0000-0000-000000000000"


class ClusterTests(unittest.TestCase):
    def open(self, cloud="aws"):
        self.cloud = cloud
        path = ROOT / "examples/kubernetes" / cloud
        module = KubernetesChallenge(ROOT / "terraform/kubernetes/team-workload", cloud)
        driver = (AWSDriver if cloud == "aws" else AlibabaDriver)({("mirror", "v1"): module})
        self.config = EventConfig.load(path / "event.yaml", path / "challenge.yaml", driver=driver)
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.service = self.enterContext(Service(temp, self.config, executor=TerraformExecutor(driver),
                                                 workers=0, retry_ms=0))
        self.slot = self.config.resolve("ctfd", "42", "one")
        self.uid = UID
        self.state, self.namespaces, self.secrets = {}, {}, {}
        self.deletes = []
        self.orphan = False
        self.calls = []
        self.enterContext(patch.object(Command, "run", autospec=True, side_effect=self.run_command))
        self.https = self.enterContext(patch("instancer.provisioning.kubernetes.http.client.HTTPSConnection"))
        self.https.side_effect = self.connection

    @staticmethod
    def connection(host, timeout):
        from unittest.mock import MagicMock
        client = MagicMock()
        response = client.getresponse.return_value
        response.status = 200
        response.read.return_value = host[4:36].encode()
        return client

    def run_command(self, cmd, *args):
        self.calls.append(args)
        path = cmd.path
        gen = path.name
        ns = "ctf-" + gen
        if args[0] == "aws":
            return b'{"Account":"123456789012"}'
        if args[0] == "aliyun":
            return b'{"AccountId":"1234567890123456"}'
        if args[0] == "kubectl":
            self.assertEqual(args[1:5], ("--kubeconfig", "/etc/instancer/" + self.cloud + ".conf",
                                         "--context", "event-" + self.cloud))
            if "kube-system" in args:
                return self.uid.encode()
            if "namespace" in args:
                self.assertEqual(args[8], ns)
                if gen not in self.namespaces:
                    return b""
                return json.dumps({"metadata": self.namespaces[gen]}).encode()
            self.assertEqual(args[6:8], ("--namespace", ns))
            if "create" in args:
                self.secrets[gen] = Path(args[-1].split("=", 2)[2]).read_bytes()
                return b""
            if gen in self.secrets:
                return json.dumps({"data": {"flag": base64.b64encode(self.secrets[gen]).decode()}}).encode()
            return b""
        self.assertEqual(args[0], "terraform")
        action = args[1]
        if action == "init":
            backend = "s3" if self.cloud == "aws" else "oss"
            self.assertIn('backend "' + backend + '"', (path / "backend.tf").read_text())
            cfg = {k: json.loads(v) for k, v in (line.split(" = ", 1) for line in
                   (path / "backend.config").read_text().splitlines())}
            (path / ".terraform").mkdir(exist_ok=True)
            (path / ".terraform/terraform.tfstate").write_text(json.dumps(
                {"backend": {"type": backend, "config": cfg}}))
        elif action == "apply":
            self.namespaces[gen] = {"name": ns, "labels": {"instancer-generation": gen}, "uid": gen}
            self.state[gen] = []
            for kind in sorted(KubernetesChallenge.resources):
                is_ns = kind == "kubernetes_namespace_v1"
                meta = dict(self.namespaces[gen])
                if not is_ns:
                    meta.update(namespace=ns, name="team")
                self.state[gen].append({"type": kind, "name": "team", "mode": "managed",
                    "instances": [{"attributes": {"id": ns if is_ns else ns + "/team",
                                                   "metadata": [meta]}}]})
        elif action == "state":
            if gen not in self.state:
                return b""
            return json.dumps({"lineage": gen, "resources": self.state[gen]})
        elif action == "output":
            return json.dumps({"public_web": {"sensitive": False, "value": {
                "host": ns + ".play.example.invalid", "port": 443}}})
        elif action == "destroy":
            self.deletes.append(gen)
            self.state[gen] = []
            if not self.orphan:
                del self.namespaces[gen], self.secrets[gen]
        else:
            raise AssertionError(action)
        return b""

    def drain(self):
        for _ in range(35):
            if not self.service.orch.step():
                return
        self.fail("queue did not drain")

    def ready(self):
        gen = self.service.start(self.slot).generation
        self.drain()
        self.assertEqual(self.service.status(self.slot).state, State.READY)
        return gen

    def lifecycle(self, cloud):
        self.open(cloud)
        gen = self.ready()
        other = self.config.resolve("rctf", "mirror", "one")
        second = self.service.start(other, [{"provider": "flags/dynamic", "flag": "supplied"}])
        self.drain()
        self.assertEqual(self.service.status(other).state, State.READY)
        self.assertEqual(self.secrets[second.generation], b"supplied")
        self.assertTrue(self.service.verify(self.slot, self.secrets[gen].decode()))
        self.assertNotIn(self.secrets[gen].decode(), repr(self.calls))
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertEqual(self.deletes, [gen])
        self.assertEqual(set(self.namespaces), {second.generation})
        self.assertFalse(self.service.held())

    def test_eks(self):
        self.lifecycle("aws")

    def test_ack(self):
        self.lifecycle("alibaba")

    def test_secret_delivery_after_interrupted_setup(self):
        self.open()
        gen = self.service.start(self.slot).generation
        self.assertTrue(self.service.orch.step())  # Apply
        self.secrets[gen] = (self.service.secrets / gen).read_bytes()
        self.drain()
        self.assertEqual(self.service.status(self.slot).state, State.READY)
        self.assertFalse(any("create" in args for args in self.calls))

    def test_unexpected_secret_blocks_setup(self):
        self.open()
        gen = self.service.start(self.slot).generation
        self.assertTrue(self.service.orch.step())
        self.secrets[gen] = b"unrelated"
        self.drain()
        self.assertTrue(self.service.held())
        self.assertFalse(self.https.called)
        self.assertFalse(self.deletes)

    def test_wrong_health_response_never_exposes_ingress(self):
        self.open()
        self.https.side_effect = lambda host, timeout: self.connection("ctf-" + "z" * 32, timeout)
        self.service.start(self.slot)
        self.drain()
        view = self.service.status(self.slot)
        self.assertEqual(view.state, State.CHECKING)
        self.assertFalse(view.endpoints)

    def test_wrong_cluster(self):
        self.open()
        self.uid = "replacement"
        self.service.start(self.slot)
        self.drain()
        self.assertTrue(self.service.held())
        self.assertFalse(any(c[0] == "terraform" for c in self.calls))

    def test_namespace_replaced(self):
        self.open()
        gen = self.ready()
        self.namespaces[gen]["uid"] = "replacement"
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertTrue(self.service.held())
        self.assertFalse(self.deletes)

    def test_unexpected_state_id(self):
        self.open()
        gen = self.ready()
        self.state[gen][0]["instances"][0]["attributes"]["id"] = "another/team"
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertTrue(self.service.held())
        self.assertFalse(self.deletes)

    def test_orphan_on_destroy(self):
        self.open()
        gen = self.ready()
        self.orphan = True
        self.service.stop(self.slot, gen)
        self.drain()
        self.assertTrue(self.service.held())
        self.assertEqual(self.deletes, [gen])
