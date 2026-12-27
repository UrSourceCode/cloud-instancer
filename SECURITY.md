# Security policy for cloud-instancer

## Report a concern privately

Please keep potential security issues out of public issues, pull requests and discussions. On GitHub, use **Security → Report a vulnerability** when available. Follow [GitHub’s private reporting guide](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability).

If that option is unavailable, ask a maintainer for a private contact without describing the issue publicly. For an active competition, contact the event operator privately first so they can protect participants and control cloud spending.

There is no published release or dedicated reporting address yet. If private reporting is unavailable, wait for a maintainer to confirm a private channel before sharing details.

## What to include

- The affected version or commit and relevant platform, driver and module revisions.
- The observed impact and a minimal description using synthetic data.
- Whether the issue affects active instances, shared infrastructure, scoring or cleanup.
- A way to reach you privately for follow-up.

Remove credentials, flags, participant information, signed links, kubeconfigs, state, plans and database contents. Share only the minimum sanitized information needed to triage the report.

## Operator response

Limit affected traffic, preserve private evidence and coordinate with the event operator. Rotate exposed credentials through the appropriate platform or cloud account. Preserve a working, authorized cleanup identity. Check for active or held generations and resources still incurring charges using the [operator runbook](docs/operations.md). A stopped worker can leave resources running.

## Maintainer response

Acknowledge the report privately, assess affected versions, agree on disclosure timing and prepare a regression test with synthetic inputs. Keep the fix private until coordinated disclosure. Provide affected versions, mitigations, upgrade instructions and any cleanup actions in the advisory. Never publish a reporter’s identity without consent.
