# AWS Terraform provisioner

**Pre-release.** The default demo never contacts AWS. The AWS driver is an opt-in Python integration. Its contract tests use simulated CLI and HTTPS responses. A live create, renewal, expiry and teardown are still required before event use. The platform names in the YAML select test bindings. They do not install a plugin.

## What the example creates

The [sum challenge](../terraform/aws/sum/main.tf) gives each generation a Lambda function and a public HTTPS function URL. Its [Python handler](../terraform/aws/sum/puzzle.py) asks a small arithmetic question. A correct answer returns the generation’s flag. This exercise is for testing provisioning and scoring with synthetic flags.

**Anyone with the URL can invoke the function.** Team ownership protects lifecycle operations. It does not authenticate requests to the puzzle. The URL can remain reachable during cleanup or a service outage. The event quota limits instance count, not HTTP requests. Review [Lambda URL access](https://docs.aws.amazon.com/lambda/latest/dg/urls-auth.html), [Lambda pricing](https://aws.amazon.com/lambda/pricing/) and [S3 pricing](https://aws.amazon.com/s3/pricing/) before a live trial. Budget for invocations, execution time, storage of state versions, requests and CloudWatch logs. Use a dedicated sandbox account, a budget alert and an operator who can remove resources independently.

| Lifetime | Owner | Resources |
| --- | --- | --- |
| Event | Operator | S3 state bucket, execution role and shared log group |
| Generation | Instancer | One Lambda function named `instancer-<generation>` and its URL |
| Recovery | Operator | SQLite database, private workspace, state objects and retained versions |

## Offline checks

From the repository root with Python 3.11+, PyYAML 6 and Terraform 1.10 or newer in the 1.x series, run the following. No AWS identity is needed.

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
terraform fmt -recursive -check terraform/aws
```

The [real CLI test](../tests/test_terraform.py) uses Terraform's built-in `terraform_data` resource and a temporary local backend. [AWS tests](../tests/test_aws.py) replace both CLI calls and HTTPS probes. Run these additional checks on a host that allows provider plugin sockets. They require access to the locked provider via a mirror or the Terraform registry. Use a fresh checkout with no existing backend metadata.

```sh
terraform -chdir=terraform/aws/foundation init -backend=false -lockfile=readonly
terraform -chdir=terraform/aws/foundation validate
terraform -chdir=terraform/aws/sum init -backend=false -lockfile=readonly
terraform -chdir=terraform/aws/sum validate
terraform -chdir=terraform/aws/sum test
```

The [Terraform test](../terraform/aws/sum/tests/puzzle.tftest.hcl) declares a mock AWS provider. It checks naming and endpoint output. It cannot establish that the worker has AWS permissions.

## Optional live IAM and EC2 check

Use the [standalone Terraform root](../terraform/aws/smoke/main.tf) to check a sandbox account before configuring an event. This check incurs AWS charges. It exercises instance creation, profile attachment, health and removal. The Lambda challenge, scoring, team leases and remote state still need a separate staging trial.

Use a named AWS CLI v2 profile, Terraform and a region with an available default subnet and support for `t3.nano`. The operator needs STS identity lookup, access to the [Amazon Linux 2023 public AMI parameter](https://docs.aws.amazon.com/linux/al2023/ug/ec2.html), EC2 lifecycle and inspection permissions, and permission to create, tag, pass, inspect and remove the test role and instance profile. Confirm the intended sandbox account before running the [script](../scripts/aws_smoke.py).

```sh
aws sts get-caller-identity --profile default --region ap-southeast-1
python3 scripts/aws_smoke.py --live --profile default --region ap-southeast-1
```

Each run uses a fresh `ci-smoke-<id>` name and a local state directory under `runtime/`. It requests one Amazon Linux instance with standard CPU credits, no public IPv4 address, a security group with no inbound or outbound rules, IMDSv2, an encrypted root volume and an [EC2 role](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/iam-roles-for-amazon-ec2.html) with no permission policies. Allow up to seven minutes for both EC2 health checks. The script checks the instance settings and attached role, then attempts destroy even after a failed apply or health check.

Terraform downloads the pinned provider during initialization. This can take several minutes before any infrastructure is created. The script prints the stage and private log path, reports every 15 seconds while Terraform runs and shows EC2 health as it waits. A progress message means the command is still running. It cannot measure download speed. To follow Terraform output, use `tail -f` on the printed log path in a second terminal. Keep this log private and avoid starting a second run.

If initialization reports `no space left on device`, check free space on the project and temporary filesystems with `df -h . /tmp`. The download archive and unpacked provider may coexist. You can reuse a trusted, unpacked provider mirror to avoid downloading another copy. Supply the directory containing `registry.terraform.io/`. Terraform checks the existing lock file. Keep the mirror available through teardown.

```sh
python3 scripts/aws_smoke.py --live --profile default --region ap-southeast-1 \
  --plugin-dir "$HOME/path/to/provider-mirror"
```

An initialization failure occurs before this script runs apply. If a run has started applying, let it finish cleanup before retrying. The script saves successful health and cleanup messages separately in `checks.log` in the private run directory when writable. A cleanup message alone does not establish that health checks passed.

**Cleanup is confirmed only when the script prints `Destroy completed and AWS cleanup verified.`** The script checks for nonterminated instances, disks, interfaces, security groups and both IAM objects. User data requests shutdown after 15 minutes with [termination on shutdown](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/Using_ChangingInstanceInitiatedShutdownBehavior.html). This depends on guest startup and cannot remove IAM objects or the security group.

If interrupted, preserve the private state, variable file and log in the printed run directory. Check that the original process has stopped and that the profile still points to the same account. Replace the example run name with the exact one printed at launch. Review the destroy plan before confirming.

```sh
WORK=runtime/ci-smoke-0123456789abcdef
AWS_PROFILE=default terraform -chdir="$WORK" destroy
```

Check AWS for the `CloudInstancerSmoke` tag using that run name, the named role and profile, and any attached disk and network interface IDs recorded in state. A second run uses a different name and cannot clean up the first. Keep state and logs private. CI runs only [mock plans](../terraform/aws/smoke/tests/instance.tftest.hcl) and [offline control flow tests](../tests/test_aws_smoke.py).

## Operator setup for a later live trial

1. Use Linux, the AWS CLI v2 and Terraform on the worker’s trusted PATH. Configure a dedicated named AWS profile backed by short-lived credentials. The worker passes `credentials_ref` as `AWS_PROFILE` and sets the target region. It drops inherited access keys, Terraform CLI arguments and custom endpoint environment variables. The worker needs access to the provider registry during initialization. Do not store credentials in YAML.
2. Use existing event infrastructure or review the optional [foundation root](../terraform/aws/foundation/main.tf) separately. Its inputs are `account`, `region`, `bucket` and an optional unique `name`. It provisions a versioned S3 bucket with public access blocked, a shared log group and a [Lambda execution role](https://docs.aws.amazon.com/lambda/latest/dg/lambda-intro-execution-role.html) scoped to writing that group’s streams. It does not create the worker identity. Protect the foundation’s own state separately. The bucket has `prevent_destroy` enabled.
3. Copy the [event](../examples/aws/event.yaml) and [challenge](../examples/aws/challenge.yaml) examples outside Git. Set the quoted account ID, region, worker profile name, bucket, execution role ARN and log group. Use the same account and region for the bucket and functions. The example targets standard commercial regions with Lambda URL support. Replace the demo platform references before integration testing.
4. Restrict worker access to its event prefix, named challenge functions and the specific role it needs to pass to Lambda. Allow the Lambda lifecycle, URL, tagging and URL permission operations required by the pinned provider. The function role needs no access to Terraform state. Keep the worker and foundation administrator separate.
5. Review [S3 backend permissions](https://developer.hashicorp.com/terraform/language/backend/s3). The worker needs bucket listing and state object reads and writes. The adjacent `.tflock` also needs object deletion. Keep [public access blocked](https://docs.aws.amazon.com/AmazonS3/latest/userguide/security-best-practices.html) and retain versions for recovery. The backend sets `encrypt = true` and `use_lockfile = true`. Each state key follows `events/<event>/<platform>/<challenge>/<generation>/terraform.tfstate`. No player-supplied team name appears in a path.

## Python interface

This configuration check only reads files. It makes no network calls.

```python
from instancer import EventConfig, Service
from instancer.provisioning.aws import AWSDriver
from instancer.provisioning.sum_challenge import SumChallenge
from instancer.provisioning.terraform import TerraformExecutor

driver = AWSDriver({("sum", "v1.0.0"): SumChallenge("terraform/aws/sum")})
config = EventConfig.load("examples/aws/event.yaml", "examples/aws/challenge.yaml", driver=driver)
executor = TerraformExecutor(driver)
slot = config.resolve("ctfd", "42", "synthetic-team")
```

**Live operations begin when workers open an AWS runtime with pending jobs or when a new job is started.** For a separately authorized trial, substitute the reviewed operator files above. The in-process entry point is `Service("runtime/aws", config, executor=executor)`. Keep it running in a context manager for the full lease and cleanup period. Use a dedicated runtime directory. The caller is responsible for authenticating team identity.

- `service.start(slot)` reserves a generation for CTFd. For rCTF pass the supplied team flag as the second argument. A repeated start returns the existing reservation.
- Poll `service.status(slot)` until `READY`. The driver requires a successful `/health` response from a matching Lambda URL before exposing the endpoint. Store the generation returned by start for subsequent operations.
- Use `service.renew(slot, generation)` or `service.stop(slot, generation)`. After stop, wait for an empty slot and verify the function is absent. Check `service.held()` if the slot remains occupied. Closing the Python process pauses reconciliation and leaves running resources in AWS.

## Add another challenge

For a flat Terraform root with generation tags and shell hooks, register a [directory module](challenge-authoring.md) under the desired module and revision. This path reuses the existing AWS driver. The Python option below is for challenges with custom packaging or resource checks.

Register a reviewed Python object under a new `(module, revision)` pair in the catalog passed to [AWSDriver](../src/instancer/provisioning/aws.py). The sample [SumChallenge](../src/instancer/provisioning/sum_challenge.py) shows the required methods. Registration is an operator action. YAML can select only a registered pair.

1. Return a flat bundle of Terraform files, a provider lock file and any required Python sources from `bundle()`. Calculate `bundle_digest(bundle)` with the [Terraform runner](../src/instancer/provisioning/terraform.py) and pin the result as `digest` after review. Declare an S3 backend and guard the AWS provider with the expected account.
2. Validate non-secret inputs and the ordered endpoint contract in `validate`. Return the approved hostname suffix from `dns_suffix`. The worker supplies `account`, `region` and `generation` in addition to the declared inputs.
3. Implement `package` as a context manager around apply and `clear_artifacts` for interrupted packaging. Check the public service in `ready` before returning player endpoints. The current runner expects Terraform to manage the entire application lifecycle.
4. In `verify_resources`, reject state containing resources outside the generation. Use `inspect` to independently confirm removal when Terraform has no managed resources left. Return `Resources.UNKNOWN` if you cannot confirm the outcome. Test both interrupted creation and teardown before enabling a new challenge.

## State, flag delivery and recovery

The worker pins the reviewed root, provider lock file and handler under `workspaces/<generation>` inside the private runtime. A digest mismatch blocks execution. When updating the sample, review all three files, pin a new revision and update the catalog digest in [SumChallenge](../src/instancer/provisioning/sum_challenge.py). Retain the original workspace and driver for active instances.

The driver packages a private flag file with the handler during apply. Terraform receives a filename. The raw flag is absent from Terraform variables and public outputs. Anyone who can download the deployed function package or read the private runtime can recover it. The temporary ZIP is removed after apply or on the next locked access after an interruption. Restrict runtime and package access accordingly.

Before mutation, the executor checks the account, backend metadata and generation ownership of tracked resources. The team root contains no shared infrastructure. After destroy, empty Terraform state and an independent Lambda lookup must agree before release. A missing state file, a surviving process, a local `errored.tfstate` or a mismatched bundle requires investigation.

For a held generation, preserve its workspace and audit trail. Confirm no previous Terraform process or provider operation is active. Check the original account, S3 object version, backend lock and Lambda function. If access fails, check [S3 authorization and encryption](https://docs.aws.amazon.com/AmazonS3/latest/userguide/troubleshoot-403-errors.html). Reconcile any missing or incorrect state under operator supervision before calling `service.retry_cleanup(generation)`. This queues inspection and teardown. It never bypasses locking. Keep the shared bucket and role in place until all generations are verified absent.
