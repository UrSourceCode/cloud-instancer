"""Offline checks for operator and maintainer tooling."""

import json
import runpy
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from instancer import LocalConfig, Service

ROOT = Path(__file__).resolve().parents[1]


def script(name):
    return runpy.run_path(str(ROOT / "scripts" / (name + ".py")))


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_private_runtime_status_is_read_only(self):
        report = script("runtime_status")["report"]
        with self.assertRaises(sqlite3.Error):
            report(self.root)
        self.assertFalse((self.root / "instances.sqlite").exists())
        config = LocalConfig.load(ROOT / "examples/event.yaml", ROOT / "examples/challenge.yaml")
        with Service(self.root, config, workers=0) as service:
            slot = config.resolve("rctf", "hello-web", "private-team")
            generation = service.start(slot, "private-flag").generation
            summary = report(self.root)
            self.assertEqual(summary["reserved"], 1)
            self.assertEqual(summary["active"][0]["generation"], generation)
            for value in ("private-team", "private-flag", "snapshot", "endpoints"):
                self.assertNotIn(value, json.dumps(summary))
            service.stop(slot, generation)
            while service.orch.step():
                pass
            self.assertEqual(report(self.root), {"reserved": 0, "held": 0, "active": []})

    def test_docs_and_anchors(self):
        broken = script("check_docs")["broken_links"]
        self.assertEqual(list(broken(ROOT)), [])
        doc = self.root / "README.md"
        doc.write_text("# Title\n[ok](#title) [bad](#gone) [missing](missing.md)")
        self.assertEqual(list(broken(self.root)), [(doc, "#gone"), (doc, "missing.md")])

    def test_release_checks(self):
        check = script("check_release")["check"]
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.root, check=True)
        for tag, version in [("v0.1.0-rc.1", "0.1.0rc1"), ("v0.1.0", "0.1.0")]:
            with self.subTest(tag=tag):
                project = self.root / "pyproject.toml"
                notes = self.root / "CHANGELOG.md"
                project.write_text(f'[project]\nversion = "{version}"\n')
                notes.write_text(f"## Unreleased\n\n## {tag}\n\nTest notes\n")
                (self.root / "LICENSE").write_text("Synthetic test fixture")
                check(self.root, tag)
                self.assertEqual(subprocess.check_output(["git", "tag", "--list"], cwd=self.root), b"")
                with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)):
                    with self.assertRaisesRegex(ValueError, "tag exists"):
                        check(self.root, tag)
                for invalid in ("v1.0", "v01.0.0", "v0.1.0-rc.0", "v2.0.0", "v1.0.0/extra"):
                    with self.assertRaises(ValueError):
                        check(self.root, invalid)
                (self.root / "LICENSE").unlink()
                with self.assertRaisesRegex(ValueError, "LICENSE"):
                    check(self.root, tag)
                for text in ("## Unreleased", f"## {tag}\n", f"## {tag}\nNotes\n## {tag}\nNotes"):
                    notes.write_text(text)
                    with self.assertRaisesRegex(ValueError, "changelog"):
                        check(self.root, tag)

    def test_workflows_and_forms(self):
        github = ROOT / ".github"
        flow = yaml.safe_load((github / "workflows/ci.yml").read_text())
        self.assertEqual(flow["permissions"], {"contents": "read"})
        self.assertIn("pull_request", flow["on"])
        self.assertNotIn("pull_request_target", flow["on"])
        for job in flow["jobs"].values():
            for step in job["steps"]:
                if "uses" in step:
                    self.assertRegex(step["uses"], r"^[^@]+@[0-9a-f]{40}$")
                if step.get("uses", "").startswith("actions/checkout@"):
                    self.assertIs(step["with"]["persist-credentials"], False)
        for name in ("bug", "proposal"):
            form = yaml.safe_load((github / f"ISSUE_TEMPLATE/{name}.yml").read_text())
            self.assertTrue(form["name"] and form["description"])
            ids = [f["id"] for f in form["body"] if f["type"] != "markdown"]
            self.assertTrue(ids)
            self.assertEqual(len(ids), len(set(ids)))
