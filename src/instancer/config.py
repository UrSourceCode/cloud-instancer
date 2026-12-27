"""Resolve operator-owned configuration into per-generation plans."""

import hashlib
import json
import re
from pathlib import Path

import yaml

from .core.states import Slot


class _Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = super().construct_mapping(node, deep)
        if len(mapping) != len(node.value):
            raise ValueError("duplicate YAML key")
        return mapping


def _read(path):
    return yaml.load(Path(path).read_text(encoding="utf-8"), Loader=_Loader)


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _fields(obj, keys):
    _require(isinstance(obj, dict) and obj.keys() == set(keys.split()),
             f"expected exactly these fields: {keys}")


def _text(value):
    _require(isinstance(value, str) and value.strip(), "expected nonempty string")


def _name(value):
    _text(value)
    _require(re.fullmatch("[a-z][a-z0-9-]{0,62}", value), "invalid identifier")


def _positive(value):
    _require(type(value) is int and 0 < value <= 2**31 - 1, "invalid integer limit")


def _mapping(obj):
    _require(isinstance(obj, dict) and obj, "expected nonempty mapping")
    return obj.items()


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _challenge(c, driver):
    _fields(c, "version id lifetime endpoints targets" + (" instructions" if "instructions" in c else ""))
    if "instructions" in c:
        _text(c["instructions"])
    _positive(c["version"])
    _require(c["version"] == 1, "unsupported challenge version")
    _name(c["id"])
    limits = c["lifetime"]
    _fields(limits, "ttl_seconds max_seconds startup_seconds extendable")
    for key in ("ttl_seconds", "max_seconds", "startup_seconds"):
        _positive(limits[key])
    _require(type(limits["extendable"]) is bool and
             limits["ttl_seconds"] <= limits["max_seconds"], "invalid lifetime")
    endpoints = c["endpoints"]
    _require(isinstance(endpoints, list) and (endpoints or c.get("instructions")),
             "endpoints or connection instructions required")
    for ep in endpoints:
        _fields(ep, "name kind output")
        _name(ep["name"])
        _text(ep["output"])
        _require(ep["kind"] in ("http", "https", "tcp", "tcp-ssl"), "invalid protocol")
    for key in ("name", "output"):
        _require(len({ep[key] for ep in endpoints}) == len(endpoints), "duplicate endpoint")
    for cloud, target in _mapping(c["targets"]):
        _fields(target, "module revision inputs")
        if driver:
            driver.validate_target(cloud, target, endpoints)
            continue
        # Only the two synthetic modules exist in this offline catalog.
        _require(cloud in ("aws", "alibaba") and target["module"] == "hello-" + cloud
                 and target["revision"] == "v1.0.0", "unknown test module or revision")
        _fields(target["inputs"], "greeting")
        _text(target["inputs"]["greeting"])


def _profile(profile, driver):
    if driver and driver.kind == "terraform-local":
        driver.validate_profile(profile)
        return
    _fields(profile, "cloud region credentials_ref state" + (" account" if driver else ""))
    _text(profile["region"])
    _text(profile["credentials_ref"])
    state = profile["state"]
    if profile["cloud"] == "aws":
        _fields(state, "backend bucket use_lockfile")
        _require(state["backend"] == "s3" and state["use_lockfile"] is True,
                 "expected S3 with locking")
    elif profile["cloud"] == "alibaba":
        _fields(state, "backend bucket tablestore_endpoint tablestore_table")
        _require(state["backend"] == "oss", "expected OSS")
        _text(state["tablestore_endpoint"])
        _text(state["tablestore_table"])
    else:
        raise ValueError("unknown cloud")
    _text(state["bucket"])
    if driver:
        driver.validate_profile(profile)


class EventConfig:
    """Validate all bindings before starting any worker."""

    def __init__(self, event, challenges, *, driver=None):
        self.driver = driver
        self.executor_kind = driver.kind if driver else "fake"
        _fields(event, "version event max_active profiles platforms")
        _positive(event["version"])
        _require(event["version"] == 1, "unsupported event version")
        _name(event["event"])
        _positive(event["max_active"])
        self.event = event["event"]
        self.max_active = event["max_active"]
        self._external = {}
        self._plans = {}
        catalog = {}
        for c in challenges:
            _challenge(c, driver)
            _require(c["id"] not in catalog, "duplicate challenge")
            catalog[c["id"]] = c
        for name, profile in _mapping(event["profiles"]):
            _name(name)
            _profile(profile, driver)
        refs = set()
        self.auth_refs = {}
        for platform, entry in _mapping(event["platforms"]):
            _fields(entry, "auth_ref bindings")
            _text(entry["auth_ref"])
            _require(entry["auth_ref"] not in refs, "reused service credential")
            refs.add(entry["auth_ref"])
            self.auth_refs[platform] = entry["auth_ref"]
            modes = {"ctfd": "generated", "rctf": "supplied"}
            _require(platform in modes, "unsupported platform")
            for external, b in _mapping(entry["bindings"]):
                _text(external)
                _fields(b, "challenge profile flag_mode" +
                        (" flag_selection" if "flag_selection" in b else ""))
                _require(b["flag_mode"] == modes[platform], "invalid flag mode")
                selection = b.get("flag_selection", "one")
                _require(selection in ("one", "flags/static", "flags/dynamic", "all")
                         and (platform == "rctf" or selection == "one"), "invalid flag selection")
                _name(b["challenge"])
                _name(b["profile"])
                c = catalog.get(b["challenge"])
                profile = event["profiles"].get(b["profile"])
                _require(c and profile and profile["cloud"] in c["targets"],
                         "missing challenge, profile or target")
                key = platform, c["id"]
                _require(key not in self._plans, "duplicate challenge binding")
                self._external[platform, external] = c["id"]
                target = c["targets"][profile["cloud"]]
                details = driver.plan(profile, target) if driver else {
                    "account": "offline-" + b["profile"],
                    "module_digest": _digest([target["module"], target["revision"]]),
                    "dns_suffix": ".example.invalid",
                }
                if selection == "all":
                    _require(details.get("multiple_flags"), "module requires one flag")
                self._plans[key] = json.dumps({
                    **details, "executor": self.executor_kind, "target": target,
                    "profile": profile, "profile_revision": _digest(profile),
                    "lifetime": c["lifetime"], "endpoints": c["endpoints"],
                    "instructions": c.get("instructions"),
                    "flag_mode": b["flag_mode"], "flag_selection": selection,
                })

    @classmethod
    def load(cls, event_file, *challenge_files, **options):
        return cls(_read(event_file), [_read(f) for f in challenge_files], **options)

    def resolve(self, platform, external, team):
        return Slot(self.event, platform, self._external[platform, external], team)

    def plan(self, slot: Slot):
        """Read a copy of the configured plan without allocating a generation."""
        _require(slot.event == self.event, "wrong event")
        return json.loads(self._plans[slot.platform, slot.challenge])

    def snapshot(self, slot: Slot, generation: str):
        plan = self.plan(slot)
        prefix = f"events/{slot.event}/{slot.platform}/{slot.challenge}/{generation}"
        backend = plan["profile"]["state"]
        if backend["backend"] == "s3":
            backend["key"] = prefix + "/terraform.tfstate"
        elif backend["backend"] == "oss":
            backend.update(prefix=prefix, key="terraform.tfstate")
        return plan


class LocalConfig(EventConfig):
    """Always use the offline catalog."""

    def __init__(self, event, challenges):
        super().__init__(event, challenges)
