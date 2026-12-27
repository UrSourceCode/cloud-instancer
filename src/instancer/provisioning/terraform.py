"""Shared Terraform lifecycle. Only the operator's driver supplies paths and commands."""

import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .executor import Context, Resources, Uncertain


def bundle_digest(files):
    """Hash exactly the reviewed bytes, including the dependency lock file."""
    hashes = {}
    for name, content in files.items():
        if not re.fullmatch(r"[.a-zA-Z0-9_-]+", name) or name in (".", ".."):
            raise ValueError("invalid bundle filename")
        hashes[name] = hashlib.sha256(content).hexdigest()
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


class Command:
    """Run one child process group with a bounded lifetime and no inherited TF flags."""

    def __init__(self, path, lock, env, timeout):
        self.path = path
        self.lock = lock
        self.env = env
        self.timeout = timeout

    def run(self, *args, missing_function=False, missing_object=False, hook_env=None):
        # Keep the generation lock alive if the worker exits before the CLI.
        with subprocess.Popen(
            args, cwd=self.path, env={**self.env, **(hook_env or {})}, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
            pass_fds=(self.lock.fileno(),),
        ) as process:
            try:
                stdout, stderr = process.communicate(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.communicate()
                raise Uncertain("CLI timeout") from None
        if process.returncode:
            if missing_function and b"(ResourceNotFoundException)" in stderr:
                return None
            if missing_object and args[:3] == ("aliyun", "oss", "stat"):
                diagnostic = stdout + b"\n" + stderr
                if (re.search(rb"\bStatusCode\s*[:=]\s*404\b", diagnostic)
                        and re.search(rb"\bErrorCode\s*[:=]\s*NoSuchKey\b", diagnostic)):
                    return None
            # Never propagate CLI diagnostics, raw Terraform state or arguments.
            raise RuntimeError("CLI returned an error")
        return stdout

    def tf(self, action, *args):
        return self.run("terraform", action, *args, "-no-color")


class ModuleCatalog:
    """Operator-selected modules shared by the local and cloud drivers."""

    def __init__(self, catalog):
        self.catalog = dict(catalog)

    def module(self, target):
        key = target["module"], target["revision"]
        if not all(isinstance(part, str) and part.strip() for part in key) or key not in self.catalog:
            raise ValueError("unapproved module or revision")
        return self.catalog[key]

    def validate_target(self, cloud, target, endpoints):
        if cloud != self.cloud:
            raise ValueError("wrong cloud for driver")
        module = self.module(target)
        if getattr(module, "cloud", cloud) != cloud:
            raise ValueError("module is for a different cloud")
        module.validate(target["inputs"], endpoints)

    def plan(self, profile, target):
        module = self.module(target)
        if bundle_digest(module.bundle()) != module.digest:
            raise ValueError("module changed without a catalog update")
        return {"account": profile.get("account", "offline"), "module_digest": module.digest,
                "multiple_flags": getattr(module, "multiple_flags", False),
                "dns_suffix": module.dns_suffix(profile, target["inputs"])}


class TerraformExecutor:
    """One persistent work directory per generation, independent of team names."""

    def __init__(self, driver, *, timeout=180):
        if timeout <= 0:
            raise ValueError("positive command timeout required")
        self.kind = driver.kind
        self.driver = driver
        self.timeout = timeout

    @contextmanager
    def _workspace(self, ctx: Context):
        if ctx.snapshot["executor"] != self.kind or not re.fullmatch("[0-9a-f]{32}", ctx.generation):
            raise Uncertain("invalid generation context")
        path = ctx.workspace
        base = path.parent
        base.mkdir(exist_ok=True, mode=0o700)
        with (base / (ctx.generation + ".lock")).open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Uncertain("previous command still active") from None
            # Remove a leftover artifact only after excluding a surviving CLI.
            module = self.driver.module(ctx.snapshot["target"])
            if module.digest != ctx.snapshot["module_digest"]:
                raise Uncertain("module revision no longer pinned")
            module.clear_artifacts(path)
            if not path.exists():
                files = module.bundle()
                if bundle_digest(files) != ctx.snapshot["module_digest"]:
                    raise Uncertain("pinned module unavailable")
                with tempfile.TemporaryDirectory(dir=base) as tmp:
                    for name, data in files.items():
                        (Path(tmp) / name).write_bytes(data)
                    Path(tmp).rename(path)
            # Reject extra configuration, overrides, tfvars and changed lock files.
            files = {p.name: p.read_bytes() for p in path.iterdir()
                     if p.name.endswith((".tf", ".tf.json", ".py", ".hcl", ".tfvars",
                                         ".tfvars.json", ".sh", ".yaml"))}
            if bundle_digest(files) != ctx.snapshot["module_digest"]:
                raise Uncertain("working bundle changed")
            if (path / "errored.tfstate").exists():
                raise Uncertain("local state requires recovery")
            env = {"HOME": str(Path.home()), "PATH": os.environ["PATH"],
                   "CHECKPOINT_DISABLE": "1", "TF_IN_AUTOMATION": "1",
                   "TF_INPUT": "0", "TF_WORKSPACE": "default",
                   "TF_CLI_CONFIG_FILE": os.devnull, **self.driver.environment(ctx)}
            command = Command(path, lock, env, self.timeout)
            self.driver.verify_identity(ctx, command)
            if hasattr(module, "verify_cluster"):
                module.verify_cluster(ctx, command)
            backend = self.driver.backend(ctx)
            init = path / ".initialized"
            if not init.exists() or not (path / ".terraform").is_dir():
                config = path / "backend.config"
                config.write_text("".join(f"{k} = {json.dumps(v)}\n" for k, v in backend.items()))
                command.tf("init", "-input=false", "-reconfigure", "-lockfile=readonly",
                           "-backend-config=backend.config")
                init.touch()
            self.driver.verify_backend(ctx, path)
            yield command, module

    def _managed(self, ctx, command, module, *, initial=False):
        raw = command.tf("state", "pull")
        if not raw.strip():
            if initial:
                if hasattr(module, "verify_live_ownership"):
                    module.verify_live_ownership(ctx, command, [])
                return False
            raise Uncertain("missing remote state")
        state = json.loads(raw)
        if not isinstance(state.get("resources"), list) or not state.get("lineage"):
            raise Uncertain("invalid state")
        managed = [r for r in state["resources"] if r["mode"] == "managed" and r["instances"]]
        if initial and managed:
            raise Uncertain("generation key already occupied")
        module.verify_resources(ctx, managed)
        if hasattr(module, "verify_live_ownership"):
            module.verify_live_ownership(ctx, command, managed)
        return bool(managed)

    def _mutate(self, ctx, command, action):
        variables = command.path / "inputs.json"
        variables.write_text(json.dumps(self.driver.inputs(ctx)))
        command.tf(action, "-auto-approve", "-input=false", "-lock-timeout=30s",
                   "-var-file=inputs.json")

    def apply(self, ctx):
        with self._workspace(ctx) as (command, module):
            marker = command.path / ".apply-started"
            self._managed(ctx, command, module, initial=not marker.exists())
            with module.package(ctx, command.path):
                marker.touch()
                self._mutate(ctx, command, "apply")

    def setup(self, ctx):
        self._hook(ctx, "setup")

    def _hook(self, ctx, phase):
        module = self.driver.module(ctx.snapshot["target"])
        if phase in getattr(module, "hooks", ()):
            with self._workspace(ctx) as (command, module):
                if phase == "setup" and not self._managed(ctx, command, module):
                    raise Uncertain("no managed resources for setup")
                module.hook(phase, ctx, command)

    def check(self, ctx):
        with self._workspace(ctx) as (command, module):
            endpoints = ctx.snapshot["endpoints"]
            outputs = json.loads(command.tf("output", "-json")) if endpoints else {}
            public = {}
            for ep in endpoints:
                key = ep["output"]
                if outputs[key]["sensitive"] is not False:
                    raise ValueError("sensitive endpoint")
                public[key] = outputs[key]["value"]
            if not module.ready(ctx, public):
                return None
            if "healthcheck" in getattr(module, "hooks", ()):
                if not module.hook("healthcheck", ctx, command):
                    return None
            return public

    def cleanup(self, ctx):
        self._hook(ctx, "cleanup")

    def destroy(self, ctx):
        with self._workspace(ctx) as (command, module):
            if self._managed(ctx, command, module):
                self._mutate(ctx, command, "destroy")

    def inspect(self, ctx):
        with self._workspace(ctx) as (command, module):
            if self._managed(ctx, command, module):
                return Resources.PRESENT
            result = module.inspect(ctx, command)
            if result is Resources.ABSENT:
                # Keep the pinned sources and recovery metadata, drop large binaries.
                providers = command.path / ".terraform" / "providers"
                if providers.is_dir():
                    (command.path / ".initialized").unlink(missing_ok=True)
                    shutil.rmtree(providers)
            return result
