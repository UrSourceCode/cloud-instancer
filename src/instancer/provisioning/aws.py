"""Named AWS profiles, reviewed module catalog and locked S3 backend."""

import json
import re

from ..config import _require, _text
from .executor import Uncertain
from .terraform import ModuleCatalog


class AWSDriver(ModuleCatalog):
    kind = "terraform-aws"
    cloud = "aws"

    def validate_profile(self, profile):
        _require(profile["cloud"] == "aws", "AWS profile required")
        _text(profile["account"])
        _require(re.fullmatch("[0-9]{12}", profile["account"]), "invalid account ID")
        _require(re.fullmatch("[a-z]{2}-[a-z]+-[0-9]+", profile["region"]), "invalid region")
        _require(re.fullmatch("[a-zA-Z0-9_][a-zA-Z0-9_.-]*", profile["credentials_ref"]),
                 "expected a named AWS profile")
        _require(re.fullmatch("[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", profile["state"]["bucket"]),
                 "invalid bucket")

    def environment(self, ctx):
        profile = ctx.snapshot["profile"]
        return {"AWS_PROFILE": profile["credentials_ref"], "AWS_REGION": profile["region"],
                "AWS_DEFAULT_REGION": profile["region"], "AWS_EC2_METADATA_DISABLED": "true",
                "AWS_IGNORE_CONFIGURED_ENDPOINT_URLS": "true", "AWS_PAGER": ""}

    def verify_identity(self, ctx, command):
        identity = json.loads(command.run("aws", "sts", "get-caller-identity", "--output", "json"))
        if identity.get("Account") != ctx.snapshot["account"]:
            raise Uncertain("unexpected AWS account")

    def backend(self, ctx):
        profile = ctx.snapshot["profile"]
        state = profile["state"]
        if (state["backend"] != "s3" or state["use_lockfile"] is not True
                or not re.fullmatch(r"events/[a-z0-9-]+/(ctfd|rctf)/[a-z0-9-]+/"
                                    + ctx.generation + r"/terraform\.tfstate", state["key"])):
            raise Uncertain("invalid backend")
        return {"bucket": state["bucket"], "key": state["key"],
                "region": profile["region"], "profile": profile["credentials_ref"],
                "allowed_account_ids": [ctx.snapshot["account"]],
                "encrypt": True, "use_lockfile": True}

    def verify_backend(self, ctx, path):
        metadata = json.loads((path / ".terraform" / "terraform.tfstate").read_bytes())
        backend = metadata["backend"]
        if backend["type"] != "s3" or any(backend["config"].get(k) != v
                                         for k, v in self.backend(ctx).items()):
            raise Uncertain("initialized backend does not match saved profile")

    def inputs(self, ctx):
        return {**ctx.snapshot["target"]["inputs"], "account": ctx.snapshot["account"],
                "region": ctx.snapshot["profile"]["region"], "generation": ctx.generation}
