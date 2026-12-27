// Run through tests/test_rctf.py. Use a trusted local checkout and no network.
import assert from "node:assert/strict";
import {existsSync, readFileSync} from "node:fs";
import {createRequire, registerHooks, stripTypeScriptTypes} from "node:module";
import {dirname, join, resolve} from "node:path";
import {fileURLToPath, pathToFileURL} from "node:url";

const root = resolve(process.env.RCTF_SOURCE);
const providers = join(root, "apps/api/src/providers");
const require = createRequire(join(root, "apps/api/package.json"));
const zod = dirname(require.resolve("zod/package.json"));
const url = path => pathToFileURL(path).href;
const input = JSON.parse(readFileSync(0, "utf8"));
delete process.env.DOCKER_INSTANCER_AUTH_TOKEN;
delete process.env.DOCKER_INSTANCER_API_URL;

// Resolve Bun's extensionless local imports and only the schema exports used by the provider.
registerHooks({
  resolve(id, context, next) {
    if (id === "zod/mini") return {url: url(join(zod, "mini/index.js")), shortCircuit: true};
    if (id === "@rctf/types") {
      return {url: url(join(root, "packages/types/src/util/schemas.ts")), shortCircuit: true};
    }
    if (id.startsWith(".") && context.parentURL?.endsWith(".ts")) {
      const path = fileURLToPath(new URL(id, context.parentURL));
      return {url: url(existsSync(path + ".ts") ? path + ".ts" : join(path, "index.ts")), shortCircuit: true};
    }
    return next(id, context);
  },
  load(id, context, next) {
    if (id.startsWith(url(root + "/")) && id.endsWith(".ts")) {
      const source = stripTypeScriptTypes(readFileSync(new URL(id), "utf8"), {mode: "transform"});
      return {format: "module", source, shortCircuit: true};
    }
    return next(id, context);
  },
});

const moduleAt = path => import(url(join(providers, path + ".ts")));
const {default: DockerProvider} = await moduleAt("instancer/docker-instancer");
const {resolveInstancerConfigs} = await moduleAt("instancer/resolve");
const {loadProvider} = await moduleAt("instances/load");
const {InstancerConfigSchema, PartialInstancerConfigSchema, TeamFlagSchema} = await import("@rctf/types");
const {dynamicFlagConfigSchema} = await moduleAt("flags/dynamic/config");
const {mintDynamicFlag} = await moduleAt("flags/dynamic/mint");
const fragment = input.fragment;
const options = PartialInstancerConfigSchema.parse(fragment.instancerConfig);
const cfg = input.settings;
cfg.instancers["cloud-demo"].options.authToken = input.token;
cfg.instancers.normal = {name: "instancers/docker", options: {
  apiUrl: "https://docker.example.invalid", authToken: "unused",
}};
cfg.defaultInstancer = "normal";
const {configs, defaultName} = resolveInstancerConfigs(cfg);
assert.equal(defaultName, "normal");
const classes = {"instancers/docker": opts => new DockerProvider(opts)};
const normal = loadProvider(classes, configs[defaultName]);
const cloud = loadProvider(classes, configs[options.instancer]);
assert.ok(normal && cloud && normal !== cloud);
options.config = cloud.configSchema.parse(options.config);
const integration = InstancerConfigSchema.parse(options);
const entry = fragment.flags[0];
const {base, mode} = dynamicFlagConfigSchema.parse(entry.config);
const flag = TeamFlagSchema.parse({provider: entry.provider, flag: mintDynamicFlag(base, mode)});
const query = {teamId: "team-7", challengeIntegrationId: integration.challengeIntegrationId,
  config: integration.config};

const requests = [];
globalThis.fetch = async (target, {method, body}) => {
  assert.equal(target, "https://instancer.internal.example/v1/instances/");
  const index = requests.length;
  requests.push({method, body: JSON.parse(body)});
  return {json: async () => input.responses?.[index] ?? {kind: "instancerInstanceDetails",
    status: "stopped", endpoints: null, timeLeftMilliseconds: null}};
};
const replies = [
  await cloud.createInstance({...integration, user: {id: query.teamId}, flags: [flag]}),
  await cloud.getInstance(query),
  await cloud.extendInstance({...query, timeoutMilliseconds: integration.timeoutMilliseconds}),
  await cloud.deleteInstance(query),
  await cloud.getInstance(query),
  await cloud.extendInstance({...query, timeoutMilliseconds: integration.timeoutMilliseconds}),
];
if (input.responses) assert.deepEqual(replies, input.responses);
process.stdout.write(JSON.stringify({requests, zod: require("zod/package.json").version}));
