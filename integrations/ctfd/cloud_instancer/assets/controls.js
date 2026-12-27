(() => {
  "use strict";
  const el = id => document.getElementById(id);
  const {nonce, url} = el("instance").dataset;
  const actions = ["start", "renew", "credentials", "stop"];
  let busy = false, generation = null, expiry = 0, secretExpiry = 0, failedPoll = false;
  const hideSecrets = () => {
    secretExpiry = 0;
    el("private").replaceChildren();
    el("credentials").textContent = "Show private details";
  };
  function clearDetails() {
    hideSecrets();
    el("instructions").textContent = "";
    el("endpoints").replaceChildren();
    el("clock").textContent = "";
    actions.forEach(id => el(id).hidden = true);
    expiry = 0;
  }
  function line(parent, name, value) {
    const p = document.createElement("p");
    p.textContent = name + " ";
    if (/^https?:\/\//i.test(value)) {
      const link = document.createElement("a");
      link.href = value;
      link.textContent = value;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      p.append(link);
    } else {
      p.append(document.createTextNode(value));
    }
    el(parent).append(p);
  }
  function tick() {
    if (secretExpiry && Date.now() >= secretExpiry) hideSecrets();
    if (!expiry) return;
    const seconds = Math.ceil((expiry - Date.now()) / 1000);
    if (seconds <= 0) {
      clearDetails();
      el("state").textContent = "Checking expiry…";
      return;
    }
    el("clock").textContent = Math.floor(seconds / 60) + ":" +
      String(seconds % 60).padStart(2, "0") + " remaining";
  }
  function render(view) {
    const ready = view.state === "READY";
    if (!ready || generation !== view.generation) clearDetails();
    generation = view.generation;
    el("state").textContent = view.state || "No active instance";
    el("start").hidden = !!generation;
    el("stop").hidden = !["REQUESTED", "APPLYING", "PROVISIONING", "CHECKING", "READY"].includes(view.state);
    if (!ready) return;
    expiry = view.expires_at_ms;
    el("instructions").textContent = view.instructions || "";
    el("renew").hidden = !view.can_renew;
    el("credentials").hidden = !view.has_credentials;
    el("endpoints").replaceChildren();
    for (const endpoint of view.endpoints) {
      const {kind, host, port} = endpoint;
      line("endpoints", "Connect", kind + "://" + host + ":" + port);
    }
    tick();
  }
  async function send(action) {
    if (busy) return;
    if (action === "credentials" && secretExpiry) return hideSecrets();
    if (action === "stop" && !window.confirm("Stop this instance for your whole team?")) return;
    busy = true;
    actions.forEach(id => el(id).disabled = true);
    const body = {action};
    if (["credentials", "stop", "renew"].includes(action)) body.generation = generation;
    try {
      const result = await fetch(url, {
        method: "POST", credentials: "same-origin", cache: "no-store", redirect: "error",
        headers: {"Content-Type": "application/json", "CSRF-Token": nonce},
        body: JSON.stringify(body), signal: AbortSignal.timeout(10000),
      });
      if (!result.ok) throw result.status;
      const data = await result.json();
      if (action !== "status" || failedPoll) el("error").textContent = "";
      failedPoll = false;
      if (action === "credentials") {
        hideSecrets();
        if (!expiry || !data.values || document.hidden) return;
        secretExpiry = Math.min(expiry, data.expires_at_ms, Date.now() + 60000);
        for (const [name, value] of Object.entries(data.values)) line("private", name, value);
        el("credentials").textContent = "Hide private details";
        tick();
      } else {
        render(data);
      }
    } catch (status) {
      failedPoll = action === "status";
      clearDetails();
      el("state").textContent = "Checking instance…";
      el("error").textContent = ({
        403: "Access denied. Refresh and check your session and team.",
        404: "Challenge or instance unavailable.",
        409: "Instance changed or action unavailable. Check the latest status.",
        429: "All instances are busy. Try again later.",
      })[status] || "Service unavailable. Check status before retrying.";
    } finally {
      busy = false;
      actions.forEach(id => el(id).disabled = false);
    }
  }
  actions.forEach(id => el(id).addEventListener("click", () => send(id)));
  document.addEventListener("visibilitychange", () => document.hidden ? hideSecrets() : send("status"));
  window.addEventListener("pagehide", clearDetails);
  window.setInterval(tick, 1000);
  window.setInterval(() => { if (!document.hidden) return send("status"); }, 5000);
  send("status");
})();
