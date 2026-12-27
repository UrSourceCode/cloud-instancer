"""Check relative Markdown links and simple heading anchors in project guides."""

import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit


def anchors(text):
    for title in re.findall(r"^#{1,6} +(.+)$", text, re.M):
        yield re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")


def broken_links(root):
    for document in sorted([*root.glob("*.md"), *root.glob("docs/**/*.md"), *root.glob(".github/**/*.md")]):
        content = document.read_text(encoding="utf-8")
        for link in re.findall(r"\]\(([^)]+)\)", content):
            parts = urlsplit(link)
            if parts.scheme or parts.netloc:
                continue
            path = (document.parent / unquote(parts.path)).resolve() if parts.path else document
            if not path.is_relative_to(root) or not path.exists():
                yield document, link
            elif parts.fragment and path.suffix == ".md":
                if unquote(parts.fragment) not in anchors(path.read_text(encoding="utf-8")):
                    yield document, link


if __name__ == "__main__":
    project = Path(__file__).resolve().parents[1]
    errors = list(broken_links(project))
    for doc, target in errors:
        print(f"{doc.relative_to(project)} has a broken link to {target}", file=sys.stderr)
    if errors:
        sys.exit(1)
    print("Local documentation links passed.")
