"""OtterSec rCTF v2.1.6 Docker instancer wire protocol."""

import hmac
import re
import secrets
from dataclasses import asdict

from flask import Blueprint, Flask, request

from . import service_token
from ..core.states import CREATING, Conflict, QuotaError, State

_FORMS = {
    "PUT": "instancerCreateInstanceForm",
    "POST": "instancerGetInstanceForm",
    "DELETE": "instancerDeleteInstanceForm",
    "PATCH": "instancerRenewInstanceForm",
}
_COMMON = {"kind", "rctfAuthToken", "teamId", "challengeIntegrationId", "config"}


def _error(message, status):
    return {"kind": "instancerError", "message": message}, status


def _identifier(value):
    return (isinstance(value, str) and 0 < len(value) <= 256 and value.isprintable()
            and value == value.strip())


def _validate(body, method):
    keys = _COMMON
    optional = set()
    if method == "PUT":
        keys = keys | {"timeoutMilliseconds", "flags"}
        optional = {"instancer", "extendable", "expose"}
    elif method == "PATCH":
        keys = keys | {"timeoutMilliseconds"}
    if (not keys <= body.keys() <= keys | optional
            or body["kind"] != _FORMS[method] or not isinstance(body["config"], dict)
            or not all(_identifier(body[k]) for k in ("teamId", "challengeIntegrationId"))):
        raise ValueError
    if "timeoutMilliseconds" in keys and type(body["timeoutMilliseconds"]) is not int:
        raise ValueError
    if "instancer" in body and not _identifier(body["instancer"]):
        raise ValueError


def _check_create(body, plan):
    life = plan["lifetime"]
    if (body["timeoutMilliseconds"] != life["ttl_seconds"] * 1000
            or body.get("extendable", True) is not life["extendable"]
            or not isinstance(body["flags"], list)):
        raise ValueError
    endpoints = plan["endpoints"]
    exposed = body.get("expose", [])
    # This protocol has no separate channel for private connection fields.
    if not endpoints or not isinstance(exposed, list) or len(exposed) != len(endpoints):
        raise ValueError
    for actual, expected in zip(exposed, endpoints):
        if (not isinstance(actual, dict) or actual.get("containerName") != expected["name"]
                or actual.get("kind") != expected["kind"]
                or type(actual.get("shouldDisplay", True)) is not bool
                or type(actual.get("containerPort")) is not int
                or not 1 <= actual["containerPort"] <= 65535
                or not isinstance(actual.get("hostPrefix"), str)
                or not re.fullmatch("[a-z0-9-]{1,63}", actual["hostPrefix"])):
            raise ValueError


def _details(view, now):
    endpoints = remaining = None
    if view.state in (None, State.DESTROYED):
        status = "stopped"
    elif view.state == State.FAILED:
        status = "errored"
    elif view.state in CREATING:
        status = "starting"
    elif view.state == State.READY and view.expires_at_ms > now:
        status = "running"
        remaining = view.expires_at_ms - now
        endpoints = [asdict(ep) for ep in view.endpoints]
    else:
        status = "stopping"
    return {"kind": "instancerInstanceDetails", "status": status,
            "timeLeftMilliseconds": remaining, "endpoints": endpoints}


def create_app(service, credentials, *, app=None):
    """Serve rCTF alone or attach it to the existing CTFd app for the same event."""
    token = service_token(service.config, credentials, "rctf")
    if app is None:
        app = Flask(__name__, static_folder=None)
    bp = Blueprint("rctf", __name__)

    @bp.after_request
    def private(response):
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @bp.errorhandler(413)
    def oversized(_):
        return _error("Request too large", 413)

    @bp.route("/v1/instances/", methods=[*_FORMS, "GET"])
    def dispatch():
        if request.method not in _FORMS:
            return _error("Unsupported method", 405)
        try:
            body = request.get_json(silent=True)
        except RecursionError:
            return _error("Invalid request", 400)
        if not isinstance(body, dict):
            return _error("Invalid request", 400)
        supplied = body.get("rctfAuthToken")
        if (not isinstance(supplied, str) or not supplied.isascii()
                or not hmac.compare_digest(token, supplied)):
            return _error("Unauthorized", 401)
        if request.args:
            return _error("Invalid request", 400)
        try:
            _validate(body, request.method)
            slot = service.config.resolve("rctf", body["challengeIntegrationId"], body["teamId"])
        except KeyError:
            return _error("Unknown challenge", 404)
        except ValueError:
            return _error("Invalid request", 400)
        try:
            if request.method == "PUT":
                _check_create(body, service.config.plan(slot))
                view = service.start(slot, body["flags"])
            elif request.method == "POST":
                view = service.status(slot)
            elif request.method == "DELETE":
                view = service.stop_current(slot)
            else:
                view = service.renew_current(slot, body["timeoutMilliseconds"])
            return _details(view, service.clock())
        except ValueError:
            return _error("Check instance configuration and team flags", 400)
        except Conflict:
            return _error("Lease cannot be renewed", 409)
        except QuotaError:
            return _error("Instance limit reached", 429)
        except Exception:
            reference = secrets.token_hex(8)
            app.logger.error("rCTF %s failed [%s]", request.method, reference)
            return _error("Service unavailable (" + reference + ")", 503)

    app.config["MAX_CONTENT_LENGTH"] = app.config.get("MAX_CONTENT_LENGTH") or 32768
    app.register_blueprint(bp)
    return app
