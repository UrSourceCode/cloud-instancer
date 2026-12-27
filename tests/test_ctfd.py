"""Exercise the private API and load the plugin against a CTFd team-mode fixture."""

import importlib.util
import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import yaml

from instancer import LocalConfig, Service

if importlib.util.find_spec("flask"):
    from flask import Flask, abort
    from jinja2 import ChoiceLoader, DictLoader
    from werkzeug.exceptions import ServiceUnavailable
    from instancer.adapters.ctfd import create_app
else:
    Flask = None

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "integrations/ctfd/cloud_instancer"
TOKEN = "a" * 48
API = "/v1/ctfd/"
PAGE = "/instancer/42"


@unittest.skipUnless(Flask, "install the ctfd extra")
class PrivateAPI(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = 1_000_000
        event = yaml.safe_load((ROOT / "examples/event.yaml").read_text())
        event["max_active"] = 1
        challenge = yaml.safe_load((ROOT / "examples/challenge.yaml").read_text())
        self.config = LocalConfig(event, [challenge])
        self.service = self.enterContext(Service(self.root, self.config, workers=0, clock=lambda: self.now))
        self.app = create_app(self.service, {"demo-ctfd-service": TOKEN})
        self.app.testing = True
        self.client = self.app.test_client()
        self.headers = {"Authorization": "Bearer " + TOKEN}

    def call(self, action, **fields):
        return self.client.post(API + action, headers=self.headers,
                                json={"team_id": "7", "challenge_id": "42", **fields})

    def drain(self):
        while self.service.orch.step():
            pass

    def test_auth_and_schema(self):
        self.assertEqual(self.client.post(API + "start", json={}).status_code, 401)
        with self.assertRaises(KeyError):
            create_app(self.service, {"demo-rctf-service": TOKEN})
        with self.assertRaises(ValueError):
            create_app(self.service, {"demo-ctfd-service": "short"})
        self.assertEqual(self.call("status", challenge_id="77").status_code, 404)
        self.assertEqual(self.call("start", team_id="").status_code, 400)
        self.assertEqual(self.call("start", profile="overwrite").status_code, 400)
        self.assertEqual(self.call("start", flag="override").status_code, 400)
        self.assertEqual(self.call("verify", submission="a" * 5000).status_code, 400)
        self.assertEqual(self.call("verify", submission="a" * 40000).status_code, 400)
        self.assertEqual(self.call("stop", generation="../../outside").status_code, 400)
        self.assertIsNone(self.call("status").json["generation"])

    def test_generation_and_capacity(self):
        start = self.call("start")
        self.assertEqual(start.status_code, 202)
        gen = start.json["generation"]
        self.assertEqual(self.call("start").status_code, 200)
        self.assertEqual(self.call("start", team_id="8").status_code, 429)
        self.assertEqual(self.call("renew", generation=gen).status_code, 409)
        self.drain()
        for action in ("credentials", "renew", "stop"):
            self.assertEqual(self.call(action, team_id="8", generation=gen).status_code, 404)
        self.assertEqual(self.call("stop", generation=gen).status_code, 202)
        self.drain()
        self.assertEqual(self.call("stop", generation=gen).status_code, 200)
        new = self.call("start").json["generation"]
        self.assertEqual(self.call("stop", generation=gen).status_code, 409)
        self.assertEqual(self.call("status").json["generation"], new)

    def test_redacted_failure(self):
        with patch.object(self.service, "status", side_effect=RuntimeError("private details")):
            with self.assertLogs(self.app.logger, "ERROR") as logs:
                response = self.call("status")
        self.assertEqual(response.status_code, 503)
        self.assertIn(response.json["reference"], str(logs.output))
        self.assertNotIn("private details", str(logs.output) + response.get_data(as_text=True))

    def test_example_wsgi_worker(self):
        env = {"INSTANCER_EVENT": str(ROOT / "examples/event.yaml"),
               "INSTANCER_CHALLENGES": str(ROOT / "examples/challenge.yaml"),
               "INSTANCER_RUNTIME": str(self.root / "offline"), "INSTANCER_DRIVER": "offline",
               "INSTANCER_CTFD_TOKEN": TOKEN}
        with patch.dict(os.environ, env):
            app = runpy.run_path(str(ROOT / "examples/server/app.py"))["build"]()
        shutdown = runpy.run_path(str(ROOT / "examples/server/gunicorn.conf.py"))["worker_exit"]
        try:
            result = app.test_client().post(API + "status", headers=self.headers,
                                            json={"team_id": "7", "challenge_id": "42"})
            self.assertEqual(result.status_code, 200)
        finally:
            shutdown(None, SimpleNamespace(wsgi=app))


class Table:
    def __init__(self, rows):
        self.rows = rows

    def filter_by(self, **filters):
        return Table([row for row in self.rows if all(getattr(row, k) == v for k, v in filters.items())])

    def first(self):
        return next(iter(self.rows), None)

    def first_or_404(self):
        return self.first() or abort(404)


@unittest.skipUnless(Flask, "install the ctfd extra")
class PluginFlow(unittest.TestCase):
    drain = PrivateAPI.drain

    def setUp(self):
        PrivateAPI.setUp(self)
        self.team = SimpleNamespace(id=7, banned=False)
        self.user = SimpleNamespace(team_id=7, banned=False)
        self.challenge = SimpleNamespace(id=42, name="Mirror", state="visible", requirements={})
        self.flag = SimpleNamespace(challenge_id=42, type="cloud_instancer")
        self.solves = []
        self.paused = False
        self.active = True
        flags = {}
        stubs = {name: ModuleType(name) for name in (
            "CTFd", "CTFd.models", "CTFd.plugins", "CTFd.plugins.flags", "CTFd.utils",
            "CTFd.utils.config", "CTFd.utils.config.visibility", "CTFd.utils.dates",
            "CTFd.utils.decorators", "CTFd.utils.user")}
        stubs["CTFd.utils"].config = stubs["CTFd.utils.config"]
        stubs["CTFd.utils.config"].is_teams_mode = lambda: True
        stubs["CTFd.utils.config.visibility"].challenges_visible = lambda: True
        stubs["CTFd.utils.user"].get_current_user = lambda: self.user
        stubs["CTFd.utils.user"].get_current_team = lambda: self.team
        stubs["CTFd.utils.dates"].ctftime = lambda: self.active
        stubs["CTFd.utils.dates"].ctf_paused = lambda: self.paused
        stubs["CTFd.utils.decorators"].authed_only = lambda view: view
        stubs["CTFd.utils.decorators"].require_verified_emails = lambda view: view
        stubs["CTFd.plugins.flags"].FLAG_CLASSES = flags
        stubs["CTFd.plugins.flags"].BaseFlag = object
        for name, rows in [("Challenges", [self.challenge]), ("Flags", [self.flag]), ("Solves", self.solves)]:
            setattr(stubs["CTFd.models"], name, SimpleNamespace(query=Table(rows)))
        spec = importlib.util.spec_from_file_location("cloud_instancer", PLUGIN / "__init__.py")
        self.plugin = importlib.util.module_from_spec(spec)
        self.enterContext(patch.dict(sys.modules, {**stubs, "cloud_instancer": self.plugin}))
        self.enterContext(patch.dict(os.environ, INSTANCER_URL="https://instancer.invalid",
                                     INSTANCER_CTFD_TOKEN=TOKEN))
        spec.loader.exec_module(self.plugin)
        front = Flask("ctfd_test")
        front.secret_key = "synthetic"
        front.testing = True
        front.add_url_rule("/challenges", "challenges.listing", lambda: "")
        front.jinja_loader = ChoiceLoader([DictLoader({"base.html": "{% block content %}{% endblock %}"}),
                                           front.jinja_loader])
        self.plugin.load(front)
        self.compare = flags["cloud_instancer"].compare
        self.browser = front.test_client()
        with self.browser.session_transaction() as session:
            session["nonce"] = "demo"
        self.transport = self.enterContext(patch.object(self.plugin.http.client, "HTTPSConnection"))
        transport = self.transport.return_value
        def forward(method, path, data, headers):
            self.assertEqual(method, "POST")
            result = self.client.post(path, data=data, headers=headers)
            transport.getresponse.return_value = SimpleNamespace(
                status=result.status_code, read=lambda n: result.data[:n])
        transport.request.side_effect = forward

    def post(self, action, **fields):
        return self.browser.post(PAGE, json={"action": action, **fields}, headers={"CSRF-Token": "demo"})

    def test_controls_scoring_and_expiry(self):
        page = self.browser.get(PAGE)
        self.assertIn(b"controls.js", page.data)
        self.assertNotIn(TOKEN.encode(), page.data)
        with self.browser.get("/plugins/cloud_instancer/assets/create.html") as asset:
            self.assertEqual(asset.status_code, 200)
        gen = self.post("start").json["generation"]
        flag = (self.service.secrets / gen).read_text()
        self.assertFalse(self.compare(self.flag, flag))
        self.drain()
        ready = self.post("status")
        self.assertEqual(ready.json["state"], "READY")
        self.assertNotIn(flag.encode(), ready.data)
        self.assertTrue(ready.cache_control.no_store)
        self.assertTrue(self.compare(self.flag, flag))
        self.assertFalse(self.compare(self.flag, "wrong"))
        self.team.id = self.user.team_id = 8
        self.assertFalse(self.compare(self.flag, flag))
        self.team.id = self.user.team_id = 7
        self.now += 30000
        renewed = self.post("renew", generation=gen)
        self.assertGreater(renewed.json["expires_at_ms"], ready.json["expires_at_ms"])
        self.now = renewed.json["expires_at_ms"]
        self.assertFalse(self.compare(self.flag, flag))
        self.drain()
        self.assertIsNone(self.post("status").json["generation"])

    def test_private_credentials_and_stop(self):
        gen = self.post("start").json["generation"]
        self.drain()
        (self.service.secrets / (gen + ".credentials")).write_text(json.dumps({
            "values": {"code": "private-value"}, "expires_at_ms": self.now + 5000}))
        view = self.post("status")
        self.assertTrue(view.json["has_credentials"])
        self.assertNotIn(b"private-value", view.data)
        self.assertEqual(self.post("credentials", generation=gen).json["values"]["code"], "private-value")
        self.assertEqual(self.post("stop", generation=gen).status_code, 202)
        self.assertEqual(self.post("credentials", generation=gen).status_code, 409)

    def test_authorization_before_transport(self):
        self.assertEqual(self.browser.post(PAGE, json={"action": "start"}).status_code, 403)
        self.assertEqual(self.post("start", team_id=8).status_code, 400)
        self.assertEqual(self.post("verify", submission="wrong").status_code, 400)
        self.challenge.state = "hidden"
        self.assertEqual(self.post("start").status_code, 404)
        self.challenge.state = "visible"
        self.challenge.requirements = {"prerequisites": [11]}
        self.assertEqual(self.post("start").status_code, 403)
        self.solves.append(SimpleNamespace(account_id=7, challenge_id=11))
        self.active = False
        self.assertEqual(self.post("start").status_code, 403)
        self.active = True
        self.paused = True
        self.assertEqual(self.post("status").status_code, 403)
        self.paused = False
        self.team = None
        self.assertEqual(self.post("start").status_code, 403)
        self.transport.assert_not_called()

    def test_verify_outage(self):
        self.transport.side_effect = None
        self.transport.return_value.request.side_effect = TimeoutError()
        with self.assertRaises(ServiceUnavailable):
            self.compare(self.flag, "sample")
        self.assertEqual(self.post("status").status_code, 503)
