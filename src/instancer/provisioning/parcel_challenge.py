"""A private per-generation Alibaba OSS object and a short-lived download link."""

import json
import re
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ..config import _fields, _require
from .alibaba import validate_bucket
from .executor import Resources, Uncertain
from .modules import save_credentials


class ParcelChallenge:
    cloud = "alibaba"
    digest = "ec59d3cf6f6dddf93200cf88cb6295daef5305e9fd6b3929f145fcf778ecee30"
    hooks = {"setup"}

    def __init__(self, root):
        self.root = Path(root).resolve()

    def bundle(self):
        return {name: (self.root / name).read_bytes()
                for name in ("main.tf", ".terraform.lock.hcl")}

    def validate(self, inputs, endpoints):
        _fields(inputs, "puzzle_bucket")
        validate_bucket(inputs["puzzle_bucket"])
        _require(not endpoints, "the private link belongs in credentials only")

    def dns_suffix(self, profile, inputs):
        _require(inputs["puzzle_bucket"] != profile["state"]["bucket"],
                 "parcels require a separate bucket")
        return ".oss-" + profile["region"] + ".aliyuncs.com"

    def verify_resources(self, ctx, managed):
        bucket = ctx.snapshot["target"]["inputs"]["puzzle_bucket"]
        for resource in managed:
            if resource["type"] != "alicloud_oss_bucket_object" or resource["name"] != "parcel":
                raise Uncertain("unexpected resource in parcel state")
            for instance in resource["instances"]:
                attrs = instance["attributes"]
                if attrs.get("bucket") != bucket or attrs.get("key") != self._key(ctx):
                    raise Uncertain("wrong bucket or generation in parcel state")

    @staticmethod
    def _key(ctx):
        return f"parcels/{ctx.generation}.txt"

    def clear_artifacts(self, path):
        (path / "parcel.txt").unlink(missing_ok=True)

    @contextmanager
    def package(self, ctx, path):
        # Deterministic ordering keeps retries of one generation identical.
        text = ctx.secret_ref.read_text(encoding="utf-8")
        rows = [f"{i:06d} {json.dumps(char)}\n" for i, char in enumerate(text, 1)]
        artifact = path / "parcel.txt"
        try:
            with artifact.open("x", encoding="utf-8") as stream:
                stream.writelines(rows[1::2] + rows[::2])
            yield
        finally:
            self.clear_artifacts(path)

    def _oss(self, ctx, command, operation, *options):
        plan = ctx.snapshot
        bucket = plan["target"]["inputs"]["puzzle_bucket"]
        profile = plan["profile"]
        return command.run(
            "aliyun", "oss", operation, f"oss://{bucket}/{self._key(ctx)}",
            "--profile", profile["credentials_ref"], "--region", profile["region"],
            "--endpoint", "https://" + plan["dns_suffix"].lstrip("."), *options,
            missing_object=operation == "stat",
        )

    def hook(self, phase, ctx, command):
        if phase != "setup" or self.inspect(ctx, command) is not Resources.PRESENT:
            raise RuntimeError("parcel unavailable")
        limits = ctx.snapshot["lifetime"]
        duration = limits["max_seconds"] + limits["startup_seconds"]
        started = int(time.time())
        response = self._oss(ctx, command, "sign", "--timeout", str(duration))
        urls = re.findall(r"https://[^\s]+", response.decode())
        if len(urls) != 1:
            raise ValueError("expected a single HTTPS link")
        url = urlsplit(urls[0])
        host = ctx.snapshot["target"]["inputs"]["puzzle_bucket"] + ctx.snapshot["dns_suffix"]
        if url.netloc != host or url.path != "/" + self._key(ctx) or url.fragment:
            raise ValueError("unexpected signed object")
        query = {k.lower(): v for k, v in parse_qs(url.query).items()}
        if not (query.get("signature") or query.get("x-oss-signature")):
            raise ValueError("unsigned download")
        expires = started + duration
        if "expires" in query:
            expires = min(expires, int(query["expires"][0]))
        if expires <= time.time():
            raise ValueError("expired download")
        save_credentials(ctx, ["download_url"], {
            "expires_at_ms": expires * 1000, "values": {"download_url": urls[0]},
        })

    def ready(self, ctx, public):
        return ctx.secret_ref.with_suffix(".credentials").is_file()

    def inspect(self, ctx, command):
        result = self._oss(ctx, command, "stat")
        return Resources.ABSENT if result is None else Resources.PRESENT
