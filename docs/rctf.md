# rCTF integration

Instancer implements the [OtterSec rCTF v2.1.6 Docker provider protocol](https://github.com/otter-sec/rctf/blob/364dc3bc223884e1c9c483bf81c5909333bb2738/apps/api/src/providers/instancer/docker-instancer.ts). Registration uses rCTF’s existing provider. The [adapter](../src/instancer/adapters/rctf.py) selects an operator-approved Terraform module from the event binding. It ignores Docker instructions and never launches the placeholder image.

The player uses the normal rCTF controls. Its API server supplies the authenticated user ID, challenge integration ID and concrete team flags. All four methods use the private path `/v1/instances/` with the trailing slash. See the [request and response contract](platforms.md#rctf).

## Start with the offline event

On Linux with Python 3.11+, install `python3 -m pip install -e '.[rctf]'` in a virtual environment. Generate a dedicated token with `secrets.token_urlsafe(32)`. Supply it through your secret manager as `INSTANCER_RCTF_TOKEN` on the worker and as the provider’s `options.authToken` on rCTF. Keep real tokens outside Git.

From the repository root, run the [shared launcher](../examples/server/app.py) with the token injected.

```sh
export INSTANCER_PLATFORMS=rctf
export INSTANCER_DRIVER=offline
export INSTANCER_EVENT="$PWD/examples/event.yaml"
export INSTANCER_CHALLENGES="$PWD/examples/challenge.yaml"
export INSTANCER_RUNTIME="$PWD/runtime/rctf-demo"
gunicorn -c examples/server/gunicorn.conf.py --pythonpath examples/server 'app:build()'
```

Use one worker process per private runtime. The example binds to loopback port 9080. Terminate HTTPS at a private reverse proxy and allow only the rCTF server to access this path. The token and flags travel in the request body. Disable body logging, caching and automatic retries of mutations. Limit request rates. The adapter accepts up to 32 KiB per request.

To run both adapters with a single event, use `INSTANCER_PLATFORMS=ctfd,rctf`, distinct CTFd and rCTF token values and distinct `auth_ref` names. Both platforms share the event quota. Team identity includes the platform. Restrict the two routes to their respective callers. The default when the variable is omitted is `ctfd`.

## Configure rCTF

1. Merge the [provider settings](../integrations/rctf/provider.yaml) into private rCTF configuration. Replace the origin and token. Set the origin without the API path. When keeping another instancer, retain its default name and set this challenge’s `instancer` explicitly to `cloud-demo`. Multiple providers require an explicit default. Check that `DOCKER_INSTANCER_API_URL` and `DOCKER_INSTANCER_AUTH_TOKEN` are unset on rCTF because they override per-provider values.
2. Use the [challenge fragment](../examples/rctf.yaml) for the challenge data fields `flags` and `instancerConfig`. The admin API uses a flag list. The [Kona example](../examples/starter/kona.yaml) uses a different input format. Change the demonstration flag base for a real event. Remove any legacy single `flag` field when using `flags`.
3. Set the explicit `challengeIntegrationId` to the external binding key in the worker's event YAML. Match the lease in milliseconds and the extension setting. Omitted `extendable` means true. Match each `expose` entry to the corresponding endpoint name and kind in declaration order. Set `shouldDisplay` explicitly. rCTF performs display filtering. A hidden entry is still sent to the platform and must never carry a secret.
4. Start a test team. Expect `starting` followed by `running`, a countdown and an endpoint. Offline addresses end in `.example.invalid`. Verify renewal and stop, then check that the service reports `stopped`. During an approved staging event, also test scoring, expiry, cleanup, cross-team separation and coexistence with any other providers.

| Sample | Worker driver | Integration ID | Web endpoint |
| --- | --- | --- | --- |
| [Offline](../examples/event.yaml) | `offline` | `hello-web` | Synthetic HTTPS |
| [AWS Lambda](../examples/aws/event.yaml) | `aws` | `sum-web` | Lambda function URL |
| [EKS](../examples/kubernetes/aws/event.yaml) | `aws` | `mirror` | Shared ingress |
| [ACK](../examples/kubernetes/alibaba/event.yaml) | `alibaba` | `mirror` | Shared ingress |

Each example uses one `web` HTTPS endpoint and a ten-minute initial lease. For a cloud trial, replace both YAML paths with private copies from the same sample, review the [AWS](aws.md) or [Kubernetes](kubernetes.md) requirements and use a separate runtime. Opening an existing cloud runtime can resume work.

## Dynamic flags and private data

rCTF mints and verifies its team flag. With `flag_mode: supplied` the worker delivers the value from the create request. The default `flag_selection: one` accepts a single flag of any provider. Set `flag_selection: flags/dynamic` to require exactly one dynamic entry, even when a static entry is also present. Use [all entries](challenge-authoring.md#rctf-flags) only with a compatible module. Duplicate starts leave the active generation and its value unchanged. Changing the flag base during a lease can break scoring. Drain the old generation first.

The adapter returns public connection endpoints and remaining time. It has no private credential channel. It rejects creation of endpoint-free challenges such as the [private OSS parcel](alibaba.md). For an Alibaba Cloud web challenge use the ACK mirror sample. Avoid workloads that require additional private details unless a separate authenticated delivery mechanism exists.

**Delayed requests.** rCTF sends no generation on stop or renewal. The worker selects the current generation and records the action in one transaction. A request first delivered after a replacement starts can still target the replacement. Never queue or blindly replay these requests.

## Verify with the upstream provider

```sh
python3 -m unittest discover -s tests -p 'test_rctf.py' -v
```

With Terraform installed, the suite also takes an HTTP request through the local starter’s apply, setup, readiness and destroy phases. For the optional provider check, use a trusted checkout of OtterSec rCTF v2.1.6 with its Zod dependency installed and Node 24. Set `RCTF_SOURCE` to the absolute checkout path and rerun the command. The [test harness](../tests/rctf_provider.mjs) loads the provider, configuration schemas and flag generator directly from that tree. It intercepts fetch, passes synthetic requests to the Flask client and sends the resulting JSON back through the provider’s parser. No live API, Redis, database or cloud account is used.
