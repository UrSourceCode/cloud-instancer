# Platform contracts

The CTFd API and plugin have local integration tests with simulated CTFd dependencies. The [rCTF adapter](rctf.md) has passed a local round trip through the v2.1.6 provider. Live platform validation is pending.

## Shared service

Both adapters authenticate a server request over HTTPS, resolve the event and platform from the service credential, and look up the external challenge ID in the [event bindings](../examples/event.yaml). Only the platform server asserts a team identity. Reject unknown bindings, empty team IDs and invalid credentials before looking up an instance. Never log request bodies or authentication headers.

The internal operations take a slot consisting of event, platform, internal challenge ID and team ID. This is an in-process interface.

| Operation | Result |
| --- | --- |
| `start(slot, flag_source)` | Reserve work or return the existing generation. A repeat never changes its flag or lifetime. |
| `status(slot)` | Return the current view or an empty view. |
| `stop(slot, generation)` | Record stop intent for that generation only. Repeating a stop is harmless. |
| `renew(slot, generation)` | Apply the [lease limits](lifecycle.md#time-limits) to a ready, unexpired generation. |
| `credentials(slot, generation)` | Retrieve approved temporary connection fields separately from status, after checking team ownership and expiry. |
| `verify(slot, submission)` | CTFd only. Compare against the current ready generation’s flag and return a boolean. |

The internal view contains `generation`, `state`, `expires_at_ms` and `endpoints`. Empty slots have null generation, state and expiry. Only a ready, unexpired generation with no stop pending may expose endpoints. Each endpoint contains a protocol `kind`, `host` and integer `port`. Operational failures return a safe error code and a reference for operators.

## CTFd

The two reference plugins register custom flag checks and delegate verification to the instancer. The [CTFd plugin](ctfd.md) also handles player controls so the browser needs only its CTFd session. This version supports team mode. Resolve the team from the current session and the challenge from the authorized CTFd challenge record. Check event access and challenge visibility before forwarding requests. Protect player mutations with CTFd’s CSRF controls.

The plugin sends JSON to the following private routes with a service bearer credential. Every request includes string `team_id` and `challenge_id`. The service binds the credential to one event and the CTFd adapter.

| Method and path | Additional fields | Success |
| --- | --- | --- |
| `POST /v1/ctfd/start` | None | 202 for a new reservation, 200 for an existing view |
| `POST /v1/ctfd/status` | None | 200 with the current or empty view |
| `POST /v1/ctfd/stop` | `generation` | 202 while stopping, 200 if already absent |
| `POST /v1/ctfd/renew` | `generation` | 200 with the updated view |
| `POST /v1/ctfd/credentials` | `generation` | 200 with private values and expiry, or an empty object if none are configured |
| `POST /v1/ctfd/verify` | `submission` | 200 with `{"correct":true}` or `{"correct":false}` |

Ready responses include `can_renew` and `has_credentials` for player controls. The browser sends no team ID. The plugin derives it from the session.

Use 400 for invalid input, 401 for failed service authentication, 404 for unknown bindings or inaccessible generations, 409 for a stale generation in the same slot or invalid transition, 429 for quota exhaustion and 503 for temporary service failure. Do not disclose another team’s state.

In `generated` mode, create one random flag per generation and deliver it through the target’s setup function. Verify using a constant-time comparison. Expired or stopped instances cannot score under this rule. The plugin distinguishes service unavailability from an incorrect answer and leaves scoring to CTFd.

## rCTF

### Observed provider protocol

The target is OtterSec rCTF **v2.1.6**, commit `364dc3b`. FireSale’s Kona configuration describes a challenge using a named Docker instancer. The separate [provider client](https://github.com/otter-sec/rctf/blob/364dc3bc223884e1c9c483bf81c5909333bb2738/apps/api/src/providers/instancer/docker-instancer.ts) establishes the HTTP contract. These are server-to-server calls to `/v1/instances/`, including the trailing slash. They differ from the player-facing rCTF API.

Each JSON body has `kind`, `rctfAuthToken`, `teamId`, `challengeIntegrationId` and `config`. The [lifecycle service](https://github.com/otter-sec/rctf/blob/364dc3bc223884e1c9c483bf81c5909333bb2738/apps/api/src/services/instance-lifecycle.ts) uses the authenticated user’s ID as the team ID.

| Method | Request `kind` | Additional data used | Operation |
| --- | --- | --- | --- |
| PUT | `instancerCreateInstanceForm` | `timeoutMilliseconds`, `flags`, `expose` and optional `extendable` | Start |
| POST | `instancerGetInstanceForm` | None | Status |
| DELETE | `instancerDeleteInstanceForm` | None | Stop |
| PATCH | `instancerRenewInstanceForm` | `timeoutMilliseconds` | Renew |

The [response schema](https://github.com/otter-sec/rctf/blob/364dc3bc223884e1c9c483bf81c5909333bb2738/apps/api/src/providers/instancer/base.ts) accepts instance details or an error. Return JSON even on failures. The following are alternative responses.

```json
{
  "kind": "instancerInstanceDetails",
  "status": "running",
  "timeLeftMilliseconds": 420000,
  "endpoints": [{"kind": "https", "host": "team-7.example.invalid", "port": 443}]
}
```

```json
{"kind": "instancerError", "message": "Instance limit reached"}
```

### Compatibility adapter

Configure a dedicated [Docker provider](https://rctf.osec.io/integrations/instancer/docker/) named `cloud-demo` with `name: instancers/docker`. Point its `options.apiUrl` at the Instancer service base URL and supply `options.authToken` privately. Check the global `DOCKER_INSTANCER_API_URL` and `DOCKER_INSTANCER_AUTH_TOKEN` overrides, which can affect other named Docker providers. Use the [challenge fragment](../examples/rctf.yaml) with an explicit integration ID. The adapter uses the existing provider interface.

- Match method and request kind, authenticate the body token and resolve the binding. Ignore Docker service instructions. Never pull a supplied image or interpret `config` as Terraform settings. The placeholder service exists for rCTF’s Docker schema.
- Require the configured timeout to equal `ttl_seconds × 1000` on start and renewal. Match extension policy on start and enforce it again locally on renewal. A disabled or expired lease cannot be renewed.
- In `supplied` mode pass concrete entries from the [rCTF service](https://github.com/otter-sec/rctf/blob/364dc3bc223884e1c9c483bf81c5909333bb2738/apps/api/src/services/instancer.ts) to the core. The default requires exactly one. The [flag selection contract](challenge-authoring.md#rctf-flags) also supports selecting a provider or delivering the full list. rCTF retains responsibility for scoring.
- Require at least one public endpoint. Match the ordered `expose` entries to endpoint names via `containerName` and protocol via `kind`. Preserve that order in responses. rCTF filters entries by `shouldDisplay`, so set it explicitly. Use the actual host and port from the validated module output.
- Use the first matching row below. Use null for both endpoint list and remaining time unless running. When running, subtract current UTC milliseconds from expiry and never return a negative duration.

| Service state | rCTF status |
| --- | --- |
| Empty or `DESTROYED` | `stopped` |
| `FAILED` awaiting recovery | `errored` |
| Stop pending, expired, `STOPPING` or `DESTROYING` | `stopping` |
| `REQUESTED`, `APPLYING`, `PROVISIONING`, `CHECKING` | `starting` |
| `READY` with a valid lease | `running` |

**Known limitation.** The provider sends no generation ID on stop or renew. Resolve the active generation and record the mutation in one transaction. For an empty slot return `stopped` on delete and an error on renewal. Worker retries stay on the selected generation. A delayed HTTP request that first arrives after a replacement starts can still affect the replacement. Disable transparent retries of mutations. Strict generation matching across the network would require a provider change.

### Verification

The [local tests](../tests/test_rctf.py) cover all four methods, missing flags, disabled extensions, mismatched timeouts, a hidden endpoint, quota errors and delayed requests. The [provider harness](../tests/rctf_provider.mjs) validates the example with upstream schemas and checks responses with the provider parser. The full admin flow and coexistence with a running Docker provider still need staging validation.
