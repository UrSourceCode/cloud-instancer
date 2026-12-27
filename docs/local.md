# Local service

Use this version to exercise the lifecycle and recovery logic with synthetic data. It has an in-process Python API. It does not listen on a port, authenticate players, launch a challenge or run Terraform.

## Install and run

Use Linux and Python 3.11 or later. If PyYAML 6 is already available, the [quickstart](../README.md#try-it-locally) works directly from source. Otherwise install the package in an isolated environment from the repository root. Installation may need access to a package index.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m instancer
.venv/bin/python -m unittest discover -s tests -v
```

The demo reads [event.yaml](../examples/event.yaml) and [challenge.yaml](../examples/challenge.yaml). Its CTFd and rCTF labels select local example bindings. Both use the same file-backed fake executor. The [rCTF fragment](../examples/rctf.yaml) is exercised by the [provider interoperability test](rctf.md#verify-with-the-upstream-provider).

## Keep state between runs

Run the following from the repository root with the package installed or `PYTHONPATH=src`. Use a dedicated runtime directory. The service creates it with mode 0700 if absent and takes an exclusive Linux file lock. Use only synthetic flags and configuration.

```python
from instancer import LocalConfig, Service, State

config = LocalConfig.load("examples/event.yaml", "examples/challenge.yaml")
slot = config.resolve("ctfd", "42", "sample-team")

with Service("runtime/demo", config, workers=0) as service:
    reservation = service.start(slot)
    while service.orch.step():
        pass
    view = service.status(slot)
    assert view.state == State.READY
    print(view)

with Service("runtime/demo", config, workers=0) as service:
    assert service.status(slot).generation == reservation.generation
    service.stop(slot, reservation.generation)
    while service.orch.step():
        pass
    assert service.status(slot).state is None
```

The default two background workers claim jobs asynchronously. Setting `workers=0` lets tests advance one due phase at a time. A false result from `step()` means no work is due right now. A pending readiness check or retry can become due later. The example assumes successful immediate checks. Closing the service drains in-flight calls and preserves queued work. Expiry processing resumes when the service runs again.

## Inspect a failed run

- `instances.sqlite` holds ownership, snapshots, deadlines, claims and the audit log. An instance’s generation is the reference for its secret and resource files.
- `resources/` contains empty marker files standing in for infrastructure and application setup. The fake executor uses no external process. Its module digest identifies a simulated catalog entry and cannot verify a Terraform bundle.
- `secrets/local-instancer/` holds plaintext test flags in mode 0600 files until teardown. Keep the runtime directory private. No production secret backend is included.
- `service.held()` reports generations that need review. Check the failed action and the corresponding markers. Once the cause is resolved, call `service.retry_cleanup(generation)` from the trusted operator process. This queues inspection before cleanup. An uncertain result keeps the reservation held.

A restarted service inspects interrupted operations before retrying. The Linux lock excludes another service using the same directory. Terraform workers also keep a per-generation lock across child processes. See the [operator runbook](operations.md) for recovery checks.

## What the tests cover

The [lifecycle suite](../tests/test_lifecycle.py) carries over duplicate starts, expiry, bounded retries, leftover checks and failure cleanup from the reference instancers. It also tests concurrent reservations, isolation, stop during apply, lease renewal, redaction, operator recovery and a subprocess that exits after applying but before recording success. The [configuration suite](../tests/test_config.py) checks the four platform and cloud selections plus invalid bindings and profiles.
