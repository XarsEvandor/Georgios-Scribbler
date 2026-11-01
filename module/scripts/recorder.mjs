import { CHUNK_MS, MIC_BITRATE, MODULE_ID, log } from "./constants.mjs";

const MIME_CANDIDATES = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/webm", "audio/mp4"];

/**
 * Records this browser's microphone in short chunks.
 *
 * Every start (and every resume after a pause) opens a new segment with its
 * own start time, so a pause never shifts the timeline of what follows.
 * Pausing releases the mic entirely: the browser's mic indicator goes off.
 */
export class MicRecorder {
  constructor({ onChunk, onState }) {
    this.onChunk = onChunk;
    this.onState = onState;
    this.stream = null;
    this.recorder = null;
    this.segmentId = null;
    this.state = "off";
  }

  static supported() {
    if (!window.isSecureContext) return { ok: false, reason: "insecure" };
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") return { ok: false, reason: "unsupported" };
    return { ok: true };
  }

  /** Name of the microphone this tab is recording from right now. */
  static lastLabel = "";

  /** Real input devices. Chrome's "default" and "communications" entries only alias one of these. */
  static async listDevices() {
    if (!navigator.mediaDevices?.enumerateDevices) return [];
    const devices = await navigator.mediaDevices.enumerateDevices();
    return devices
      .filter(d => d.kind === "audioinput" && d.deviceId && !["default", "communications"].includes(d.deviceId))
      .map((d, i) => ({ id: d.deviceId, label: d.label || `Microphone ${i + 1}`, named: !!d.label }));
  }

  /** Browsers only reveal device names after the page has had mic access once. */
  static async unlockLabels() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    stream.getTracks().forEach(t => t.stop());
  }

  #setState(state, message = "") {
    this.state = state;
    this.onState?.(state, message, MicRecorder.lastLabel);
  }

  /** Switch to the microphone now chosen in settings. A new segment starts, so timing stays exact. */
  async switchDevice() {
    if (this.state !== "recording") return;
    this.pause();
    await this.resume();
  }

  async start() {
    const support = MicRecorder.supported();
    if (!support.ok) {
      this.#setState(support.reason);
      return false;
    }
    const deviceId = game.settings.get(MODULE_ID, "micDeviceId");
    const constraints = id => ({
      audio: { deviceId: id ? { exact: id } : undefined, echoCancellation: true, noiseSuppression: true,
        autoGainControl: true, channelCount: 1 }
    });
    try {
      try {
        this.stream = await navigator.mediaDevices.getUserMedia(constraints(deviceId));
      } catch (err) {
        // The chosen mic is unplugged or renamed: record from the default one rather than not at all.
        if (!deviceId || !["OverconstrainedError", "NotFoundError"].includes(err.name)) throw err;
        ui.notifications.warn(game.i18n.localize("GS.Mic.Missing"));
        this.stream = await navigator.mediaDevices.getUserMedia(constraints(""));
      }
    } catch (err) {
      log("microphone unavailable", err);
      this.#setState(err.name === "NotAllowedError" ? "denied" : "error", err.message);
      return false;
    }
    MicRecorder.lastLabel = this.stream.getAudioTracks()[0]?.label ?? "";
    const mimeType = MIME_CANDIDATES.find(m => MediaRecorder.isTypeSupported(m)) ?? "";
    this.recorder = new MediaRecorder(this.stream, { mimeType, audioBitsPerSecond: MIC_BITRATE });
    const segmentId = `s${Date.now().toString(36)}`;
    this.segmentId = segmentId;
    let seq = 0;
    let startMs = Date.now();
    const mime = this.recorder.mimeType || mimeType || "audio/webm";

    this.recorder.addEventListener("start", () => { startMs = Date.now(); });
    this.recorder.addEventListener("dataavailable", async event => {
      if (!event.data?.size) return;
      const mySeq = seq++;  // assign before the await so order survives
      const data = await event.data.arrayBuffer();
      this.onChunk?.({ segmentId, seq: mySeq, startMs, mime, data });
    });
    this.recorder.addEventListener("error", event => {
      log("recorder error", event.error);
      this.#setState("error", event.error?.message ?? "Recorder error");
    });
    this.stream.getAudioTracks()[0]?.addEventListener("ended", () => {
      if (this.state === "recording") this.#setState("error", "The microphone was disconnected.");
    });
    this.recorder.start(CHUNK_MS);
    this.#setState("recording");
    return true;
  }

  #release() {
    try {
      if (this.recorder && this.recorder.state !== "inactive") this.recorder.stop();
    } catch (err) {
      log("stop failed", err);
    }
    this.stream?.getTracks().forEach(t => t.stop());
    this.recorder = null;
    this.stream = null;
  }

  pause() {
    if (this.state !== "recording") return;
    this.#release();
    this.#setState("paused");
  }

  async resume() {
    if (this.state !== "paused") return false;
    return this.start();
  }

  stop() {
    this.#release();
    this.#setState("off");
  }
}
