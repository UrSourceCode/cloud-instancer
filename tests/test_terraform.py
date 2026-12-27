"""Real Terraform CLI smoke test using only the built-in terraform_data provider."""

import contextlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from instancer.provisioning.executor import Context, Resources, Uncertain
from instancer.provisioning.terraform import TerraformExecutor, bundle_digest


class LocalDriver:
    kind = "terraform-test"

    def module(self, target):
        return self

    @property
    def digest(self):
        return bundle_digest(self.bundle())

    def bundle(self):
        return {"main.tf": b"""
terraform {
  backend "local" {}
}
variable "generation" { type = string }
resource "terraform_data" "sample" {
  input = var.generation
}
output "web" {
  value = { host = "test.example.invalid", port = 443 }
}
"""}

    def environment(self, ctx):
        return {}

    def verify_identity(self, ctx, command):
        pass

    def clear_artifacts(self, path):
        pass

    def backend(self, ctx):
        return {"path": str(ctx.workspace / "example.tfstate")}

    def verify_backend(self, ctx, path):
        metadata = json.loads((path / ".terraform/terraform.tfstate").read_text())
        if metadata["backend"]["type"] != "local":
            raise AssertionError("unexpected backend")

    def inputs(self, ctx):
        return {"generation": ctx.generation}

    def verify_resources(self, ctx, managed):
        for resource in managed:
            assert resource["type"] == "terraform_data"

    def package(self, ctx, path):
        return contextlib.nullcontext()

    def ready(self, ctx, public):
        return True

    def inspect(self, ctx, command):
        return Resources.ABSENT


@unittest.skipUnless(shutil.which("terraform"), "requires Terraform CLI")
class TerraformTest(unittest.TestCase):
    def test_real_cli_lifecycle_and_state_loss(self):
        driver = LocalDriver()
        executor = TerraformExecutor(driver, timeout=30)
        with tempfile.TemporaryDirectory() as tmp:
            gen = "a" * 32
            plan = {"executor": driver.kind, "target": {}, "endpoints": [{"output": "web"}],
                    "module_digest": driver.digest}
            ctx = Context(gen, plan, Path(tmp) / "unused", Path(tmp) / gen)
            executor.apply(ctx)
            self.assertEqual(executor.inspect(ctx), Resources.PRESENT)
            self.assertEqual(executor.check(ctx)["web"]["port"], 443)
            executor.destroy(ctx)
            self.assertEqual(executor.inspect(ctx), Resources.ABSENT)
            (ctx.workspace / "example.tfstate").unlink()
            with self.assertRaises(Uncertain):
                executor.destroy(ctx)
