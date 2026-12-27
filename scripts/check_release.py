"""Check a proposed release name and its metadata without changing Git refs."""

import argparse
import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NUMBER = r"(?:0|[1-9][0-9]*)"
TAG = re.compile(rf"v({NUMBER}\.{NUMBER}\.{NUMBER})(?:-rc\.([1-9][0-9]*))?")


def check(root, tag):
    match = TAG.fullmatch(tag)
    if not match:
        raise ValueError("expected vX.Y.Z or vX.Y.Z-rc.N")
    base, candidate = match.groups()
    expected = base + ("rc" + candidate if candidate else "")
    version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    if version != expected:
        raise ValueError(f"pyproject.toml version must be {expected}")
    notes = (root / "CHANGELOG.md").read_text()
    sections = re.split(r"(?m)^## ", notes)[1:]
    entries = [s.partition("\n")[2] for s in sections if s.partition("\n")[0].strip() == tag]
    if len(entries) != 1 or not entries[0].strip():
        raise ValueError(f"expected one nonempty changelog section headed ## {tag}")
    if not (root / "LICENSE").is_file() or not (root / "LICENSE").read_text().strip():
        raise ValueError("add the approved LICENSE before the first release")
    exists = subprocess.run(["git", "show-ref", "--verify", "--quiet", "refs/tags/" + tag], cwd=root)
    if exists.returncode != 1:
        raise ValueError("tag exists or Git could not check local refs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    args = parser.parse_args()
    try:
        check(ROOT, args.tag)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(f"Metadata checks passed for {args.tag}. No tag was created.")
