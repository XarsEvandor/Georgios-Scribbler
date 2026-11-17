import { MODULE_ID } from "./constants.mjs";
import { setting, setSetting } from "./settings.mjs";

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

/**
 * A small banner every user sees while a session is being recorded.
 * Each user can drag it anywhere and fold it down to the red dot; this browser remembers both.
 */
export class Indicator {
  constructor(manager) {
    this.manager = manager;
    this.el = null;
    this.drag = null;
    window.addEventListener("resize", () => this.#position());
  }

  get #layout() {
    return setting("indicatorLayout") ?? {};
  }

  render() {
    const active = this.manager.active;
    if (!active?.recording) {
      this.el?.remove();
      this.el = null;
      this.drag = null;
      return;
    }
    if (!this.el) {
      this.el = document.createElement("div");
      this.el.id = "gs-indicator";
      this.el.addEventListener("click", event => this.#onClick(event));
      this.el.addEventListener("pointerdown", event => this.#onPointerDown(event));
      this.el.addEventListener("pointermove", event => this.#onPointerMove(event));
      this.el.addEventListener("pointerup", event => this.#onPointerUp(event));
      this.el.addEventListener("pointercancel", event => this.#onPointerUp(event));
      document.body.append(this.el);
    }
    const i18n = key => game.i18n.localize(key);
    const state = this.manager.localState;
    const mine = i18n(LABELS[state] ?? LABELS.off);
    const title = game.i18n.format("GS.Indicator.Session", { number: active.number ?? "" });
    const canPause = ["recording", "paused"].includes(state);
    const pauseLabel = state === "paused" ? "GS.Indicator.Resume" : "GS.Indicator.Pause";
    const collapsed = !!this.#layout.collapsed;
    const fold = collapsed ? "GS.Indicator.Expand" : "GS.Indicator.Collapse";
    this.el.className = `gs-indicator gs-state-${state}${collapsed ? " gs-collapsed" : ""}${this.drag ? " gs-dragging" : ""}`;
    this.el.innerHTML = `
      <i class="fa-solid fa-grip-vertical gs-grip" data-tooltip="${i18n("GS.Indicator.Drag")}" aria-hidden="true"></i>
      <span class="gs-dot" ${collapsed ? `role="img" aria-label="${title}: ${mine}" data-tooltip="${title}<br>${mine}"` : `aria-hidden="true"`}></span>
      ${collapsed ? "" : `
      <strong>${title}</strong>
      <span class="gs-mine">${mine}</span>
      ${canPause ? `<button type="button" data-action="pause">${i18n(pauseLabel)}</button>` : ""}
      <button type="button" data-action="mic" data-tooltip="${i18n("GS.Mic.Title")}" aria-label="${i18n("GS.Mic.Title")}"><i class="fa-solid fa-microphone"></i></button>
      ${game.user.isGM ? `<button type="button" data-action="panel">${i18n("GS.Indicator.Open")}</button>` : ""}`}
      <button type="button" data-action="fold" class="gs-fold" data-tooltip="${i18n(fold)}" aria-label="${i18n(fold)}" aria-expanded="${!collapsed}">
        <i class="fa-solid ${collapsed ? "fa-chevron-right" : "fa-chevron-left"}"></i></button>`;
    // A redraw mid-drag (someone's mic state changed) keeps the banner under the pointer.
    if (this.drag?.at) this.#position(this.drag.at.left, this.drag.at.top);
    else this.#position();
  }

  /** Puts the banner where this user left it, kept fully on screen. No saved spot: the CSS centres it at the top. */
  #position(left = this.#layout.left, top = this.#layout.top) {
    if (!this.el) return null;
    if (typeof left !== "number" || typeof top !== "number") {
      this.el.style.removeProperty("left");
      this.el.style.removeProperty("top");
      this.el.style.removeProperty("transform");
      return null;
    }
    left = Math.round(Math.min(Math.max(0, left), Math.max(0, window.innerWidth - this.el.offsetWidth)));
    top = Math.round(Math.min(Math.max(0, top), Math.max(0, window.innerHeight - this.el.offsetHeight)));
    Object.assign(this.el.style, { left: `${left}px`, top: `${top}px`, transform: "none" });
    return { left, top };
  }

  async #save(changes) {
    await setSetting("indicatorLayout", { ...this.#layout, ...changes });
  }

  #onPointerDown(event) {
    if (event.button !== 0 || event.target.closest("button")) return;
    const rect = this.el.getBoundingClientRect();
    this.drag = { id: event.pointerId, dx: event.clientX - rect.left, dy: event.clientY - rect.top, at: null };
    this.el.setPointerCapture(event.pointerId);
    this.el.classList.add("gs-dragging");
    event.preventDefault();
  }

  #onPointerMove(event) {
    if (this.drag?.id !== event.pointerId) return;
    this.drag.at = this.#position(event.clientX - this.drag.dx, event.clientY - this.drag.dy);
  }

  #onPointerUp(event) {
    if (this.drag?.id !== event.pointerId) return;
    const at = this.drag.at;
    this.drag = null;
    this.el?.classList.remove("gs-dragging");
    if (at) this.#save(at);
  }

  async #onClick(event) {
    const action = event.target.closest("button")?.dataset.action;
    if (action === "pause") this.manager.togglePause();
    if (action === "panel") Hooks.callAll(`${MODULE_ID}.openPanel`);
    if (action === "mic") Hooks.callAll(`${MODULE_ID}.openMic`);
    if (action === "fold") {
      game.tooltip?.deactivate?.();
      await this.#save({ collapsed: !this.#layout.collapsed });
      this.render();
    }
  }
}
