"""One shared-cluster workload for both remote Terraform backends."""

import base64
import hmac
import http.client
import json
import re
from contextlib import nullcontext
from pathlib import Path

from ..config import _fields, _require, _text
from .executor import Resources, Uncertain


class KubernetesChallenge:
    hooks = {"setup"}
    digests = {
        "aws": "4f4c8891ae2f16284a96b2928435164c23fe6278cdbd3fe9c2839b7a1b38d134",
        "alibaba": "095260465b8afec58ce4dee3f08b5795d75bf4a334e0712d4a0b9f8189ed8233",
    }
    resources = {"kubernetes_namespace_v1", "kubernetes_network_policy_v1",
                 "kubernetes_resource_quota_v1", "kubernetes_deployment_v1",
                 "kubernetes_service_v1", "kubernetes_ingress_v1"}

    def __init__(self, root, cloud):
        self.root = Path(root).resolve()
        self.cloud = cloud
        self.digest = self.digests[cloud]

    def bundle(self):
        files = {name: (self.root / name).read_bytes()
                 for name in ("main.tf", ".terraform.lock.hcl")}
        files["backend.tf"] = (self.root / (self.cloud + ".tf.template")).read_bytes()
        return files

    def validate(self, inputs, endpoints):
        _fields(inputs, "kubeconfig context cluster_uid domain image ingress_class ingress_namespace")
        for value in inputs.values():
            _text(value)
        _require(endpoints == [{"name": "web", "kind": "https", "output": "public_web"}],
                 "expected one HTTPS endpoint")
        _require(Path(inputs["kubeconfig"]).is_absolute(), "absolute kubeconfig path required")
        _require(re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",
                              inputs["cluster_uid"]), "expected kube-system UID")
        label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
        for field in ("ingress_class", "ingress_namespace"):
            _require(re.fullmatch(label, inputs[field]), "invalid ingress setting")
        domain = inputs["domain"]
        _require("." in domain and len(domain) <= 216 and
                 all(re.fullmatch(label, s) for s in domain.split(".")), "invalid domain")
        _require(re.fullmatch(r"[a-z0-9./_:-]+@sha256:[a-f0-9]{64}", inputs["image"]),
                 "expected a digest-pinned image")

    def dns_suffix(self, profile, inputs):
        return "." + inputs["domain"]

    def package(self, ctx, path):
        return nullcontext()

    def clear_artifacts(self, path):
        pass  # No copies of the secret are staged.

    def _kubectl(self, ctx, command, *args):
        inputs = ctx.snapshot["target"]["inputs"]
        return command.run("kubectl", "--kubeconfig", inputs["kubeconfig"],
                           "--context", inputs["context"], "--request-timeout=15s", *args)

    def verify_cluster(self, ctx, command):
        result = self._kubectl(ctx, command, "get", "namespace", "kube-system",
                               "-o", "jsonpath={.metadata.uid}")
        if result.decode().strip() != ctx.snapshot["target"]["inputs"]["cluster_uid"]:
            raise Uncertain("unexpected Kubernetes cluster")

    def verify_resources(self, ctx, managed):
        namespace = "ctf-" + ctx.generation
        for resource in managed:
            if (resource["type"] not in self.resources or resource["name"] != "team"
                    or resource.get("module") or len(resource["instances"]) != 1):
                raise Uncertain("unexpected Kubernetes resource")
            is_ns = resource["type"] == "kubernetes_namespace_v1"
            attrs = resource["instances"][0]["attributes"]
            meta = attrs["metadata"][0]
            if (attrs["id"] != (namespace if is_ns else namespace + "/team")
                    or meta["name"] != (namespace if is_ns else "team")
                    or (not is_ns and meta["namespace"] != namespace)
                    or meta["labels"].get("instancer-generation") != ctx.generation):
                raise Uncertain("wrong Kubernetes ownership")

    def _namespace(self, ctx, command):
        name = "ctf-" + ctx.generation
        raw = self._kubectl(ctx, command, "get", "namespace", name,
                            "--ignore-not-found", "-o", "json")
        if not raw.strip():
            return None
        meta = json.loads(raw)["metadata"]
        if (meta["name"] != name or not meta.get("uid")
                or meta["labels"].get("instancer-generation") != ctx.generation):
            raise Uncertain("foreign namespace")
        return meta

    def verify_live_ownership(self, ctx, command, managed):
        live = self._namespace(ctx, command)
        if live is None:
            return
        for resource in managed:
            if resource["type"] == "kubernetes_namespace_v1":
                meta = resource["instances"][0]["attributes"]["metadata"][0]
                if live["uid"] == meta["uid"]:
                    return
        raise Uncertain("namespace replaced or outside state")

    def hook(self, phase, ctx, command):
        if phase != "setup" or self._namespace(ctx, command) is None:
            raise Uncertain("missing team namespace")
        namespace = "ctf-" + ctx.generation
        prefix = ("--namespace", namespace)
        raw = self._kubectl(ctx, command, *prefix, "get", "secret", "team-flag",
                            "--ignore-not-found", "-o", "json")
        if raw.strip():
            # A previous attempt might have succeeded before the worker exited.
            flag = base64.b64decode(json.loads(raw)["data"]["flag"], validate=True)
            if not hmac.compare_digest(flag, ctx.secret_ref.read_bytes()):
                raise Uncertain("unexpected workload secret")
            return
        self._kubectl(ctx, command, *prefix, "create", "secret", "generic", "team-flag",
                      "--from-file=flag=" + str(ctx.secret_ref))

    def ready(self, ctx, public):
        host = "ctf-" + ctx.generation + ctx.snapshot["dns_suffix"]
        if public["public_web"] != {"host": host, "port": 443}:
            raise Uncertain("unexpected ingress")
        connection = http.client.HTTPSConnection(host, timeout=4)
        try:
            connection.request("GET", "/health")
            response = connection.getresponse()
            return response.status == 200 and response.read(64) == ctx.generation.encode()
        except (OSError, http.client.HTTPException):
            return False
        finally:
            connection.close()

    def inspect(self, ctx, command):
        return Resources.PRESENT if self._namespace(ctx, command) else Resources.ABSENT
