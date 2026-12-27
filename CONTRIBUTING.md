# Contributing to cloud-instancer

Read the [project context](CONTEXT.md) and [repository layout](README.md#repository-layout). Start with a small change you can demonstrate locally. Useful contributions include a regression test, an integration clarification or a reusable challenge with synthetic data.

## Branches and pull requests

Fork the repository if you need a writable copy. Create a short-lived branch from the latest `main` and target `main` with a focused pull request.

| Change | Example branch |
| --- | --- |
| Feature | `feat/new-workload` |
| Bug fix | `fix/expiry-retry` |
| Documentation | `docs/aws-setup` |
| Tests | `test/duplicate-requests` |

Use the [bug report](.github/ISSUE_TEMPLATE/bug.yml) or [proposal](.github/ISSUE_TEMPLATE/proposal.yml) for public discussions. For changes to platform contracts, state layout or resource ownership, describe compatibility and recovery before implementation. Follow [SECURITY.md](SECURITY.md) for sensitive concerns.

## Local checks

Use a virtual environment on Linux with Python 3.11 or 3.12, Terraform 1.10+ in the 1.x series and Node 24. From the repository root run the checks below. Package installation requires a package index or a prepared cache.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[ctfd,rctf]' ruff==0.11.12
ruff check --select E9,F src tests scripts examples integrations terraform
python scripts/check_docs.py
python -W error -m unittest discover -s tests -v
node tests/ctfd_controls.mjs
terraform fmt -check -recursive terraform
git diff --check
```

The real provider interoperability test runs when `RCTF_SOURCE` points at a trusted OtterSec v2.1.6 checkout with Zod available. See the [rCTF test instructions](docs/rctf.md#verify-with-the-upstream-provider). Missing optional dependencies cause skips. Report them with the results.

Use `bash scripts/check_terraform.sh` to validate all roots and run the mock provider tests in disposable copies. This needs access to the locked providers and a host that allows provider processes. Use an environment without cloud credentials. The script checks both Kubernetes backend templates and uses [backend-disabled initialization](https://developer.hashicorp.com/terraform/cli/commands/validate). For a new root, add it to the checks if it is outside the scanned AWS and Alibaba directories.

## Prepare a change

- Keep secrets, real flags, signed URLs, team information, state and plans out of Git, test output and review messages. Review `git diff --cached` and any new files.
- Add tests for behavior changes. For a challenge, show how to verify readiness, ownership and cleanup after interrupted creation. Update the [author guide](docs/challenge-authoring.md) and pin a new reviewed bundle digest when module content changes. Preserve active revisions.
- Update relevant examples, the deployment guide and the [Unreleased changelog](CHANGELOG.md#unreleased) for user-facing changes. State which platforms and drivers were exercised.
- Use the [pull request template](.github/PULL_REQUEST_TEMPLATE.md). Include migration and rollback steps if live events could be affected.

## Review and merge

[CI](.github/workflows/ci.yml) checks the installed package, both Python versions, upstream rCTF schemas, JavaScript controls, documentation links, linting and Terraform roots. Contributors need no deployment credentials. Keep live cloud trials separate and explicitly scoped by environment, budget and cleanup owner.

Maintainers should review the diff and test evidence, resolve comments and require passing checks before merging. Prefer squash merges for a focused change. Delete the merged topic branch when no longer needed. Follow the [release guide](docs/releases.md) for maintenance branches, candidates and version tags.
