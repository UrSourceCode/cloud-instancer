# Write a reusable Terraform challenge

Start with [examples/starter](../examples/starter/). Its built-in `terraform_data` resource records a generation and a greeting. The endpoints and access code are synthetic. No server is listening on them. From the repository root with Python 3.11+, PyYAML 6 and Terraform 1.10+ in the 1.x series, run the following offline check.

```sh
PYTHONPATH=src python3 examples/starter/demo.py
```

Expect `READY`, a web URL, a TCP address, the names of two connection fields and finally `Released`. The [demo](../examples/starter/demo.py) runs the service in a temporary directory. It passes a sample rCTF request directly to the core. The [rCTF guide](rctf.md) covers HTTP integration.

## Files and trust

| File | Responsibility |
| --- | --- |
| [challenge.yaml](../examples/starter/challenge.yaml) | Challenge ID, lease limits, non-secret inputs, public endpoints and optional instructions |
| [event.yaml](../examples/starter/event.yaml) | Organizer-controlled platform bindings, flag selection and provisioning profile |
| [module.yaml](../examples/starter/module.yaml) | Allowed inputs, DNS suffix, state ownership checks, delivery mode and credential field names |
| [terraform/](../examples/starter/terraform/) | Flat root containing `.tf` or `.tf.json` files and, for external providers, `.terraform.lock.hcl` |
| [hooks/](../examples/starter/hooks/) | Optional reviewed shell scripts executed in the generation’s workspace |

**Review the entire bundle before registration.** Terraform and hooks execute with the worker’s permissions. A digest detects edits but does not sandbox code. Keep the catalog, workspace and operator configuration out of player control. Do not put secrets in YAML, Terraform variables, output values or hook logs. Keep external module dependencies immutable and reviewed. The digest covers the staged root and hooks only.

Copy the starter and edit it. After review, calculate the bundle digest from the repository root, replacing the sample directory with your copy.

```sh
PYTHONPATH=src python3 - <<'PY'
from instancer.provisioning.modules import DirectoryModule
from instancer.provisioning.terraform import bundle_digest
print(bundle_digest(DirectoryModule.files("examples/starter")))
PY
```

Pin this value in the operator’s catalog as shown in `demo.py`. Register a new revision whenever inputs, Terraform sources, the module manifest or hooks change. Keep earlier revisions registered until their instances are gone. The service checks both the catalog and staged files. The operator’s event and challenge YAML are validated separately and snapshotted per reservation.

## Terraform contract

- The local example uses an explicit `local` backend. Its worker supplies `generation` and the declared inputs. Both cloud drivers also supply `account` and `region`. Custom input types are `string`, `integer` and `boolean`.
- Bind each managed resource to one generation. The `ownership` map identifies a dotted attribute path in the raw state for each Terraform resource type. The value at that path must exactly equal the generation. For example, `terraform_data` stores the sample under `input.value.generation`. An AWS resource that supports tags can use `tags.InstancerGeneration` when the module sets that tag to `var.generation`. Shared resources belong in a separate root.
- Each declared public output must be non-sensitive and contain only `host` and integer `port`. Use an approved DNS suffix with a leading dot. Supported protocols are `http`, `https`, `tcp` and `tcp-ssl`. Access the formatted address through `endpoint.url`. Use `endpoints: []` with nonempty `instructions` for a console-only challenge. Render instructions as plain text.
- For AWS, register `DirectoryModule(path, digest)` in the [AWSDriver catalog](aws.md#python-interface), specify `cloud: aws` and use the AWS profile and locked S3 backend. Include an independent `inspect.sh`, provider lock file and account guard. A workload with resources that cannot carry an ownership attribute may require a Python module with custom verification, like [SumChallenge](../src/instancer/provisioning/sum_challenge.py).
- For Alibaba Cloud, register a directory in the [AlibabaDriver catalog](alibaba.md#python-interface) with `cloud: alibaba`, an OSS backend, the provider lock file and an independent `inspect.sh`. Use the same account guard and ownership checks. The [parcel module](../src/instancer/provisioning/parcel_challenge.py) illustrates custom packaging and a bucket plus key ownership check.
- Module inputs, hook names and files are fixed at registration. The current loader stages a flat root. Local child module directories and arbitrary application assets need custom packaging.

## rCTF flags

The [Kona example](../examples/starter/kona.yaml) requests a dynamic flag. OtterSec rCTF v2.1.6 [looks up an existing value](https://github.com/otter-sec/rctf/blob/364dc3bc223884e1c9c483bf81c5909333bb2738/apps/api/src/providers/flags/dynamic/provider.ts) for the team, challenge and base. Recreating an instance normally delivers the same flag. The instancer does not generate a replacement or score submissions. CTFd bindings continue to use a newly generated single flag per generation.

A trusted caller passes `service.start(slot, flags)` with a concrete list such as `[{"provider":"flags/dynamic","flag":"rctf{synthetic_example}"}]`. Use `flag_mode: supplied` on the rCTF binding. Configure `flag_selection` as follows.

| Selection | New reservation |
| --- | --- |
| `one` (default) | Require one concrete entry. The original single-string call is also supported. |
| `flags/dynamic` or `flags/static` | Require exactly one matching entry. Ignore other valid providers. |
| `all` | Send the full ordered JSON array to a compatible directory module. The Lambda sum example accepts only a single value. |

Empty, malformed or ambiguous input fails before reserving a slot. Repeated starts of an active instance keep the original payload. If the organizer changes the rCTF flag base, drain existing instances before resuming play.

## Hook contract

The runner invokes reviewed scripts with `/bin/sh -eu` under the generation lock. Files appear in the workspace as `./setup.sh` and similar names. Use `INSTANCER_GENERATION` for resource identifiers. The working directory has the initialized Terraform root, so hooks can read required non-secret outputs. Make each operation idempotent. A hook can be retried after interruption and cleanup can run after partial creation. Do not detach background processes.

| Hook | When and what to return |
| --- | --- |
| `publish.sh` | Reference delivery only. Write the payload to the operator’s secret store under `INSTANCER_SECRET_REF`. Exit successfully only after publishing. |
| `setup.sh` | After apply and ownership verification. Install the flag and optionally emit the private credential document below. |
| `healthcheck.sh` | Print `ready` or `pending`. Pending checks repeat until the startup deadline. Without this hook, validated outputs determine readiness. |
| `cleanup.sh` | Before destroy. Revoke issued credentials, delete any published secret and remove application resources. Tolerate missing resources. |
| `inspect.sh` | After Terraform reports no managed resources. Print `absent` or `present`. Unknown output or failed inspection blocks release. Cloud modules must implement this check independently of Terraform state. |

Choose one `delivery` in `module.yaml`. The setup hook receives `INSTANCER_FLAG_FORMAT` set to `text` or `json`.

- `file` gives setup the private `INSTANCER_FLAG_FILE` path. This is the recommended default.
- `environment` sets `INSTANCER_FLAG` for one flag or `INSTANCER_FLAGS` for an array, scoped to setup. Avoid dumping the environment and prevent child processes from inheriting it unnecessarily.
- `reference` gives the publish hook the file path and reference, then passes only the reference `instancer/<generation>` to setup, health, cleanup and inspection. Both publish and cleanup hooks are required. Implement the store-specific calls in those hooks. This is a reference handoff, with no built-in cloud secret-store client.
- `none` skips flag delivery. Use it for infrastructure-only exercises.

## Temporary connection credentials

Declare the exact permitted field names in `credentials`. Use `[]` to disable this feature. Otherwise setup must emit a single JSON object on stdout. The expiry is an absolute Unix timestamp in milliseconds. For example, the starter generates a timestamp five minutes ahead and returns these fields.

```json
{"expires_at_ms":1900000000000,"values":{"username":"demo","access_code":"synthetic"}}
```

Retrieve the result from `service.credentials(slot, generation)` only after authenticating the team. It is excluded from status, Terraform outputs and the SQLite audit log. A private plaintext file holds the values until teardown. Access ends on stop or the earlier of the credential and instance expiries. Renewing an instance does not rotate credentials. The challenge must enforce actual expiry and revoke access in its own system. The service controls retrieval only. The [CTFd player page](ctfd.md) fetches private details on demand. The rCTF provider protocol has no dedicated private credentials field.
