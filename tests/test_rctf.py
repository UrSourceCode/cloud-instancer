"""Offline HTTP tests plus optional OtterSec provider and schema interoperability."""

import importlib.util
import json
import os
import runpy
import shutil
import subprocess
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import yaml

from instancer import EventConfig, LocalConfig, Service, State, View
from instancer.provisioning.modules import DirectoryModule, LocalTerraformDriver
from instancer.provisioning.terraform import TerraformExecutor

if importlib.util.find_spec("flask"):
    from instancer.adapters.rctf import _details, create_app
else:
    create_app = None

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "r" * 48
API = "/v1/instances/"
KINDS = {"PUT": "instancerCreateInstanceForm", "POST": "instancerGetInstanceForm",
         "DELETE": "instancerDeleteInstanceForm", "PATCH": "instancerRenewInstanceForm"}
FLAGS = [{"provider": "flags/static", "flag": "static-sample"},
         {"provider": "flags/dynamic", "flag": "rctf{per_team_example}"}]


def read(name):
    return yaml.safe_load((ROOT / name).read_text())


@unittest.skipUnless(create_app, "install the rctf extra")
class RCTFTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.event = read("examples/event.yaml")
        binding = self.event["platforms"]["rctf"]["bindings"]["hello-web"]
        binding["flag_selection"] = "flags/dynamic"
        self.challenge = read("examples/challenge.yaml")
        self.fragment = read("examples/rctf.yaml")
        self.now = 1000000
        self.service = None
        self.open()

    def open(self):
        if self.service:
            self.service.close()
        config = LocalConfig(self.event, [self.challenge])
        self.service = Service(self.root, config, workers=0, clock=lambda: self.now, retry_ms=0)
        if not hasattr(self, "app"):
            self.addCleanup(lambda: self.service.close())
        self.slot = config.resolve("rctf", "hello-web", "team-7")
        self.app = create_app(self.service, {"demo-rctf-service": TOKEN})
        self.app.testing = True
        self.client = self.app.test_client()

    def body(self, method):
        config = deepcopy(self.fragment["instancerConfig"])
        body = dict(kind=KINDS[method], rctfAuthToken=TOKEN, teamId="team-7",
                    challengeIntegrationId=config["challengeIntegrationId"], config=config["config"])
        if method == "PUT":
            body.update(config, flags=deepcopy(FLAGS))
        if method == "PATCH":
            body.update(timeoutMilliseconds=600000)
        return body

    def call(self, method, status=200, **changes):
        response = self.client.open(API, method=method, json={**self.body(method), **changes})
        self.assertEqual(response.status_code, status, response.data)
        self.assertTrue(response.cache_control.no_store)
        self.assertEqual(response.json["kind"], "instancerInstanceDetails" if status == 200
                         else "instancerError")
        for value in [TOKEN, *(f["flag"] for f in FLAGS)]:
            self.assertNotIn(value.encode(), response.data)
        return response.json

    def drain(self):
        for _ in range(32):
            if not self.service.orch.step():
                return
        self.fail("queue did not settle")

    def test_dynamic_flag_retry_and_renew(self):
        self.assertEqual(self.call("POST")["status"], "stopped")
        reply = self.call("PUT", config={"services": {"ignored": {"image": "unused"}}})
        self.assertEqual(reply["status"], "starting")
        self.assertIsNone(reply["endpoints"])
        self.assertIsNone(reply["timeLeftMilliseconds"])
        gen = self.service.status(self.slot).generation
        self.call("PUT", flags=[{"provider": "flags/dynamic", "flag": "replacement"}])
        self.drain()
        view = self.call("POST")
        self.assertEqual(view["status"], "running")
        self.assertEqual(view["timeLeftMilliseconds"], 600000)
        self.assertEqual(view["endpoints"], [
            {"kind": "https", "host": gen + ".example.invalid", "port": 443}])
        self.assertEqual((self.service.secrets / gen).read_text(), FLAGS[1]["flag"])
        self.assertEqual(self.service.executor.calls["apply", gen], 1)
        dump = " ".join(self.service.store.db.iterdump())
        for value in (TOKEN, "unused", FLAGS[1]["flag"], FLAGS[0]["flag"]):
            self.assertNotIn(value, dump)
        self.now += 11000
        self.assertEqual(self.call("POST")["timeLeftMilliseconds"], 589000)
        self.assertEqual(self.call("PATCH")["timeLeftMilliseconds"], 600000)
        self.assertEqual(self.call("DELETE")["status"], "stopping")
        self.drain()
        self.assertEqual(self.call("DELETE")["status"], "stopped")
        self.call("PATCH", 409)
        self.assertFalse(list(self.service.secrets.iterdir()))

    def test_reject_invalid_authentication_and_forms(self):
        for method in KINDS:
            self.call(method, 401, rctfAuthToken="wrong")
            self.call(method, 404, challengeIntegrationId="42")
            self.call(method, 400, kind="anotherForm")
            self.call(method, 400, teamId=" ")
            self.call(method, 400, generation="unexpected")
            self.call(method, 400, config=None)
        self.assertEqual(self.client.put(API, data=b"{", content_type="application/json").status_code, 400)
        self.assertEqual(self.client.get(API).json["kind"], "instancerError")
        self.assertEqual(self.client.post(API, json={"large": "x" * 40000}).json["kind"], "instancerError")
        self.assertIsNone(self.service.status(self.slot).generation)

    def test_invalid_creation_never_reserves_a_slot(self):
        for attrs in ({"timeoutMilliseconds": 1234}, {"extendable": False}, {"extendable": 1},
                      {"flags": []}, {"flags": [FLAGS[0]]}, {"flags": "plaintext"},
                      {"flags": [FLAGS[1], FLAGS[1]]}, {"expose": []}, {"expose": [{}]},
                      {"flags": [{"provider": "flags/dynamic", "config": {"base": "template"}}]}):
            with self.subTest(fields=attrs.keys()):
                self.call("PUT", 400, **attrs)
        self.assertIsNone(self.service.status(self.slot).generation)

    def test_hidden_endpoint_order(self):
        self.challenge["endpoints"].append({"name": "ssh", "kind": "tcp", "output": "terminal"})
        self.open()
        exposed = self.fragment["instancerConfig"]["expose"]
        exposed.append(dict(kind="tcp", containerName="ssh", containerPort=22, hostPrefix="other",
                            shouldDisplay=False))
        self.call("PUT", 400, expose=list(reversed(exposed)))
        self.call("PUT")
        self.drain()
        # rCTF applies shouldDisplay after the provider parses the entire ordered list.
        endpoints = self.call("POST")["endpoints"]
        self.assertEqual([e["kind"] for e in endpoints], ["https", "tcp"])
        self.assertEqual(endpoints[1]["port"], 8080)
        self.assertNotIn("bypassExpose", endpoints[1])

    def test_no_public_route_for_private_only_challenge(self):
        self.challenge.update(endpoints=[], instructions="Use private credentials")
        self.open()
        self.call("PUT", 400, expose=[])

    def test_disabled_extensions_and_omitted_field(self):
        self.challenge["lifetime"]["extendable"] = False
        self.open()
        del self.fragment["instancerConfig"]["extendable"]
        self.call("PUT", 400)
        self.call("PUT", extendable=False)
        self.drain()
        self.call("PATCH", 409)

    def test_expiry_and_pinned_timeout_after_restart(self):
        self.call("PUT")
        self.drain()
        self.challenge["lifetime"]["ttl_seconds"] = 100
        self.open()
        self.call("PATCH", 409, timeoutMilliseconds=100000)
        self.assertEqual(self.call("PATCH")["timeLeftMilliseconds"], 600000)
        self.now += 600000
        self.call("PATCH", 409)
        reply = self.call("POST")
        self.assertEqual(reply["status"], "stopping")
        self.assertIsNone(reply["endpoints"])
        self.drain()
        self.assertEqual(self.call("POST")["status"], "stopped")

    def test_quota_and_platform_isolation(self):
        self.event["max_active"] = 1
        self.open()
        self.call("PUT")
        self.call("PUT", 429, teamId="second")
        self.assertEqual(self.call("DELETE", teamId="second")["status"], "stopped")
        other = self.service.config.resolve("ctfd", "42", "team-7")
        with self.assertRaises(ValueError):
            self.service.stop_current(other)
        with self.assertRaises(ValueError):
            self.service.renew_current(other, 600000)
        self.drain()
        self.assertEqual(self.call("POST")["status"], "running")

    def test_generationless_delay_is_explicit(self):
        self.call("PUT")
        delayed = self.body("DELETE")
        self.call("DELETE")
        self.drain()
        self.call("PUT")
        self.drain()
        result = self.client.delete(API, json=delayed)
        self.assertEqual(result.json["status"], "stopping")
        self.assertEqual(self.service.status(self.slot).state, State.STOPPING)

    def test_failure_and_expiry_mapping(self):
        for state, status in [(State.FAILED, "errored"), (State.DESTROYING, "stopping"),
                              (State.READY, "stopping"), (State.DESTROYED, "stopped")]:
            data = _details(View("generation", state, self.now), self.now)
            self.assertEqual(data["status"], status)
            self.assertIsNone(data["endpoints"])
        with patch.object(self.service, "status", side_effect=RuntimeError(TOKEN)):
            with self.assertLogs(self.app.logger, "ERROR") as logs:
                self.call("POST", 503)
            self.assertNotIn(TOKEN, str(logs.output))

    @unittest.skipUnless(shutil.which("terraform"), "requires Terraform CLI")
    def test_http_through_local_terraform(self):
        path = ROOT / "examples/starter"
        digest = runpy.run_path(str(path / "demo.py"))["DIGEST"]
        driver = LocalTerraformDriver({("starter", "v1"): DirectoryModule(path, digest)})
        config = EventConfig.load(path / "event.yaml", path / "challenge.yaml", driver=driver)
        self.service.close()
        self.service = Service(self.root / "starter", config, workers=0,
                               executor=TerraformExecutor(driver))
        self.client = create_app(self.service, {"practice-rctf": TOKEN}).test_client()
        settings = self.fragment["instancerConfig"]
        settings["challengeIntegrationId"] = "starter-web"
        settings["expose"].append(dict(kind="tcp", hostPrefix="terminal", containerName="terminal",
                                       containerPort=2222, shouldDisplay=False))
        self.call("PUT")
        self.drain()
        result = self.call("POST")
        self.assertEqual(result["status"], "running")
        self.assertEqual([e["port"] for e in result["endpoints"]], [443, 2222])
        self.assertNotIn("access_code", str(result))
        self.assertEqual(self.call("PATCH")["status"], "running")
        self.call("DELETE")
        self.drain()
        self.assertEqual(self.call("POST")["status"], "stopped")
        self.assertFalse(self.service.held())
        self.assertFalse(list(self.service.secrets.iterdir()))

    def test_shared_launcher_and_separate_tokens(self):
        build = runpy.run_path(str(ROOT / "examples/server/app.py"))["build"]
        options = {"INSTANCER_DRIVER": "offline", "INSTANCER_RUNTIME": str(self.root / "both"),
                   "INSTANCER_EVENT": str(ROOT / "examples/event.yaml"),
                   "INSTANCER_CHALLENGES": str(ROOT / "examples/challenge.yaml"),
                   "INSTANCER_PLATFORMS": "ctfd,rctf", "INSTANCER_CTFD_TOKEN": TOKEN,
                   "INSTANCER_RCTF_TOKEN": TOKEN}
        with patch.dict(os.environ, options):
            with self.assertRaises(ValueError):
                build()
            os.environ["INSTANCER_CTFD_TOKEN"] = "c" * 48
            app = build()
            self.addCleanup(app.extensions["instancer"].close)
            client = app.test_client()
            self.assertEqual(client.post(API, json=self.body("POST")).status_code, 200)
            self.assertEqual(client.post("/v1/ctfd/status", json={},
                                         headers={"Authorization": "Bearer " + TOKEN}).status_code, 401)
            self.assertEqual(client.put(API, json={"large": "a" * 40000}).json["kind"], "instancerError")

    @unittest.skipUnless(os.environ.get("RCTF_SOURCE"), "set RCTF_SOURCE to the v2.1.6 checkout")
    def test_upstream_provider_round_trip(self):
        def provider(**values):
            payload = dict(fragment=self.fragment, token=TOKEN,
                           settings=read("integrations/rctf/provider.yaml"), **values)
            run = subprocess.run(["node", str(ROOT / "tests/rctf_provider.mjs")], check=True,
                                 text=True, input=json.dumps(payload), stdout=subprocess.PIPE, timeout=20)
            return json.loads(run.stdout)
        capture = provider()
        responses = []
        for item in capture["requests"]:
            result = self.client.open(API, method=item["method"], json=item["body"])
            responses.append(result.json)
            self.drain()
        self.assertEqual([v.get("status") for v in responses],
                         ["starting", "running", "running", "stopping", "stopped", None])
        self.assertEqual(responses[-1]["kind"], "instancerError")
        self.assertEqual(provider(responses=responses)["zod"], capture["zod"])
