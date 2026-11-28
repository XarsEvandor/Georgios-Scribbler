// Sheets and journals for the DM assistant, under stubbed Foundry documents. Run: node module/test/sheets.test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const EN = JSON.parse(readFileSync(new URL("../lang/en.json", import.meta.url), "utf8"));
const fmt = (key, data = {}) => {
  if (!(key in EN)) throw new Error(`no string ${key}`);
  return EN[key].replace(/\{(\w+)\}/g, (_, k) => String(data[k] ?? `{${k}}`));
};

/** A Foundry collection: a Map that iterates its values. */
class Coll extends Map { [Symbol.iterator]() { return this.values(); } }
// Foundry 14 deletes a field with a ForcedDeletion value; older versions use a "-=key" path.
class ForcedDeletion {}
let deletions = 0;
const setProp = (o, path, v) => {
  const keys = path.split(".");
  const last = keys.pop();
  const parent = keys.reduce((x, k) => (x[k] ??= {}), o);
  if (v instanceof ForcedDeletion) { deletions++; delete parent[last]; }
  else if (last.startsWith("-=")) delete parent[last.slice(2)];
  else parent[last] = v;
};
const clone = o => structuredClone(o);

class NumberField {}
class StringField {}
class SetField {}
const FIELDS = { "attributes.movement.speeds.fly": StringField, "attributes.movement.speeds.walk": StringField, "attributes.ac.override": NumberField,
  "abilities.str.value": NumberField, "attributes.hp.max": NumberField, "traits.dr.value": SetField };
const schema = { getField: path => (FIELDS[path] ? new FIELDS[path]() : path === "attributes" ? { fields: {} } : null) };
globalThis.foundry = { data: { fields: { NumberField, StringField, SetField, BooleanField: class {}, ArrayField: class {} }, operators: { ForcedDeletion } } };
let nextId = 0;
function makeItem(actor, data) {
  const item = {
    id: data._id ?? `i${++nextId}`, name: data.name, type: data.type, system: clone(data.system ?? {}), documentName: "Item",
    get uuid() { return `${actor.uuid}.Item.${this.id}`; },
    toObject() { return { _id: this.id, name: this.name, type: this.type, system: clone(this.system) }; },
    async update(d) { for (const [k, v] of Object.entries(d)) setProp(this, k, v); }
  };
  return item;
}
function makeActor({ id, name, system, items = [] }) {
  const actor = {
    id, name, type: "npc", documentName: "Actor", uuid: `Actor.${id}`, system: clone(system), items: new Coll(), isOwner: true,
    toObject() { return { name: this.name, system: clone(this.system), items: [...this.items].map(i => i.toObject()) }; },
    async update(d) { for (const [k, v] of Object.entries(d)) setProp(this, k, v); },
    async createEmbeddedDocuments(_type, datas) {
      return datas.map(d => { const it = makeItem(this, d); this.items.set(it.id, it); return it; });
    },
    async deleteEmbeddedDocuments(_type, ids) { ids.forEach(i => this.items.delete(i)); }
  };
  for (const d of items) { const it = makeItem(actor, d); actor.items.set(it.id, it); }
  Object.defineProperty(actor.system, "schema", { value: schema, enumerable: false });
  return actor;
}

const MINOTAUR = {
  abilities: { str: { value: 18, mod: 4, proficient: 1, save: { value: 7 } }, dex: { value: 12, mod: 1, proficient: 0 }, con: { value: 16, mod: 3, proficient: 1 },
    int: { value: 8, mod: -1, proficient: 0 }, wis: { value: 10, mod: 0, proficient: 0 }, cha: { value: 8, mod: -1, proficient: 0 } },
  attributes: { hp: { value: 400, max: 400, temp: null }, ac: { flat: 15, override: 15, value: 15 }, movement: { speeds: { walk: "30" }, units: "ft" }, prof: 3 },
  details: { cr: 5, type: { value: "monstrosity", subtype: "minotaur" }, biography: { value: "<p>Hill rabble with a peat spade.</p>" } },
  traits: { size: "lg", dr: { value: [], custom: "" }, di: { value: ["poison"], custom: "" } },
  skills: { ath: { value: 1, total: 7 }, acr: { value: 0, total: 1 } }
};
const spade = { name: "Peat Spade", type: "weapon", system: { description: { value: "<p>A heavy spade.</p>" }, damage: { base: { number: 2, denomination: 10, bonus: "9", types: ["bludgeoning"] } },
  activities: { a1: { activation: { type: "action" }, attack: { flat: true, ability: "none", bonus: "10" }, labels: { toHit: "+10", damage: [{ label: "2d10 + 9 Bludgeoning" }] } } } } };
const shoulder = { name: "Shoulder to Shoulder", type: "feat", system: { description: { value: "<p>They can't be shoved.</p>" } } };

const base = makeActor({ id: "mino", name: "Minotaur, acolyte fighter", system: MINOTAUR, items: [spade, shoulder] });
const vinnet = makeActor({ id: "vin", name: "Vinnet Thistlebeard", system: { ...clone(MINOTAUR), details: { cr: 9, type: { value: "humanoid", subtype: "goatfolk" } } } });
// An unlinked token has its own copy of the sheet (Foundry's synthetic actor).
const grukkActor = makeActor({ id: "mino", name: "Minotaur, acolyte fighter", system: MINOTAUR, items: [spade, shoulder] });
grukkActor.uuid = "Scene.temple.Token.grukk.Actor.mino";
const token = (id, name, actor, extra = {}) => ({
  id, name, actor, actorId: actor.id, actorLink: false, disposition: -1, hidden: false, documentName: "Token", uuid: `Scene.temple.Token.${id}`,
  async update(d) { Object.assign(this, d); }, ...extra
});
const grukk = token("grukk", "Grukk Hornsby", grukkActor);
const mavra = token("mavra", "Mavra", makeActor({ id: "mino", name: "Minotaur, acolyte fighter", system: MINOTAUR }));
const vinTok = token("vinnet", "Vinnet Thistlebeard", vinnet, { actorLink: true, disposition: 0 });
const scene = { name: "Chadonvel Temple", uuid: "Scene.temple", tokens: new Coll([[grukk.id, grukk], [mavra.id, mavra], [vinTok.id, vinTok]]) };
const crewPage = { id: "p1", name: "Trouble", type: "text", sort: 0,
  text: { content: `<h2>Who</h2><p>The <strong>faithful</strong> of @UUID[Actor.vin]{Vinnet}.</p><table><tr><td>Grukk</td><td>fights</td></tr></table><ul><li>For the Lord!</li></ul>` } };
const crew = { name: "Trouble: Temple", uuid: "JournalEntry.crew", documentName: "JournalEntry", folder: { name: "Crews", folder: null }, pages: new Coll([["p1", crewPage]]) };
crewPage.parent = crew;
const packItem = { _id: "gx", name: "Greataxe", type: "weapon" };
const greataxe = { name: "Greataxe", toObject: () => ({ _id: "gx", name: "Greataxe", type: "weapon", system: { damage: { base: { number: 1, denomination: 12 } } } }) };

const docs = { "Actor.mino": base, "Actor.vin": vinnet, "Scene.temple.Token.grukk": grukk, "Scene.temple.Token.vinnet": vinTok, "JournalEntry.crew": crew,
  "Compendium.dnd5e.items.Item.gx": greataxe };
globalThis.fromUuid = async uuid => docs[uuid] ?? null;
globalThis.document = { createElement: () => ({}) };
globalThis.game = {
  i18n: { localize: k => fmt(k), format: (k, d) => fmt(k, d) },
  system: { id: "dnd5e" },
  actors: new Coll([["mino", base], ["vin", vinnet]]),
  scenes: [scene],
  journal: new Coll([["crew", crew]]),
  items: new Coll(),
  documentTypes: { Item: ["base", "weapon", "feat", "spell"] },
  packs: [{ documentName: "Item", collection: "dnd5e.items", title: "Items (SRD)", metadata: { packageType: "system" },
    getIndex: async () => new Coll([["gx", packItem]]) }]
};
globalThis.canvas = { scene, tokens: { controlled: [{ document: grukk }] } };

const s = await import("../scripts/sheets.mjs");

// Journals as text keep their lines: headings, paragraphs, table rows, list items, links with their uuid.
assert.equal(s.htmlText(crewPage.text.content), "Who\nThe faithful of Vinnet [Actor.vin].\nGrukk | fights\n- For the Lord!");

// Names in a question: whole names, a first name, possessives; a description is no name.
assert.deepEqual(s.namedIn("Give the bull fighter more strength", ["Grukk Hornsby", "Minotaur, acolyte fighter"]), []);
assert.deepEqual(s.namedIn("What's Vinnet's AC?", ["Vinnet Thistlebeard", "Blake"]), [0]);
assert.deepEqual(s.namedIn("how is blake doing", ["Vinnet Thistlebeard", "Blake"]), [1]);
assert.deepEqual(s.namedIn("the guard", ["Guard One", "Guard Two", "Guard Three"]), []);

// A sheet: where a change lands, the numbers, the items as played, and the data line with the paths to write.
const sheet = s.sheetText(grukkActor, grukk);
assert.match(sheet, /^### Grukk Hornsby \[Scene\.temple\.Token\.grukk\]\nunlinked token: a change here touches only this token; its base sheet is "Minotaur, acolyte fighter" \[Actor\.mino\], used by 2 tokens/);
assert.match(sheet, /npc, CR 5, lg, monstrosity \(minotaur\)/);
assert.match(sheet, /AC 15 · HP 400 of 400 · speed walk 30 ft · proficiency \+3/);
assert.match(sheet, /STR 18 \(\+4\) · DEX 12 \(\+1\)/);
assert.match(sheet, /saves STR \+7, CON · skills ath \+7 · immune to poison/);
assert.match(sheet, /- Peat Spade \(weapon\): \+10 to hit \(fixed bonus, not from an ability\), 2d10 \+ 9 Bludgeoning\. A heavy spade\. \[data: system\.damage\.base\.number=2; system\.damage\.base\.denomination=10; system\.damage\.base\.bonus="9"; system\.activities\.a1\.attack\.bonus="10"\]/);
assert.match(sheet, /biography: Hill rabble with a peat spade\./);
assert.match(sheet, /data: system\.abilities\.str\.value=18; system\.abilities\.str\.proficient=1;.*system\.attributes\.hp\.value=400;.*system\.attributes\.ac\.override=15;.*system\.attributes\.movement\.speeds\.walk="30";.*system\.traits\.dr\.value=\[\];.*system\.skills\.ath\.value=1/);
assert.doesNotMatch(sheet, /ac\.flat/);
// No walk speed stored yet: the data line still offers the path.
assert.match(s.dataLine({ attributes: { movement: { speeds: {} } } }, "dnd5e"), /^system\.attributes\.movement\.speeds\.walk=null$/);
assert.doesNotMatch(sheet, /skills\.acr/);
assert.match(s.sheetText(vinnet, vinTok), /linked token: a change here changes its sheet "Vinnet Thistlebeard" \[Actor\.vin\] itself/);
assert.match(s.sheetText(base), /the sheet itself: a change here reaches every token made from it \(2 on scenes\)/);

// What is open: every token in a line, the selected one marked and its sheet in full, and sheets named in the question.
const view = s.foundryView("Is Vinnet hurt?");
assert.match(view, /^Scene open: Chadonvel Temple \[Scene\.temple\], 3 tokens/);
assert.match(view, /- Grukk Hornsby \[Scene\.temple\.Token\.grukk\]: sheet "Minotaur, acolyte fighter", CR 5 monstrosity \(minotaur\), HP 400\/400, AC 15, hostile, unlinked, SELECTED/);
assert.match(view, /- Vinnet Thistlebeard \[Scene\.temple\.Token\.vinnet\]: CR 9 humanoid \(goatfolk\), HP 400\/400, AC 15, neutral, linked/);
assert.equal(view.match(/^### /gm).length, 2);
assert.match(view, /### Grukk Hornsby/);
assert.match(view, /### Vinnet Thistlebeard \[Scene\.temple\.Token\.vinnet\]/);

// Whole documents on request: by name (tokens on the scene first), by uuid, and the closest names when nothing matches.
const read = await s.readDocuments([{ name: "trouble: temple" }, { uuid: "Scene.temple.Token.grukk" }, { name: "Grukk the Bull" }]);
assert.deepEqual(read.names, ["Trouble: Temple", "Grukk Hornsby"]);
assert.match(read.text, /### Journal "Trouble: Temple" \[JournalEntry\.crew\], folder Crews\n#### Trouble\nWho\n/);
assert.match(read.text, /Not found: "Grukk the Bull"\. Closest names: Grukk Hornsby\./);

// Values that fit the field: numbers stay numbers, lists stay lists; groups and unknown paths are refused.
assert.deepEqual(s.fitValue(18, "22", true), { value: 22 });
assert.deepEqual(s.fitValue([], "fire, cold", true), { value: ["fire", "cold"] });
assert.deepEqual(s.fitValue("30", 40, true), { value: "40" });
assert.equal(s.fitValue({ value: 1 }, 2, true).why, "a group of fields, not one value");
assert.equal(s.fitValue(null, 2, false).why, "this sheet has no such field");
assert.equal(s.fitValue(18, "strong", true).why, "needs a number");

// An edit on the unlinked token: the plan shows each change; Apply writes it on that token only; Undo puts it back.
const action = {
  action: "edit", target: "Scene.temple.Token.grukk",
  changes: [{ path: "system.abilities.str.value", value: 22 }, { path: "system.attributes.hp.max", value: 500 }, { path: "system.abilities.str.strength", value: 3 },
    { path: "system.attributes.ac.override", value: 15 }, { path: "name", value: "Grukk the Strong" }, { path: "system.attributes.movement.speeds.fly", value: 40 },
    { path: "system.attributes", value: 1 }],
  add_items: [{ name: "Greataxe", compendium: true }, { name: "Berserk", type: "feat", description: "Below half HP, +2 damage." }],
  remove_items: ["Shoulder to Shoulder", "Wings"],
  item_changes: [{ item: "Peat Spade", path: "name", value: "Great Spade" }, { item: "Peat Spade", path: "system.description.value", value: "A heavier spade." },
    { item: "Peat Spade", path: "system.activities.a1.attack.bonus", value: 12 }, { item: "Peat Spade", path: "system.damage.base.bonus", value: "11" }]
};
const plan = await s.planEdit(action);
assert.equal(plan.target, "Scene.temple.Token.grukk");
assert.equal(plan.where, "this token only");
assert.deepEqual(plan.rows.map(r => [r.label, r.before, r.after, r.why ?? ""]), [
  ["STR", "18", "22", ""],
  ["HP max", "400", "500", ""],
  ["abilities.str.strength", "none", "3", "this sheet has no such field"],
  ["AC", "15", "15", "already this value"],
  ["Name", "Minotaur, acolyte fighter", "Grukk the Strong", ""],
  ["fly speed", "none", "40", ""],
  ["attributes", "(several fields)", "1", "a group of fields, not one value"],
  ["Peat Spade: Name", "Peat Spade", "Great Spade", ""],
  ["Peat Spade: Description", "A heavy spade.", "A heavier spade.", ""],
  ["Peat Spade: To-hit bonus", "10", "12", ""],
  ["Peat Spade: Damage bonus", "9", "11", ""],
  ["Remove", "Shoulder to Shoulder (feat)", "", ""],
  ["Remove", "Wings", "", "no item named Wings on this sheet"],
  ["Add", "", "Greataxe (weapon, copied from Items (SRD))", ""],
  ["Add", "", "Berserk (feat)", ""]
]);
const card = s.editHtml(plan);
assert.match(card, /<strong>Grukk Hornsby<\/strong> <span class="gs-meta">this token only<\/span>/);
assert.match(card, /<li><span class="gs-edit-label">STR<\/span> <span class="gs-diff"><del>18<\/del> <i class="fa-solid fa-arrow-right"><\/i> <ins>22<\/ins><\/span><\/li>/);
assert.match(card, /<li class="gs-skip">.*no item named Wings/);

const undo = await s.applyEdit(plan);
assert.equal(grukkActor.system.abilities.str.value, 22);
assert.equal(grukkActor.system.attributes.hp.max, 500);
assert.equal(grukkActor.system.attributes.movement.speeds.fly, "40", "a speed is a formula: text");
assert.equal([...grukkActor.items].find(i => i.name === "Great Spade").system.description.value, "<p>A heavier spade.</p>");
assert.equal([...grukkActor.items].find(i => i.name === "Great Spade").system.activities.a1.attack.bonus, "12", "a bonus is a formula: text");
assert.equal(grukk.name, "Grukk the Strong");
assert.equal(grukkActor.name, "Grukk the Strong");
assert.deepEqual([...grukkActor.items].map(i => i.name).sort(), ["Berserk", "Great Spade", "Greataxe"]);
assert.equal([...grukkActor.items].find(i => i.name === "Berserk").system.description.value, "<p>Below half HP, +2 damage.</p>");
assert.equal(base.system.abilities.str.value, 18, "the shared sheet is untouched");

await s.undoEdit(undo);
assert.equal(grukkActor.system.abilities.str.value, 18);
assert.equal(grukkActor.system.attributes.hp.max, 400);
assert.ok(!("fly" in grukkActor.system.attributes.movement.speeds), "a speed the edit added is gone again");
assert.equal(deletions, 1, "removed with Foundry 14's ForcedDeletion, not the deprecated -=key");
assert.equal([...grukkActor.items].find(i => i.name === "Peat Spade").system.description.value, "<p>A heavy spade.</p>");
assert.equal([...grukkActor.items].find(i => i.name === "Peat Spade").system.activities.a1.attack.bonus, "10");
assert.equal([...grukkActor.items].find(i => i.name === "Peat Spade").system.damage.base.bonus, "9");
assert.equal(grukk.name, "Grukk Hornsby");
assert.equal(grukkActor.name, "Minotaur, acolyte fighter");
assert.deepEqual([...grukkActor.items].map(i => i.name).sort(), ["Peat Spade", "Shoulder to Shoulder"]);

// A target nobody has: the card says so and offers nothing to apply.
const none = await s.planEdit({ target: "Scene.temple.Token.nobody", changes: [{ path: "system.abilities.str.value", value: 20 }] });
assert.equal(none.error, 'Scribbler: no token or actor matches "Scene.temple.Token.nobody".');
assert.equal(s.editHtml(none), '<p class="gs-warn-text">Scribbler: no token or actor matches &quot;Scene.temple.Token.nobody&quot;.</p>');

// Every GS key the module and its templates use is in the English strings.
const { readdirSync } = await import("node:fs");
const files = [...readdirSync(new URL("../scripts/", import.meta.url), { recursive: true }).filter(f => f.endsWith(".mjs")).map(f => new URL(`../scripts/${f.replace(/\\/g, "/")}`, import.meta.url)),
  ...readdirSync(new URL("../templates/", import.meta.url)).map(f => new URL(`../templates/${f}`, import.meta.url))];
const missing = new Set();
for (const f of files) {
  const text = readFileSync(f, "utf8");
  for (const m of text.matchAll(/["'`](GS\.[A-Za-z.]+[A-Za-z])["'`]/g)) if (!(m[1] in EN)) missing.add(m[1]);
  if (f.pathname.endsWith("sheets.mjs")) for (const m of text.matchAll(/\bt\("([A-Za-z.]+)"/g)) if (!(`GS.Edit.${m[1]}` in EN)) missing.add(`GS.Edit.${m[1]}`);
}
assert.deepEqual([...missing], []);

console.log("sheets test passed");
