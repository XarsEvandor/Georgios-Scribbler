import { companion } from "../companion.mjs";
import { MODULE_ID, TEMPLATES, escapeHTML, formatTokens, usageLabel } from "../constants.mjs";
import { JournalWriter } from "../journal-writer.mjs";
import { MicRecorder } from "../recorder.mjs";
import { setting } from "../settings.mjs";

const { ApplicationV2, HandlebarsApplicationMixin, DialogV2 } = foundry.applications.api;

const USAGE_TASKS = { notes: "Notes", assistant: "Assistant questions", test: "Test" };

const STATE_LABELS = {
  recording: "Recording", paused: "Paused", declined: "Declined", denied: "Mic blocked",
  insecure: "Needs HTTPS", unsupported: "Browser unsupported", error: "Error", off: "Not recording"
};
const STATUS_LABELS = {
  recording: "Recording", stopped: "Recorded", transcribing: "Transcribing", transcribed: "Transcribed",
  generating: "Writing notes", ready: "Notes ready", published: "Published", error: "Error"
};

/** The GM's control room: record, process, publish, review. */
export class ControlPanel extends HandlebarsApplicationMixin(ApplicationV2) {
  static DEFAULT_OPTIONS = {
    id: "georgios-scribbler-panel",
    classes: ["georgios-scribbler", "gs-panel"],
    window: { title: "GS.Panel.Title", icon: "fa-solid fa-feather-pointed", resizable: true },
    position: { width: 600, height: 720 },
    actions: {
      start: ControlPanel.#onStart,
      stop: ControlPanel.#onStop,
      process: ControlPanel.#onProcess,
      notesOnly: ControlPanel.#onNotesOnly,
      publish: ControlPanel.#onPublish,
      review: ControlPanel.#onReview,
      openJournal: ControlPanel.#onOpenJournal,
      deleteSession: ControlPanel.#onDelete,
      settings: () => Hooks.callAll(`${MODULE_ID}.openSettings`),
      assistant: () => Hooks.callAll(`${MODULE_ID}.openAssistant`),
      refresh: function () { this.render(); },
      toggleLoopback: ControlPanel.#onToggleLoopback,
      mic: () => Hooks.callAll(`${MODULE_ID}.openMic`),
      setup: () => Hooks.callAll(`${MODULE_ID}.openSetup`)
    }
  };

  static PARTS = {
    body: { template: `${TEMPLATES}/control-panel.hbs`, scrollable: [".gs-scroll"] }
  };

  constructor(manager, options = {}) {
    super(options);
    this.manager = manager;
    this.gmContext = "";
    this.newTitle = "";
    this._hook = Hooks.on(`${MODULE_ID}.changed`, foundry.utils.debounce(() => this.rendered && this.render(), 800));
  }

  async close(options) {
    Hooks.off(`${MODULE_ID}.changed`, this._hook);
    return super.close(options);
  }

  async _prepareContext() {
    const ctx = { companion: { ok: false }, sessions: [], active: null, devices: [], liveLines: [] };
    try {
      const health = await companion.health();
      ctx.companion = { ok: true, paired: health.paired, version: health.version };
    } catch (err) {
      ctx.companion = { ok: false, error: err.message };
    }

    const a = this.manager.active;
    if (a.recording) {
      const rows = [];
      for (const user of game.users) {
        if (!user.active && !this.manager.participants.has(user.id)) continue;
        const p = this.manager.participants.get(user.id) ?? {};
        const age = p.lastChunkAt ? Math.round((Date.now() - p.lastChunkAt) / 1000) : null;
        rows.push({
          name: user.name, character: user.isGM ? "GM" : (user.character?.name ?? ""), active: user.active,
          state: STATE_LABELS[p.state] ?? (user.active ? "Waiting" : "Offline"),
          stateClass: p.state ?? "waiting", message: p.message ?? "", device: p.device ?? "",
          lastChunk: age === null ? "-" : `${age}s ago`, stale: age !== null && age > 20 && p.state === "recording",
          kb: p.bytes ? Math.round(p.bytes / 1024) : 0
        });
      }
      const minutes = Math.floor((Date.now() - (a.startedAt ?? Date.now())) / 60000);
      ctx.active = { ...a, rows, minutes, isMine: a.gmUserId === game.user.id, loopback: this.manager.loopback ?? false };
      ctx.liveLines = this.manager.live?.lines.slice(-12) ?? [];
      // How far the companion has transcribed (and deleted) the audio so far.
      try {
        const view = await companion.getSession(a.sessionId);
        const t = view.transcription;
        if (t) {
          const ts = s => new Date(Math.max(0, s) * 1000).toISOString().slice(11, 19);
          ctx.active.transcribed = ts(t.transcribed_s);
          ctx.active.received = ts(t.received_s);
          ctx.active.pace = setting("liveTranscript") ? "live, about every 30 seconds" : "every few minutes";
        }
      } catch {
        // The companion is unreachable; the participant table still shows what the GM's browser knows.
      }
    }

    if (ctx.companion.ok && ctx.companion.paired) {
      try {
        const sessions = await companion.listSessions(game.world.id);
        ctx.sessions = sessions.reverse().map(s => {
          const watched = this.manager.watched.get(s.id);
          const view = watched?.status && watched.status !== s.status ? s : (watched ?? s);
          const busy = ["transcribing", "generating"].includes(view.status) || view.queue_position !== null;
          return {
            id: view.id, number: view.number, date: view.date, title: view.title || "Untitled",
            status: STATUS_LABELS[view.status] ?? view.status, statusClass: view.status, error: view.error,
            pct: Math.round((view.progress?.pct ?? 0) * 100), message: view.progress?.message ?? "", busy,
            canProcess: !busy && view.status !== "recording" && !view.audio_purged,
            canNotes: !busy && view.has_transcript,
            canPublish: !busy && view.has_journal,
            canReview: view.has_journal && !!JournalWriter.findSessionJournal(view.id),
            journalUuid: JournalWriter.findSessionJournal(view.id)?.uuid ?? null,
            tracks: Object.keys(view.tracks ?? {}).length,
            sizeMb: (Object.values(view.tracks ?? {}).reduce((n, t) => n + t.bytes, 0) / 1048576).toFixed(1),
            purged: view.audio_purged,
            tokens: usageLabel(view.usage?.all),
            tokensDetail: Object.entries(view.usage ?? {}).filter(([k]) => k !== "all")
              .map(([k, t]) => `${USAGE_TASKS[k] ?? k}: ${formatTokens(t.total)} in ${t.calls} call${t.calls === 1 ? "" : "s"}`).join(", ")
          };
        });
      } catch (err) {
        ctx.sessionsError = err.message;
      }
    }

    ctx.myMic = MicRecorder.lastLabel;
    ctx.secure = window.isSecureContext;
    ctx.gmContext = this.gmContext;
    ctx.newTitle = this.newTitle;
    return ctx;
  }

  _onRender(context, options) {
    super._onRender(context, options);
    const el = this.element;
    el.querySelector("[name=gmContext]")?.addEventListener("input", e => { this.gmContext = e.target.value; });
    el.querySelector("[name=title]")?.addEventListener("input", e => { this.newTitle = e.target.value; });
  }

  static async #onStart() {
    try {
      await this.manager.start({ title: this.newTitle });
      this.newTitle = "";
    } catch (err) {
      ui.notifications.error(err.message);
    }
    this.render();
  }

  static async #onStop() {
    const ok = await DialogV2.confirm({
      window: { title: game.i18n.localize("GS.Panel.StopTitle") },
      content: `<p>${game.i18n.localize("GS.Panel.StopBody")}</p>`
    });
    if (!ok) return;
    try {
      const view = await this.manager.stop();
      if (view) {
        const go = await DialogV2.confirm({
          window: { title: game.i18n.localize("GS.Panel.ProcessNowTitle") },
          content: `<p>${game.i18n.localize("GS.Panel.ProcessNowBody")}</p>`
        });
        if (go) await this.manager.process(view.id, { gmContext: this.gmContext });
      }
    } catch (err) {
      ui.notifications.error(err.message);
    }
    this.render();
  }

  static async #onProcess(_event, target) {
    try {
      await this.manager.process(target.dataset.id, { gmContext: this.gmContext });
    } catch (err) {
      ui.notifications.error(err.message);
    }
    this.render();
  }

  static async #onNotesOnly(_event, target) {
    try {
      await this.manager.process(target.dataset.id, { steps: ["notes"], gmContext: this.gmContext });
    } catch (err) {
      ui.notifications.error(err.message);
    }
    this.render();
  }

  static async #onPublish(_event, target) {
    const id = target.dataset.id;
    const existing = JournalWriter.findSessionJournal(id);
    if (existing) {
      const ok = await DialogV2.confirm({
        window: { title: game.i18n.localize("GS.Panel.RepublishTitle") },
        content: `<p>${game.i18n.format("GS.Panel.RepublishBody", { name: escapeHTML(existing.name) })}</p>`
      });
      if (!ok) return;
    }
    try {
      await this.manager.publish(id, { overwrite: !!existing });
    } catch (err) {
      ui.notifications.error(err.message);
    }
    this.render();
  }

  static #onReview(_event, target) {
    Hooks.callAll(`${MODULE_ID}.openReview`, target.dataset.id);
  }

  static async #onOpenJournal(_event, target) {
    const doc = await fromUuid(target.dataset.uuid);
    doc?.sheet.render(true);
  }

  static async #onDelete(_event, target) {
    const ok = await DialogV2.confirm({
      window: { title: game.i18n.localize("GS.Panel.DeleteTitle") },
      content: `<p>${game.i18n.localize("GS.Panel.DeleteBody")}</p>`
    });
    if (!ok) return;
    await companion.deleteSession(target.dataset.id).catch(err => ui.notifications.error(err.message));
    this.render();
  }

  static async #onToggleLoopback() {
    try {
      await this.manager.setLoopback(!this.manager.loopback);
    } catch (err) {
      ui.notifications.error(err.message);
    }
    this.render();
  }
}
