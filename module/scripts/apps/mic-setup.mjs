import { MODULE_ID, TEMPLATES } from "../constants.mjs";
import { MicRecorder } from "../recorder.mjs";
import { setting, setSetting } from "../settings.mjs";

const { ApplicationV2, HandlebarsApplicationMixin } = foundry.applications.api;

/**
 * Lets each user pick the microphone their Foundry tab records, with a live level meter so they can
 * see the right one move when they talk. Open it from the recording banner, the consent prompt,
 * the GM panel, or Configure Settings.
 */
export class MicSetup extends HandlebarsApplicationMixin(ApplicationV2) {
  static DEFAULT_OPTIONS = {
    id: "georgios-scribbler-mic",
    classes: ["georgios-scribbler", "gs-mic"],
    window: { title: "GS.Mic.Title", icon: "fa-solid fa-microphone", resizable: false },
    position: { width: 440, height: "auto" },
    actions: {
      reveal: MicSetup.#onReveal,
      save: MicSetup.#onSave
    }
  };

  static PARTS = { body: { template: `${TEMPLATES}/mic-setup.hbs` } };

  constructor(options = {}) {
    super(options);
    this.selected = null;
    this.meter = null;
  }

  static open() {
    const existing = foundry.applications.instances.get("georgios-scribbler-mic");
    if (existing) return existing.render({ force: true });
    return new MicSetup().render({ force: true });
  }

  async _prepareContext() {
    const support = MicRecorder.supported();
    if (!support.ok) return { unsupported: true, reason: support.reason };
    const devices = await MicRecorder.listDevices();
    this.selected ??= setting("micDeviceId") || "";
    const named = devices.some(d => d.named);
    return {
      devices: devices.map(d => ({ ...d, selected: d.id === this.selected })),
      named,
      defaultSelected: !this.selected,
      current: MicRecorder.lastLabel
    };
  }

  _onRender(context, options) {
    super._onRender(context, options);
    this.element.querySelector("select[name=mic]")?.addEventListener("change", e => {
      this.selected = e.target.value;
      this.#startMeter();
    });
    if (!context.unsupported) this.#startMeter();
  }

  async #startMeter() {
    this.#stopMeter();
    const bar = () => this.element?.querySelector(".gs-meter-fill");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: this.selected ? { deviceId: { exact: this.selected } } : true
      });
      const ctx = new AudioContext();
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      ctx.createMediaStreamSource(stream).connect(analyser);
      const data = new Float32Array(analyser.fftSize);
      const meter = { stream, ctx, raf: 0, peak: 0 };
      const tick = () => {
        analyser.getFloatTimeDomainData(data);
        let sum = 0;
        for (const v of data) sum += v * v;
        const level = Math.min(1, Math.sqrt(sum / data.length) * 4);
        meter.peak = Math.max(level, meter.peak * 0.92);
        const el = bar();
        if (el) el.style.width = `${Math.round(meter.peak * 100)}%`;
        meter.raf = requestAnimationFrame(tick);
      };
      tick();
      this.meter = meter;
      const label = this.element?.querySelector(".gs-meter-label");
      if (label) label.textContent = stream.getAudioTracks()[0]?.label || "";
    } catch (err) {
      const label = this.element?.querySelector(".gs-meter-label");
      if (label) label.textContent = game.i18n.format("GS.Mic.MeterError", { error: err.message || err.name });
    }
  }

  #stopMeter() {
    if (!this.meter) return;
    cancelAnimationFrame(this.meter.raf);
    this.meter.stream.getTracks().forEach(t => t.stop());
    this.meter.ctx.close().catch(() => {});
    this.meter = null;
  }

  async close(options) {
    this.#stopMeter();
    return super.close(options);
  }

  /** Browsers hide microphone names until the page has had mic access once. */
  static async #onReveal() {
    await MicRecorder.unlockLabels();
    this.render();
  }

  static async #onSave() {
    this.#stopMeter();
    await setSetting("micDeviceId", this.selected ?? "");
    const manager = game.modules.get(MODULE_ID).api?.manager;
    await manager?.switchMic();
    ui.notifications.info(game.i18n.localize("GS.Mic.Saved"));
    this.close();
  }
}
