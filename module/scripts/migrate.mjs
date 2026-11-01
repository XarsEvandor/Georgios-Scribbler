import { MODULE_ID } from "./constants.mjs";
import { withUnlocked } from "./shelf.mjs";

/** The module's id up to 0.2.0, when it was called George's Scribbler. */
export const LEGACY_ID = "georges-scribbler";

/**
 * Move settings this browser saved under the old id. Runs for every user at init, before anything reads
 * them, so the GM stays connected to the companion and players keep their microphone choice.
 */
export function migrateClientSettings() {
  const prefix = `${LEGACY_ID}.`;
  for (const key of Object.keys(localStorage)) {
    if (!key.startsWith(prefix)) continue;
    const target = `${MODULE_ID}.${key.slice(prefix.length)}`;
    if (localStorage.getItem(target) === null) localStorage.setItem(target, localStorage.getItem(key));
    localStorage.removeItem(key);
  }
}

/** The update that moves a document's old-id flags under the new id and deletes the old ones. */
function flagUpdate(doc) {
  const old = doc._source.flags?.[LEGACY_ID];
  if (old === undefined) return null;
  const update = { _id: doc.id, [`flags.-=${LEGACY_ID}`]: null };
  // Documents back from the Shelf keep an empty object under the old id; that only needs deleting.
  if (!foundry.utils.isEmpty(old)) {
    update[`flags.${MODULE_ID}`] = foundry.utils.mergeObject(foundry.utils.deepClone(old), doc._source.flags?.[MODULE_ID] ?? {});
  }
  return update;
}

async function migrateDocuments(cls, docs, options = {}) {
  let count = 0;
  // Journal pages carry flags of their own: which generated page they are, and the hash that spots hand edits.
  for (const doc of docs) {
    if (doc.documentName !== "JournalEntry") continue;
    const pages = doc.pages.map(flagUpdate).filter(Boolean);
    if (pages.length) await doc.updateEmbeddedDocuments("JournalEntryPage", pages);
    count += pages.length;
  }
  const updates = docs.map(flagUpdate).filter(Boolean);
  if (updates.length) await cls.updateDocuments(updates, options);
  return count + updates.length;
}

async function migrateWorldSettings() {
  const storage = game.settings.storage.get("world");
  const old = storage.filter(s => s.key.startsWith(`${LEGACY_ID}.`));
  for (const doc of old) {
    const key = doc.key.slice(LEGACY_ID.length + 1);
    if (game.settings.settings.has(`${MODULE_ID}.${key}`) && !storage.getSetting(`${MODULE_ID}.${key}`)) {
      await game.settings.set(MODULE_ID, key, doc.value);
    }
  }
  if (old.length) await getDocumentClass("Setting").deleteDocuments(old.map(d => d.id));
  return old.length;
}

/**
 * Once per world, move everything saved under the old id: world settings, the flags that tie the Chronicle
 * together, and the Shelf's records in the world compendiums. The active GM runs it before anything else
 * reads them, so links, review state and shelved documents carry on as before.
 */
export async function migrateWorld() {
  if (game.modules.get(LEGACY_ID)?.active) ui.notifications.warn(game.i18n.localize("GS.Migrate.OldActive"), { permanent: true });
  if (game.users.activeGM !== game.user || game.settings.get(MODULE_ID, "legacyMigrated")) return;
  let moved = await migrateWorldSettings();
  for (const collection of [game.folders, game.journal, game.actors, game.items, game.scenes, game.tables,
    game.macros, game.playlists, game.cards]) {
    moved += await migrateDocuments(collection.documentClass, collection.contents);
  }
  for (const pack of game.packs.filter(p => p.metadata.packageType === "world")) {
    const index = await pack.getIndex({ fields: [`flags.${LEGACY_ID}`] });
    const ids = index.filter(e => e.flags?.[LEGACY_ID]).map(e => e._id);
    if (!ids.length) continue;
    moved += await withUnlocked(pack, async () => {
      const docs = await pack.getDocuments({ _id__in: ids });
      return migrateDocuments(pack.documentClass, docs, { pack: pack.collection });
    });
  }
  await game.settings.set(MODULE_ID, "legacyMigrated", true);
  if (moved) ui.notifications.info(game.i18n.format("GS.Migrate.Done", { count: moved }));
}
