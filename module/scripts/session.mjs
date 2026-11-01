import { companion, CompanionError } from "./companion.mjs";
import { MODULE_ID, SOCKET, base64ToBytes, bufferToBase64, escapeHTML, log, sleep } from "./constants.mjs";
import { buildContext } from "./context.mjs";
import { JournalWriter } from "./journal-writer.mjs";
import { MicRecorder } from "./recorder.mjs";
import { setting, setSetting } from "./settings.mjs";
import { Indicator } from "./indicator.mjs";

const MAX_QUEUED_BYTES = 150 * 1024 * 1024;
const CLOCK_SYNC_INTERVAL = 120_000;

/** GM side: sends chunks to the companion in order, retrying while it is unreachable. */
class UploadQueue {
  constructor() {
    this.items = [];
    this.bytes = 0;
    this.running = false;
    this.failures = 0;
    this.warned = false;
  }

  push(item) {
    this.items.push(item);
    this.bytes += item.data.byteLength;
    while (this.bytes > MAX_QUEUED_BYTES && this.items.length) {
      const dropped = this.items.shift();
      this.bytes -= dropped.data.byteLength;
      ui.notifications.error(game.i18n.localize("GS.Errors.UploadBacklog"));
    }
    this.#drain();
  }

  get idle() {
    return !this.running && this.items.length === 0;
  }

  async #drain() {
    if (this.running) return;
    this.running = true;
    while (this.items.length) {
      const it = this.items[0];
      try {
        await companion.uploadChunk(it.sessionId, it.trackId, it.segmentId, it.seq, it.startMs, it.mime, it.data);
        this.items.shift();
        this.bytes -= it.data.byteLength;
        this.failures = 0;
        this.warned = false;
      } catch (err) {
        if (err instanceof CompanionError && [400, 401, 404, 409, 413].includes(err.status)) {
          log("chunk rejected", err.status, err.message);
          this.items.shift();
          this.bytes -= it.data.byteLength;
          continue;
        }
        this.failures++;
        if (!this.warned) {
          ui.notifications.warn(game.i18n.localize("GS.Errors.UploadRetrying"));
          this.warned = true;
        }
        await sleep(Math.min(30_000, 1000 * 2 ** Math.min(this.failures, 5)));
      }
    }
    this.running = false;
  }

  async flush(timeoutMs = 20_000) {
    const end = Date.now() + timeoutMs;
    while (!this.idle && Date.now() < end) await sleep(250);
    return this.idle;
  }
}

export class SessionManager {
  constructor() {
    this.recorder = null;
    this.joinedSession = null;      // the session this client is recording into
    this.localState = "off";
    this.participants = new Map();  // GM: userId -> {state, message, lastChunkAt, bytes}
    this.clock = new Map();         // GM: userId -> {offset, rtt}
    this.knownTracks = new Set();   // GM: tracks registered with the companion
    this.uploads = new UploadQueue();
    this.watched = new Map();       // GM: sessionId -> latest session view while processing
    this.indicator = new Indicator(this);
    this.syncTimer = null;
  }

  get active() {
    return setting("activeSession") ?? {};
  }

  get isRecordingGM() {
    const a = this.active;
    return game.user.isGM && a.recording && a.gmUserId === game.user.id;
  }

  init() {
    game.socket.on(SOCKET, msg => this.#onMessage(msg).catch(err => log("socket handler failed", err)));
  }

  async ready() {
    this.indicator.render();
    if (game.user.isGM) {
      await this.#resumeIfNeeded();
      this.#resumeWatching();
    } else {
      await this.onActiveChanged(this.active);
    }
  }

  #emit(msg) {
    game.socket.emit(SOCKET, msg);
  }

  #changed() {
    Hooks.callAll(`${MODULE_ID}.changed`, this);
    this.indicator.render();
  }

  // ---------------------------------------------------------------- GM ---

  #participantFor(user) {
    return {
      track_id: user.id,
      user_id: user.id,
      user_name: user.name,
      character_name: user.isGM ? "" : (user.character?.name ?? ""),
      is_gm: user.isGM,
      source: "browser"
    };
  }

  async start({ title = "", number = null } = {}) {
    if (!game.user.isGM || this.active.recording) return;
    const players = game.users.filter(u => u.active || !u.isGM).map(u => this.#participantFor(u));
    // Names Whisper should spell right; the companion transcribes during the session, so it needs them now.
    const { glossary } = await buildContext();
    const session = await companion.createSession({
      world_id: game.world.id, world_title: game.world.title, title, number, participants: players,
      live: !!setting("liveTranscript"), glossary
    });
    players.forEach(p => this.knownTracks.add(p.track_id));
    this.participants.clear();
    await setSetting("activeSession", {
      sessionId: session.id, number: session.number, gmUserId: game.user.id, recording: true,
      startedAt: session.started_at
    });
    await this.#startLocal(session.id);
    this.#startLive(session.id);
    this.#syncClocks();
    this.syncTimer = setInterval(() => this.#syncClocks(), CLOCK_SYNC_INTERVAL);
    ui.notifications.info(game.i18n.format("GS.Notify.Started", { number: session.number }));
    this.#changed();
    return session;
  }

  async stop() {
    if (!this.isRecordingGM) return;
    const { sessionId } = this.active;
    clearInterval(this.syncTimer);
    this.#stopLive();
    this.loopback = false;
    this.recorder?.stop();
    this.recorder = null;
    await setSetting("activeSession", { ...this.active, recording: false });
    // Players flush their last chunk when they see the stop; give it a moment to arrive.
    ui.notifications.info(game.i18n.localize("GS.Notify.Stopping"));
    await sleep(7000);
    await this.uploads.flush();
    const view = await companion.stopSession(sessionId);
    await setSetting("activeSession", { lastSessionId: sessionId });
    this.joinedSession = null;
    this.localState = "off";
    this.watched.set(sessionId, view);
    this.#changed();
    return view;
  }

  async #startLocal(sessionId) {
    this.joinedSession = sessionId;
    this.recorder = new MicRecorder({
      onChunk: chunk => this.#queueChunk(sessionId, game.user.id, chunk, chunk.startMs),
      onState: (state, message, device) => {
        this.localState = state;
        this.participants.set(game.user.id, { ...this.participants.get(game.user.id), state, message, device });
        this.#changed();
      }
    });
    await this.recorder.start();
  }

  async #resumeIfNeeded() {
    const a = this.active;
    if (!a.recording || a.gmUserId !== game.user.id) return;
    try {
      const view = await companion.getSession(a.sessionId);
      if (view.status !== "recording") {
        await setSetting("activeSession", { lastSessionId: a.sessionId });
        return;
      }
      Object.values(view.participants).forEach(p => this.knownTracks.add(p.track_id));
      await this.#startLocal(a.sessionId);
      this.#startLive(a.sessionId);
      this.#syncClocks();
      this.syncTimer = setInterval(() => this.#syncClocks(), CLOCK_SYNC_INTERVAL);
      ui.notifications.info(game.i18n.format("GS.Notify.Resumed", { number: a.number }));
    } catch (err) {
      ui.notifications.error(err.message);
    }
    this.#changed();
  }

  #queueChunk(sessionId, userId, chunk, startMsGmClock) {
    const p = this.participants.get(userId) ?? {};
    this.participants.set(userId, {
      ...p, lastChunkAt: Date.now(), bytes: (p.bytes ?? 0) + chunk.data.byteLength, state: p.state ?? "recording"
    });
    if (!this.knownTracks.has(userId)) {
      this.knownTracks.add(userId);
      const user = game.users.get(userId);
      if (user) companion.addParticipant(sessionId, this.#participantFor(user)).catch(err => log(err));
    }
    this.uploads.push({ sessionId, trackId: userId, segmentId: chunk.segmentId, seq: chunk.seq,
      startMs: startMsGmClock, mime: chunk.mime, data: chunk.data });
  }

  #syncClocks(userId = null) {
    for (let i = 0; i < 3; i++) {
      setTimeout(() => this.#emit({ type: "ping", t0: Date.now(), target: userId }), i * 400);
    }
  }

  #clockOffset(userId) {
    return this.clock.get(userId)?.offset ?? 0;
  }

  async #onGMMessage(msg) {
    const a = this.active;
    switch (msg.type) {
      case "hello":
        if (a.recording) this.#syncClocks(msg.userId);
        break;
      case "pong": {
        const t1 = Date.now();
        const rtt = t1 - msg.t0;
        const prev = this.clock.get(msg.userId);
        // Keep the sample with the shortest round trip: it has the smallest error.
        if (!prev || rtt <= prev.rtt * 1.5 || t1 - (prev.at ?? 0) > CLOCK_SYNC_INTERVAL) {
          this.clock.set(msg.userId, { offset: msg.tp - (msg.t0 + t1) / 2, rtt, at: t1 });
        }
        break;
      }
      case "chunk": {
        if (!a.recording || msg.sessionId !== a.sessionId) return;
        const data = base64ToBytes(msg.data).buffer;
        const startGm = msg.startMs - this.#clockOffset(msg.userId);
        this.#queueChunk(msg.sessionId, msg.userId, { ...msg, data }, startGm);
        this.#changed();
        break;
      }
      case "status": {
        const p = this.participants.get(msg.userId) ?? {};
        this.participants.set(msg.userId, { ...p, state: msg.state, message: msg.message ?? "", device: msg.device ?? p.device });
        if (msg.state === "insecure" && !this.warnedInsecure) {
          this.warnedInsecure = true;
          ui.notifications.warn(game.i18n.localize("GS.Errors.PlayerInsecure"), { permanent: true });
        }
        this.#changed();
        break;
      }
    }
  }

  // ---------------------------------------------------------- players ---

  /** Called on every client when the world's activeSession setting changes. */
  async onActiveChanged(value) {
    this.indicator.render();
    if (game.user.isGM) return this.#changed();
    const recording = value?.recording && value.sessionId;
    if (recording && this.joinedSession !== value.sessionId) {
      this.joinedSession = value.sessionId;
      const consent = await this.#askConsent(value.sessionId);
      if (!consent) {
        this.localState = "declined";
        this.#emit({ type: "status", userId: game.user.id, state: "declined" });
        return this.#changed();
      }
      await this.#startPlayerRecorder(value.sessionId);
    } else if (!recording && this.joinedSession) {
      this.recorder?.stop();
      this.recorder = null;
      this.joinedSession = null;
      this.localState = "off";
      this.#changed();
    }
  }

  async #askConsent(sessionId) {
    if (!setting("requireConsent")) return true;
    if (setting("consentWorlds")?.[game.world.id]) return true;
    const key = `${MODULE_ID}.consent.${sessionId}`;
    const remembered = sessionStorage.getItem(key);
    if (remembered) return remembered === "yes";
    // Let the player pick the mic they talk into on Discord right here.
    const current = setting("micDeviceId");
    const devices = await MicRecorder.listDevices().catch(() => []);
    const options = [`<option value="">${game.i18n.localize("GS.Mic.Default")}</option>`,
      ...devices.map(d => `<option value="${escapeHTML(d.id)}" ${d.id === current ? "selected" : ""}>${escapeHTML(d.label)}</option>`)];
    const pick = action => (_event, button) => ({ action, device: button.form?.elements.mic?.value ?? current });
    const result = await foundry.applications.api.DialogV2.wait({
      window: { title: game.i18n.localize("GS.Consent.Title"), icon: "fa-solid fa-microphone" },
      content: `<p>${game.i18n.localize("GS.Consent.Body")}</p>
        <label class="gs-field"><span>${game.i18n.localize("GS.Mic.Label")}</span><select name="mic">${options.join("")}</select></label>
        <p class="gs-meta">${game.i18n.localize("GS.Mic.ChangeLater")}</p>`,
      buttons: [
        { action: "allow", label: game.i18n.localize("GS.Consent.Allow"), icon: "fa-solid fa-check", default: true, callback: pick("allow") },
        { action: "always", label: game.i18n.localize("GS.Consent.Always"), icon: "fa-solid fa-check-double", callback: pick("always") },
        { action: "decline", label: game.i18n.localize("GS.Consent.Decline"), icon: "fa-solid fa-xmark" }
      ],
      rejectClose: false
    });
    const choice = typeof result === "object" && result ? result.action : result;
    if (result?.device !== undefined && result.device !== current) await setSetting("micDeviceId", result.device);
    if (choice === "always") {
      await setSetting("consentWorlds", { ...setting("consentWorlds"), [game.world.id]: true });
    }
    const yes = choice === "allow" || choice === "always";
    sessionStorage.setItem(key, yes ? "yes" : "no");
    return yes;
  }

  async #startPlayerRecorder(sessionId) {
    this.recorder = new MicRecorder({
      onChunk: chunk => this.#emit({
        type: "chunk", sessionId, userId: game.user.id, segmentId: chunk.segmentId, seq: chunk.seq,
        startMs: chunk.startMs, mime: chunk.mime, data: bufferToBase64(chunk.data)
      }),
      onState: (state, message, device) => {
        this.localState = state;
        this.#emit({ type: "status", userId: game.user.id, state, message, device });
        if (state === "insecure") ui.notifications.warn(game.i18n.localize("GS.Errors.Insecure"), { permanent: true });
        if (state === "denied") ui.notifications.warn(game.i18n.localize("GS.Errors.MicDenied"));
        this.#changed();
      }
    });
    this.#emit({ type: "hello", userId: game.user.id });
    await this.recorder.start();
  }

  /** Restart this tab's recording on the microphone chosen in settings. */
  async switchMic() {
    await this.recorder?.switchDevice();
    this.#changed();
  }

  togglePause() {
    if (!this.recorder) return;
    if (this.recorder.state === "recording") this.recorder.pause();
    else if (this.recorder.state === "paused") this.recorder.resume();
  }

  async #onPlayerMessage(msg) {
    if (msg.type === "ping" && (!msg.target || msg.target === game.user.id)) {
      this.#emit({ type: "pong", userId: game.user.id, t0: msg.t0, tp: Date.now() });
    }
  }

  async #onMessage(msg) {
    if (!msg?.type) return;
    if (game.user.isGM) {
      if (this.isRecordingGM || ["hello"].includes(msg.type)) await this.#onGMMessage(msg);
    } else {
      await this.#onPlayerMessage(msg);
    }
  }

  // ------------------------------------------ live + loopback (GM) ---

  /** Capture the Discord app's audio on this PC as an extra track, for players who can't use their Foundry mic. */
  async setLoopback(enabled) {
    if (!this.isRecordingGM) return;
    const r = await companion.loopback(this.active.sessionId, enabled);
    this.loopback = !!r.enabled;
    if (r.message) ui.notifications.info(r.message);
    this.#changed();
  }

  #startLive(sessionId) {
    if (!setting("liveTranscript")) return;
    this.live = { sessionId, since: 0, lines: [] };
    const tick = async () => {
      if (!this.live || this.live.sessionId !== sessionId) return;
      try {
        const r = await companion.liveSince(sessionId, this.live.since);
        if (r.lines?.length) {
          this.live.lines.push(...r.lines);
          this.live.lines = this.live.lines.slice(-200);
          this.#changed();
        }
        this.live.since = r.next ?? this.live.since;
      } catch (err) {
        log("live transcript poll failed", err.message);
      }
      if (this.live?.sessionId === sessionId) this.liveTimer = setTimeout(tick, 8000);
    };
    this.liveTimer = setTimeout(tick, 8000);
  }

  #stopLive() {
    clearTimeout(this.liveTimer);
    this.live = null;
  }

  // ----------------------------------------------- processing (GM) ---

  async process(sessionId, { steps = ["transcribe", "notes"], gmContext = "" } = {}) {
    const context = await buildContext({ gmContext });
    const view = await companion.process(sessionId, steps, context);
    this.watched.set(sessionId, view);
    this.#watch(sessionId);
    this.#changed();
  }

  async #resumeWatching() {
    let sessions;
    try {
      sessions = await companion.listSessions(game.world.id);
    } catch (err) {
      log("companion not reachable on ready", err.message);
      return;
    }
    for (const s of sessions) {
      if (["transcribing", "generating", "stopped", "transcribed"].includes(s.status) && s.queue_position !== null) {
        this.watched.set(s.id, s);
        this.#watch(s.id);
      } else if (s.status === "ready" && setting("autoPublish") && !JournalWriter.findSessionJournal(s.id)) {
        await this.publish(s.id).catch(err => ui.notifications.error(err.message));
      }
    }
  }

  async #watch(sessionId) {
    for (;;) {
      await sleep(3000);
      let view;
      try {
        view = await companion.getSession(sessionId);
      } catch (err) {
        if (err.status === 404) return this.watched.delete(sessionId);
        continue;
      }
      this.watched.set(sessionId, view);
      this.#changed();
      if (view.status === "error") {
        ui.notifications.error(game.i18n.format("GS.Errors.Processing", { error: view.error }));
        return;
      }
      if (view.status === "ready") {
        if (setting("autoPublish")) await this.publish(sessionId).catch(err => ui.notifications.error(err.message));
        else ui.notifications.info(game.i18n.format("GS.Notify.Ready", { number: view.number }));
        return;
      }
      if (view.queue_position === null && !["transcribing", "generating"].includes(view.status)) return;
    }
  }

  async publish(sessionId, { overwrite = false } = {}) {
    const journal = await companion.journal(sessionId);
    const entry = await JournalWriter.publishSession(journal, { overwrite });
    const view = await companion.published(sessionId, entry.uuid);
    this.watched.set(sessionId, view);
    const pending = journal.proposals.filter(p => (p.review ?? "pending") === "pending").length;
    ui.notifications.info(game.i18n.format("GS.Notify.Published", { name: entry.name, pending }));
    this.#changed();
    if (pending) Hooks.callAll(`${MODULE_ID}.openReview`, sessionId);
    return entry;
  }
}
