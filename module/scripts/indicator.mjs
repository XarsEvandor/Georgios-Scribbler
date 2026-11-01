import { MODULE_ID } from "./constants.mjs";

const LABELS = {
  recording: "GS.Indicator.Recording",
  paused: "GS.Indicator.Paused",
  declined: "GS.Indicator.Declined",
  denied: "GS.Indicator.Denied",
  insecure: "GS.Indicator.Insecure",
  unsupported: "GS.Indicator.Insecure",
  error: "GS.Indicator.Error",
  off: "GS.Indicator.NotRecordingYou"
};

/** A small banner every user sees while a session is being recorded. */
export class Indicator {
  constructor(manager) {
    this.manager = manager;
    this.el = null;
  }

  render() {
    const active = this.manager.active;
    if (!active?.recording) {
      this.el?.remove();
      this.el = null;
      return;
    }
    if (!this.el) {
      this.el = document.createElement("div");
      this.el.id = "gs-indicator";
      this.el.addEventListener("click", event => this.#onClick(event));
      document.body.append(this.el);
    }
    const state = this.manager.localState;
    const mine = game.i18n.localize(LABELS[state] ?? LABELS.off);
    const title = game.i18n.format("GS.Indicator.Session", { number: active.number ?? "" });
    const canPause = ["recording", "paused"].includes(state);
    const pauseLabel = state === "paused" ? "GS.Indicator.Resume" : "GS.Indicator.Pause";
    this.el.className = `gs-indicator gs-state-${state}`;
    this.el.innerHTML = `
      <span class="gs-dot" aria-hidden="true"></span>
      <strong>${title}</strong>
      <span class="gs-mine">${mine}</span>
      ${canPause ? `<button type="button" data-action="pause">${game.i18n.localize(pauseLabel)}</button>` : ""}
      <button type="button" data-action="mic" data-tooltip="${game.i18n.localize("GS.Mic.Title")}" aria-label="${game.i18n.localize("GS.Mic.Title")}"><i class="fa-solid fa-microphone"></i></button>
      ${game.user.isGM ? `<button type="button" data-action="panel">${game.i18n.localize("GS.Indicator.Open")}</button>` : ""}`;
  }

  #onClick(event) {
    const action = event.target.closest("button")?.dataset.action;
    if (action === "pause") this.manager.togglePause();
    if (action === "panel") Hooks.callAll(`${MODULE_ID}.openPanel`);
    if (action === "mic") Hooks.callAll(`${MODULE_ID}.openMic`);
  }
}
