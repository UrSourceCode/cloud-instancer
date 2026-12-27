"""Package and verify the sample AWS Lambda challenge."""

import http.client
import re
import zipfile
from contextlib import contextmanager
from pathlib import Path

from ..config import _fields, _require, _text
from .executor import Resources, Uncertain


class SumChallenge:
    cloud = "aws"
    digest = "70d8549fa665af15a77c24f9ec68616cf18730d76fcfb01047a13f7afe269952"

    def __init__(self, root):
        self.root = Path(root).resolve()

    def bundle(self):
        return {name: (self.root / name).read_bytes()
                for name in ("main.tf", "puzzle.py", ".terraform.lock.hcl")}

    def validate(self, inputs, endpoints):
        _require(endpoints == [{"name": "web", "kind": "https", "output": "public_web"}],
                 "expected the sum challenge endpoint")
        _fields(inputs, "role_arn greeting log_group")
        _text(inputs["greeting"])
        _text(inputs["role_arn"])
        _text(inputs["log_group"])

    def dns_suffix(self, profile, inputs):
        account = profile["account"]
        _require(re.fullmatch(f"arn:aws:iam::{account}:role/[a-zA-Z0-9+=,.@_/-]+",
                              inputs["role_arn"]), "role must belong to worker account")
        return ".lambda-url." + profile["region"] + ".on.aws"

    def verify_resources(self, ctx, managed):
        expected = "instancer-" + ctx.generation
        for resource in managed:
            if resource["type"] not in ("aws_lambda_function", "aws_lambda_function_url"):
                raise Uncertain("unexpected resource in team state")
            for instance in resource["instances"]:
                if instance["attributes"].get("function_name") != expected:
                    raise Uncertain("wrong generation in team state")

    def clear_artifacts(self, path):
        (path / "puzzle.zip").unlink(missing_ok=True)

    @contextmanager
    def package(self, ctx, path):
        # The only copy sent to AWS travels as part of the function artifact.
        artifact = path / "puzzle.zip"
        try:
            with zipfile.ZipFile(artifact, "w") as archive:
                for name, source in (("puzzle.py", path / "puzzle.py"), ("flag.txt", ctx.secret_ref)):
                    entry = zipfile.ZipInfo(name)
                    entry.external_attr = 0o100644 << 16
                    archive.writestr(entry, source.read_bytes())
            yield
        finally:
            artifact.unlink(missing_ok=True)

    def ready(self, ctx, outputs):
        endpoint = outputs["public_web"]
        suffix = ctx.snapshot["dns_suffix"]
        if endpoint["port"] != 443 or not re.fullmatch(
                "[a-z0-9]+" + re.escape(suffix), endpoint["host"]):
            raise ValueError("unexpected Lambda URL")
        connection = http.client.HTTPSConnection(endpoint["host"], timeout=4)
        try:
            connection.request("GET", "/health")
            response = connection.getresponse()
            return response.status == 200 and response.read(16) == b"ready"
        except (OSError, http.client.HTTPException):
            return False
        finally:
            connection.close()

    def inspect(self, ctx, command):
        # A missing function also rules out a surviving URL for this function.
        response = command.run("aws", "lambda", "get-function-configuration",
                               "--function-name", "instancer-" + ctx.generation,
                               "--query", "FunctionName", "--output", "json",
                               missing_function=True)
        return Resources.ABSENT if response is None else Resources.PRESENT
