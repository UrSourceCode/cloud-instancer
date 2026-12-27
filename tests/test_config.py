import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import yaml

from instancer import LocalConfig, Slot

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.event = yaml.safe_load((EXAMPLES / "event.yaml").read_text())
        self.challenge = yaml.safe_load((EXAMPLES / "challenge.yaml").read_text())

    def test_four_offline_bindings(self):
        for platform, external in (("ctfd", "42"), ("rctf", "hello-web")):
            for cloud in ("aws", "alibaba"):
                with self.subTest(platform=platform, cloud=cloud):
                    binding = self.event["platforms"][platform]["bindings"][external]
                    binding["profile"] = cloud + "-demo"
                    config = LocalConfig(self.event, [self.challenge])
                    slot = config.resolve(platform, external, "../../team")
                    plan = config.snapshot(slot, "test")
                    self.assertEqual(plan["target"]["module"], "hello-" + cloud)
                    self.assertNotIn(slot.team, str(plan))
                    self.assertEqual(plan["executor"], "fake")

    def test_duplicate_keys_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "event.yaml"
            path.write_text((EXAMPLES / "event.yaml").read_text() + "\nversion: 1\n")
            with self.assertRaisesRegex(ValueError, "duplicate YAML key"):
                LocalConfig.load(path, EXAMPLES / "challenge.yaml")

    def test_invalid_challenges(self):
        for section, field, value in (
            ("lifetime", "ttl_seconds", True),
            ("lifetime", "max_seconds", 1),
            ("lifetime", "startup_seconds", 0),
            ("lifetime", "extendable", "yes"),
            ("targets", "alibaba", None),
            ("targets", "aws", {"module": "/tmp", "revision": "main", "inputs": {}}),
        ):
            with self.subTest(section=section, field=field):
                challenge = deepcopy(self.challenge)
                if value is None:
                    del challenge[section][field]
                else:
                    challenge[section][field] = value
                with self.assertRaises(ValueError):
                    LocalConfig(self.event, [challenge])

    def test_bindings_and_profiles_fail_closed(self):
        for path, value in (
            ("profiles aws-demo state use_lockfile", False),
            ("profiles alibaba-demo state backend", "s3"),
            ("platforms ctfd bindings 42 profile", "other"),
            ("platforms ctfd bindings 42 flag_mode", "supplied"),
            ("platforms rctf auth_ref", "demo-ctfd-service"),
            ("event", "../a"),
            ("max_active", -1),
            ("unknown", "unexpected"),
        ):
            with self.subTest(path=path):
                event = deepcopy(self.event)
                container = event
                *fields, key = path.split()
                for field in fields:
                    container = container[field]
                container[key] = value
                with self.assertRaises(ValueError):
                    LocalConfig(event, [self.challenge])

    def test_config_isolated_from_callers(self):
        config = LocalConfig.load(EXAMPLES / "event.yaml", EXAMPLES / "challenge.yaml")
        slot = config.resolve("ctfd", "42", "blue")
        first = config.snapshot(slot, "one")
        first["target"]["inputs"].clear()
        self.assertTrue(config.snapshot(slot, "two")["target"]["inputs"])
        with self.assertRaises(KeyError):
            config.resolve("ctfd", "unknown", "blue")
        with self.assertRaises(ValueError):
            Slot("demo", "ctfd", "hello", "")
