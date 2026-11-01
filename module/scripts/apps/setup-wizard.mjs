import { companion } from "../companion.mjs";
import { MODULE_ID, TEMPLATES, sleep } from "../constants.mjs";
import { setSetting } from "../settings.mjs";
import { CompanionConfig } from "./companion-config.mjs";
import { MicSetup } from "./mic-setup.mjs";

const { ApplicationV2, HandlebarsApplicationMixin } = foundry.applications.api;

export const RELEASES = "https://github.com/XarsEvandor/Georgios-Scribbler/releases/latest/download";
const INSTALL_COMMAND = `irm ${RELEASES}/install.ps1 | iex`;
const POPUP = "popup,width=560,height=640";
const LOCAL_HOSTS = ["localhost", "127.0.0.1", "::1", "[::1]"];

const gbText = gb => `${gb < 1 ? gb.toFixed(2) : gb.toFixed(1)} GB`;

/**
 * First-run setup for the GM: install the companion, connect with one click, download the speech model,
 * sign in to Claude, set the table's languages, and check that players can use their microphones.
 * Opens by itself until this browser is connected; reopen it from the panel or the module settings.
 */
export class SetupWizard extends HandlebarsApplicationMixin(ApplicationV2) {
  static DEFAULT_OPTIONS = {
    id: "georgios-scribbler-setup",
    classes: ["georgios-scribbler", "gs-setup"],
    window: { title: "GS.Setup.Title", icon: "fa-solid fa-feather-pointed", resizable: true },
    position: { width: 640, height: 800 },
    actions: {
      download: () => window.open(`${RELEASES}/Setup-GeorgiosScribbler.cmd`, "_blank"),
      copy: SetupWizard.#onCopy,
      recheck: function () { this.render(); },
      connect: SetupWizard.#onConnect,
      reopenPair: function () { if (this.pair) window.open(this.pair.url, "gs-pair", POPUP); },
      useModel: SetupWizard.#onUseModel,
      claudeInstall: SetupWizard.#onClaude,
      claudeLogin: SetupWizard.#onClaude,
      claudeRefresh: SetupWizard.#onClaude,
      otherBackends: () => new CompanionConfig().render({ force: true }),
      mic: () => MicSetup.open(),
      panel: function () { Hooks.callAll(`${MODULE_ID}.openPanel`); this.close(); },
      finish: function () { this.close(); }
    }
  };

  static PARTS = { body: { template: `${TEMPLATES}/setup-wizard.hbs`, scrollable: [".gs-scroll"] } };

  static open() {
    if (!game.user.isGM) return;
    const existing = foundry.applications.instances.get("georgios-scribbler-setup");
    if (existing) return existing.render({ force: true });
    return new SetupWizard().render({ force: true });
  }

  constructor(options = {}) {
    super(options);
    this.pair = null;            // { id, url, state: waiting | denied | expired }
    this.selectedModel = null;
    this.languageList = null;
    this.waitingForClaude = false;
    this.timer = null;
  }

  async close(options) {
    clearTimeout(this.timer);
    return super.close(options);
  }

  async _prepareContext() {
    const ctx = {
      installCommand: INSTALL_COMMAND, url: companion.baseUrl, hasToken: !!companion.token,
      pair: this.pair, pairWaiting: this.pair?.state === "waiting", pairDenied: this.pair?.state === "denied",
      pairExpired: this.pair?.state === "expired", players: this.#players()
    };
    try {
      ctx.health = await companion.health();
    } catch {
      ctx.health = null;
    }
    ctx.reachable = !!ctx.health;
    ctx.paired = !!ctx.health?.paired;
    if (ctx.paired) {
      try {
        const [overview, config] = await Promise.all([companion.setupOverview(), companion.getConfig()]);
        this.languageList ??= await companion.languages();
        ctx.speech = this.#speech(overview);
        ctx.claude = this.#claude(overview);
        ctx.langs = this.#languages(config);
      } catch (err) {
        ctx.error = err.message;
      }
    }
    ctx.allDone = ctx.paired && ctx.speech?.done && ctx.claude?.done;
    this.pollSoon = !ctx.reachable || ctx.pairWaiting || ctx.speech?.running || (this.waitingForClaude && !ctx.claude?.done);
    return ctx;
  }

  #speech(s) {
    const w = s.whisper;
    const dls = s.downloads ?? {};
    const running = ["whisper", "embeddings"].filter(k => dls[k]?.state === "running");
    const sel = this.selectedModel ?? (running.includes("whisper") ? dls.whisper.model : w.downloaded ? w.model : w.recommended);
    const choice = w.choices.find(c => c.id === sel);
    const gpu = s.gpu ?? {};
    let gpuText;
    if (gpu.usable) gpuText = `Found ${gpu.name ?? "an NVIDIA GPU"}${gpu.vram_gb ? ` with ${gpu.vram_gb} GB` : ""}. Speech recognition runs on it.`;
    else if (gpu.name) gpuText = `Found ${gpu.name}, but its GPU libraries aren't installed, so speech recognition runs on the processor. Run the installer again to add them.`;
    else gpuText = "No NVIDIA graphics card found, so speech recognition runs on the processor. That works but takes longer; consider turning off Live transcript in the module settings.";

    let action = null;
    if (!running.length && choice && (sel !== w.model || !choice.downloaded || !s.embeddings.downloaded)) {
      const need = (choice.downloaded ? 0 : choice.gb) + (s.embeddings.downloaded ? 0 : 0.22);
      action = { model: sel, label: need ? `Download and use (${gbText(need)})` : "Use this model" };
    }
    const progress = running.map(k => {
      const st = dls[k];
      const started = st.total && st.done > 5e6;
      return {
        label: k === "whisper" ? `Speech model ${st.model}` : "Search model",
        pct: started ? Math.min(99, Math.floor((st.done / st.total) * 100)) : 0,
        text: started ? `${gbText(st.done / 1e9)} of ${gbText(st.total / 1e9)}` : "starting"
      };
    });
    return {
      gpuText, running: running.length > 0, progress, action,
      errors: ["whisper", "embeddings"].filter(k => dls[k]?.state === "error").map(k => `Download failed: ${dls[k].error}`),
      choices: w.choices.map(c => ({ ...c, gbText: gbText(c.gb), checked: c.id === sel, inUse: c.id === w.model })),
      embeddingsReady: s.embeddings.downloaded,
      done: w.downloaded && s.embeddings.downloaded && sel === w.model && !running.length
    };
  }

  #claude(s) {
    const c = s.claude ?? {};
    const usesClaude = s.notes?.type === "claude_cli";
    const plan = c.plan ? c.plan[0].toUpperCase() + c.plan.slice(1) : "";
    return { ...c, plan, usesClaude, provider: s.notes?.provider, type: s.notes?.type,
      done: !usesClaude || c.logged_in === true };
  }

  #languages(config) {
    const chosen = config.whisper?.languages ?? [];
    const list = (this.languageList ?? []).map(l => ({ code: l.code, name: l.native && l.native !== l.name ? `${l.name} (${l.native})` : l.name }));
    const mark = code => list.map(l => ({ ...l, selected: l.code === code }));
    return {
      main: mark(chosen[0] ?? ""), second: mark(chosen[1] ?? ""), notes: mark(config.notes?.language ?? ""),
      mixed: config.whisper?.mixed ?? true
    };
  }

  #players() {
    const { protocol, hostname, origin } = window.location;
    const state = protocol === "https:" ? "good" : LOCAL_HOSTS.includes(hostname) ? "warn" : "bad";
    return { origin, good: state === "good", warn: state === "warn", bad: state === "bad" };
  }

  _onRender(context, options) {
    super._onRender(context, options);
    const el = this.element;
    el.querySelectorAll("input[name=model]").forEach(input => input.addEventListener("change", () => {
      this.selectedModel = input.value;
      this.render();
    }));
    el.querySelectorAll("[name^='lang.']").forEach(input => input.addEventListener("change", () => this.#saveLanguages()));
    clearTimeout(this.timer);
    if (this.pollSoon) this.timer = setTimeout(() => this.rendered && this.render(), 2500);
  }

  async #saveLanguages() {
    const el = this.element;
    const main = el.querySelector("[name='lang.main']").value;
    const second = el.querySelector("[name='lang.second']").value;
    const languages = [main, second].filter((v, i, a) => v && a.indexOf(v) === i);
    try {
      await companion.putConfig({
        whisper: { languages, mixed: el.querySelector("[name='lang.mixed']").checked },
        notes: { language: el.querySelector("[name='lang.notes']").value }
      });
      ui.notifications.info(game.i18n.localize("GS.Setup.LanguagesSaved"));
    } catch (err) {
      ui.notifications.error(err.message);
    }
  }

  static async #onCopy(_event, target) {
    await navigator.clipboard.writeText(target.dataset.text);
    ui.notifications.info(game.i18n.localize("GS.Setup.Copied"));
  }

  static async #onConnect() {
    // Open the window inside the click so the popup blocker lets it through; point it at the request after.
    const popup = window.open("about:blank", "gs-pair", POPUP);
    let req;
    try {
      req = await companion.pairRequest(game.world.title, game.user.name);
    } catch (err) {
      popup?.close();
      ui.notifications.error(err.message);
      return this.render();
    }
    const url = companion.pairPageUrl(req.id);
    if (popup) popup.location.href = url;
    this.pair = { id: req.id, url, state: "waiting" };
    this.render();
    this.#waitForApproval(req.id);
  }

  async #waitForApproval(id) {
    const deadline = Date.now() + 10 * 60 * 1000;
    while (Date.now() < deadline && this.pair?.id === id) {
      await sleep(1200);
      let reply;
      try {
        reply = await companion.pairPoll(id);
      } catch {
        continue;  // the companion restarted or blinked; keep asking
      }
      if (reply.state === "pending") continue;
      if (reply.state === "approved") {
        await setSetting("companionToken", reply.token);
        this.pair = null;
        ui.notifications.info(game.i18n.localize("GS.Setup.Connected"));
        Hooks.callAll(`${MODULE_ID}.connected`);
      } else {
        this.pair.state = reply.state;
      }
      break;
    }
    if (this.pair?.id === id && this.pair.state === "waiting") this.pair.state = "expired";
    if (this.rendered) this.render();
  }

  static async #onUseModel(_event, target) {
    const model = target.dataset.model;
    try {
      const overview = await companion.setupOverview();
      await companion.setupModel(model);
      if (!overview.whisper.choices.find(c => c.id === model)?.downloaded) await companion.setupDownload("whisper", model);
      if (!overview.embeddings.downloaded) await companion.setupDownload("embeddings");
      this.selectedModel = null;
    } catch (err) {
      ui.notifications.error(err.message);
    }
    this.render();
  }

  static async #onClaude(_event, target) {
    const action = target.dataset.action;
    try {
      if (action === "claudeRefresh") {
        await companion.claudeRefresh();
      } else {
        // Both open a window on this PC; keep checking until the sign-in lands.
        await (action === "claudeInstall" ? companion.claudeInstall() : companion.claudeLogin());
        this.waitingForClaude = true;
        ui.notifications.info(game.i18n.localize("GS.Setup.ClaudeWindow"));
      }
    } catch (err) {
      ui.notifications.error(err.message);
    }
    this.render();
  }
}
