# Branches and releases

Use short-lived branches from `main` and review changes through pull requests. The [contributor guide](../CONTRIBUTING.md) covers branch names and local checks. Keep `main` ready for a candidate after validation. Create a maintenance branch such as `release/0.1` only if a supported series needs a backport. Fix the issue on `main` first and open a separate backport PR.

## Repository settings

Run [CI](../.github/workflows/ci.yml) once before selecting required checks. Protect `main` against force pushes and deletion. Require reviewed pull requests and the checks named `Repository checks`, `Python 3.11 and platform tests`, `Python 3.12 and platform tests` and `Terraform validation`. Restrict creation of `v*` tags to release maintainers and prevent moving or deleting published tags. Enable a private reporting path as described in [SECURITY.md](../SECURITY.md).

The workflow uses read-only repository permissions and commit-pinned actions. It runs on pull requests to `main`, pushes to `main` and manual dispatch. Follow [GitHub’s workflow security guidance](https://docs.github.com/en/actions/reference/security/secure-use). Keep deployment secrets and live validation outside contributor workflows. The workflow does not publish packages, create tags or write releases.

## Version policy

Use Semantic Versioning for the operator configuration, adapter contracts, module interface and lifecycle behavior. Document every incompatible change, including during initial development. Use patch versions for compatible fixes and minor versions for compatible features. Once stable, increment the major version for breaking changes.

| Stage | Proposed Git tag | Python project version |
| --- | --- | --- |
| Development | No tag | `0.1.0.dev0` |
| Candidate | `v0.1.0-rc.1` | `0.1.0rc1` |
| Stable | `v0.1.0` | `0.1.0` |

These are examples only. The repository name is `cloud-instancer`, the Python distribution is `ctf-instancer` and the import name is `instancer`. No package registry upload is configured.

## Prepare a candidate

1. Review staging evidence for CTFd and rCTF on AWS and Alibaba Cloud. Record platform and provider versions, costs, cleanup results and unsupported paths. Confirm the approved license is present and the private reporting route works.
2. Open a release PR updating `pyproject.toml` and [CHANGELOG.md](../CHANGELOG.md). Keep an empty Unreleased section above a single release heading such as `## v0.1.0-rc.1`. Include changes, migrations, compatibility, rollback limits and outstanding risks. Repeat for the stable version after candidate testing.
3. Merge after review and successful CI. Record the exact full commit ID. Fetch tags from the canonical remote. Run `python3 scripts/check_release.py v0.1.0-rc.1` on that commit with the intended tag. Alternatively select **CI → Run workflow** on `main` and supply `release_tag`. Compare the workflow commit with the reviewed commit.
4. The read-only check verifies version mapping, one nonempty changelog section, a nonempty license file and local tag availability. It cannot determine license suitability or staging readiness. Confirm no matching remote tag or release exists immediately before publishing.

## Publish after explicit approval

Confirm the owner, repository, commit, version and release notes. Use an annotated tag on that exact reviewed commit. The following commands illustrate the process for a release maintainer. Set `RELEASE_TAG` and `RELEASE_COMMIT` in the shell only after review.

```sh
set -eu
git fetch origin --tags
test "$(git rev-parse HEAD)" = "$RELEASE_COMMIT"
git merge-base --is-ancestor "$RELEASE_COMMIT" origin/main
test -z "$(git status --porcelain)"
python3 scripts/check_release.py "$RELEASE_TAG"
git tag --annotate "$RELEASE_TAG" "$RELEASE_COMMIT" --message "cloud-instancer $RELEASE_TAG"
git push origin "refs/tags/$RELEASE_TAG"
```

Create a [GitHub Release](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository) from the existing tag. Start with a draft. Mark candidates as prereleases. Check that the source archive contains the integrations, examples, Terraform roots and provider locks. A wheel alone contains just the Python package. Include the reviewed commit, tested combinations, installation instructions, migrations and recovery notes. Publish only the approved draft.

## Roll back

Block new starts and renewals and retain the current worker for cleanup. Follow the [operator runbook](operations.md) before switching versions. Confirm the older build understands the database, active snapshots, driver revisions and backend settings. If compatibility is uncertain, drain the active generations first or prepare a forward fix. Never restore an old database or remote state over newer activity without reconciling actual resources. Keep published tags intact. Record the affected version and issue a corrected release under a new version.
