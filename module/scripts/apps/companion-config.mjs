import { companion } from "../companion.mjs";
import { MODULE_ID, TEMPLATES } from "../constants.mjs";

const { ApplicationV2, HandlebarsApplicationMixin } = foundry.applications.api;

const PROVIDER_FIELDS = {
  claude_cli: [
    { key: "model", label: "Model", hint: "opus, sonnet, haiku, fable, or a full model id", type: "text" },
    { key: "effort", label: "Effort", hint: "Optional: low, medium, high, xhigh, max", type: "text" },
    { key: "binary", label: "Claude CLI path", hint: "Leave empty to find Claude Code automatically", type: "text" }
  ],
  anthropic: [
    { key: "api_key", label: "API key", type: "password" },
    { key: "model", label: "Model", hint: "claude-opus-5-5, claude-sonnet-5-5, claude-haiku-5-5", type: "text" },
    { key: "effort", label: "Effort", hint: "Optional: low, medium, high, xhigh, max", type: "text" }
  ],
  openai_compat: [
    { key: "base_url", label: "Base URL", hint: "Ollama: http://127.0.0.1:11434/v1 · LM Studio: http://127.0.0.1:1234/v1", type: "text" },
    { key: "model", label: "Model", type: "text" },
    { key: "api_key", label: "API key", hint: "Only if the server needs one", type: "password" },
    { key: "context", label: "Context window (tokens)", type: "number" }
  ],
  llama_server: [
    { key: "model_path", label: "GGUF model file", hint: "Full path, e.g. D:\\models\\qwen3-14b-q4_k_m.gguf", type: "text" },
    { key: "server_binary", label: "llama-server path", hint: "Leave empty if llama-server is on PATH", type: "text" },
    { key: "context", label: "Context window (tokens)", type: "number" },
    { key: "gpu_layers", label: "GPU layers", type: "number" },
    { key: "port", label: "Port", type: "number" }
  ]
};

const TYPE_LABELS = {
  claude_cli: "Claude subscription (Claude Code)",
  anthropic: "Anthropic API key",
  openai_compat: "OpenAI-compatible server",
  llama_server: "Local model file (GGUF)"
};

/** Edits the companion's config. Secrets go straight to the companion and never into Foundry settings. */
export class CompanionConfig extends HandlebarsApplicationMixin(ApplicationV2) {
  static DEFAULT_OPTIONS = {
    id: "georgios-scribbler-config",
    tag: "form",
    classes: ["georgios-scribbler", "gs-config"],
    window: { title: "GS.Config.Title", icon: "fa-solid fa-server", resizable: true },
    position: { width: 640, height: 760 },
    form: { handler: CompanionConfig.#onSubmit, closeOnSubmit: false, submitOnChange: false },
    actions: {
      test: CompanionConfig.#onTest,
      addProvider: CompanionConfig.#onAddProvider,
      removeProvider: CompanionConfig.#onRemoveProvider,
      pdfs: CompanionConfig.#onPdfs
    }
  };

  static PARTS = { body: { template: `${TEMPLATES}/companion-config.hbs`, scrollable: [".gs-scroll"] } };

  constructor(options = {}) {
    super(options);
    this.config = null;
    this.error = null;
    this.tests = {};
  }

  async _prepareContext() {
    try {
      this.config ??= await companion.getConfig();
      this.languages ??= await companion.request("GET", "/languages");
      this.error = null;
    } catch (err) {
      this.error = err.message;
    }
    const cfg = this.config;
    const providers = cfg ? Object.entries(cfg.providers).map(([name, p]) => ({
      name, type: p.type, typeLabel: TYPE_LABELS[p.type] ?? p.type, test: this.tests[name],
      fields: (PROVIDER_FIELDS[p.type] ?? []).map(f => ({ ...f, value: p[f.key] ?? "", path: `providers.${name}.${f.key}` }))
    })) : [];
    const names = providers.map(p => p.name);
    const tasks = cfg ? ["notes", "assistant", "live"].map(task => ({
      task, label: game.i18n.localize(`GS.Config.Task.${task}`),
      options: names.map(n => ({ value: n, selected: cfg.tasks[task] === n }))
    })) : [];
    return {
      error: this.error, cfg, providers, tasks,
      typeOptions: Object.entries(TYPE_LABELS).map(([value, label]) => ({ value, label })),
      url: game.settings.get(MODULE_ID, "companionUrl"),
      pdfFolders: (cfg?.rag?.pdf_folders ?? []).join("\n"),
      lang: this.#languageContext(cfg)
    };
  }

  #languageContext(cfg) {
    if (!cfg) return null;
    const current = cfg.whisper.languages?.length ? cfg.whisper.languages : (cfg.whisper.language ? [cfg.whisper.language] : []);
    const options = selected => (this.languages ?? []).map(l => ({
      value: l.code, label: l.native === l.name ? l.name : `${l.native} (${l.name})`, selected: l.code === selected
    }));
    return {
      main: options(current[0]), second: options(current[1]), notes: options(cfg.notes?.language ?? ""),
      mixed: cfg.whisper.mixed ?? true
    };
  }

  #collect() {
    const data = new foundry.applications.ux.FormDataExtended(this.element).object;
    const out = foundry.utils.expandObject(data);
    const cfg = foundry.utils.deepClone(this.config);
    for (const [name, values] of Object.entries(out.providers ?? {})) {
      for (const [k, v] of Object.entries(values)) {
        cfg.providers[name][k] = typeof v === "number" ? v : (v ?? "");
      }
    }
    Object.assign(cfg.tasks, out.tasks ?? {});
    Object.assign(cfg.whisper, {
      model: out.whisper?.model || cfg.whisper.model,
      live_batch_seconds: Number(out.whisper?.live_batch_seconds) || cfg.whisper.live_batch_seconds,
      rolling_minutes: Number(out.whisper?.rolling_minutes) || cfg.whisper.rolling_minutes,
      language: null,
      languages: [out.lang?.main, out.lang?.second].filter((c, i, a) => c && a.indexOf(c) === i),
      mixed: !!out.lang?.mixed
    });
    cfg.notes = { ...(cfg.notes ?? {}), language: out.lang?.notes || "" };
    cfg.retention.keep_raw_audio = !!out.retention?.keep_raw_audio;
    cfg.capture.loopback_process = out.capture?.loopback_process || cfg.capture.loopback_process;
    cfg.rag.pdf_folders = String(out.rag?.pdf_folders ?? "").split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    cfg.assistant.live_context_minutes = Number(out.assistant?.live_context_minutes) || cfg.assistant.live_context_minutes;
    return cfg;
  }

  static async #onSubmit() {
    try {
      this.config = await companion.putConfig(this.#collect());
      ui.notifications.info(game.i18n.localize("GS.Config.Saved"));
    } catch (err) {
      ui.notifications.error(err.message);
    }
    this.render();
  }

  static async #onTest(_event, target) {
    const name = target.dataset.name;
    try {
      this.config = await companion.putConfig(this.#collect());
      this.tests[name] = { pending: true };
      this.render();
      const r = await companion.testProvider(name);
      this.tests[name] = { ok: true, text: `${r.text} (${r.seconds}s)` };
    } catch (err) {
      this.tests[name] = { ok: false, text: err.message };
    }
    this.render();
  }

  static async #onAddProvider() {
    const type = this.element.querySelector("[name=newType]").value;
    let name = this.element.querySelector("[name=newName]").value.trim().replace(/[^A-Za-z0-9_-]/g, "");
    if (!name) return ui.notifications.warn(game.i18n.localize("GS.Config.NeedName"));
    this.config = this.#collect();
    if (this.config.providers[name]) return ui.notifications.warn(game.i18n.localize("GS.Config.NameTaken"));
    const defaults = { claude_cli: { model: "opus" }, anthropic: { model: "claude-opus-5-5", api_key: "" },
      openai_compat: { base_url: "http://127.0.0.1:11434/v1", model: "", api_key: "", context: 8192 },
      llama_server: { model_path: "", server_binary: "", context: 16384, gpu_layers: 99, port: 8766 } };
    this.config.providers[name] = { type, ...defaults[type] };
    this.render();
  }

  static #onRemoveProvider(_event, target) {
    this.config = this.#collect();
    const name = target.dataset.name;
    if (Object.values(this.config.tasks).includes(name)) {
      return ui.notifications.warn(game.i18n.localize("GS.Config.InUse"));
    }
    delete this.config.providers[name];
    this.render();
  }

  static async #onPdfs() {
    try {
      this.config = await companion.putConfig(this.#collect());
      const r = await companion.ragIngestPdfs(game.world.id);
      ui.notifications.info(game.i18n.format("GS.Config.PdfsQueued", { count: r.files ?? 0 }));
    } catch (err) {
      ui.notifications.error(err.message);
    }
  }
}
