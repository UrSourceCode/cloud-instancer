// Browser interaction checks using Node's built-in test runner and a minimal DOM.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import vm from "node:vm";

const script = readFileSync(new URL("../integrations/ctfd/cloud_instancer/assets/controls.js", import.meta.url), "utf8");

function harness() {
  const listeners = {}, timers = {}, calls = [], elements = {};
  let now = 100000, next = {state: null, generation: null};
  function element(id) {
    return {
      children: [], dataset: {nonce: "csrf", url: "/instancer/42"},
      addEventListener(event, fn) { listeners[id + event] = fn; },
      append(item) { this.children.push(item); },
      replaceChildren() { this.children = []; },
    };
  }
  const get = id => elements[id] ??= element(id);
  const document = {
    ...element("document"), getElementById: get, createElement: element, createTextNode: x => x,
  };
  const window = {
    ...element("window"), confirm: () => true, setInterval(fn, interval) { timers[interval] = fn; },
  };
  async function fetch(url, options) {
    assert.equal(url, "/instancer/42");
    assert.equal(options.headers["CSRF-Token"], "csrf");
    calls.push(JSON.parse(options.body));
    return {ok: typeof next === "object", status: next, json: async () => next};
  }
  vm.runInNewContext(script, {window, document, fetch, AbortSignal, Date: {now: () => now}});
  return {
    el: get, calls, timers, listeners, document, reply: data => { next = data; },
    tick: ms => { now += ms; timers[1000](); },
    click: id => listeners[id + "click"](),
  };
}

const ready = {
  state: "READY", generation: "a".repeat(32), expires_at_ms: 220000, can_renew: true,
  endpoints: [{kind: "https", host: "demo.example.invalid", port: 443}], has_credentials: true,
};

test("start, countdown, renew and stop carry the correct generation", async () => {
  const ui = harness();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(ui.el("start").hidden, false);
  ui.reply(ready);
  await ui.click("start");
  assert.deepEqual(ui.calls[1], {action: "start"});
  assert.equal(ui.el("clock").textContent, "2:00 remaining");
  ui.tick(1000);
  assert.equal(ui.el("clock").textContent, "1:59 remaining");
  await ui.click("renew");
  assert.deepEqual(ui.calls[2], {action: "renew", generation: ready.generation});
  ui.reply({state: "STOPPING", generation: ready.generation});
  await ui.click("stop");
  assert.deepEqual(ui.calls[3], {action: "stop", generation: ready.generation});
  assert.equal(ui.el("endpoints").children.length, 0);
});

test("private fields expire and the UI clears access on failure", async () => {
  const ui = harness();
  await new Promise(resolve => setImmediate(resolve));
  ui.reply(ready);
  await ui.click("start");
  ui.reply({values: {code: "<synthetic>"}, expires_at_ms: 101000});
  await ui.click("credentials");
  assert.equal(ui.el("private").children.length, 1);
  ui.tick(1000);
  assert.equal(ui.el("private").children.length, 0);
  ui.reply(403);
  await ui.timers[5000]();
  assert.match(ui.el("error").textContent, /Access denied/);
  assert.equal(ui.el("endpoints").children.length, 0);
});
