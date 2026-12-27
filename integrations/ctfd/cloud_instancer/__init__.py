"""CTFd team-mode controls and remote flag checking. Install this directory as a plugin."""

import hmac
import http.client
import json
import os
import re
from urllib.parse import urlsplit

from flask import Blueprint, abort, jsonify, render_template, request, session

from CTFd.models import Challenges, Flags, Solves
from CTFd.plugins.flags import FLAG_CLASSES, BaseFlag
from CTFd.utils import config
from CTFd.utils.config.visibility import challenges_visible
from CTFd.utils.dates import ctf_paused, ctftime
from CTFd.utils.decorators import authed_only, require_verified_emails
from CTFd.utils.user import get_current_team, get_current_user


def _settings():
    url = urlsplit(os.environ["INSTANCER_URL"])
    token = os.environ["INSTANCER_CTFD_TOKEN"]
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.path not in ("", "/") or url.query or url.fragment
            or not re.fullmatch("[A-Za-z0-9_-]{32,256}", token)):
        raise ValueError("configure an HTTPS Instancer origin and dedicated token")
    return url.hostname, url.port or 443, token


def _call(action, team, challenge_id, **fields):
    host, port, token = _settings()
    body = {"team_id": str(team.id), "challenge_id": str(challenge_id), **fields}
    connection = http.client.HTTPSConnection(host, port, timeout=5)
    try:
        connection.request("POST", "/v1/ctfd/" + action, json.dumps(body),
                           {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status in (400, 404, 409, 429):
            return response.status, {}
        if response.status in (200, 202):
            data = json.loads(response.read(131073))
            if isinstance(data, dict):
                return response.status, data
    except (ValueError, OSError, http.client.HTTPException):
        pass
    finally:
        connection.close()
    return 503, {}


def _access(challenge_id):
    user, team = get_current_user(), get_current_team()
    if (not config.is_teams_mode() or not user or not team or user.banned or team.banned
            or user.team_id != team.id or not challenges_visible() or not ctftime() or ctf_paused()):
        abort(403)
    challenge = Challenges.query.filter_by(id=challenge_id, state="visible").first_or_404()
    if not Flags.query.filter_by(challenge_id=challenge.id, type=CloudFlag.name).first():
        abort(404)
    for required in (challenge.requirements or {}).get("prerequisites", []):
        if not Solves.query.filter_by(account_id=team.id, challenge_id=required).first():
            abort(403)
    return team, challenge


class CloudFlag(BaseFlag):
    name = "cloud_instancer"
    templates = {
        "create": "/plugins/cloud_instancer/assets/create.html",
        "update": "/plugins/cloud_instancer/assets/edit.html",
    }

    @staticmethod
    def compare(saved, provided):
        team, challenge = _access(saved.challenge_id)
        if len(provided.encode()) > 4096:
            return False
        status, data = _call("verify", team, challenge.id, submission=provided)
        if status != 200 or type(data.get("correct")) is not bool:
            # Abort before the standard challenge records a wrong attempt.
            abort(503, description="Flag verification unavailable. Please try again.")
        return data["correct"]


def load(app):
    _settings()
    bp = Blueprint("cloud_instancer", __name__, template_folder="templates",
                   static_folder="assets", static_url_path="/plugins/cloud_instancer/assets")
    FLAG_CLASSES[CloudFlag.name] = CloudFlag

    @bp.after_request
    def private(response):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @bp.route("/instancer/<int:challenge_id>", methods=["GET", "POST"])
    @authed_only
    @require_verified_emails
    def controls(challenge_id):
        team, challenge = _access(challenge_id)
        if request.method in ("GET", "HEAD"):
            return render_template("cloud_instancer.html", challenge=challenge, nonce=session["nonce"])
        if not session.get("nonce") or not hmac.compare_digest(
                session["nonce"].encode(), request.headers.get("CSRF-Token", "").encode()):
            abort(403)
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or request.args:
            abort(400)
        action = body.get("action")
        if action not in ("start", "stop", "renew", "status", "credentials"):
            abort(400)
        extra = {}
        if action in ("stop", "renew", "credentials"):
            generation = body.get("generation")
            if not isinstance(generation, str) or not re.fullmatch("[a-f0-9]{32}", generation):
                abort(400)
            extra["generation"] = generation
        if set(body) != {"action", *extra}:
            abort(400)
        status, data = _call(action, team, challenge.id, **extra)
        if status not in (200, 202):
            return jsonify(error="instance request failed"), status
        return jsonify(data), status

    app.register_blueprint(bp)
