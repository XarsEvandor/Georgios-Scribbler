// Loads the module under stubbed Foundry globals: catches broken imports and top-level errors,
// then unit-tests the pure helpers. Run: node module/test/smoke.test.mjs
import assert from "node:assert/strict";

const hooks = {};
class ApplicationV2 { constructor(options = {}) { this.options = options; } render() { return this; } }
globalThis.foundry = {
  applications: {
    api: { ApplicationV2, DialogV2: class {}, HandlebarsApplicationMixin: Base => class extends Base {} },
    handlebars: { loadTemplates: () => {} },
    ux: { TextEditor: { implementation: { enrichHTML: async h => h } }, FormDataExtended: class {} },
    instances: new Map()
  },
  utils: { debounce: f => f, throttle: f => f, deepClone: o => structuredClone(o) }
};
globalThis.Hooks = {
  on: (name, fn) => { (hooks[name] ??= []).push(fn); return fn; },
  once: (name, fn) => { (hooks[name] ??= []).push(fn); return fn; },
  off: () => {},
  callAll: (name, ...args) => (hooks[name] ?? []).forEach(fn => fn(...args))
};
globalThis.CONST = { DOCUMENT_OWNERSHIP_LEVELS: { INHERIT: -1, NONE: 0, LIMITED: 1, OBSERVER: 2, OWNER: 3 },
  JOURNAL_ENTRY_PAGE_FORMATS: { HTML: 1, MARKDOWN: 2 } };
globalThis.document = { createElement: () => ({ set innerHTML(v) { this.textContent = v.replace(/<[^>]+>/g, ""); } }) };

await import("../scripts/main.mjs");
for (const h of ["init", "ready", "getSceneControlButtons", "renderJournalDirectory", "georgios-scribbler.activeChanged"]) {
  assert.ok(hooks[h]?.length, `hook ${h} registered`);
}

const c = await import("../scripts/constants.mjs");
assert.equal(c.normalizeName("The Gilded Eel"), "gilded eel");
assert.equal(c.normalizeName("Bräm  Thistle-wick!"), "bram thistle wick");
assert.equal(c.normalizeName("Ο Μπράμ"), c.normalizeName("μπραμ"));
assert.equal(c.normalizeName("Η Ταβέρνα του Χέλι"), "ταβερνα του χελι");
assert.equal(c.hashString("abc"), c.hashString("abc"));
assert.notEqual(c.hashString("abc"), c.hashString("abd"));
const bytes = new Uint8Array(70_000).map((_, i) => i % 256);
assert.deepEqual(c.base64ToBytes(c.bufferToBase64(bytes.buffer)), bytes);
assert.equal(c.escapeHTML(`<a href="x">'&'</a>`), "&lt;a href=&quot;x&quot;&gt;&#39;&amp;&#39;&lt;/a&gt;");

// Link resolution with a stubbed journal collection.
globalThis.game = {
  journal: [
    { name: "Bram Thistlewick", uuid: "JournalEntry.bram", getFlag: (_m, k) => ({ kind: "entity", aliases: ["Old Kettle"] })[k] },
    { name: "The Gilded Eel", uuid: "JournalEntry.eel", getFlag: (_m, k) => ({ kind: "entity", aliases: [] })[k] }
  ]
};
const { JournalWriter } = await import("../scripts/journal-writer.mjs");
const html = JournalWriter.resolveLinks("<p>[[Bram Thistlewick]] at [[Gilded Eel]], aka [[old kettle]], met [[Nobody <b>]]</p>");
assert.equal(html, "<p>@UUID[JournalEntry.bram]{Bram Thistlewick} at @UUID[JournalEntry.eel]{Gilded Eel}, aka "
  + "@UUID[JournalEntry.bram]{old kettle}, met Nobody &lt;b&gt;</p>");

// Shelf: link rewriting both ways, including page links and legacy @Actor[...] links.
const shelf = await import("../scripts/shelf.mjs");
const toShelf = new Map([["Actor.abc", "Compendium.world.scribbler-shelf-actor.Actor.abc"],
  ["JournalEntry.j1", "Compendium.world.scribbler-shelf-journalentry.JournalEntry.j1"]]);
const text = "@UUID[Actor.abc]{Bram} @Actor[abc]{Bram} @UUID[JournalEntry.j1.JournalEntryPage.p9]{Page} @UUID[Actor.zzz]{Other}";
const shelved = shelf.rewriteLinks(text, toShelf);
assert.equal(shelved, "@UUID[Compendium.world.scribbler-shelf-actor.Actor.abc]{Bram} "
  + "@UUID[Compendium.world.scribbler-shelf-actor.Actor.abc]{Bram} "
  + "@UUID[Compendium.world.scribbler-shelf-journalentry.JournalEntry.j1.JournalEntryPage.p9]{Page} @UUID[Actor.zzz]{Other}");
const back = new Map([...toShelf].map(([a, b]) => [b, a]));
assert.equal(shelf.rewriteLinks(shelved, back),
  "@UUID[Actor.abc]{Bram} @UUID[Actor.abc]{Bram} @UUID[JournalEntry.j1.JournalEntryPage.p9]{Page} @UUID[Actor.zzz]{Other}");

// Shelf: resolving assistant targets against the world.
const ch1 = { name: "Chapter 1", ancestors: [{ name: "Saltmarsh" }] };
const doc = (documentName, id, name, folder = null) => ({ documentName, id, name, folder, uuid: `${documentName}.${id}` });
const scenes = [doc("Scene", "s1", "Gilded Eel", ch1), doc("Scene", "s2", "Lighthouse", ch1), doc("Scene", "s3", "Town Map")];
const actors = [doc("Actor", "a1", "Bram Thistlewick"), doc("Actor", "a2", "Goblin Boss", ch1)];
game.collections = new Map([["Scene", scenes], ["Actor", actors]]);
game.packs = { find: () => null };
assert.deepEqual(shelf.folderPath(ch1), ["Saltmarsh", "Chapter 1"]);
const r = await shelf.resolveTargets({ action: "shelve", targets: [
  { type: "Scene", folder: "Saltmarsh/Chapter 1" }, { type: "Actor", name: "bram thistlewick" }, { name: "Nobody" }] });
assert.deepEqual(r.items.map(d => d.id).sort(), ["a1", "s1", "s2"]);
assert.deepEqual(r.missing, ["Nobody"]);
const byFolderName = await shelf.resolveTargets({ action: "shelve", targets: [{ folder: "chapter 1" }] });
assert.deepEqual(byFolderName.items.map(d => d.id).sort(), ["a2", "s1", "s2"]);

// Shelf: safety checks.
game.users = [{ name: "Maria", character: { id: "a2" } }];
game.scenes = [{ uuid: "Scene.s3", name: "Town Map", tokens: [{ actorId: "a1" }], notes: [] }];
const check = shelf.checkShelve([actors[0], actors[1], { ...scenes[0], active: true }]);
assert.deepEqual(check.allowed.map(d => d.id), ["a1"]);
assert.equal(check.blocked.length, 2);
assert.match(check.warnings[0], /Bram Thistlewick has tokens on Town Map/);

console.log("module smoke test passed");
