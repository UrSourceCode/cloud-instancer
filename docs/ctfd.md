# CTFd team integration

The [plugin](../integrations/ctfd/cloud_instancer/) adds a player page and a custom flag type to a standard CTFd challenge. The [private API](../src/instancer/adapters/ctfd.py) runs with Instancer. Terraform, cloud profiles and the runtime stay on the worker. A browser talks only to CTFd for instance controls.

The target is CTFd 3.7.7 in team mode. The tests use Flask clients, simulated CTFd models and a real local Instancer service. Compatibility with a running CTFd installation still needs verification. See the [CTFd plugin guide](https://docs.ctfd.io/docs/plugins/overview/), [attempt handling](https://github.com/CTFd/CTFd/blob/3.7.7/CTFd/api/v1/challenges.py) and [standard challenge flag checks](https://github.com/CTFd/CTFd/blob/3.7.7/CTFd/plugins/challenges/__init__.py).

## Check the integration locally

Use a Python 3.11+ environment on Linux. Run these commands from the repository root. The tests need no server, token or cloud profile. Node 20+ runs the browser logic against a simulated DOM.

```sh
python3 -m pip install -e '.[ctfd]'
python3 -m unittest discover -s tests -p 'test_ctfd.py' -v
node tests/ctfd_controls.mjs
```

## Configure the private service

1. Use a new high-entropy token for each event and platform. Generate it with `secrets.token_urlsafe(32)` and deliver it through your secret manager as `INSTANCER_CTFD_TOKEN` to the worker and CTFd servers. Use 32 to 256 URL-safe letters, digits, underscores or hyphens. Keep it out of challenge content, YAML, browser responses and logs.
2. Choose the [event file](../examples/event.yaml) and [challenge file](../examples/challenge.yaml). Use private copies for deployments. Under `platforms.ctfd.bindings` set the quoted numeric CTFd challenge ID, internal challenge, profile and `flag_mode: generated`. The sample uses `"42"`. The [app factory](../examples/server/app.py) maps the event's `ctfd.auth_ref` to the injected token. The service handles one event and driver per runtime.
3. Start the offline service with the token already injected. Use a new private runtime owned by the worker, mode `0700`. The sample endpoint is synthetic. For automation, run the command from the repository root with a dedicated system user.

```sh
export INSTANCER_PLATFORMS=ctfd
export INSTANCER_DRIVER=offline
export INSTANCER_EVENT="$PWD/examples/event.yaml"
export INSTANCER_CHALLENGES="$PWD/examples/challenge.yaml"
export INSTANCER_RUNTIME="$PWD/runtime/ctfd-demo"
gunicorn -c examples/server/gunicorn.conf.py --pythonpath examples/server 'app:build()'
```

4. Terminate HTTPS at a private reverse proxy forwarding to `127.0.0.1:9080`. Allow only the CTFd servers to reach `/v1/ctfd/`. Set request size and rate limits. Disable response caching, request and response body logging, header logging and automatic mutation retries. Use a trusted certificate. The shipped [Gunicorn configuration](../examples/server/gunicorn.conf.py) uses one process, threads and an exit hook to drain the service. Avoid preloading, overlapping reloads and concurrent processes on one runtime.
5. For an authorized cloud trial set `INSTANCER_DRIVER` to `aws` or `alibaba` and supply matching files and a dedicated runtime. Separate multiple challenge paths with `:` on Linux. The catalog includes the [AWS sum](aws.md), [Alibaba parcel](alibaba.md) and [shared Kubernetes mirror](kubernetes.md) modules for their respective drivers. A restart can resume pending operations. Preserve previous profiles and module revisions until every active generation is retired.

## Install in CTFd

1. Copy the entire [cloud_instancer directory](../integrations/ctfd/cloud_instancer/) to `CTFd/plugins/cloud_instancer/` inside the CTFd installation or container image. Retain the directory name and both asset and template folders. Set `INSTANCER_URL` to the private HTTPS origin, for example `https://instancer.internal.example`. Set the matching `INSTANCER_CTFD_TOKEN`. Restart all CTFd processes.
2. In team mode create a standard challenge. Add one flag of type `cloud_instancer`. The stored `managed` placeholder has no scoring value. Remove other flags to ensure that every accepted submission requires a live instance. Check that the challenge ID matches the event binding.
3. Link to the controls from the challenge description using the path `/instancer/42` and the label “Manage team instance”. Substitute the actual ID and include the installation prefix if CTFd runs under a subpath. Publish the challenge when ready.
4. Open the link as a player during the event. Team members share one generation. The page polls every five seconds while visible, shows a countdown and offers extension when permitted. Private details are requested separately. They clear on tab hide, generation change, expiry or after one minute. Hiding a credential does not revoke a copied value.

## Access and scoring

CTFd supplies the authenticated user, team and challenge record. Controls require team mode, an active unpaused event, challenge visibility, prerequisites, the custom flag type and a session CSRF token on POST. Keep prerequisite IDs current. Missing prerequisite solves block access. The API accepts numeric IDs as strings and a generation for stop, renew and private details. See the [route contract](platforms.md#ctfd).

Submit the flag through the normal CTFd challenge form. Only a ready, unexpired generation can pass. CTFd owns attempts and points. A verification outage aborts the request with HTTP 503 before the standard challenge records a failed attempt. Protect CTFd’s own submission records and logs, which can contain submitted flags.

## Acceptance checklist

Use two team accounts in a staging event. Confirm repeat starts return the same instance, a team cannot control another team’s generation, and a second challenge cannot use the first challenge’s flag. Test locked challenges, unmet prerequisites, paused play and missing CSRF. Verify the correct flag scores once, a wrong flag fails, an outage preserves attempts, and a stopped or expired flag fails. Check worker cleanup and retained shared infrastructure. For offline testing, an operator can read the synthetic generation’s flag inside the private test runtime. Never expose the runtime to players.
