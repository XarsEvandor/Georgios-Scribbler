import { companion } from "../companion.mjs";
import { MODULE_ID, TEMPLATES, escapeHTML, usageLabel } from "../constants.mjs";
import { JournalWriter } from "../journal-writer.mjs";
import { setting, setSetting } from "../settings.mjs";
import { describeCounts, inventoryText, resolveTargets } from "../shelf.mjs";
import { recoverWithConfirm, shelveWithConfirm } from "./shelf-app.mjs";
import { reviewAndApply, undoCorrection } from "../corrections.mjs";
import { captureScene, mapApi } from "../look.mjs";
import { applyEdit, editHtml, foundryView, planEdit, readDocuments, undoEdit } from "../sheets.mjs";

// Messages that sound like storage requests get the world and shelf inventory attached.
const SHELF_INTENT = /\b(shel(f|ve|ved|ves|ving)|unshel\w*|archiv\w*|put .{0,80}\baway|pack .{0,40}\b(up|away)|store\b|stash|recover|restore|bring .{0,80}\bback|take .{0,80}\bout)/i;

const { ApplicationV2, HandlebarsApplicationMixin } = foundry.applications.api;

/** The companion reports input, cache and output tokens separately; the window shows their sum. */
function totalUsage(u) {
  return u ? { total: (u.input ?? 0) + (u.cache_write ?? 0) + (u.cache_read ?? 0) + (u.output ?? 0) } : null;
}

export const DEFAULT_PRESETS = [
  { name: "Campaign assistant", prompt: "" },
  { name: "Rules lookup", prompt: "You answer rules questions for the game system in use, precisely and briefly. Quote the rule from the provided context when it is there and cite it. When the rules leave room for judgment, say so and suggest a quick ruling the GM can make at the table." },
  { name: "NPC improv", prompt: "You help the GM voice NPCs on the spot. For any NPC, give a name if needed, two mannerisms, what they want right now, what they know, and two or three lines of dialogue in their voice. Stay consistent with the campaign notes provided." },
  { name: "Encounter builder", prompt: "You design encounters that fit the party's level, the current location and the story so far. Give the creatures, terrain, tactics, a twist, and what changes if the party wins, loses or negotiates." },
  { name: "Session prep", prompt: "You help the GM prepare the next session. Use open threads, unresolved promises, NPC motives and the last recap from the campaign notes. Suggest scenes, hooks, and what each NPC is doing off-screen." }
];

/** The DM assistant: retrieval over campaign notes, live session context, custom system prompt. */
export class AssistantApp extends HandlebarsApplicationMixin(ApplicationV2) {
  static DEFAULT_OPTIONS = {
    id: "georgios-scribbler-assistant",
    classes: ["georgios-scribbler", "gs-assistant"],
    window: { title: "GS.Assistant.Title", icon: "fa-solid fa-hat-wizard", resizable: true },
    position: { width: 560, height: 760 },
    actions: {
      send: AssistantApp.#onSend,
      stop: AssistantApp.#onStop,
      clear: AssistantApp.#onClear,
      togglePrompt: function () { this.editingPrompt = !this.editingPrompt; this.render(); },
      savePrompt: AssistantApp.#onSavePrompt,
      savePreset: AssistantApp.#onSavePreset,
      deletePreset: AssistantApp.#onDeletePreset,
      create: AssistantApp.#onCreate,
      runAction: AssistantApp.#onRunAction,
      undoCorrection: AssistantApp.#onUndoCorrection,
      undoEdit: AssistantApp.#onUndoEdit,
      showRoute: AssistantApp.#onShowRoute
    }
  };

  static PARTS = { body: { template: `${TEMPLATES}/assistant.hbs`, scrollable: [".gs-chat"] } };

  constructor(manager, options = {}) {
    super(options);
    this.manager = manager;
    this.messages = foundry.utils.deepClone(setting("assistantHistory") ?? []);
    this.streaming = null;
    this.controller = null;
    this.editingPrompt = false;
    this.useRag = true;
    this.useLive = true;
    // A picture of the scene goes with the next question only (then it switches off again).
    this.useLook = false;
    // The open scene, its tokens and the selected tokens' sheets go with each question; the assistant may
    // read whole sheets and journals, and propose sheet edits.
    this.useSheets = true;
    this.draft = "";
  }

  get presets() {
    const saved = setting("assistantPresets");
    return saved?.length ? saved : DEFAULT_PRESETS;
  }

  async _prepareContext() {
    const prompt = setting("assistantPrompt");
    const messages = [];
    for (const m of this.messages) {
      let html;
      if (m.auto) {
        // What Foundry sent back by itself (a route Map Maker measured, documents read): folded, it is long.
        const icon = m.kind === "read" ? "fa-book-open" : "fa-map-location-dot";
        html = `<details class="gs-auto"><summary><i class="fa-solid ${icon}"></i> ${escapeHTML(m.note ?? "")}</summary><pre>${escapeHTML(m.content)}</pre></details>`
          + (m.drawn ? `<a class="gs-show-route" data-action="showRoute"><i class="fa-solid fa-route"></i> ${escapeHTML(game.i18n.localize("GS.Map.Show"))}</a>` : "");
      } else if (m.role === "assistant") {
        const asked = !m.content?.replace(/```(map-route|foundry-read)[\s\S]*?```/g, "").trim() && m.requests?.length;
        const read = m.requests?.find(r => r.type === "read");
        html = !asked ? await foundry.applications.ux.TextEditor.implementation.enrichHTML(m.html ?? escapeHTML(m.content))
          : read ? `<p class="gs-meta"><i class="fa-solid fa-book-open"></i> ${escapeHTML(game.i18n.format("GS.Read.Reading", { names: read.documents.map(d => d.name ?? d.uuid).join(", ") }))}</p>`
          : `<p class="gs-meta"><i class="fa-solid fa-ruler"></i> ${escapeHTML(game.i18n.localize("GS.Map.Measuring"))}</p>`;
      } else {
        html = escapeHTML(m.content).replace(/\n/g, "<br>")
          + (m.look ? `<span class="gs-meta gs-look"><i class="fa-solid fa-camera"></i> ${escapeHTML(game.i18n.format("GS.Look.Note", { scene: m.look }))}</span>` : "");
      }
      messages.push({
        ...m,
        html,
        proposals: (m.proposals ?? []).map((p, i) => ({ ...p, index: i })),
        actions: (m.actions ?? []).map((a, i) => ({
          ...a, index: i, recover: a.action === "recover", correct: a.action === "correct", edit: a.action === "edit",
          editHtml: a.action === "edit" ? editHtml(a.plan) : "",
          canApply: a.action !== "edit" || !!a.plan?.rows?.some(r => !r.why),
          label: game.i18n.localize(a.action === "edit" ? "GS.Edit.Apply" : a.action === "correct" ? "GS.Correct.Review" : a.action === "recover" ? "GS.Shelf.ActionRecover" : "GS.Shelf.ActionShelve"),
          undoLabel: game.i18n.localize("GS.Correct.Undo"), undoneLabel: game.i18n.localize("GS.Correct.Undone")
        }))
      });
    }
    return {
      messages, streaming: this.streaming, editingPrompt: this.editingPrompt, prompt,
      presets: this.presets.map((p, i) => ({ ...p, index: i, selected: p.prompt === prompt })),
      useRag: this.useRag, useLive: this.useLive, recording: !!this.manager.active.recording,
      useLook: this.useLook, canLook: !!globalThis.canvas?.ready && !!canvas.scene, useSheets: this.useSheets,
      draft: this.draft, busy: !!this.controller
    };
  }

  _onRender(context, options) {
    super._onRender(context, options);
    const el = this.element;
    const input = el.querySelector("[name=question]");
    input?.addEventListener("input", e => { this.draft = e.target.value; });
    input?.addEventListener("keydown", e => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        AssistantApp.#onSend.call(this);
      }
    });
    el.querySelector("[name=useRag]")?.addEventListener("change", e => { this.useRag = e.target.checked; });
    el.querySelector("[name=useLive]")?.addEventListener("change", e => { this.useLive = e.target.checked; });
    el.querySelector("[name=useLook]")?.addEventListener("change", e => { this.useLook = e.target.checked; });
    el.querySelector("[name=useSheets]")?.addEventListener("change", e => { this.useSheets = e.target.checked; });
    el.querySelector("[name=preset]")?.addEventListener("change", async e => {
      const preset = this.presets[Number(e.target.value)];
      if (preset) await setSetting("assistantPrompt", preset.prompt);
      this.render();
    });
    const chat = el.querySelector(".gs-chat");
    if (chat) chat.scrollTop = chat.scrollHeight;
    if (!this.editingPrompt) input?.focus();
  }

  async #persist() {
    await setSetting("assistantHistory", this.messages.slice(-40));
  }

  static async #onSend() {
    const question = (this.draft ?? "").trim();
    if (!question || this.controller) return;
    this.draft = "";
    // "Look": a picture of the scene the GM is looking at goes with this question.
    let images = [];
    let look = null;
    if (this.useLook) {
      this.useLook = false;
      try {
        const shot = await captureScene();
        images = [{ media_type: shot.media_type, data: shot.data }];
        look = shot.scene;
      } catch (err) {
        ui.notifications.warn(err.message);
      }
    }
    this.messages.push({ role: "user", content: question, ...(look ? { look } : {}) });
    await this.#ask(question, images, true);
  }

  /**
   * One answer from the assistant, streamed in. When it asks for a route (and this was the GM's own
   * question), Map Maker measures it and the route goes back to the assistant by itself, once, with
   * a picture of the way; the assistant answers from that.
   */
  async #ask(question, images, followUp) {
    this.streaming = { text: "" };
    this.controller = new AbortController();
    this.render();

    const inventory = SHELF_INTENT.test(question) ? await inventoryText().catch(() => "") : "";
    const payload = {
      inventory,
      world_id: game.world.id,
      world_title: game.world.title,
      system: game.system.id,
      system_prompt: setting("assistantPrompt") || "",
      messages: this.messages.filter(m => m.content).slice(-12).map(m => ({ role: m.role, content: m.content })),
      use_rag: this.useRag,
      use_live: this.useLive && !!this.manager.active.recording,
      session_id: this.manager.active.sessionId ?? null,
      images,
      map: !!mapApi(),
      // What "here" means: the town of the scene the GM has open (Map Maker knows).
      map_here: mapApi()?.here?.() ?? "",
      // The way drawn on the world map now (the GM may have clicked it there).
      map_drawn: mapApi()?.drawnRoute?.() ?? "",
      sheets: this.useSheets,
      foundry_view: this.useSheets ? foundryView(question) : "",
      gm: true
    };
    let route = null;
    let read = null;
    const repaint = foundry.utils.throttle(() => {
      const el = this.element?.querySelector(".gs-streaming .gs-text");
      if (el) {
        el.textContent = this.streaming?.text ?? "";
        el.closest(".gs-chat").scrollTop = 1e9;
      }
    }, 100);
    try {
      let final = null;
      await companion.chat(payload, {
        signal: this.controller.signal,
        onText: t => { this.streaming.text += t; repaint(); },
        onSources: s => { this.streaming.sources = s; },
        onDone: d => { final = d; }
      }).then(r => { final ??= r.done; });
      const actions = final?.actions ?? [];
      // A sheet edit shows what changes before the GM applies it: the values now and after.
      for (const a of actions.filter(x => x.action === "edit")) a.plan = await planEdit(a).catch(err => ({ error: err.message, rows: [] }));
      this.messages.push({
        role: "assistant", content: this.streaming.text, html: final?.html, proposals: final?.proposals ?? [], actions,
        requests: final?.requests ?? [], sources: this.streaming.sources ?? [], tokens: usageLabel(totalUsage(final?.usage))
      });
      if (followUp) {
        route = (final?.requests ?? []).find(r => r.type === "route") ?? null;
        read = (final?.requests ?? []).find(r => r.type === "read") ?? null;
      }
    } catch (err) {
      if (err.name !== "AbortError") {
        this.messages.push({ role: "assistant", content: "", html: `<p class="gs-error">${escapeHTML(err.message)}</p>` });
      } else if (this.streaming.text) {
        this.messages.push({ role: "assistant", content: this.streaming.text });
      }
    } finally {
      this.streaming = null;
      this.controller = null;
      await this.#persist();
      this.render();
    }
    if (read) {
      // Foundry reads the sheets and journals the assistant asked for and sends them back, once.
      const docs = await readDocuments(read.documents).catch(err => ({ text: err.message, names: [] }));
      this.messages.push({
        role: "user", auto: true, kind: "read",
        note: docs.names.length ? game.i18n.format("GS.Read.Sent", { names: docs.names.join(", ") }) : game.i18n.localize("GS.Read.None"),
        content: `<foundry_documents>\n${docs.text}\n</foundry_documents>\nAnswer my question above with this.`
      });
      return this.#ask("", [], false);
    }
    const map = route && mapApi();
    if (!map) return;
    // Map Maker also draws the way on its world map, replacing the way drawn before.
    const via = route.via ?? [];
    const measured = await map.route({ from: route.from, to: route.to, via, land: !!route.land, draw: true }).catch(err => ({ found: false, text: err.message }));
    const note = via.length
      ? game.i18n.format("GS.Map.MeasuredVia", { from: route.from, to: route.to, via: via.join(", ") })
      : game.i18n.format("GS.Map.Measured", { from: route.from, to: route.to });
    this.messages.push({
      role: "user", auto: true, drawn: measured.drawn?.name ?? null,
      note: measured.drawn ? `${note} ${game.i18n.localize("GS.Map.AndDrawn")}` : note,
      content: `<map_route>\n${measured.text ?? ""}\n</map_route>\nAnswer my question above with this.`
    });
    await this.#ask("", measured.image ? [measured.image] : [], false);
  }

  static #onStop() {
    this.controller?.abort();
  }

  static async #onClear() {
    this.messages = [];
    await this.#persist();
    this.render();
  }

  static async #onSavePrompt() {
    const value = this.element.querySelector("[name=systemPrompt]").value;
    await setSetting("assistantPrompt", value);
    this.editingPrompt = false;
    this.render();
  }

  static async #onSavePreset() {
    const value = this.element.querySelector("[name=systemPrompt]").value;
    const name = this.element.querySelector("[name=presetName]").value.trim();
    if (!name) return ui.notifications.warn(game.i18n.localize("GS.Assistant.NeedPresetName"));
    const presets = [...this.presets.filter(p => p.name !== name), { name, prompt: value }];
    await setSetting("assistantPresets", presets);
    await setSetting("assistantPrompt", value);
    this.editingPrompt = false;
    this.render();
  }

  static async #onDeletePreset() {
    const prompt = setting("assistantPrompt");
    const presets = this.presets.filter(p => p.prompt !== prompt);
    await setSetting("assistantPresets", presets.length ? presets : DEFAULT_PRESETS);
    await setSetting("assistantPrompt", "");
    this.render();
  }

  /** A shelve/recover request the assistant proposed: resolve it, confirm, run it. */
  static async #onRunAction(_event, target) {
    const msg = this.messages[Number(target.dataset.message)];
    const action = msg?.actions?.[Number(target.dataset.index)];
    if (!action || action.done) return;
    if (action.action === "edit") {
      // The card already shows every change; Apply writes them, Undo puts them back.
      try {
        action.undo = await applyEdit(action.plan);
        action.done = game.i18n.localize("GS.Edit.Applied");
        await this.#persist();
      } catch (err) {
        ui.notifications.error(err.message);
      }
      return this.render();
    }
    if (action.action === "correct") {
      // Every change is shown, record by record, before anything is written.
      try {
        const result = await reviewAndApply(action);
        if (result) {
          action.done = result.label;
          action.correction = result.id;
          await this.#persist();
        }
      } catch (err) {
        ui.notifications.error(err.message);
      }
      return this.render();
    }
    const rag = game.modules.get(MODULE_ID).api?.rag;
    const { items, missing } = await resolveTargets(action);
    if (missing.length) ui.notifications.warn(game.i18n.format("GS.Shelf.NotFound", { names: missing.join(", ") }));
    const result = action.action === "recover"
      ? await recoverWithConfirm(items, { rag })
      : await shelveWithConfirm(items, { rag });
    if (result) {
      action.done = describeCounts(result.byType) || "nothing";
      await this.#persist();
    }
    this.render();
  }

  /** Undoes an applied correction everywhere it reached. */
  /** Opens the world map on the way Map Maker drew. */
  static async #onShowRoute() {
    const map = mapApi();
    if (!map?.showRoute || !(await map.showRoute())) ui.notifications.warn(game.i18n.localize("GS.Map.NoRoute"));
  }

  /** Puts a sheet back the way it was before an edit the assistant made. */
  static async #onUndoEdit(_event, target) {
    const msg = this.messages[Number(target.dataset.message)];
    const action = msg?.actions?.[Number(target.dataset.index)];
    if (!action?.undo || action.undone) return;
    try {
      await undoEdit(action.undo);
      action.undone = true;
      await this.#persist();
    } catch (err) {
      ui.notifications.error(err.message);
    }
    this.render();
  }

  static async #onUndoCorrection(_event, target) {
    const msg = this.messages[Number(target.dataset.message)];
    const action = msg?.actions?.[Number(target.dataset.index)];
    if (!action?.correction || action.undone) return;
    const ok = await foundry.applications.api.DialogV2.confirm({
      window: { title: game.i18n.localize("GS.Correct.Undo") },
      content: `<p>${escapeHTML(game.i18n.localize("GS.Correct.UndoConfirm"))}</p>`,
      rejectClose: false
    });
    if (!ok) return;
    try {
      await undoCorrection(action.correction);
      action.undone = true;
      await this.#persist();
    } catch (err) {
      ui.notifications.error(err.message);
    }
    this.render();
  }

  static async #onCreate(_event, target) {
    const msg = this.messages[Number(target.dataset.message)];
    const proposal = msg?.proposals?.[Number(target.dataset.index)];
    if (!proposal) return;
    try {
      const entry = await JournalWriter.createFromAssistant(proposal);
      proposal.created = entry.uuid;
      await this.#persist();
      entry.sheet.render(true);
    } catch (err) {
      ui.notifications.error(err.message);
    }
    this.render();
  }
}

export function openAssistant(manager) {
  const existing = foundry.applications.instances.get("georgios-scribbler-assistant");
  if (existing) return existing.bringToFront?.() ?? existing.render(true);
  return new AssistantApp(manager).render(true);
}

