"""Exercise the local worker pool and SQLite lifecycle without network access."""

import argparse
import json
import time
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from . import LocalConfig, Service, State


def wait(service, slot, expected):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        view = service.status(slot)
        if view.state == expected:
            return view
        if service.held():
            raise RuntimeError("cleanup needs attention")
        time.sleep(0.02)
    raise TimeoutError(f"expected {expected}, got {view.state}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--examples", type=Path, default=Path("examples"))
    args = parser.parse_args()
    config = LocalConfig.load(args.examples / "event.yaml", args.examples / "challenge.yaml")
    with TemporaryDirectory() as directory, Service(directory, config) as service:
        for platform, external, flag in (("ctfd", "42", None), ("rctf", "hello-web", "demo")):
            slot = config.resolve(platform, external, "demo-team")
            start = service.start(slot, flag)
            ready = wait(service, slot, State.READY)
            print(platform, json.dumps(asdict(ready)))
            service.stop(slot, start.generation)
            wait(service, slot, None)
            print(platform, "released")


if __name__ == "__main__":
    main()
