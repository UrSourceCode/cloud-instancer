# Challenge and event configuration

The [offline service](local.md) accepts the two sample module names and uses synthetic profiles. The [AWS](aws.md) and [Alibaba Cloud](alibaba.md) examples use separate Terraform bundles. Each running service currently uses one executor type.

## One challenge, two deployments

The author writes [challenge.yaml](../examples/challenge.yaml) once. The organizer chooses the deployment in [event.yaml](../examples/event.yaml). In this example both platforms offer the same ten-minute web challenge.

| Platform request | Event binding | Cloud profile | Module |
| --- | --- | --- | --- |
| CTFd challenge `42` | `hello` | `aws-demo` | `hello-aws` |
| rCTF integration `hello-web` | `hello` | `alibaba-demo` | `hello-alibaba` |

To offer the rCTF challenge on AWS, change its binding’s `profile` to `aws-demo`. The corresponding [rCTF challenge fragment](../examples/rctf.yaml) stays the same. New instances pick up the change. Existing instances keep the original profile and module through teardown.

```mermaid
flowchart LR
    C[CTFd plugin] --> A[CTFd adapter]
    R[rCTF provider] --> B[rCTF adapter]
    A --> L[Lifecycle service]
    B --> L
    L <--> S[(SQLite)]
    L --> W[Worker]
    W --> T[Terraform executor]
    T --> AWS[AWS target]
    T --> ALI[Alibaba Cloud target]
```

## Challenge file

| Field | Version 1 contract |
| --- | --- |
| `version`, `id` | Integer `1` and an event-unique challenge name |
| `lifetime` | Positive integer seconds for startup, initial lease and maximum lease. Require `ttl_seconds <= max_seconds` and an explicit boolean `extendable`. See [timing rules](lifecycle.md#time-limits). |
| `endpoints` | Ordered list of unique names, each with a protocol and a unique Terraform output name. Allow `http`, `https`, `tcp` and `tcp-ssl`. |
| `instructions` | Optional plain text for the team once ready. Required if the endpoint list is empty. Keep temporary credentials separate. |
| `targets` | Each names a reviewed module, revision and non-secret inputs. The offline fake accepts AWS and Alibaba examples. The Terraform drivers currently accept their own target only, one of `local`, `aws` or `alibaba`. |

The operator catalog resolves a module and revision to an immutable bundle digest, input types, provider lock file and any setup, readiness or cleanup functions. Retain the bundle for recovery. Reject an unknown revision or a changed digest. Configuration cannot contain executable commands, arbitrary module URLs or working directory paths.

For the example, both modules must declare `public_web` as a non-sensitive object like `{"host":"team-7.example.invalid","port":443}`. Check the host against the target’s approved addresses or DNS suffixes and the port against 1–65535. Use the protocol and order from the declaration. A missing, malformed or sensitive endpoint fails readiness. Never pass through undeclared outputs.

## Event file

| Field | Version 1 contract |
| --- | --- |
| `version`, `event` | Integer `1` and a stable event name |
| `max_active` | Positive integer cap on all reserved instances in the event, including startup and pending cleanup |
| `profiles` | Named combinations of cloud, region, worker identity reference and remote state settings. Use S3 for AWS or OSS for Alibaba Cloud. See [state isolation](lifecycle.md#terraform-state). |
| `platforms` | One entry per enabled platform. A unique service credential reference authenticates each event and platform pair. |
| `bindings` | Map an external challenge ID string to a challenge, profile and flag mode. Use the CTFd challenge ID or rCTF integration ID. See [rCTF flags](challenge-authoring.md#rctf-flags) for the optional `flag_selection` setting. |

Validate both files before accepting traffic. Reject duplicate YAML keys, unknown fields, unresolved references, incompatible targets and mismatched flag modes. Restrict internal identifiers to lowercase letters, digits and hyphens, 1–63 characters, beginning with a letter. Treat external IDs as opaque, nonempty strings. Never interpolate them into filesystem paths. Allow one binding per internal challenge on each platform to avoid accidental aliasing.

For example, removing `targets.alibaba` while `hello-web` still uses `alibaba-demo` is a configuration error. It must never silently fall back to AWS.

## Secret handling

Resolve `auth_ref` and `credentials_ref` through operator-managed secret or identity configuration. The sample names are placeholders. A platform service credential grants no cloud access. Only a worker can assume its selected profile’s identity.

The [platform adapter](platforms.md) requests a generated flag for CTFd or accepts a platform-supplied rCTF flag. Place the value in protected, generation-specific secret storage before dispatch. Pass only its reference to a reviewed packaging or setup function. Keep raw flags out of SQLite, Terraform variables, plans, outputs, logs and player status. Remove the secret during cleanup. The prototype uses private plaintext files. The AWS sample also puts the flag inside the Lambda deployment package.
