import { TEMPLATES, escapeHTML } from "../constants.mjs";
import {
  SHELF_TYPES, checkShelve, describeCounts, folderDocuments, itemsListHTML, recover, shelfContents, shelfIcon, shelve,
  worldTree
} from "../shelf.mjs";

const { ApplicationV2, HandlebarsApplicationMixin, DialogV2 } = foundry.applications.api;

/**
 * Confirm, check and shelve a set of world documents. Shared by the Shelf window,
 * the sidebar right-click menus and the assistant.
 */
export async function shelveWithConfirm(docs, { rag } = {}) {
  const { allowed, blocked, warnings } = checkShelve(docs);
  if (!allowed.length) {
    ui.notifications.warn(blocked.length ? blocked.join(" ") : game.i18n.localize("GS.Shelf.Nothing"));
    return null;
  }
  const extra = [
    blocked.length ? `<p class="gs-error"><strong>${game.i18n.localize("GS.Shelf.Skipped")}</strong><br>${blocked.map(escapeHTML).join("<br>")}</p>` : "",
    warnings.length ? `<p class="gs-warn-text"><strong>${game.i18n.localize("GS.Shelf.Heads")}</strong><br>${warnings.map(escapeHTML).join("<br>")}</p>` : ""
  ].join("");
  const ok = await DialogV2.confirm({
    window: { title: game.i18n.format("GS.Shelf.ConfirmShelve", { count: allowed.length }), icon: "fa-solid fa-box-archive" },
    content: `${itemsListHTML(allowed)}${extra}<p class="gs-meta">${game.i18n.localize("GS.Shelf.ShelveNote")}</p>`,
    position: { width: 520 }
  });
  if (!ok) return null;
  const result = await shelve(allowed, { rag });
  ui.notifications.info(game.i18n.format("GS.Shelf.Shelved", { what: describeCounts(result.byType) }));
  Hooks.callAll("georgios-scribbler.shelfChanged");
  return result;
}

/** Confirm and bring shelved entries back. Entries: {type, id, name}. */
export async function recoverWithConfirm(entries, { rag } = {}) {
  if (!entries.length) {
    ui.notifications.warn(game.i18n.localize("GS.Shelf.Nothing"));
    return null;
  }
  const ok = await DialogV2.confirm({
    window: { title: game.i18n.format("GS.Shelf.ConfirmRecover", { count: entries.length }), icon: "fa-solid fa-box-open" },
    content: `${itemsListHTML(entries)}<p class="gs-meta">${game.i18n.localize("GS.Shelf.RecoverNote")}</p>`,
    position: { width: 520 }
  });
  if (!ok) return null;
  const result = await recover(entries, { rag });
  ui.notifications.info(game.i18n.format("GS.Shelf.Recovered", { what: describeCounts(result.byType) }));
  Hooks.callAll("georgios-scribbler.shelfChanged");
  return result;
}

/** The Shelf window: put things away, see what's stored, bring things back. */
export class ShelfApp extends HandlebarsApplicationMixin(ApplicationV2) {
  static DEFAULT_OPTIONS = {
    id: "georgios-scribbler-shelf",
    classes: ["georgios-scribbler", "gs-shelf"],
    window: { title: "GS.Shelf.Title", icon: "fa-solid fa-box-archive", resizable: true },
    position: { width: 560, height: 720 },
    actions: {
      view: ShelfApp.#onView,
      type: ShelfApp.#onType,
      shelve: ShelfApp.#onShelve,
      recover: ShelfApp.#onRecover,
      clear: function () { this.selected.clear(); this.render(); }
    }
  };

  static PARTS = { body: { template: `${TEMPLATES}/shelf.hbs`, scrollable: [".gs-shelf-list"] } };

  constructor({ rag = null, tab = "world", type = "Scene" } = {}) {
    super();
    this.rag = rag;
    this.tab = tab;
    this.type = type;
    this.filter = "";
    this.selected = new Set();
    this._hook = Hooks.on("georgios-scribbler.shelfChanged", () => this.rendered && this.render());
  }

  async close(options) {
    Hooks.off("georgios-scribbler.shelfChanged", this._hook);
    return super.close(options);
  }

  async _prepareContext() {
    const shelved = await shelfContents();
    const shelvedCount = type => shelved.filter(e => e.type === type).length;
    const types = Object.entries(SHELF_TYPES).map(([type, label]) => ({
      type, label, icon: shelfIcon(type), active: type === this.type,
      count: this.tab === "world" ? (game.collections.get(type)?.size ?? 0) : shelvedCount(type)
    }));
    const needle = this.filter.toLowerCase();
    let rows;
    if (this.tab === "world") {
      const allSelected = folder => {
        const docs = folderDocuments(folder);
        return docs.length > 0 && docs.every(d => this.selected.has(d.uuid));
      };
      rows = worldTree(this.type).map(r => ({ ...r, key: r.kind === "doc" ? r.uuid : `folder:${r.id}`, pad: r.depth * 1.1,
        checked: r.kind === "doc" ? this.selected.has(r.uuid) : allSelected(game.folders.get(r.id)) }));
      if (needle) rows = rows.filter(r => r.kind === "doc" && r.name.toLowerCase().includes(needle));
    } else {
      const list = shelved.filter(e => e.type === this.type);
      const groups = Map.groupBy(list, e => e.path.join(" / ") || "");
      rows = [];
      for (const [path, entries] of [...groups].sort()) {
        const visible = entries.filter(e => !needle || e.name.toLowerCase().includes(needle))
          .sort((a, b) => a.name.localeCompare(b.name));
        if (!visible.length) continue;
        if (path) rows.push({ kind: "folder", name: path, depth: 0, pad: 0, count: visible.length, key: `path:${path}`,
          checked: visible.every(e => this.selected.has(`${e.type}.${e.id}`)) });
        for (const e of visible) {
          const key = `${e.type}.${e.id}`;
          rows.push({ kind: "doc", name: e.name, depth: path ? 1 : 0, pad: path ? 1.1 : 0, key, checked: this.selected.has(key),
            date: e.shelvedAt ? new Date(e.shelvedAt).toLocaleDateString() : "" });
        }
      }
    }
    return { tab: this.tab, types, rows, filter: this.filter, selectedCount: this.selected.size,
      isWorld: this.tab === "world" };
  }

  _onRender(context, options) {
    super._onRender(context, options);
    const el = this.element;
    el.querySelector("[name=filter]")?.addEventListener("input", foundry.utils.debounce(e => {
      this.filter = e.target.value;
      this.render();
    }, 250));
    for (const box of el.querySelectorAll("input[data-key]")) {
      box.addEventListener("change", e => this.#toggle(e.target.dataset.key, e.target.checked, e.target.dataset.kind));
    }
  }

  #toggle(key, on, kind) {
    let keys = [key];
    if (kind === "folder" && this.tab === "world") {
      const folder = game.folders.get(key.slice("folder:".length));
      keys = folder ? folderDocuments(folder).map(d => d.uuid) : [];
    } else if (kind === "folder") {
      const box = this.element.querySelector(`[data-key="${CSS.escape(key)}"]`);
      keys = [];
      for (let row = box.closest(".gs-row").nextElementSibling; row && !row.classList.contains("gs-folder"); row = row.nextElementSibling) {
        const k = row.querySelector("input[data-key]")?.dataset.key;
        if (k) keys.push(k);
      }
    }
    for (const k of keys) on ? this.selected.add(k) : this.selected.delete(k);
    this.render();
  }

  static #onView(_event, target) {
    this.tab = target.dataset.view;
    this.selected.clear();
    this.render();
  }

  static #onType(_event, target) {
    this.type = target.dataset.type;
    this.render();
  }

  static async #onShelve() {
    const docs = [];
    for (const uuid of this.selected) {
      const doc = fromUuidSync(uuid);
      if (doc) docs.push(doc);
    }
    const result = await shelveWithConfirm(docs, { rag: this.rag });
    if (result) this.selected.clear();
    this.render();
  }

  static async #onRecover() {
    const shelved = await shelfContents();
    const byKey = new Map(shelved.map(e => [`${e.type}.${e.id}`, e]));
    const entries = [...this.selected].map(k => byKey.get(k)).filter(Boolean);
    const result = await recoverWithConfirm(entries, { rag: this.rag });
    if (result) this.selected.clear();
    this.render();
  }
}
