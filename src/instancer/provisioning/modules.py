"""Operator-reviewed Terraform modules with optional per-generation shell hooks."""

import json
import os
import re
import tempfile
from contextlib import nullcontext
from pathlib import Path

from ..config import _fields, _mapping, _read, _require, _text
from .executor import Resources, Uncertain
from .terraform import ModuleCatalog, bundle_digest


def save_credentials(ctx, names, data):
    _fields(data, "expires_at_ms values")
    _require(type(data["expires_at_ms"]) is int and data["expires_at_ms"] > 0,
             "invalid credential expiry")
    values = data["values"]
    _require(isinstance(values, dict) and values.keys() == set(names),
             "unexpected credential fields")
    for value in values.values():
        _text(value)
    target = ctx.secret_ref.with_suffix(".credentials")
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        try:
            stream.write(json.dumps(data).encode())
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(stream.name, target)
        finally:
            Path(stream.name).unlink(missing_ok=True)


class DirectoryModule:
    """Register trusted files by digest. Never take a directory from a player request."""

    def __init__(self, root, digest):
        self.root = Path(root).resolve()
        self.digest = digest
        files = self.bundle()
        _require(bundle_digest(files) == digest, "module digest mismatch")
        spec = _read(self.root / "module.yaml")
        _fields(spec, "cloud inputs dns_suffix ownership delivery credentials")
        self.cloud = spec["cloud"]
        _require(self.cloud in ("aws", "alibaba", "local"), "unsupported module cloud")
        self.suffix = spec["dns_suffix"]
        _text(self.suffix)
        _require(re.fullmatch(r"\.[a-z0-9-]+(?:\.[a-z0-9-]+)+", self.suffix),
                 "expected a DNS suffix with a leading dot")
        self.inputs = spec["inputs"]
        _require(isinstance(self.inputs, dict), "expected input mapping")
        for key, kind in self.inputs.items():
            _text(key)
            _require(key not in ("account", "region", "generation")
                     and kind in ("string", "boolean", "integer"), "invalid input schema")
        self.ownership = spec["ownership"]
        for resource, attribute in _mapping(self.ownership):
            _text(resource)
            _text(attribute)
        self.hooks = {name[:-3] for name in files if name.endswith(".sh")}
        self.delivery = spec["delivery"]
        _require(self.delivery in ("file", "environment", "reference", "none"),
                 "invalid delivery")
        self.multiple_flags = self.delivery != "none"
        self.credentials = spec["credentials"]
        _require(isinstance(self.credentials, list), "expected credential names")
        for name in self.credentials:
            _text(name)
        if self.delivery != "none" or self.credentials:
            _require("setup" in self.hooks, "delivery needs a setup hook")
        if self.delivery == "reference":
            _require({"publish", "cleanup"} <= self.hooks, "reference needs publish and cleanup")
        else:
            _require("publish" not in self.hooks, "publish requires reference delivery")
        if self.credentials:
            _require("cleanup" in self.hooks, "credentials require cleanup")
        if self.cloud != "local":
            _require("inspect" in self.hooks and ".terraform.lock.hcl" in files,
                     "cloud modules need independent inspection and a provider lock")

    @staticmethod
    def files(root):
        root = Path(root)
        files = {"module.yaml": (root / "module.yaml").read_bytes()}
        for path in (root / "terraform").iterdir():
            if path.name == ".terraform.lock.hcl" or path.name.endswith((".tf", ".tf.json")):
                files[path.name] = path.read_bytes()
        _require(any(k.endswith((".tf", ".tf.json")) for k in files), "missing Terraform root")
        for path in (root / "hooks").glob("*.sh"):
            _require(path.stem in {"setup", "healthcheck", "cleanup", "inspect", "publish"},
                     "unknown hook")
            files[path.name] = path.read_bytes()
        return files

    def bundle(self):
        return self.files(self.root)

    def validate(self, inputs, endpoints):
        _require(isinstance(inputs, dict) and inputs.keys() == self.inputs.keys(),
                 "unexpected module inputs")
        for key, kind in self.inputs.items():
            expected = {"string": str, "boolean": bool, "integer": int}[kind]
            _require(type(inputs[key]) is expected, "wrong input type")

    def dns_suffix(self, profile, inputs):
        return self.suffix

    def verify_resources(self, ctx, managed):
        for resource in managed:
            key = self.ownership.get(resource["type"])
            if not key:
                raise Uncertain("unapproved resource type")
            for instance in resource["instances"]:
                value = instance["attributes"]
                for field in key.split("."):
                    value = value.get(field) if isinstance(value, dict) else None
                if value != ctx.generation:
                    raise Uncertain("resource ownership mismatch")

    def clear_artifacts(self, path):
        # Delivery is scoped to a hook invocation. No bundle staging is needed.
        pass

    def package(self, ctx, path):
        return nullcontext()

    def ready(self, ctx, public):
        return True  # Optional healthcheck runs under the generation lock.

    def hook(self, phase, ctx, command):
        def invoke(name, env):
            return command.run("/bin/sh", "-eu", "./" + name + ".sh", hook_env=env)

        env = {"INSTANCER_GENERATION": ctx.generation}
        if self.delivery == "reference":
            env["INSTANCER_SECRET_REF"] = "instancer/" + ctx.generation
        if phase == "setup":
            many = ctx.snapshot.get("flag_selection") == "all"
            env["INSTANCER_FLAG_FORMAT"] = "json" if many else "text"
            if self.delivery == "file":
                env["INSTANCER_FLAG_FILE"] = str(ctx.secret_ref)
            elif self.delivery == "environment":
                key = "INSTANCER_FLAGS" if many else "INSTANCER_FLAG"
                env[key] = ctx.secret_ref.read_text(encoding="utf-8")
            elif self.delivery == "reference":
                invoke("publish", {**env, "INSTANCER_FLAG_FILE": str(ctx.secret_ref)})
        raw = invoke(phase, env)
        if phase == "setup" and self.credentials:
            save_credentials(ctx, self.credentials, json.loads(raw))
        if phase == "healthcheck":
            _require(raw.strip() in (b"ready", b"pending"), "invalid health response")
            return raw.strip() == b"ready"
        if phase == "inspect":
            return {b"absent": Resources.ABSENT, b"present": Resources.PRESENT}.get(
                raw.strip(), Resources.UNKNOWN)

    def inspect(self, ctx, command):
        if "inspect" in self.hooks:
            return self.hook("inspect", ctx, command)
        return Resources.ABSENT  # Local Terraform state is already empty.


class LocalTerraformDriver(ModuleCatalog):
    """Run a trusted local root using a separate local backend for each generation."""

    kind = "terraform-local"
    cloud = "local"

    def validate_profile(self, profile):
        _require(profile == {"cloud": "local", "state": {"backend": "local"}},
                 "expected a local Terraform profile")

    def environment(self, ctx):
        return {}

    def verify_identity(self, ctx, command):
        pass  # No provider account.

    def backend(self, ctx):
        return {"path": str(ctx.workspace / "instance.tfstate")}

    def verify_backend(self, ctx, path):
        backend = json.loads((path / ".terraform/terraform.tfstate").read_bytes())["backend"]
        if backend["type"] != "local" or backend["config"]["path"] != self.backend(ctx)["path"]:
            raise Uncertain("wrong local backend")

    def inputs(self, ctx):
        return {**ctx.snapshot["target"]["inputs"], "generation": ctx.generation}
