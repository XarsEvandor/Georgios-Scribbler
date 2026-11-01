import { MODULE_ID, escapeHTML, hashString, log, normalizeName } from "./constants.mjs";

/**
 * The Shelf: puts world documents away into hidden world compendiums and brings them back.
 *
 * - One compendium per document type ("Scribbler Shelf · Actors" and so on), hidden from players,
 *   grouped in a "Scribbler Shelf" compendium folder.
 * - Documents keep their IDs. Token actors, scene pins, hotbar macros and table results point at
 *   IDs, so they reconnect on their own when a document comes back.
 * - Journal links are rewritten while a document is shelved (to its compendium copy) and back on recovery.
 * - The original folder path is stored on each shelved document and rebuilt inside the compendium
 *   and again in the world on recovery.
 */
export const SHELF_TYPES = {
  Actor: "Actors",
  Item: "Items",
  Scene: "Scenes",
  JournalEntry: "Journals",
  RollTable: "Roll Tables",
  Macro: "Macros",
  Playlist: "Playlists",
  Cards: "Cards"
};

const FLAG = "shelf";
const LEGACY_LINK = /@(Actor|Item|Scene|JournalEntry|RollTable|Macro|Playlist|Cards)\[([^\]]+)\]/g;
const UUID_LINK = /@UUID\[([^\]]+)\]/g;

export const shelfIcon = type => CONFIG[type]?.sidebarIcon ?? "fa-solid fa-box";
const packName = type => `scribbler-shelf-${type.toLowerCase()}`;
const packLabel = type => `Scribbler Shelf · ${SHELF_TYPES[type]}`;
const docClass = type => CONFIG[type].documentClass;
const Compendiums = () => foundry.documents.collections.CompendiumCollection;

// ------------------------------------------------------------------ packs ---

export function findShelfPack(type) {
  return game.packs.find(p => p.metadata.packageType === "world" && p.documentName === type
    && (p.metadata.name === packName(type) || p.metadata.label === packLabel(type))) ?? null;
}

async function shelfFolder() {
  let folder = game.folders.find(f => f.type === "Compendium" && f.getFlag(MODULE_ID, "shelf"));
  folder ??= await Folder.create({ name: "Scribbler Shelf", type: "Compendium", sorting: "a",
    flags: { [MODULE_ID]: { shelf: true } } });
  return folder;
}

export async function shelfPack(type) {
  let pack = findShelfPack(type);
  if (pack) return pack;
  pack = await Compendiums().createCompendium({ name: packName(type), label: packLabel(type), type });
  await pack.configure({ ownership: { PLAYER: "NONE", TRUSTED: "NONE", ASSISTANT: "OWNER" }, locked: true });
  await pack.setFolder((await shelfFolder()).id);
  return pack;
}

export async function withUnlocked(pack, fn) {
  const wasLocked = pack.locked;
  if (wasLocked) await pack.configure({ locked: false });
  try {
    return await fn();
  } finally {
    if (wasLocked) await pack.configure({ locked: true });
  }
}

// --------------------------------------------------------------- folders ---

export function folderPath(folder) {
  if (!folder) return [];
  return [...folder.ancestors.slice().reverse().map(f => f.name), folder.name];
}

async function ensurePackFolder(pack, path) {
  let parent = null;
  for (const name of path) {
    let folder = pack.folders.find(f => f.name === name && (f.folder?.id ?? null) === parent);
    folder ??= await Folder.create({ name, type: pack.documentName, folder: parent, sorting: "a" },
      { pack: pack.collection });
    parent = folder.id;
  }
  return parent;
}

async function ensureWorldFolder(type, path) {
  let parent = null;
  for (const name of path) {
    let folder = game.folders.find(f => f.type === type && f.name === name && (f.folder?.id ?? null) === parent);
    folder ??= await Folder.create({ name, type, folder: parent, sorting: "a" });
    parent = folder.id;
  }
  return parent;
}

/** Every world document inside a folder and its subfolders. */
export function folderDocuments(folder) {
  const ids = new Set([folder.id, ...folder.getSubfolders(true).map(f => f.id)]);
  return game.collections.get(folder.type)?.filter(d => d.folder && ids.has(d.folder.id)) ?? [];
}

async function removeEmptyFolders(folders) {
  let pending = [...folders].filter(Boolean);
  while (pending.length) {
    const parents = [];
    // Deepest first, so a parent is checked after its children are gone.
    for (const folder of pending.sort((a, b) => b.ancestors.length - a.ancestors.length)) {
      if (!game.folders.has(folder.id)) continue;
      const empty = !folder.contents.length && !game.folders.some(f => f._source.folder === folder.id);
      if (!empty) continue;
      const parent = folder.folder;
      await folder.delete({ deleteSubfolders: false, deleteContents: false });
      if (parent) parents.push(parent);
    }
    pending = parents;
  }
}

// ----------------------------------------------------------------- links ---

function linkKey(uuid) {
  const parts = uuid.split(".");
  return uuid.startsWith("Compendium.") ? parts.slice(0, 5).join(".") : parts.slice(0, 2).join(".");
}

/** Point links at the new home of moved documents. ``map``: old document uuid -> new document uuid. */
export function rewriteLinks(text, map) {
  if (!text || !map.size) return text;
  let out = String(text).replace(UUID_LINK, (match, uuid) => {
    const key = linkKey(uuid);
    const to = map.get(key);
    return to ? `@UUID[${to}${uuid.slice(key.length)}]` : match;
  });
  out = out.replace(LEGACY_LINK, (match, type, id) => {
    const to = map.get(`${type}.${id}`);
    return to ? `@UUID[${to}]` : match;
  });
  return out;
}

function rewritePageData(data, map) {
  for (const page of data.pages ?? []) {
    if (page.text?.content) page.text.content = rewriteLinks(page.text.content, map);
  }
}

async function rewriteJournals(entries, map, pack = null) {
  for (const entry of entries) {
    const updates = [];
    const restamp = [];
    for (const page of entry.pages) {
      const before = page.text?.content;
      if (!before) continue;
      const after = rewriteLinks(before, map);
      if (after === before) continue;
      updates.push({ _id: page.id, "text.content": after });
      // Keep the Scribbler's "untouched by hand" marker valid on generated pages.
      if (page.getFlag(MODULE_ID, "hash") === hashString(before)) restamp.push(page.id);
    }
    if (!updates.length) continue;
    const options = pack ? { pack: pack.collection } : {};
    await entry.updateEmbeddedDocuments("JournalEntryPage", updates, options);
    const stamps = restamp.map(id => ({ _id: id, [`flags.${MODULE_ID}.hash`]: hashString(entry.pages.get(id)?.text?.content ?? "") }));
    if (stamps.length) await entry.updateEmbeddedDocuments("JournalEntryPage", stamps, options);
  }
}

async function rewriteEverywhere(map) {
  if (!map.size) return;
  await rewriteJournals(game.journal.contents, map);
  const journalShelf = findShelfPack("JournalEntry");
  if (journalShelf) {
    const docs = await journalShelf.getDocuments();
    await withUnlocked(journalShelf, () => rewriteJournals(docs, map, journalShelf));
  }
}

// ---------------------------------------------------------------- checks ---

/** Split documents into what may be shelved and why some may not, plus warnings to show before moving. */
export function checkShelve(docs) {
  const moving = new Set(docs.map(d => d.uuid));
  const allowed = [];
  const blocked = [];
  const warnings = [];
  for (const d of docs) {
    if (d.documentName === "JournalEntry" && d.getFlag(MODULE_ID, "kind") === "index") {
      blocked.push(`${d.name}: the Campaign Index is rebuilt automatically.`);
      continue;
    }
    if (d.documentName === "Scene" && d.active) {
      blocked.push(`${d.name}: it is the active scene.`);
      continue;
    }
    if (d.documentName === "Actor") {
      const owner = game.users.find(u => u.character?.id === d.id);
      if (owner) {
        blocked.push(`${d.name}: it is ${owner.name}'s character.`);
        continue;
      }
      const scenes = game.scenes.filter(s => !moving.has(s.uuid) && s.tokens.some(t => t.actorId === d.id));
      if (scenes.length) warnings.push(`${d.name} has tokens on ${scenes.map(s => s.name).join(", ")}. They lose their actor until you recover it.`);
    }
    if (d.documentName === "JournalEntry") {
      const scenes = game.scenes.filter(s => !moving.has(s.uuid) && s.notes.some(n => n.entryId === d.id));
      if (scenes.length) warnings.push(`${d.name} is pinned on ${scenes.map(s => s.name).join(", ")}. The pins go blank until you recover it.`);
    }
    if (d.documentName === "Playlist" && d.playing) warnings.push(`${d.name} is playing and will stop.`);
    if (d.documentName === "Macro" && game.users.some(u => Object.values(u.hotbar ?? {}).includes(d.id))) {
      warnings.push(`${d.name} is on a hotbar. The slot comes back when you recover it.`);
    }
    allowed.push(d);
  }
  return { allowed, blocked, warnings };
}

// ----------------------------------------------------------------- shelve ---

/**
 * Move world documents into the shelf compendiums.
 * @returns {Promise<{moved: number, byType: Record<string, number>}>}
 */
export async function shelve(docs, { removeFolders = true, rag = null } = {}) {
  const byType = Map.groupBy(docs, d => d.documentName);
  const map = new Map();
  const packs = new Map();
  for (const [type, list] of byType) {
    const pack = await shelfPack(type);
    packs.set(type, pack);
    for (const d of list) map.set(`${type}.${d.id}`, `Compendium.${pack.collection}.${type}.${d.id}`);
  }

  const touched = new Set();
  const counts = {};
  const createdJournals = [];
  for (const [type, list] of byType) {
    const pack = packs.get(type);
    const created = await withUnlocked(pack, async () => {
      const datas = [];
      for (const d of list) {
        if (d.folder) touched.add(d.folder);
        const path = folderPath(d.folder);
        const data = d.toObject();
        delete data._stats;
        data.folder = path.length ? await ensurePackFolder(pack, path) : null;
        foundry.utils.setProperty(data, `flags.${MODULE_ID}.${FLAG}`, {
          path, shelvedAt: Date.now(), color: d.folder?.color ?? null
        });
        if (type === "JournalEntry") rewritePageData(data, map);
        datas.push(data);
      }
      return docClass(type).createDocuments(datas, { pack: pack.collection, keepId: true });
    });
    // Only delete what verifiably arrived on the shelf.
    const arrived = new Set(created.map(c => c.id));
    const ids = list.map(d => d.id).filter(id => arrived.has(id));
    if (type === "JournalEntry") createdJournals.push(...created);
    await docClass(type).deleteDocuments(ids);
    counts[type] = ids.length;
    if (ids.length < list.length) log(`shelf: ${list.length - ids.length} ${type} documents did not arrive and stayed in the world`);
  }

  await rewriteEverywhere(map);
  if (rag) await rag.indexShelved(createdJournals).catch(err => log("shelf: search index update failed", err));
  if (removeFolders) await removeEmptyFolders(touched);
  return { moved: Object.values(counts).reduce((a, b) => a + b, 0), byType: counts };
}

// ----------------------------------------------------------------- recover ---

/**
 * Bring shelved documents back into the world, into their original folders.
 * @param {{type: string, id: string}[]} entries
 */
export async function recover(entries, { rag = null } = {}) {
  const byType = Map.groupBy(entries, e => e.type);
  const map = new Map();
  const counts = {};
  const shelvedPageUuids = [];
  for (const [type, list] of byType) {
    const pack = findShelfPack(type);
    if (!pack) continue;
    const docs = await pack.getDocuments({ _id__in: list.map(e => e.id) });
    const collection = game.collections.get(type);
    const keep = [];
    const fresh = [];
    for (const d of docs) {
      const info = d.getFlag(MODULE_ID, FLAG) ?? {};
      const data = d.toObject();
      delete data._stats;
      if (data.flags?.[MODULE_ID]) delete data.flags[MODULE_ID][FLAG];
      data.folder = await ensureWorldFolder(type, info.path ?? []);
      (collection.has(d.id) ? fresh : keep).push(data);
      if (type === "JournalEntry") shelvedPageUuids.push(...d.pages.map(p => p.uuid));
    }
    const cls = docClass(type);
    const restored = keep.length ? await cls.createDocuments(keep, { keepId: true }) : [];
    for (const r of restored) map.set(`Compendium.${pack.collection}.${type}.${r.id}`, `${type}.${r.id}`);
    // An ID already taken in the world (someone recreated it): restore under a new ID and repoint links.
    for (const data of fresh) {
      const oldId = data._id;
      delete data._id;
      const [r] = await cls.createDocuments([data]);
      map.set(`Compendium.${pack.collection}.${type}.${oldId}`, `${type}.${r.id}`);
      restored.push(r);
    }
    const back = new Set([...map.keys()].filter(k => k.startsWith(`Compendium.${pack.collection}.`)).map(k => k.split(".").at(-1)));
    await withUnlocked(pack, () => cls.deleteDocuments([...back], { pack: pack.collection }));
    counts[type] = restored.length;
  }
  await rewriteEverywhere(map);
  if (rag && shelvedPageUuids.length) await rag.forget(shelvedPageUuids).catch(err => log("shelf: search index update failed", err));
  return { moved: Object.values(counts).reduce((a, b) => a + b, 0), byType: counts };
}

// ---------------------------------------------------------------- listing ---

/** Everything on the shelf: [{type, id, name, uuid, path, shelvedAt, flags}] */
export async function shelfContents() {
  const out = [];
  for (const type of Object.keys(SHELF_TYPES)) {
    const pack = findShelfPack(type);
    if (!pack) continue;
    const index = await pack.getIndex({ fields: [`flags.${MODULE_ID}`] });
    for (const e of index) {
      const info = e.flags?.[MODULE_ID]?.[FLAG] ?? {};
      out.push({ type, id: e._id, name: e.name, uuid: e.uuid ?? pack.getUuid(e._id), path: info.path ?? [],
        shelvedAt: info.shelvedAt ?? 0, flags: e.flags?.[MODULE_ID] ?? {} });
    }
  }
  return out;
}

/** World documents that could go on the shelf, as a flat tree for one type. */
export function worldTree(type) {
  const collection = game.collections.get(type);
  if (!collection) return [];
  const rows = [];
  const visit = (parent, depth) => {
    const folders = game.folders.filter(f => f.type === type && (f.folder?.id ?? null) === parent)
      .sort((a, b) => a.name.localeCompare(b.name));
    for (const f of folders) {
      rows.push({ kind: "folder", id: f.id, name: f.name, depth, count: folderDocuments(f).length });
      visit(f.id, depth + 1);
    }
    const docs = collection.filter(d => (d.folder?.id ?? null) === parent)
      .sort((a, b) => a.name.localeCompare(b.name));
    for (const d of docs) rows.push({ kind: "doc", id: d.id, uuid: d.uuid, name: d.name, depth, folder: parent });
  };
  visit(null, 0);
  return rows;
}

// --------------------------------------------- assistant: inventory + targets ---

const MAX_INVENTORY = 14_000;

/** A compact listing of the world and the shelf for the assistant to choose targets from. */
export async function inventoryText() {
  const lines = ["In the world (can be shelved):"];
  for (const type of Object.keys(SHELF_TYPES)) {
    const collection = game.collections.get(type);
    if (!collection?.size) continue;
    const groups = Map.groupBy(collection.contents, d => folderPath(d.folder).join("/") || "(no folder)");
    for (const [path, docs] of [...groups].sort()) {
      const names = docs.map(d => d.name).sort();
      lines.push(`- ${type} | ${path} | ${names.slice(0, 40).join("; ")}${names.length > 40 ? `; ...and ${names.length - 40} more` : ""}`);
    }
  }
  const shelved = await shelfContents();
  lines.push("", "On the shelf (can be recovered):");
  if (!shelved.length) lines.push("- (empty)");
  const groups = Map.groupBy(shelved, e => `${e.type} | ${e.path.join("/") || "(no folder)"}`);
  for (const [key, list] of [...groups].sort()) {
    const names = list.map(e => e.name).sort();
    lines.push(`- ${key} | ${names.slice(0, 40).join("; ")}${names.length > 40 ? `; ...and ${names.length - 40} more` : ""}`);
  }
  const text = lines.join("\n");
  return text.length > MAX_INVENTORY ? `${text.slice(0, MAX_INVENTORY)}\n(listing truncated)` : text;
}

const pathMatches = (path, wanted) => {
  const p = path.map(normalizeName).join("/");
  const w = String(wanted).split("/").map(normalizeName).filter(Boolean).join("/");
  return !!w && (p === w || p.startsWith(`${w}/`) || p.endsWith(`/${w}`) || p.includes(`/${w}/`));
};

/**
 * Resolve an assistant action's targets to concrete documents.
 * Targets: {type?, name?, folder?}. Folders include their subfolders.
 */
export async function resolveTargets(action) {
  const types = Object.keys(SHELF_TYPES);
  const found = new Map();
  const missing = [];
  const shelved = action.action === "recover" ? await shelfContents() : [];
  for (const t of action.targets ?? []) {
    const wantTypes = t.type && types.includes(t.type) ? [t.type] : types;
    let hits = [];
    if (action.action === "recover") {
      hits = shelved.filter(e => wantTypes.includes(e.type)
        && (t.name ? normalizeName(e.name) === normalizeName(t.name) : true)
        && (t.folder ? pathMatches(e.path, t.folder) : true)
        && (t.name || t.folder));
      for (const e of hits) found.set(`${e.type}.${e.id}`, { type: e.type, id: e.id, name: e.name, path: e.path });
    } else {
      for (const type of wantTypes) {
        const collection = game.collections.get(type);
        if (!collection) continue;
        hits.push(...collection.filter(d => (t.name ? normalizeName(d.name) === normalizeName(t.name) : true)
          && (t.folder ? pathMatches(folderPath(d.folder), t.folder) : true)
          && (t.name || t.folder)));
      }
      for (const d of hits) found.set(d.uuid, d);
    }
    if (!hits.length) missing.push([t.type, t.folder, t.name].filter(Boolean).join(" › "));
  }
  return { items: [...found.values()], missing };
}

export function describeCounts(byType) {
  return Object.entries(byType).filter(([, n]) => n).map(([t, n]) => `${n} ${SHELF_TYPES[t] ?? t}`).join(", ");
}

/** HTML list for confirmation dialogs. */
export function itemsListHTML(items) {
  const groups = Map.groupBy(items, i => i.documentName ?? i.type);
  return [...groups].map(([type, list]) => `<p><strong>${escapeHTML(SHELF_TYPES[type] ?? type)} (${list.length})</strong><br>`
    + list.slice(0, 30).map(i => escapeHTML(i.name)).join(", ")
    + (list.length > 30 ? `, and ${list.length - 30} more` : "") + "</p>").join("");
}
