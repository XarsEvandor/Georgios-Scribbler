/**
 * Sheets and journals for the DM assistant: what is open in Foundry as text, whole documents on the
 * assistant's request, and the sheet edits it proposes (planned, applied on the GM's click, undone).
 */
import { escapeHTML, normalizeName } from "./constants.mjs";

const ABILITIES = ["str", "dex", "con", "int", "wis", "cha"];
const MAX_TOKENS_LISTED = 80;
const MAX_SHEETS = 3;
const MAX_SHEET_CHARS = 7000;
const MAX_JOURNAL_CHARS = 12000;
const MAX_READ_CHARS = 30000;

const t = (key, data) => (data ? game.i18n.format(`GS.Edit.${key}`, data) : game.i18n.localize(`GS.Edit.${key}`));
const signed = n => (Number(n) >= 0 ? `+${Number(n)}` : `${Number(n)}`);
const isNum = v => typeof v === "number" && Number.isFinite(v);
const getProp = (o, path) => path.split(".").reduce((x, k) => (x == null ? undefined : x[k]), o);
const hasProp = (o, path) => {
  const keys = path.split(".");
  const last = keys.pop();
  const parent = keys.reduce((x, k) => (x == null ? undefined : x[k]), o);
  return parent != null && typeof parent === "object" && Object.prototype.hasOwnProperty.call(parent, last);
};
const cut = (s, n) => (s.length > n ? `${s.slice(0, n - 3).trimEnd()}...` : s);
const list = v => (v instanceof Set ? [...v] : Array.isArray(v) ? v : []);

/** HTML as plain text with its lines kept (paragraphs, list items, table rows), links as "label [uuid]". */
export function htmlText(html) {
  const marked = String(html ?? "")
    .replace(/@UUID\[([^\]]+)\]\{([^}]*)\}/g, "$2 [$1]")
    .replace(/@UUID\[([^\]]+)\]/g, "[$1]")
    .replace(/<\/(p|div|li|h[1-6]|tr|blockquote|section|table)>|<br\s*\/?>/gi, "\n")
    .replace(/<\/t[dh]>/gi, " | ")
    .replace(/<li[^>]*>/gi, "- ");
  let text;
  if (typeof DOMParser !== "undefined") text = new DOMParser().parseFromString(marked, "text/html").body.textContent ?? "";
  else text = marked.replace(/<[^>]*>/g, "").replace(/&nbsp;/g, " ").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, "&");
  return text.split("\n").map(l => l.replace(/[ \t]+/g, " ").replace(/\s*\|\s*$/, "").trim()).filter(Boolean).join("\n");
}

/** The leaves of an object as [path, value]: numbers, text, true/false, nothing, lists of those. */
export function leaves(obj, prefix = "", out = []) {
  if (obj instanceof Set) obj = [...obj];
  if (Array.isArray(obj)) {
    if (obj.every(v => v === null || typeof v !== "object")) out.push([prefix, obj]);
    return out;
  }
  if (obj !== null && typeof obj === "object") {
    for (const [k, v] of Object.entries(obj)) leaves(v, prefix ? `${prefix}.${k}` : k, out);
    return out;
  }
  out.push([prefix, obj ?? null]);
  return out;
}

const showValue = v => (v === null || v === undefined || v === "" ? "none"
  : Array.isArray(v) ? (v.length ? v.join(", ") : "none")
  : typeof v === "string" ? cut(htmlText(v) || v, 90)
  : typeof v === "object" ? t("Fields") : String(v));

/** The parts of a dnd5e sheet worth writing to, as they are stored ("data" line of a sheet). */
const DND5E_DATA = [
  /^abilities\.\w+\.(value|proficient)$/,
  /^attributes\.hp\.(value|max|temp|tempmax)$/,
  /^attributes\.ac\.override$/,
  /^attributes\.movement\.(speeds\.)?(walk|fly|swim|climb|burrow|hover)$/,
  /^attributes\.senses\.(ranges\.)?(darkvision|blindsight|tremorsense|truesight)$/,
  /^details\.(cr|level|alignment)$/,
  /^details\.type\.(value|subtype|custom)$/,
  /^traits\.(size)$/,
  /^traits\.(dr|di|dv|ci)\.(value|custom)$/,
  /^traits\.languages\.(value|custom)$/
];

/** The data line: every stored path the assistant may write, with its value now. */
export function dataLine(system, systemId) {
  const all = leaves(system ?? {});
  const keep = systemId === "dnd5e"
    ? all.filter(([p, v]) => DND5E_DATA.some(r => r.test(p)) || (/^skills\.\w+\.value$/.test(p) && v))
    : all.filter(([, v]) => v !== null && v !== "" && !(Array.isArray(v) && !v.length));
  const speeds = system?.attributes?.movement?.speeds;
  if (systemId === "dnd5e" && speeds && typeof speeds === "object" && !("walk" in speeds)) keep.push(["attributes.movement.speeds.walk", null]);
  const text = keep.map(([p, v]) => `system.${p}=${JSON.stringify(v)}`).join("; ");
  return cut(text, 3000);
}

const typeLabel = type => {
  if (!type) return null;
  if (typeof type === "string") return type;
  const value = type.value === "custom" ? type.custom : (globalThis.CONFIG?.DND5E?.creatureTypes?.[type.value]?.label ?? type.value);
  return [value, type.subtype ? `(${type.subtype})` : ""].filter(Boolean).join(" ") || null;
};

const label = (table, key) => {
  const v = globalThis.CONFIG?.DND5E?.[table]?.[key];
  return (typeof v === "string" ? v : v?.label) ?? key;
};

const crText = cr => (cr === 0.125 ? "1/8" : cr === 0.25 ? "1/4" : cr === 0.5 ? "1/2" : String(cr));

function dnd5eLines(actor) {
  const s = actor.system ?? {};
  const lines = [];
  const a = s.attributes ?? {};
  const head = [actor.type, s.details?.cr != null ? `CR ${crText(s.details.cr)}` : null, s.details?.level ? `level ${s.details.level}` : null,
    s.traits?.size ? label("actorSizes", s.traits.size) : null, typeLabel(s.details?.type),
    typeof s.details?.race === "string" ? s.details.race : s.details?.race?.name].filter(Boolean);
  lines.push(head.join(", "));
  const hp = a.hp ?? {};
  const moves = a.movement?.speeds ?? a.movement ?? {};
  const speed = ["walk", "fly", "swim", "climb", "burrow"].filter(k => Number(moves[k]) > 0).map(k => `${k} ${moves[k]} ft`).join(", ");
  lines.push([a.ac?.value != null ? `AC ${a.ac.value}` : null, hp.max != null ? `HP ${hp.value ?? 0} of ${hp.max}${hp.temp ? `, temp ${hp.temp}` : ""}` : null,
    speed ? `speed ${speed}` : null, a.prof ? `proficiency ${signed(a.prof)}` : null].filter(Boolean).join(" · "));
  const ab = s.abilities ?? {};
  lines.push(ABILITIES.filter(k => ab[k]).map(k => `${k.toUpperCase()} ${ab[k].value}${isNum(ab[k].mod) ? ` (${signed(ab[k].mod)})` : ""}`).join(" · "));
  const saves = ABILITIES.filter(k => ab[k]?.proficient).map(k => {
    const v = isNum(ab[k].save) ? ab[k].save : ab[k].save?.value;
    return `${k.toUpperCase()} ${isNum(v) ? signed(v) : ""}`.trim();
  });
  const skills = Object.entries(s.skills ?? {}).filter(([, v]) => Number(v?.value) > 0).map(([k, v]) => `${label("skills", k)} ${isNum(v.total) ? signed(v.total) : ""}`.trim());
  const senseSrc = a.senses?.ranges ?? a.senses ?? {};
  const senses = ["darkvision", "blindsight", "tremorsense", "truesight"].filter(k => Number(senseSrc[k]) > 0).map(k => `${k} ${senseSrc[k]} ft`);
  const more = [saves.length ? `saves ${saves.join(", ")}` : null, skills.length ? `skills ${skills.join(", ")}` : null, senses.length ? `senses ${senses.join(", ")}` : null];
  const tr = s.traits ?? {};
  for (const [k, name, table] of [["dr", "resists", "damageTypes"], ["di", "immune to", "damageTypes"], ["dv", "vulnerable to", "damageTypes"], ["ci", "condition immunities", "conditionTypes"]]) {
    const vals = [...list(tr[k]?.value).map(v => label(table, v)), tr[k]?.custom].filter(Boolean);
    if (vals.length) more.push(`${name} ${vals.join(", ")}`);
  }
  const langs = [...list(tr.languages?.value).map(v => label("languages", v)), tr.languages?.custom].filter(Boolean);
  if (langs.length) more.push(`languages ${langs.join(", ")}`);
  if (more.some(Boolean)) lines.push(more.filter(Boolean).join(" · "));
  return lines.filter(Boolean);
}

/** One item: what it does at the table (attacks, damage, saves, uses) and its text. */
export function itemLine(item) {
  const s = item.system ?? {};
  const kind = [item.type, s.type?.value && typeof s.type.value === "string" ? s.type.value : null].filter(Boolean).join(", ");
  const bits = [];
  const acts = s.activities ? [...(s.activities.values?.() ?? Object.values(s.activities))] : [];
  for (const act of acts) {
    const lb = act.labels ?? {};
    const part = [];
    if (act.activation?.type && act.activation.type !== "action") part.push(act.activation.type);
    if (lb.toHit) part.push(`${lb.toHit} to hit${act.attack?.flat ? " (fixed bonus, not from an ability)" : ""}`);
    if (lb.save) part.push(lb.save);
    const dmg = (lb.damage ?? lb.damages ?? []).map(d => d.label ?? d.formula).filter(Boolean);
    if (dmg.length) part.push(dmg.join(" + "));
    if (part.length) bits.push(part.join(", "));
  }
  const uses = s.uses;
  if (uses?.max) bits.push(`uses ${Math.max(0, Number(uses.max) - Number(uses.spent ?? 0))} of ${uses.max}`);
  const recharge = list(uses?.recovery).find(r => r?.period === "recharge");
  if (recharge) bits.push(`recharge ${recharge.formula ?? 6}${Number(recharge.formula) < 6 ? "-6" : ""}`);
  if (s.quantity > 1) bits.push(`x${s.quantity}`);
  if (s.level != null && item.type === "spell") bits.push(s.level ? `level ${s.level}` : "cantrip");
  if (s.equipped === false && ["weapon", "equipment"].includes(item.type)) bits.push("not equipped");
  const text = htmlText(s.description?.value ?? "");
  const paths = itemPaths(item);
  return `- ${item.name} (${kind})${bits.length ? `: ${bits.join("; ")}` : ""}${text ? `. ${cut(text.replace(/\n/g, " "), 260)}` : ""}`
    + (paths.length ? ` [data: ${paths.join("; ")}]` : "");
}

/** Where an item keeps its numbers in play: base damage dice, the to-hit bonus and save DC of each activity. */
export function itemPaths(item) {
  const src = (typeof item.toObject === "function" ? item.toObject() : item).system ?? {};
  const out = [];
  const base = src.damage?.base;
  if (base && (base.number || base.denomination)) {
    for (const k of ["number", "denomination", "bonus"]) if (k in base) out.push(`system.damage.base.${k}=${JSON.stringify(base[k] ?? null)}`);
  }
  for (const [id, a] of Object.entries(src.activities ?? {})) {
    if (a?.attack && "bonus" in a.attack) out.push(`system.activities.${id}.attack.bonus=${JSON.stringify(a.attack.bonus ?? "")}`);
    if (a?.save?.dc && "formula" in a.save.dc) out.push(`system.activities.${id}.save.dc.formula=${JSON.stringify(a.save.dc.formula ?? "")}`);
  }
  return out;
}

/** How many tokens on all scenes use this actor. */
function tokensOf(actor) {
  let n = 0;
  for (const scene of game.scenes ?? []) for (const tk of scene.tokens ?? []) if (tk.actorId === actor.id) n++;
  return n;
}

/** Where a change would land: this token only, the sheet itself, or the actor and every token of it. */
function whereText(actor, token) {
  if (!token) return `the sheet itself: a change here reaches every token made from it (${tokensOf(actor)} on scenes)`;
  const base = game.actors?.get(token.actorId);
  if (token.actorLink) return `linked token: a change here changes its sheet "${base?.name ?? actor.name}" [${base?.uuid ?? actor.uuid}] itself`;
  return `unlinked token: a change here touches only this token; its base sheet is "${base?.name ?? actor.name}" [${base?.uuid ?? "?"}], used by ${base ? tokensOf(base) : 1} tokens`;
}

/** A sheet as text: who, where a change lands, the numbers, the items, the story, and the data line. */
export function sheetText(actor, token = null) {
  const name = token?.name ?? actor.name;
  const uuid = token?.uuid ?? actor.uuid;
  const lines = [`### ${name} [${uuid}]`, whereText(actor, token)];
  if (token && token.name !== actor.name) lines.push(`sheet name: ${actor.name}`);
  const systemId = game.system?.id;
  if (systemId === "dnd5e") lines.push(...dnd5eLines(actor));
  else lines.push(actor.type);
  const items = [...(actor.items ?? [])];
  if (items.length) lines.push("items:", ...items.slice(0, 40).map(itemLine));
  if (items.length > 40) lines.push(`(${items.length - 40} more items)`);
  const bio = htmlText(actor.system?.details?.biography?.value ?? "");
  if (bio) lines.push(`biography: ${cut(bio.replace(/\n/g, " "), 900)}`);
  const source = typeof actor.toObject === "function" ? actor.toObject() : actor;
  lines.push(`data: ${dataLine(source.system, systemId)}`);
  return cut(lines.join("\n"), MAX_SHEET_CHARS);
}

export function journalText(entry, only = null) {
  const folder = [];
  for (let f = entry.folder; f; f = f.folder) folder.unshift(f.name);
  const lines = [`### Journal "${entry.name}" [${entry.uuid}]${folder.length ? `, folder ${folder.join(" / ")}` : ""}`];
  const pages = [...(entry.pages ?? [])].filter(p => !only || p.id === only.id).sort((a, b) => (a.sort ?? 0) - (b.sort ?? 0));
  for (const p of pages) {
    lines.push(`#### ${p.name}`);
    if (p.type === "text") lines.push(htmlText(p.text?.content ?? "") || "(empty)");
    else lines.push(`(${p.type} page${p.src ? `: ${p.src}` : ""})`);
  }
  const text = lines.join("\n");
  return text.length > MAX_JOURNAL_CHARS ? `${text.slice(0, MAX_JOURNAL_CHARS)}\n(cut at ${MAX_JOURNAL_CHARS} characters)` : text;
}

function itemText(item) {
  return `### Item ${item.name} [${item.uuid}]\n${itemLine(item)}\ndata: ${dataLine(item.toObject?.().system ?? item.system, "")}`;
}

const DISPOSITION = { 1: "friendly", 0: "neutral", "-1": "hostile", "-2": "secret" };

/** One token on the scene in a line: who, which sheet, the numbers that matter in a fight. */
export function tokenLine(token, selected = false) {
  const actor = token.actor;
  const bits = [];
  if (actor && actor.name !== token.name) bits.push(`sheet "${actor.name}"`);
  if (actor && game.system?.id === "dnd5e") {
    const s = actor.system ?? {};
    const kind = [s.details?.cr != null ? `CR ${crText(s.details.cr)}` : null, typeLabel(s.details?.type)].filter(Boolean).join(" ");
    if (kind) bits.push(kind);
    const hp = s.attributes?.hp;
    if (hp?.max != null) bits.push(`HP ${hp.value ?? 0}/${hp.max}`);
    if (s.attributes?.ac?.value != null) bits.push(`AC ${s.attributes.ac.value}`);
  } else if (actor) bits.push(actor.type);
  if (!actor) bits.push("no sheet");
  bits.push(DISPOSITION[token.disposition] ?? "neutral");
  bits.push(token.actorLink ? "linked" : "unlinked");
  if (token.hidden) bits.push("hidden");
  if (selected) bits.push("SELECTED");
  return `- ${token.name} [${token.uuid}]: ${bits.join(", ")}`;
}

/** Names in a question: the whole name, or a first name of four letters or more that only one or two share. */
export function namedIn(question, names) {
  const plain = x => normalizeName(x).replace(/'s\b/g, "").replace(/'/g, " ").replace(/\s+/g, " ").trim();
  const q = ` ${plain(question)} `;
  const norm = names.map(plain);
  const first = new Map();
  for (const n of norm) {
    const w = n.split(" ");
    if (w.length > 1 && w[0].length >= 4) first.set(w[0], (first.get(w[0]) ?? 0) + 1);
  }
  const hits = [];
  norm.forEach((n, i) => {
    if (!n) return;
    const w = n.split(" ")[0];
    if (q.includes(` ${n} `) || (n.includes(" ") && w.length >= 4 && first.get(w) <= 2 && q.includes(` ${w} `))) hits.push(i);
  });
  return hits;
}

/** What is open in Foundry: the scene, its tokens, and the sheets of the tokens selected or named. */
export function foundryView(question = "") {
  const scene = globalThis.canvas?.scene ?? null;
  const tokens = scene ? [...scene.tokens] : [];
  const picked = new Set((globalThis.canvas?.tokens?.controlled ?? []).map(o => o.document?.id));
  const out = [];
  if (scene) {
    out.push(`Scene open: ${scene.name} [${scene.uuid}], ${tokens.length} tokens`);
    for (const tk of tokens.slice(0, MAX_TOKENS_LISTED)) out.push(tokenLine(tk, picked.has(tk.id)));
    if (tokens.length > MAX_TOKENS_LISTED) out.push(`(${tokens.length - MAX_TOKENS_LISTED} more tokens)`);
  } else out.push("No scene is open.");
  const sheets = [];
  const seen = new Set();
  const add = (actor, token) => {
    if (!actor) return;
    const key = token?.uuid ?? actor.uuid;
    if (seen.has(key) || sheets.length >= MAX_SHEETS * 2) return;
    seen.add(key);
    if (token?.actorLink) seen.add(actor.uuid);
    sheets.push(sheetText(actor, token));
  };
  for (const tk of tokens.filter(x => picked.has(x.id)).slice(0, MAX_SHEETS)) if (tk.actor) add(tk.actor, tk);
  if (question) {
    const named = namedIn(question, tokens.map(x => x.name)).map(i => tokens[i]).filter(x => x.actor).slice(0, MAX_SHEETS);
    for (const tk of named) add(tk.actor, tk);
    const actors = [...(game.actors ?? [])];
    const onScene = new Set(named.map(x => x.actorLink && x.actorId));
    for (const i of namedIn(question, actors.map(a => a.name)).slice(0, MAX_SHEETS)) if (!onScene.has(actors[i].id)) add(actors[i]);
  }
  if (sheets.length) out.push("", "Sheets (selected or named):", ...sheets);
  return out.join("\n");
}

/** Documents by name: tokens on the open scene first, then actors, journals and items; exact names, then all words. */
export function findByName(name) {
  const n = normalizeName(name);
  if (!n) return [];
  const pools = [[...(globalThis.canvas?.scene?.tokens ?? [])], [...(game.actors ?? [])], [...(game.journal ?? [])], [...(game.items ?? [])]];
  const pick = test => {
    const out = [];
    const linked = new Set();
    for (const pool of pools) for (const doc of pool) {
      if (out.length >= 3 || !test(normalizeName(doc.name))) continue;
      if (doc.documentName === "Actor" && linked.has(doc.id)) continue;
      if (doc.documentName === "Token" && doc.actorLink) linked.add(doc.actorId);
      out.push(doc);
    }
    return out;
  };
  const exact = pick(x => x === n);
  if (exact.length) return exact;
  const words = n.split(" ").filter(w => w.length > 2);
  return words.length ? pick(x => words.every(w => x.includes(w))) : [];
}

function nearest(name) {
  const words = new Set(normalizeName(name).split(" ").filter(w => w.length > 2));
  const all = [...(globalThis.canvas?.scene?.tokens ?? []), ...(game.actors ?? []), ...(game.journal ?? [])];
  return [...new Set(all.map(d => d.name))]
    .map(n => ({ n, score: normalizeName(n).split(" ").filter(w => words.has(w)).length }))
    .filter(x => x.score > 0).sort((a, b) => b.score - a.score).slice(0, 6).map(x => x.n);
}

/** A document as text for the assistant, whatever it is. */
export function docText(doc) {
  switch (doc?.documentName) {
    case "Token": return doc.actor ? sheetText(doc.actor, doc) : `### ${doc.name} [${doc.uuid}]\n(no sheet)`;
    case "Actor": return sheetText(doc);
    case "JournalEntry": return journalText(doc);
    case "JournalEntryPage": return journalText(doc.parent, doc);
    case "Item": return itemText(doc);
    case "Scene": return [`### Scene ${doc.name} [${doc.uuid}]`, ...[...doc.tokens].slice(0, MAX_TOKENS_LISTED).map(tk => tokenLine(tk))].join("\n");
    default: return `### ${doc?.name ?? "?"}\n(${doc?.documentName ?? "unknown"}: not readable here)`;
  }
}

/** The documents the assistant asked for, as one text block, and the names found. */
export async function readDocuments(requests) {
  const parts = [];
  const names = [];
  for (const req of (requests ?? []).slice(0, 4)) {
    let docs = [];
    if (req.uuid) {
      const doc = await fromUuid(req.uuid).catch(() => null);
      if (doc) docs = [doc];
    }
    if (!docs.length && req.name) docs = findByName(req.name);
    if (!docs.length) {
      const near = req.name ? nearest(req.name) : [];
      parts.push(`Not found: "${req.name ?? req.uuid}".${near.length ? ` Closest names: ${near.join(", ")}.` : ""}`);
      continue;
    }
    for (const doc of docs) {
      parts.push(docText(doc));
      names.push(doc.name);
    }
  }
  let text = parts.join("\n\n");
  if (text.length > MAX_READ_CHARS) text = `${text.slice(0, MAX_READ_CHARS)}\n(cut at ${MAX_READ_CHARS} characters)`;
  return { text, names };
}

/* ---------------------------------------------------------------- */
/*  Edits                                                            */
/* ---------------------------------------------------------------- */

const SKILL = /^system\.skills\.(\w+)\.value$/;
const LABELS = [
  [/^name$/, () => t("Label.Name")],
  [/^system\.abilities\.(\w+)\.value$/, m => m[1].toUpperCase()],
  [/^system\.abilities\.(\w+)\.proficient$/, m => t("Label.Save", { ability: m[1].toUpperCase() })],
  [/^system\.attributes\.hp\.value$/, () => "HP"],
  [/^system\.attributes\.hp\.max$/, () => t("Label.HpMax")],
  [/^system\.attributes\.hp\.temp$/, () => t("Label.HpTemp")],
  [/^system\.attributes\.ac\.(flat|override)$/, () => "AC"],
  [/^system\.attributes\.ac\.calc$/, () => t("Label.AcCalc")],
  [/^system\.attributes\.movement\.(?:speeds\.)?(\w+)$/, m => t("Label.Speed", { kind: m[1] })],
  [/^system\.details\.cr$/, () => "CR"],
  [/^system\.traits\.dr\.value$/, () => t("Label.Resists")],
  [/^system\.traits\.di\.value$/, () => t("Label.Immune")],
  [/^system\.traits\.dv\.value$/, () => t("Label.Vulnerable")],
  [/^system\.traits\.ci\.value$/, () => t("Label.Conditions")],
  [SKILL, m => t("Label.Skill", { skill: label("skills", m[1]) })],
  [/^system\.description\.value$/, () => t("Label.Description")],
  [/^system\.damage\.base\.number$/, () => t("Label.DamageDice")],
  [/^system\.damage\.base\.denomination$/, () => t("Label.DamageDie")],
  [/^system\.damage\.base\.bonus$/, () => t("Label.DamageBonus")],
  [/^system\.activities\.\w+\.attack\.bonus$/, () => t("Label.ToHit")],
  [/^system\.activities\.\w+\.save\.dc\.formula$/, () => t("Label.SaveDc")],
  [/^system\.details\.biography\.value$/, () => t("Label.Biography")]
];

export function pathLabel(path) {
  for (const [re, fn] of LABELS) {
    const m = path.match(re);
    if (m) return fn(m);
  }
  return path.replace(/^system\./, "");
}

/**
 * The value to write at a path whose value now is `before`, or { why } when it does not fit:
 * numbers stay numbers, text stays text, lists stay lists.
 */
export function fitValue(before, value, exists, kind = null) {
  if (!exists) return { why: t("NoPath") };
  if (kind === "group") return { why: t("Group") };
  if (before === null || before === undefined) before = { number: null, string: "", list: [], boolean: null }[kind] ?? before;
  if (before === null && kind === "number") {
    const n = typeof value === "string" && value.trim() !== "" ? Number(value) : value;
    return isNum(n) || value === null ? { value: value === null ? null : n } : { why: t("NotNumber") };
  }
  if (before === null && kind === "boolean") before = false;
  if (before !== null && before !== undefined && typeof before === "object" && !Array.isArray(before)) return { why: t("Group") };
  if (typeof before === "number") {
    const n = typeof value === "string" && value.trim() !== "" ? Number(value) : value;
    return isNum(n) ? { value: n } : value === null ? { value: null } : { why: t("NotNumber") };
  }
  if (typeof before === "boolean") {
    if (typeof value === "boolean") return { value };
    if (value === 0 || value === 1) return { value: !!value };
    return { why: t("NotBoolean") };
  }
  if (Array.isArray(before)) {
    if (Array.isArray(value)) return { value };
    if (typeof value === "string") return { value: value.split(",").map(s => s.trim()).filter(Boolean) };
    return { why: t("NotList") };
  }
  if (typeof before === "string") {
    if (typeof value === "string") return { value };
    if (isNum(value)) return { value: String(value) };
    return { why: t("NotText") };
  }
  return { value };
}

/** What the data model keeps at a path: number, string, list, boolean, group, any; null when it has none. */
function fieldKind(doc, path) {
  let field = null;
  try { field = doc.system?.schema?.getField?.(path.replace(/^system\./, "")) ?? null; } catch { field = null; }
  const F = globalThis.foundry?.data?.fields;
  if (!field) return null;
  if (field.fields) return "group";
  if (!F) return "any";
  if (F.NumberField && field instanceof F.NumberField) return "number";
  if (F.StringField && field instanceof F.StringField) return "string";
  if (F.BooleanField && field instanceof F.BooleanField) return "boolean";
  if ((F.SetField && field instanceof F.SetField) || (F.ArrayField && field instanceof F.ArrayField)) return "list";
  return "any";
}

/** A path the document has: stored now, or known to its data model. */
function pathOf(doc, source, path) {
  if (path === "name") return { exists: true, before: source.name, kind: "string" };
  const kind = fieldKind(doc, path);
  if (hasProp(source, path)) return { exists: true, before: getProp(source, path), kind };
  return { exists: !!kind && kind !== "group", before: null, kind };
}

const HTML = /<\w+[^>]*>/;

/** The value to write, cleaned for its field: plain text into a field that holds HTML becomes paragraphs. */
function fitFor(before, value, exists, kind) {
  const fit = fitValue(before, value, exists, kind);
  if (!fit.why && typeof before === "string" && HTML.test(before) && typeof fit.value === "string" && !HTML.test(fit.value)) fit.value = descriptionHtml(fit.value);
  return fit;
}

const sameValue = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/** The token or actor an edit is for: by uuid, else an exact name (tokens on the scene first). */
async function editTarget(target) {
  let doc = /^(Scene|Actor|Compendium)\./.test(target) ? await fromUuid(target).catch(() => null) : null;
  if (!doc) {
    const found = findByName(target).filter(d => d.documentName === "Token" || d.documentName === "Actor");
    if (found.length === 1 || (found.length && normalizeName(found[0].name) === normalizeName(target))) doc = found[0];
  }
  if (doc?.documentName === "Token") return { token: doc, actor: doc.actor };
  if (doc?.documentName === "Actor") return { token: null, actor: doc };
  return { token: null, actor: null };
}

const itemNamed = (actor, name) => {
  const n = normalizeName(name);
  return [...actor.items].find(i => normalizeName(i.name) === n) ?? null;
};

/** The official item of that name, from an item compendium (the game system's packs first). */
async function compendiumItem(name) {
  const n = normalizeName(name);
  const packs = [...(game.packs ?? [])].filter(p => p.documentName === "Item")
    .sort((a, b) => (b.metadata?.packageType === "system") - (a.metadata?.packageType === "system"));
  for (const pack of packs) {
    const index = await pack.getIndex().catch(() => null);
    const hit = index && [...index.values()].find(e => normalizeName(e.name) === n);
    if (hit) return { uuid: hit.uuid ?? `Compendium.${pack.collection}.Item.${hit._id}`, pack: pack.title, type: hit.type };
  }
  return null;
}

function itemTypes() {
  const types = game.documentTypes?.Item ?? Object.keys(globalThis.CONFIG?.Item?.dataModels ?? {});
  return types.filter(x => x !== "base");
}

const descriptionHtml = text => (/<\w+[^>]*>/.test(text) ? text : text.split(/\n{2,}/).map(p => `<p>${escapeHTML(p.trim())}</p>`).join(""));

/**
 * The plan of an edit: the target, where the change lands, and one row per change with the value now
 * and the value after. Rows that cannot be written carry `why` and are left out on Apply.
 */
export async function planEdit(action) {
  const { token, actor } = await editTarget(action.target);
  if (!actor) return { error: t("NoTarget", { target: action.target }), rows: [] };
  const source = actor.toObject();
  const rows = [];
  for (const c of action.changes ?? []) {
    const { exists, before, kind } = pathOf(actor, source, c.path);
    const fit = fitFor(before, c.value, exists, kind);
    const row = { kind: "set", path: c.path, label: pathLabel(c.path), before: showValue(before), after: showValue(fit.value ?? c.value), value: fit.value };
    if (fit.why) row.why = fit.why;
    else if (sameValue(before, fit.value)) row.why = t("Same");
    rows.push(row);
  }
  for (const c of action.item_changes ?? []) {
    const item = itemNamed(actor, c.item);
    if (!item) {
      rows.push({ kind: "item", label: `${c.item}: ${pathLabel(c.path)}`, before: "", after: showValue(c.value), why: t("NoItem", { item: c.item }) });
      continue;
    }
    const { exists, before, kind } = pathOf(item, item.toObject(), c.path);
    const fit = fitFor(before, c.value, exists, kind);
    const row = { kind: "item", item: item.id, path: c.path, label: `${item.name}: ${pathLabel(c.path)}`, before: showValue(before), after: showValue(fit.value ?? c.value), value: fit.value };
    if (fit.why) row.why = fit.why;
    else if (sameValue(before, fit.value)) row.why = t("Same");
    rows.push(row);
  }
  for (const name of action.remove_items ?? []) {
    const item = itemNamed(actor, name);
    rows.push(item ? { kind: "remove", item: item.id, label: t("Remove"), before: `${item.name} (${item.type})`, after: "" }
      : { kind: "remove", label: t("Remove"), before: name, after: "", why: t("NoItem", { item: name }) });
  }
  const types = itemTypes();
  for (const add of action.add_items ?? []) {
    const found = add.compendium ? await compendiumItem(add.name) : null;
    if (found) {
      rows.push({ kind: "add", label: t("Add"), before: "", after: t("FromPack", { name: add.name, type: found.type, pack: found.pack }), uuid: found.uuid });
      continue;
    }
    const type = types.includes(add.type) ? add.type : types.includes("feat") ? "feat" : types[0];
    const data = { name: add.name, type, system: { description: { value: descriptionHtml(add.description ?? "") } } };
    rows.push({ kind: "add", label: t("Add"), before: "", after: `${add.name} (${type})${add.compendium ? `, ${t("NotInPack")}` : ""}`, data });
  }
  return {
    target: token?.uuid ?? actor.uuid, name: token?.name ?? actor.name,
    where: token ? (token.actorLink ? t("ScopeLinked") : t("ScopeToken")) : t("ScopeActor", { n: tokensOf(actor) }),
    rows
  };
}

/** Applies the rows of a plan that can be written. Returns what undo needs. */
export async function applyEdit(plan) {
  const { token, actor } = await editTarget(plan.target);
  if (!actor) throw new Error(t("NoTarget", { target: plan.target }));
  const rows = plan.rows.filter(r => !r.why);
  const source = actor.toObject();
  const undo = { target: plan.target, set: {}, unset: [], items: [], created: [], deleted: [], tokenName: null };
  const update = {};
  for (const r of rows.filter(x => x.kind === "set")) {
    if (r.path === "name" && token) {
      undo.tokenName = token.name;
      await token.update({ name: r.value });
      if (token.actorLink) continue;
    }
    update[r.path] = r.value;
    // A field the edit adds (a fly speed the sheet never had) is taken away again on undo.
    if (r.path !== "name" && !hasProp(source, r.path)) undo.unset.push(r.path);
    else undo.set[r.path] = r.path === "name" ? source.name : (getProp(source, r.path) ?? null);
  }
  // Foundry adds its own keys to the object it is given: it gets a copy.
  if (Object.keys(update).length) await actor.update({ ...update });
  for (const r of rows.filter(x => x.kind === "item")) {
    const item = actor.items.get(r.item);
    if (!item) continue;
    undo.items.push({ id: item.id, path: r.path, before: r.path === "name" ? item.name : (getProp(item.toObject(), r.path) ?? null) });
    await item.update({ [r.path]: r.value });
  }
  const gone = rows.filter(x => x.kind === "remove").map(r => actor.items.get(r.item)).filter(Boolean);
  if (gone.length) {
    undo.deleted = gone.map(i => i.toObject());
    await actor.deleteEmbeddedDocuments("Item", gone.map(i => i.id));
  }
  const adds = [];
  for (const r of rows.filter(x => x.kind === "add")) {
    if (r.uuid) {
      const doc = await fromUuid(r.uuid).catch(() => null);
      if (doc) {
        const data = doc.toObject();
        delete data._id;
        adds.push(data);
      }
    } else if (r.data) adds.push(r.data);
  }
  if (adds.length) {
    const made = await actor.createEmbeddedDocuments("Item", adds);
    undo.created = made.map(i => i.id);
  }
  return undo;
}

/** Puts a sheet back the way it was before an edit. */
export async function undoEdit(undo) {
  const { token, actor } = await editTarget(undo.target);
  if (!actor) throw new Error(t("NoTarget", { target: undo.target }));
  const made = (undo.created ?? []).filter(id => actor.items.has(id));
  if (made.length) await actor.deleteEmbeddedDocuments("Item", made);
  if (undo.deleted?.length) await actor.createEmbeddedDocuments("Item", undo.deleted, { keepId: true });
  for (const x of undo.items ?? []) await actor.items.get(x.id)?.update({ [x.path]: x.before });
  const back = { ...undo.set };
  // Foundry 14 deletes a field with ForcedDeletion; the older "-=key" form is deprecated there.
  const DEL = globalThis.foundry?.data?.operators?.ForcedDeletion;
  for (const path of undo.unset ?? []) {
    if (DEL) back[path] = new DEL();
    else back[path.replace(/\.([^.]+)$/, ".-=$1")] = null;
  }
  if (Object.keys(back).length) await actor.update(back);
  if (undo.tokenName && token) await token.update({ name: undo.tokenName });
}

/** The edit card in the chat: the target, where it lands, and each change as before and after. */
export function editHtml(plan) {
  if (!plan) return "";
  if (plan.error) return `<p class="gs-warn-text">${escapeHTML(plan.error)}</p>`;
  const rows = plan.rows.map(r => {
    const change = r.kind === "add" ? `<ins>${escapeHTML(r.after)}</ins>`
      : r.kind === "remove" ? `<del>${escapeHTML(r.before)}</del>`
      : `<del>${escapeHTML(r.before)}</del> <i class="fa-solid fa-arrow-right"></i> <ins>${escapeHTML(r.after)}</ins>`;
    return `<li${r.why ? ' class="gs-skip"' : ""}><span class="gs-edit-label">${escapeHTML(r.label)}</span> <span class="gs-diff">${change}</span>${r.why ? ` <span class="gs-warn-text">${escapeHTML(r.why)}</span>` : ""}</li>`;
  }).join("");
  return `<div class="gs-edit-head"><strong>${escapeHTML(plan.name)}</strong> <span class="gs-meta">${escapeHTML(plan.where)}</span></div><ul class="gs-edit-rows">${rows}</ul>`;
}
