"""Alibaba Cloud account checks and per-generation OSS state with TableStore locks."""

import json
import re

from ..config import _require, _text
from .executor import Uncertain
from .terraform import ModuleCatalog


def validate_bucket(name):
    _text(name)
    _require(re.fullmatch("[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", name), "invalid OSS bucket")


class AlibabaDriver(ModuleCatalog):
    kind = "terraform-alibaba"
    cloud = "alibaba"

    def validate_profile(self, profile):
        _require(profile["cloud"] == self.cloud, "Alibaba Cloud profile required")
        _text(profile["account"])
        _require(re.fullmatch("[0-9]{1,32}", profile["account"]), "invalid account ID")
        region = profile["region"]
        _require(re.fullmatch("[a-z]{2}-[a-z0-9]+(-[a-z0-9]+)*", region), "invalid region")
        _require(re.fullmatch("[a-zA-Z0-9_][a-zA-Z0-9_.-]*", profile["credentials_ref"]),
                 "expected a named Alibaba CLI profile")
        state = profile["state"]
        validate_bucket(state["bucket"])
        _require(re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", state["tablestore_table"]),
                 "invalid lock table")
        _require(re.fullmatch(r"https://[a-z0-9][a-z0-9-]*\." + re.escape(region)
                              + r"\.ots\.aliyuncs\.com", state["tablestore_endpoint"]),
                 "expected a regional HTTPS TableStore endpoint")

    def environment(self, ctx):
        profile = ctx.snapshot["profile"]
        return {"ALIBABA_CLOUD_PROFILE": profile["credentials_ref"],
                "ALICLOUD_PROFILE": profile["credentials_ref"],
                "ALIBABA_CLOUD_REGION": profile["region"],
                "ALICLOUD_REGION": profile["region"]}

    def verify_identity(self, ctx, command):
        profile = ctx.snapshot["profile"]
        identity = json.loads(command.run(
            "aliyun", "sts", "GetCallerIdentity", "--profile", profile["credentials_ref"],
            "--region", profile["region"]))
        if identity.get("AccountId") != ctx.snapshot["account"]:
            raise Uncertain("unexpected Alibaba Cloud account")

    def backend(self, ctx):
        profile = ctx.snapshot["profile"]
        self.validate_profile(profile)
        state = profile["state"]
        if (state["backend"] != "oss" or state["key"] != "terraform.tfstate"
                or not re.fullmatch(r"events/[a-z0-9-]+/(ctfd|rctf)/[a-z0-9-]+/"
                                    + ctx.generation, state["prefix"])):
            raise Uncertain("unexpected OSS state location")
        return {"bucket": state["bucket"], "prefix": state["prefix"], "key": state["key"],
                "encrypt": True, "acl": "private", "region": profile["region"],
                "profile": profile["credentials_ref"],
                "tablestore_endpoint": state["tablestore_endpoint"],
                "tablestore_table": state["tablestore_table"]}

    def verify_backend(self, ctx, path):
        metadata = json.loads((path / ".terraform" / "terraform.tfstate").read_bytes())
        backend = metadata["backend"]
        if backend["type"] != "oss" or any(backend["config"].get(k) != v
                                           for k, v in self.backend(ctx).items()):
            raise Uncertain("initialized OSS backend does not match saved profile")

    def inputs(self, ctx):
        return {**ctx.snapshot["target"]["inputs"], "account": ctx.snapshot["account"],
                "region": ctx.snapshot["profile"]["region"], "generation": ctx.generation}
