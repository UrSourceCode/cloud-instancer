"""Private, single-event CTFd API. Mount behind a trusted HTTPS terminator."""

import hmac
import re
import secrets
from dataclasses import asdict

from flask import Flask, request

from . import service_token
from ..core.states import Conflict, QuotaError, State

_FIELDS = {"start": set(), "status": set(), "stop": {"generation"},
           "renew": {"generation"}, "credentials": {"generation"}, "verify": {"submission"}}


def _valid(action, body):
    if (not isinstance(body, dict) or set(body) != _FIELDS[action] | {"team_id", "challenge_id"}
            or not all(isinstance(value, str) for value in body.values())):
        return False
    if not all(re.fullmatch(r"[1-9][0-9]{0,19}", body[k]) for k in ("team_id", "challenge_id")):
        return False
    if "generation" in body and not re.fullmatch("[a-f0-9]{32}", body["generation"]):
        return False
    if "submission" in body:
        try:
            return len(body["submission"].encode()) <= 4096
        except UnicodeError:
            return False
    return True


def create_app(service, credentials):
    token = service_token(service.config, credentials, "ctfd")
    expected = ("Bearer " + token).encode()
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 32768

    @app.after_request
    def private(response):
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.errorhandler(413)
    def oversized(_):
        return {"error": "invalid_request"}, 400

    @app.post("/v1/ctfd/<action>")
    def dispatch(action):
        if not hmac.compare_digest(expected, request.headers.get("Authorization", "").encode()):
            return {"error": "unauthorized"}, 401
        if action not in _FIELDS:
            return {"error": "not_found"}, 404
        body = request.get_json(silent=True)
        if request.args or not _valid(action, body):
            return {"error": "invalid_request"}, 400
        try:
            slot = service.config.resolve("ctfd", body["challenge_id"], body["team_id"])
        except KeyError:
            return {"error": "not_found"}, 404
        try:
            status = 200
            if action == "start":
                view, created = service.start_or_get(slot)
                status = 202 if created else 200
            elif action == "stop":
                view = service.stop(slot, body["generation"])
                status = 202 if view.generation else 200
            elif action == "renew":
                view = service.renew(slot, body["generation"])
            elif action == "verify":
                return {"correct": service.verify(slot, body["submission"])}
            elif action == "credentials":
                return service.credentials(slot, body["generation"])
            else:
                view = service.status(slot)
            payload = asdict(view)
            if view.state == State.READY:
                payload.update(service.controls(slot, view.generation))
            return payload, status
        except Conflict:
            return {"error": "conflict"}, 409
        except QuotaError:
            return {"error": "capacity"}, 429
        except LookupError:
            return {"error": "not_found"}, 404
        except Exception:
            reference = secrets.token_hex(8)
            app.logger.error("CTFd %s failed [%s]", action, reference)
            return {"error": "unavailable", "reference": reference}, 503

    return app
