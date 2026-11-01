import { companion } from "./companion.mjs";
import { MODULE_ID, hashString, log, stripHTML } from "./constants.mjs";
import { setting } from "./settings.mjs";

/**
 * Keeps the companion's search index in step with this world's journals.
 * Only the GM's client runs this.
 */
export class RagSync {
  constructor() {
    this.pending = new Map();   // page uuid -> "upsert" | "delete"
    this.flush = foundry.utils.debounce(() => this.#flush(), 2500);
  }

  static pageDoc(page, kindOverride = null) {
    if (page.type !== "text") return null;
    const entry = page.parent;
    const text = stripHTML(page.text?.content ?? "");
    if (!text) return null;
    const folderPath = [];
    for (let f = entry.folder; f; f = f.folder) folderPath.unshift(f.name);
    const kind = entry.getFlag(MODULE_ID, "kind") ?? "journal";
    return {
      id: page.uuid,
      world_id: game.world.id,
      kind: kindOverride ?? (kind === "session" ? "session_notes" : kind === "entity" ? "entity" : "journal"),
      title: entry.pages.size > 1 ? `${entry.name} › ${page.name}` : entry.name,
      uuid: page.uuid,
      entry_uuid: entry.uuid,
      folder: folderPath.join(" / "),
      session_id: entry.getFlag(MODULE_ID, "sessionId") ?? null,
      text,
      hash: hashString(`${entry.name}|${page.name}|${text}`)
    };
  }

  allDocs() {
    const docs = [];
    for (const entry of game.journal) {
      if (entry.getFlag(MODULE_ID, "kind") === "index") continue;  // generated summary, would only duplicate
      for (const page of entry.pages) {
        const doc = RagSync.pageDoc(page);
        if (doc) docs.push(doc);
      }
    }
    return docs;
  }

  async fullSync() {
    if (!setting("ragSync")) return;
    const docs = this.allDocs();
    try {
      const { need } = await companion.ragSync(game.world.id, docs.map(d => ({ id: d.id, hash: d.hash })));
      const wanted = new Set(need);
      const batch = docs.filter(d => wanted.has(d.id));
      for (let i = 0; i < batch.length; i += 40) await companion.ragUpsert(batch.slice(i, i + 40));
      log(`search index synced: ${batch.length} journal pages updated`);
    } catch (err) {
      log("search index sync skipped:", err.message);
    }
  }

  registerHooks() {
    const upsert = page => { this.pending.set(page.uuid, page); this.flush(); };
    const remove = uuid => { this.pending.set(uuid, "delete"); this.flush(); };
    Hooks.on("createJournalEntry", entry => entry.pages.forEach(upsert));
    Hooks.on("createJournalEntryPage", upsert);
    Hooks.on("updateJournalEntryPage", upsert);
    Hooks.on("deleteJournalEntryPage", page => remove(page.uuid));
    Hooks.on("updateJournalEntry", entry => entry.pages.forEach(upsert));
    Hooks.on("deleteJournalEntry", entry => entry.pages.forEach(p => remove(p.uuid)));
  }

  async #flush() {
    if (!setting("ragSync")) return this.pending.clear();
    const items = [...this.pending.entries()];
    this.pending.clear();
    const deletes = items.filter(([, v]) => v === "delete").map(([k]) => k);
    const docs = items.filter(([, v]) => v !== "delete").map(([, page]) => RagSync.pageDoc(page)).filter(Boolean);
    try {
      if (deletes.length) await companion.ragDelete(deletes);
      if (docs.length) await companion.ragUpsert(docs);
    } catch (err) {
      log("search index update failed:", err.message);
    }
  }

  /** Shelved journals stay searchable under their compendium address. */
  async indexShelved(entries) {
    const docs = entries.flatMap(e => [...e.pages].map(p => RagSync.pageDoc(p, "shelf"))).filter(Boolean);
    for (let i = 0; i < docs.length; i += 40) await companion.ragUpsert(docs.slice(i, i + 40));
  }

  async forget(uuids) {
    if (uuids.length) await companion.ragDelete(uuids);
  }

  /** Index selected compendium packs (journals and items) for the assistant. */
  async indexCompendiums(packIds) {
    let count = 0;
    for (const id of packIds) {
      const pack = game.packs.get(id);
      if (!pack) continue;
      const docs = [];
      const documents = await pack.getDocuments();
      for (const doc of documents) {
        if (pack.documentName === "JournalEntry") {
          for (const page of doc.pages) {
            const text = page.type === "text" ? stripHTML(page.text?.content ?? "") : "";
            if (!text) continue;
            docs.push({ id: page.uuid, world_id: game.world.id, kind: "compendium", uuid: page.uuid,
              entry_uuid: doc.uuid, title: `${pack.title} › ${doc.name} › ${page.name}`, folder: pack.title,
              text, hash: hashString(text) });
          }
        } else if (pack.documentName === "Item") {
          const text = stripHTML(doc.system?.description?.value ?? "");
          if (!text) continue;
          docs.push({ id: doc.uuid, world_id: game.world.id, kind: "compendium", uuid: doc.uuid, entry_uuid: doc.uuid,
            title: `${pack.title} › ${doc.name}`, folder: pack.title, text: `${doc.name} (${doc.type}). ${text}`,
            hash: hashString(text) });
        }
      }
      for (let i = 0; i < docs.length; i += 40) await companion.ragUpsert(docs.slice(i, i + 40));
      count += docs.length;
    }
    return count;
  }
}
