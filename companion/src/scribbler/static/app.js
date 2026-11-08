// The companion's own page: setup checklist, connection approvals, downloads, background options.
const $app = document.getElementById("app");
const ui = { data: null, last: "", selected: null, advanced: false, showToken: false, error: null, copied: null };
const pairId = location.pathname.match(/^\/pair\/([\w-]+)/)?.[1];

const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const gb = n => `${n.toFixed(n < 1 ? 2 : 1)} GB`;

async function api(method, path, body) {
  const res = await fetch(`/local${path}`, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || res.statusText);
  return data;
}

async function copy(text, key) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    window.prompt("Copy this:", text);
  }
  ui.copied = key;
  render();
  setTimeout(() => { ui.copied = null; render(); }, 1500);
}

function copyBox(text, key) {
  return `<div class="copy"><code>${esc(text)}</code>
    <button data-act="copy" data-text="${esc(text)}" data-key="${key}">${ui.copied === key ? "Copied" : "Copy"}</button></div>`;
}

function step(n, title, done, badge, body) {
  const pill = done ? `<span class="pill ok">Done</span>` : badge;
  return `<section class="card step ${done ? "done" : ""}">
    <div class="num">${done ? "&#10003;" : n}</div>
    <div class="step-head"><h2>${title}</h2>${pill}</div>
    <div class="step-body">${body}</div>
  </section>`;
}

function progress(label, st) {
  const pct = st.total ? Math.min(99, Math.floor((st.done / st.total) * 100)) : 0;
  const amount = st.total && st.done > 5e6 ? `${gb(st.done / 1e9)} of ${gb(st.total / 1e9)}` : "starting";
  return `<p class="small">${esc(label)}: ${amount}</p><div class="bar"><div style="width:${pct}%"></div></div>`;
}

// ---- steps -------------------------------------------------------------------

function speechStep(d) {
  const w = d.whisper;
  const dls = d.downloads ?? {};
  const running = ["whisper", "embeddings"].filter(k => dls[k]?.state === "running");
  const sel = ui.selected ?? (running.includes("whisper") ? dls.whisper.model : w.downloaded ? w.model : w.recommended);
  const choice = w.choices.find(c => c.id === sel);
  const ready = w.downloaded && d.embeddings.downloaded;
  const gpu = d.gpu;
  const gpuLine = gpu.usable
    ? `Found <strong>${esc(gpu.name ?? "an NVIDIA GPU")}</strong>${gpu.vram_gb ? ` with ${gpu.vram_gb} GB` : ""}. Speech recognition runs on it.`
    : gpu.name
      ? `Found <strong>${esc(gpu.name)}</strong>, but its GPU libraries aren't installed, so speech recognition runs on the processor. Run the installer again to add them.`
      : `No NVIDIA graphics card found, so speech recognition runs on the processor. That works but takes longer: in Foundry, turn off <em>Live transcript</em> in the module settings.`;
  const choices = w.choices.map(c => `
    <label class="choice">
      <input type="radio" name="model" value="${c.id}" ${c.id === sel ? "checked" : ""} ${running.length ? "disabled" : ""}>
      <span><span class="name">${esc(c.label)}</span> <span class="muted small">${c.id}, ${gb(c.gb)}</span>
        ${c.recommended ? `<span class="pill ok">Recommended for this PC</span>` : ""}
        ${c.downloaded ? `<span class="pill idle">Downloaded</span>` : ""}
        ${c.id === w.model ? `<span class="pill warn">In use</span>` : ""}</span>
    </label>`).join("");

  let action = "";
  const errors = ["whisper", "embeddings"].filter(k => dls[k]?.state === "error")
    .map(k => `<p class="error">Download failed: ${esc(dls[k].error)}</p>`).join("");
  if (running.length) {
    action = running.map(k => progress(k === "whisper" ? `Speech model ${dls[k].model}` : "Search model", dls[k])).join("")
      + `<p class="small muted">You can close this page; the download continues in the background.</p>`;
  } else if (choice && (sel !== w.model || !choice.downloaded || !d.embeddings.downloaded)) {
    const need = (choice.downloaded ? 0 : choice.gb) + (d.embeddings.downloaded ? 0 : 0.22);
    const label = need ? `Download and use (${gb(need)})` : "Use this model";
    action = `<div class="row"><button class="primary" data-act="useModel" data-model="${sel}">${label}</button></div>`;
  }
  const body = `<p>${gpuLine}</p>
    <p class="small muted">Georgios Scribbler turns your table's voices into text on this PC. Pick a model; the
    downloads happen once.</p>
    <div class="choices">${choices}</div>
    ${errors}${action}
    <p class="small muted">Search model for the DM assistant: ${d.embeddings.downloaded ? "downloaded" : "not downloaded yet (0.22 GB, included above)"}.</p>`;
  const badge = running.length ? `<span class="pill warn">Downloading</span>` : `<span class="pill bad">To do</span>`;
  return step(1, "Speech recognition", ready && !running.length && sel === w.model, badge, body);
}

function claudeStep(d) {
  const c = d.claude;
  const usesClaude = d.notes.type === "claude_cli";
  const done = !usesClaude || c.logged_in === true;
  let body;
  if (!usesClaude) {
    body = `<p>Session notes are written by your <strong>${esc(d.notes.provider)}</strong> backend (${esc(d.notes.type)}).
      Change it in Foundry under Game Settings &rsaquo; Georgios Scribbler &rsaquo; Configure companion.</p>`;
  } else if (!c.installed) {
    body = `<p>Georgios Scribbler writes your session notes with your Claude subscription (Pro or Max) through
      Claude Code, which isn't installed yet.</p>
      <div class="row"><button class="primary" data-act="claudeInstall">Install Claude Code</button></div>
      <p class="small muted">A window opens, runs Anthropic's official installer, then opens your browser so you can sign in.</p>`;
  } else if (c.logged_in === false) {
    body = `<p>Claude Code is installed but not signed in.</p>
      <div class="row"><button class="primary" data-act="claudeLogin">Sign in to Claude</button>
      <button data-act="claudeRefresh">Check again</button></div>
      <p class="small muted">Your browser opens and asks you to log in with your Claude account.</p>`;
  } else if (c.logged_in) {
    const plan = c.plan ? ` (${esc(c.plan[0].toUpperCase() + c.plan.slice(1))} plan)` : "";
    body = `<p>Signed in to Claude${plan}. Session notes and the DM assistant use your subscription.</p>`;
  } else {
    body = `<p class="error">${esc(c.error ?? "Couldn't check Claude Code.")}</p>
      <div class="row"><button data-act="claudeRefresh">Check again</button></div>`;
  }
  body += `<p class="small muted">No Claude subscription? Use an Anthropic API key or a model on this PC instead:
    in Foundry, open Game Settings &rsaquo; Georgios Scribbler &rsaquo; Configure companion.</p>`;
  return step(2, "Claude, for writing the notes", done, `<span class="pill bad">To do</span>`, body);
}

function foundryStep(d) {
  const conns = d.connections ?? [];
  const list = conns.length
    ? `<p><strong>Connected:</strong></p><ul>${conns.map(c =>
      `<li>${esc(c.world || "a world")} at ${esc(c.origin)} <span class="muted small">(${esc(c.user)}, ${esc(c.at)})</span></li>`).join("")}</ul>`
    : "";
  const body = `<ol class="how">
      <li>In Foundry's setup screen, open <strong>Add-on Modules</strong> and click <strong>Install Module</strong>.</li>
      <li>Paste this into <strong>Manifest URL</strong> and click <strong>Install</strong>:${copyBox(d.manifest_url, "manifest")}</li>
      <li>Launch your world, open <strong>Game Settings &rsaquo; Manage Modules</strong>, tick <strong>Georgios Scribbler</strong> and save.</li>
      <li>The setup wizard opens for you as the GM. Click <strong>Connect</strong>, then <strong>Allow</strong> on this PC.</li>
    </ol>${list}`;
  return step(3, "Add it to Foundry", conns.length > 0, `<span class="pill bad">To do</span>`, body);
}

function backgroundStep(d) {
  const can = d.autostart !== null && d.can_autostart;
  const body = `<label class="switch"><input type="checkbox" data-act="autostart" ${d.autostart ? "checked" : ""} ${can ? "" : "disabled"}>
      Start Georgios Scribbler when Windows starts</label>
    <p class="small muted">${can
      ? "It waits quietly behind the feather icon by the clock until a session starts. Right-click that icon to open this page or quit."
      : "Available once Georgios Scribbler is installed with the installer."}</p>`;
  return step(4, "Keep it running", !!d.autostart, `<span class="pill idle">Optional</span>`, body);
}

const tokens = n => n < 1000 ? String(n) : n < 1e6 ? `${(n / 1e3).toFixed(n < 1e4 ? 1 : 0)}k` : `${(n / 1e6).toFixed(2)}M`;
const TASKS = { notes: "Session notes", assistant: "Assistant", test: "Connection test" };
const when = ts => new Date(ts * 1000).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
// "claude-opus-5-5" reads as "Opus 5.5"; other backends' model names stay as they are.
const modelName = m => m.startsWith("claude-")
  ? m.slice(7).replace(/-(\d+)-(\d+)$/, " $1.$2").replace(/-(\d+)$/, " $1").replace(/^\w/, c => c.toUpperCase()) : m;

function usageCard(d) {
  const u = d.usage;
  if (!u) return "";
  const week = u.last_7_days;
  const split = t => `${tokens(t.input)} input, ${tokens(t.cache_write)} cache writes, ${tokens(t.cache_read)} cache reads,
    ${tokens(t.output)} output`;
  const price = t => t.cost_usd !== null ? ` Claude reports the same work at API prices as $${t.cost_usd.toFixed(2)}.` : "";
  const tasks = Object.entries(u.by_task).map(([k, t]) =>
    `<tr><td>${esc(TASKS[k] ?? k)}</td><td>${t.calls}</td><td class="num">${tokens(t.total)}</td></tr>`).join("");
  const runs = u.runs.map(r => {
    const what = r.task === "notes" ? `Notes for ${esc(r.session ?? "a deleted session")}`
      : r.task === "assistant" ? `Question${r.session ? ` during ${esc(r.session)}` : ""}` : esc(TASKS[r.task] ?? r.task);
    const calls = r.calls > 1 ? ` <span class="muted small">(${r.calls} calls)</span>` : "";
    return `<tr><td class="when">${when(r.ended)}</td><td>${what}${calls}</td><td class="num">${tokens(r.total)}</td>
      <td class="muted small">${esc(r.models.map(modelName).join(" + ") || r.provider)}</td></tr>`;
  }).join("");
  const body = week.calls
    ? `<p>Last 7 days: <strong>${tokens(week.total)} tokens</strong> in ${week.calls} call${week.calls === 1 ? "" : "s"}
        <span class="muted">(previous 7 days: ${tokens(u.previous_7_days.total)})</span>.</p>
      <p class="small muted">${split(week)}.${price(week)}</p>
      <table class="usage"><thead><tr><th>Last 7 days</th><th>Calls</th><th class="num">Tokens</th></tr></thead><tbody>${tasks}</tbody></table>`
    : `<p class="muted">Nothing in the last 7 days.</p>`;
  const recent = runs ? `<h3 style="margin-top:14px">Recent</h3>
      <table class="usage"><thead><tr><th>When</th><th>What</th><th class="num">Tokens</th><th>Model</th></tr></thead><tbody>${runs}</tbody></table>` : "";
  return `<section class="card"><h2>Token use</h2>${body}${recent}
      <p class="small muted" style="margin-top:12px">To see what this is in your Claude plan: open claude.ai &rsaquo; Settings &rsaquo; Usage
      and note the weekly percentage, process a session, then look again. Divide the tokens of that notes run by the change.
      Chat and Claude Code count against the same limit, so don't use them in between.</p>
    </section>`;
}

function pendingCards(d) {
  return (d.pending ?? []).map(p => `<section class="card attention">
      <h2>Foundry wants to connect</h2>
      <p class="pair-origin">${esc(p.origin)}</p>
      <p>World <strong>${esc(p.world || "?")}</strong>, user <strong>${esc(p.user || "?")}</strong>.
        Allow it only if you just clicked Connect in your own game.</p>
      <div class="row"><button class="primary" data-act="approve" data-id="${p.id}">Allow</button>
        <button data-act="deny" data-id="${p.id}">Don't allow</button></div>
    </section>`).join("");
}

function advanced(d) {
  return `<section class="card"><details ${ui.advanced ? "open" : ""} data-act="advanced">
      <summary>More options</summary>
      <p>Data folder: <code>${esc(d.data_dir)}</code></p>
      <div class="row"><button data-act="open" data-what="data">Open data folder</button>
        <button data-act="open" data-what="log">Open the log</button></div>
      <p style="margin-top:14px">If Connect doesn't work, paste the pairing token into Foundry by hand: Game Settings &rsaquo;
        Configure Settings &rsaquo; Georgios Scribbler &rsaquo; Companion pairing token.</p>
      ${ui.showToken ? copyBox(d.token, "token") : `<div class="row"><button data-act="showToken">Show pairing token</button></div>`}
      <div class="row" style="margin-top:14px">
        <button class="danger" data-act="resetToken">Disconnect every Foundry browser</button>
        <button class="danger" data-act="quit">Quit Georgios Scribbler</button>
      </div>
    </details></section>`;
}

function render() {
  const d = ui.data;
  if (!d || pairId) return;
  document.getElementById("sub").textContent = `Companion ${d.version}, running on this PC`;
  const err = ui.error ? `<section class="card"><p class="error">${esc(ui.error)}</p></section>` : "";
  $app.innerHTML = pendingCards(d) + err + speechStep(d) + claudeStep(d) + foundryStep(d) + backgroundStep(d) + usageCard(d)
    + advanced(d);
}

async function refresh() {
  try {
    const data = await api("GET", "/overview");
    const json = JSON.stringify(data);
    document.getElementById("running").className = "pill ok";
    document.getElementById("running").textContent = "Running";
    if (json !== ui.last) {
      ui.last = json;
      ui.data = data;
      render();
    }
  } catch {
    document.getElementById("running").className = "pill bad";
    document.getElementById("running").textContent = "Not running";
  }
}

async function act(fn) {
  ui.error = null;
  try {
    await fn();
  } catch (err) {
    ui.error = err.message;
  }
  ui.last = "";
  await refresh();
  render();
}

$app.addEventListener("click", event => {
  const el = event.target.closest("[data-act]");
  if (!el || el.tagName === "INPUT" || el.tagName === "DETAILS") return;
  const a = el.dataset.act;
  if (a === "copy") return copy(el.dataset.text, el.dataset.key);
  if (a === "showToken") { ui.showToken = true; return render(); }
  if (a === "approve" || a === "deny") return act(() => api("POST", `/pair/${el.dataset.id}/${a}`));
  if (a === "useModel") {
    return act(async () => {
      const model = el.dataset.model;
      await api("POST", "/whisper", { model });
      const d = ui.data;
      if (!d.whisper.choices.find(c => c.id === model)?.downloaded) await api("POST", "/download", { what: "whisper", model });
      if (!d.embeddings.downloaded) await api("POST", "/download", { what: "embeddings" });
      ui.selected = null;
    });
  }
  if (a === "claudeInstall") return act(() => api("POST", "/claude/install"));
  if (a === "claudeLogin") return act(() => api("POST", "/claude/login"));
  if (a === "claudeRefresh") return act(() => api("POST", "/claude/refresh"));
  if (a === "open") return act(() => api("POST", "/open", { what: el.dataset.what }));
  if (a === "resetToken" && confirm("Every Foundry browser loses its connection and has to click Connect again. Continue?")) {
    return act(() => api("POST", "/token/reset"));
  }
  if (a === "quit" && confirm("Quit Georgios Scribbler? Recording and transcription stop until you start it again from the Start menu.")) {
    api("POST", "/quit").catch(() => {});
    $app.innerHTML = `<section class="card"><p>Georgios Scribbler has stopped. Start it again from the Start menu.</p></section>`;
    clearInterval(timer);
  }
});

$app.addEventListener("change", event => {
  const el = event.target;
  if (el.name === "model") { ui.selected = el.value; render(); }
  if (el.dataset.act === "autostart") act(() => api("POST", "/autostart", { enabled: el.checked }));
});

$app.addEventListener("toggle", event => {
  if (event.target.dataset?.act === "advanced") ui.advanced = event.target.open;
}, true);

// ---- the approval window Foundry opens ------------------------------------------

async function pairView() {
  let req;
  try {
    req = await api("GET", `/pair/${pairId}`);
  } catch (err) {
    $app.innerHTML = `<section class="card center"><h2>Request expired</h2><p>${esc(err.message)}</p></section>`;
    return;
  }
  if (req.state !== "pending") {
    $app.innerHTML = `<section class="card center"><h2>${req.state === "approved" ? "Already connected" : "Not allowed"}</h2>
      <p>You can close this window.</p></section>`;
    return;
  }
  $app.innerHTML = `<section class="card attention center">
      <h2>Connect Foundry to this PC?</h2>
      <p class="muted">This Foundry game asked to use Georgios Scribbler:</p>
      <p class="pair-origin">${esc(req.origin)}</p>
      <p>World <strong>${esc(req.world || "?")}</strong>, user <strong>${esc(req.user || "?")}</strong></p>
      <p class="small muted">Allow it only if you just clicked Connect in your own game.</p>
      <div class="row" style="justify-content:center">
        <button class="primary" id="allow">Allow</button><button id="deny">Don't allow</button>
      </div>
    </section>`;
  const decide = async approve => {
    try {
      await api("POST", `/pair/${pairId}/${approve ? "approve" : "deny"}`);
      $app.innerHTML = `<section class="card center"><h2>${approve ? "Connected" : "Not allowed"}</h2>
        <p>${approve ? "Go back to Foundry. This window closes by itself." : "You can close this window."}</p></section>`;
      if (approve) setTimeout(() => window.close(), 2000);
    } catch (err) {
      $app.innerHTML = `<section class="card center"><p class="error">${esc(err.message)}</p></section>`;
    }
  };
  document.getElementById("allow").addEventListener("click", () => decide(true));
  document.getElementById("deny").addEventListener("click", () => decide(false));
}

let timer = null;
if (pairId) {
  document.getElementById("sub").textContent = "Connection request";
  pairView();
} else {
  refresh();
  timer = setInterval(refresh, 2500);
}
