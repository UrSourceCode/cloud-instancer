# Alibaba Cloud

The [parcel challenge](../examples/alibaba/challenge.yaml) gives each generation one private OSS object. The player downloads a text file, sorts its lines by number, decodes the JSON character on each line and joins them to recover the flag. This small example exercises flag delivery and teardown without requiring a Kubernetes cluster.

The Python tests simulate Alibaba Cloud. The [CTFd plugin](ctfd.md) retrieves the private link. The [rCTF adapter](rctf.md) requires a public endpoint and cannot deliver this private link. Use the ACK mirror example for rCTF. Live cloud validation is pending.

## Prepare an event

1. Use a dedicated test account and an approved budget. Check regional availability, TableStore charges, OSS storage and retained versions, requests and download traffic. Use Terraform 1.10 through 1.x and the pinned `aliyun/alicloud` provider. The example targets the `aliyun` CLI 3.5.1 interface with `aliyun oss stat` and `aliyun oss sign`.
2. Review the optional [foundation](../terraform/alibaba/foundation/main.tf) once per event, or provide equivalent infrastructure. Supply `account` as a quoted string, `region`, `state_bucket`, `puzzle_bucket`, `lock_instance` and optionally `lock_table`. Keep the foundation state separate under operator control. Confirm both buckets are private and block public access. The state bucket uses versioning and Terraform deletion protection. Keep the puzzle bucket unversioned so normal deletion removes the parcel.
3. Use the [OSS backend](https://developer.hashicorp.com/terraform/language/backend/oss) with a dedicated TableStore table. Its single string primary key must be `LockID`. The foundation sets `max_version = 1` and `time_to_live = -1`. Use the regional HTTPS endpoint shown in the foundation outputs. The driver requires the bucket, lock instance and workload in the configured region.
4. Configure a named worker profile in `$HOME/.aliyun/config.json`. Verify that the CLI, provider and backend use the intended account. The driver checks the [STS account ID](https://www.alibabacloud.com/help/en/ram/developer-reference/api-sts-2015-04-01-getcalleridentity) before initialization. The Terraform root checks the provider account before creating the object. Keep access keys and tokens out of YAML.
5. Grant the worker the operations needed for identity checks, state listing and access under the event prefix, TableStore lock operations, and object creation, download, inspection and deletion under `parcels/` in the puzzle bucket. Reserve foundation management for a separate administrator.
6. Copy the [event](../examples/alibaba/event.yaml) and [challenge](../examples/alibaba/challenge.yaml) files outside Git. Replace the sample profile, account, region, bucket names, TableStore settings and platform references. The driver requests encryption and a private state ACL. Each state object has the path `events/<event>/<platform>/<internal-challenge>/<generation>/terraform.tfstate`.

## Python interface

Run this configuration check from the repository root with the package installed or `PYTHONPATH=src`. It reads local files only.

```python
from instancer import EventConfig, Service
from instancer.provisioning.alibaba import AlibabaDriver
from instancer.provisioning.parcel_challenge import ParcelChallenge
from instancer.provisioning.terraform import TerraformExecutor

driver = AlibabaDriver({("parcel", "v1"): ParcelChallenge("terraform/alibaba/parcel")})
config = EventConfig.load("examples/alibaba/event.yaml", "examples/alibaba/challenge.yaml", driver=driver)
executor = TerraformExecutor(driver)
slot = config.resolve("rctf", "parcel", "demo-team")
```

**Opening a service can resume live cloud work.** For an approved trial, use the reviewed operator files and keep `Service("runtime/alibaba", config, executor=executor)` open as a context manager through cleanup. Use a dedicated private runtime directory with mode `0700` and one driver per service. The caller must authenticate the team before resolving a slot.

- For rCTF, pass the team’s platform-supplied flag to `service.start(slot, [{"provider": "flags/dynamic", "flag": team_flag}])`. The sample selects that provider explicitly. For CTFd, resolve `config.resolve("ctfd", "42", team_id)` and call `service.start(slot)` to generate a flag.
- Save the returned generation and poll `view = service.status(slot)` until `READY`. Fetch `service.credentials(slot, view.generation)["values"]["download_url"]` only for the owning team. The challenge declares `endpoints: []` so the link stays out of public status.
- Call `service.stop(slot, generation)` or let the 600-second lease expire. Renewals are disabled. Wait for the slot to become empty and check `service.held()`. Keep the worker running until cleanup finishes.

## Private downloads and recovery

The [parcel module](../src/instancer/provisioning/parcel_challenge.py) writes a temporary `parcel.txt` during apply and removes it afterward or on the next locked workspace access following an interruption. Anyone with the file can recover the flag. Protect the runtime, state, puzzle objects and links. Never log the URL.

Setup checks the object and requests a [signed download](https://www.alibabacloud.com/help/en/oss/developer-reference/sign) for `startup_seconds + max_seconds`, or 900 seconds in this example. Stop or expiry blocks new credential retrieval. A copied link can still work until deletion, signing credential expiry or URL expiry. A downloaded copy remains readable.

Before destroy the driver checks the pinned backend and the bucket and key in state. Release requires empty managed state and a separate OSS lookup confirming that `parcels/<generation>.txt` is gone. The lookup accepts only a failed `stat` reporting both HTTP 404 and `NoSuchKey`. A missing bucket, denied access or ambiguous result requires investigation.

If cleanup is held, preserve the runtime and check for ongoing commands, the original account and region, the state version, TableStore lock and exact object. Reconcile discrepancies before calling `service.retry_cleanup(generation)`. Keep shared infrastructure until all generations are accounted for. Review retained versions and ongoing costs separately when retiring an event.

## Verification and other services

Run the Python contract tests offline. Terraform initialization may download the locked provider. The Terraform test uses a mock provider.

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_alibaba.py'
terraform fmt -check -recursive terraform/alibaba
for root in terraform/alibaba/foundation terraform/alibaba/parcel; do
  terraform -chdir="$root" init -backend=false -lockfile=readonly
  terraform -chdir="$root" validate
done
terraform -chdir=terraform/alibaba/parcel test
```

Before an event, test both bindings in an approved sandbox. Confirm the named profile and lock behavior, check that anonymous downloads fail, fetch the correct parcel with the signed link and verify that stop and expiry delete the object. Confirm the installed CLI reports missing keys in the expected format and that a second team’s parcel survives.

To use another Alibaba Cloud service, register a reviewed [directory module](challenge-authoring.md) with `cloud: alibaba`, an OSS backend, a provider lock file, an account guard and an independent inspection hook. Use a custom Python module for more complex ownership checks or packaging. Pin a new digest and revision when changing a bundle and retain old revisions through teardown.
