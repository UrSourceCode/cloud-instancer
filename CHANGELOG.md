# Changelog

Changes are grouped by release. This project is in development and has no published version yet.

## Unreleased

### Added

- A shared lifecycle service with team reservations, quotas, lease renewal, background workers, recovery and cleanup holds.
- A Terraform runner with reviewed module revisions, configuration snapshots, remote state locking, setup hooks and independent cleanup checks.
- AWS and Alibaba Cloud examples for Lambda, OSS and shared Kubernetes on EKS and ACK.
- A CTFd team plugin with instance controls and flag verification, plus an rCTF v2.1.6 adapter for platform-supplied flags.
- A local Terraform starter, integration guides, an operator runbook and pull request checks.
- An opt-in [IAM and EC2 check](docs/aws.md#optional-live-iam-and-ec2-check) with automatic teardown and an independent AWS inventory check.

### Known limitations

- The [live IAM and EC2 check](PROGRESS.md#live-aws-check) passed. The CTF platforms and cloud challenges still need end-to-end staging.
- Each runtime uses one service process and one driver. Keep the complete private runtime for recovery.
- The rCTF provider lacks generation IDs for stop and renew and has no private credential channel. The OSS parcel example requires CTFd.
