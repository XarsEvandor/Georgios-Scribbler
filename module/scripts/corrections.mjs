/**
 * Corrections: a misheard name or a wrong detail, fixed in every record. The DM assistant proposes one
 * (a "correct" action); the GM reviews every change, record by record, applies what is ticked, and can
 * undo it. It reaches:
 * - Foundry: journal names, pages (their text, never tags or attributes) and the Scribbler's flags on
 *   them (aliases, summaries, relationships); actors, their items, token names and biographies; world
 *   items; scenes, their tokens and map notes;
 * - the companion: every session's transcript, notes, journal copy and glossary (it keeps the old files
 *   and the Foundry undo data);
 * - Georgios' Nemesis, when active, through its own api (it checks the records like any GM edit).
 * A name is replaced where it stands as a whole word, in its own case or in capitals; a detail is an
 * exact phrase (a phrase that inline markup splits is fixed in its whole paragraph, which then loses that
 * markup: the review says so). A corrected name's wrong spelling joins the person's "heard" list: the
 * notes writer learns it, the transcriber's glossary does not.
 */

import { companion } from "./companion.mjs";
import { MODULE_ID, escapeHTML, hashString, normalizeName } from "./constants.mjs";

const NEMESIS = "georgios-nemesis";
const t = (key, data) => (data ? game.i18n.format(`GS.Correct.${key}`, data) : game.i18n.localize(`GS.Correct.${key}`));

/** The action's rules, trimmed and checked (the same rules as the companion's and Nemesis'). */
export function parseRules(action) {
  const pairs = (xs, a, b, limit) => (Array.isArray(xs) ? xs : []).slice(0, 20).flatMap(x => {
    const src = String(x?.[a] ?? "").trim();
    const dst = String(x?.[b] ?? "").trim();
    return src && src !== dst && src.length <= limit && dst.length <= limit ? [{ [a]: src, [b]: dst }] : [];
  });
  return { names: pairs(action?.names, "from", "to", 80), details: pairs(action?.details, "before", "after", 400) };
}

const escapeRe = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** The text with every rule applied, and how many replacements were made. */
export function applyRules(text, rules) {
  let count = 0;
  for (const { from, to } of rules.names) {
    const forms = [...new Set([from, from.toUpperCase()])].sort((x, y) => y.length - x.length).map(escapeRe);
    const re = new RegExp(`(?<![\\p{L}\\p{N}_])(?:${forms.join("|")})(?![\\p{L}\\p{N}_])`, "gu");
    text = text.replace(re, m => {
      count++;
      return m === from.toUpperCase() && from !== from.toUpperCase() ? to.toUpperCase() : to;
    });
  }
  for (const { before, after } of rules.details) {
    const n = text.split(before).length - 1;
    if (n) {
      text = text.split(before).join(after);
      count += n;
    }
  }
  return { text, count };
}

const ENTITIES = { "&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": "\"", "&#39;": "'", "&#039;": "'", "&nbsp;": " " };
const decode = s => s.replace(/&(amp|lt|gt|quot|#39|#039|nbsp);/g, m => ENTITIES[m]);
const encode = s => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/ /g, "&nbsp;");

/**
 * HTML with the rules applied to its text, never to tags or attributes. A detail that inline markup
 * (or a link) splits is fixed in its whole paragraph by its visible text: that paragraph loses its
 * markup (lossy).
 */
export function fixHtml(html, rules) {
  let count = 0;
  const parts = String(html ?? "").split(/(<[^>]*>)/);
  for (let i = 0; i < parts.length; i += 2) {
    if (!parts[i]) continue;
    const r = applyRules(decode(parts[i]), rules);
    if (r.count) {
      parts[i] = encode(r.text);
      count += r.count;
    }
  }
  let out = parts.join("");
  let lossy = false;
  for (const { before, after } of rules.details) {
    out = out.replace(/<(p|li|h[1-6]|td|th|blockquote|dd|dt)(\s[^>]*)?>([\s\S]*?)<\/\1>/gi, (m, tag, attrs, inner) => {
      const visible = decode(inner.replace(/<[^>]*>/g, "")).replace(/@UUID\[[^\]]*\]\{([^}]*)\}/g, "$1");
      if (!visible.includes(before)) return m;
      lossy = true;
      count += visible.split(before).length - 1;
      return `<${tag}${attrs ?? ""}>${encode(visible.split(before).join(after))}</${tag}>`;
    });
  }
  return { html: out, count, lossy };
}

/** Where two texts first differ, with some words around it (plain text). */
export function snippet(before, after, width = 60) {
  const a = String(before).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
  const b = String(after).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
  let i = 0;
  while (i < Math.min(a.length, b.length) && a[i] === b[i]) i++;
  let j = 0;
  while (j < Math.min(a.length, b.length) - i && a[a.length - 1 - j] === b[b.length - 1 - j]) j++;
  const start = Math.max(0, i - width);
  const cut = (s, end) => (start ? "…" : "") + s.slice(start, end) + (end < s.length ? "…" : "");
  return { before: cut(a, Math.min(a.length, a.length - j + width)), after: cut(b, Math.min(b.length, b.length - j + width)) };
}

/** One field's change, or null. kind: "text", "html" or "json" (a value whose strings are fixed). */
function change(uuid, field, old, rules, kind = "text") {
  if (old === undefined || old === null || old === "") return null;
  if (kind === "html") {
    if (typeof old !== "string") return null;
    const r = fixHtml(old, rules);
    return r.count ? { uuid, field, old, value: r.html, count: r.count, lossy: r.lossy, snippet: snippet(old, r.html) } : null;
  }
  if (kind === "json") {
    let count = 0;
    const walk = v => {
      if (typeof v === "string") {
        const r = applyRules(v, rules);
        count += r.count;
        return r.text;
      }
      if (Array.isArray(v)) return v.map(walk);
      if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, walk(x)]));
      return v;
    };
    const value = walk(old);
    return count ? { uuid, field, old, value, count, snippet: snippet(JSON.stringify(old), JSON.stringify(value)) } : null;
  }
  if (typeof old !== "string") return null;
  const r = applyRules(old, rules);
  return r.count ? { uuid, field, old, value: r.text, count: r.count, snippet: snippet(old, r.text) } : null;
}

/** A journal's own changes: its name and, for the Scribbler's people and places, their aliases, summary, relationships and heard list. */
function journalChanges(entry, rules) {
  const out = [change(entry.uuid, "name", entry.name, rules)];
  const f = entry.flags?.[MODULE_ID] ?? {};
  out.push(change(entry.uuid, `flags.${MODULE_ID}.summaryHtml`, f.summaryHtml, rules, "html"));
  out.push(change(entry.uuid, `flags.${MODULE_ID}.relationships`, f.relationships, rules, "json"));
  if (f.kind === "entity") {
    const name = applyRules(entry.name, rules).text;
    const oldAliases = f.aliases ?? [];
    const aliases = [...new Set(oldAliases.map(a => applyRules(a, rules).text))].filter(a => normalizeName(a) !== normalizeName(name));
    // The wrong spellings this entity went by, so the notes writer knows them again, the glossary never.
    const wrong = rules.names.filter(r => [entry.name, ...oldAliases].some(s => applyRules(s, { names: [r], details: [] }).count)).map(r => r.from);
    const heard = [...new Set([...(f.heard ?? []), ...wrong])];
    if (JSON.stringify(aliases) !== JSON.stringify(oldAliases)) out.push({ uuid: entry.uuid, field: `flags.${MODULE_ID}.aliases`, old: oldAliases, value: aliases, count: 1, snippet: snippet(oldAliases.join(", "), aliases.join(", ")) });
    if (heard.length !== (f.heard ?? []).length) out.push({ uuid: entry.uuid, field: `flags.${MODULE_ID}.heard`, old: f.heard ?? [], value: heard, count: 0, snippet: snippet((f.heard ?? []).join(", "), `${t("HeardAs")}: ${heard.join(", ")}`) });
  }
  for (const page of entry.pages ?? []) {
    out.push(change(page.uuid, "name", page.name, rules));
    if (page.type === "text") out.push(change(page.uuid, "text.content", page.text?.content, rules, "html"));
    out.push(change(page.uuid, `flags.${MODULE_ID}.source`, page.flags?.[MODULE_ID]?.source, rules, "html"));
  }
  return out.filter(Boolean);
}

function actorChanges(actor, rules) {
  const out = [
    change(actor.uuid, "name", actor.name, rules),
    change(actor.uuid, "prototypeToken.name", actor.prototypeToken?.name, rules),
    change(actor.uuid, "system.details.biography.value", actor.system?.details?.biography?.value, rules, "html"),
  ];
  for (const item of actor.items ?? []) out.push(...itemChanges(item, rules));
  return out.filter(Boolean);
}

function itemChanges(item, rules) {
  return [change(item.uuid, "name", item.name, rules), change(item.uuid, "system.description.value", item.system?.description?.value, rules, "html")].filter(Boolean);
}

function sceneChanges(scene, rules) {
  const out = [change(scene.uuid, "name", scene.name, rules), change(scene.uuid, "navName", scene.navName, rules)];
  for (const tk of scene.tokens ?? []) {
    out.push(change(tk.uuid, "name", tk.name, rules));
    if (typeof tk.delta?.name === "string") out.push(change(tk.uuid, "delta.name", tk.delta.name, rules));
  }
  for (const note of scene.notes ?? []) out.push(change(note.uuid, "text", note.text, rules));
  return out.filter(Boolean);
}

/** Every Foundry document the rules change, grouped by the document a GM would recognise. */
export function planFoundry(rules) {
  const groups = [];
  const add = (doc, type, changes) => changes.length && groups.push({ key: `f:${doc.uuid}`, type, label: doc.name, changes });
  for (const entry of game.journal) add(entry, "JournalEntry", journalChanges(entry, rules));
  for (const actor of game.actors) add(actor, "Actor", actorChanges(actor, rules));
  for (const item of game.items) add(item, "Item", itemChanges(item, rules));
  for (const scene of game.scenes) add(scene, "Scene", sceneChanges(scene, rules));
  return groups;
}

/** Applies the planned changes of the ticked groups; returns what undo needs ({ uuid, field, old }). */
export async function applyFoundry(groups) {
  const undo = [];
  const byDoc = new Map();
  for (const c of groups.flatMap(g => g.changes)) {
    if (!byDoc.has(c.uuid)) byDoc.set(c.uuid, []);
    byDoc.get(c.uuid).push(c);
  }
  for (const [uuid, changes] of byDoc) {
    const doc = await fromUuid(uuid);
    if (!doc) continue;
    // A generated page untouched by hand stays "generated": its hash follows the correction.
    const page = doc.documentName === "JournalEntryPage" && changes.some(c => c.field === "text.content");
    const untouched = page && hashString(doc.text?.content ?? "") === doc.getFlag(MODULE_ID, "hash");
    const oldHash = page ? doc.getFlag(MODULE_ID, "hash") : undefined;
    await doc.update(Object.fromEntries(changes.map(c => [c.field, c.value])));
    undo.push(...changes.map(c => ({ uuid, field: c.field, old: c.old })));
    if (untouched) {
      await doc.update({ [`flags.${MODULE_ID}.hash`]: hashString(doc.text?.content ?? "") });
      undo.push({ uuid, field: `flags.${MODULE_ID}.hash`, old: oldHash });
    }
  }
  return undo;
}

export async function undoFoundry(undo) {
  const byDoc = new Map();
  for (const u of undo ?? []) {
    if (!byDoc.has(u.uuid)) byDoc.set(u.uuid, {});
    byDoc.get(u.uuid)[u.field] = u.old;
  }
  let n = 0;
  for (const [uuid, update] of byDoc) {
    const doc = await fromUuid(uuid);
    if (!doc) continue;
    await doc.update(update);
    n++;
  }
  return n;
}

/** Nemesis, when active: its records the rules change ({ world, records }), or null. */
async function planNemesis(rules) {
  const api = game.modules.get(NEMESIS)?.active ? game.modules.get(NEMESIS).api : null;
  if (!api?.correct) return null;
  try {
    return await api.correct({ ...rules, apply: false });
  } catch (err) {
    console.warn(`${MODULE_ID} | Nemesis could not preview the correction`, err);
    return { world: null, records: [], error: err.message };
  }
}

function changeHtml(s) {
  return `<span class="gs-diff"><del>${escapeHTML(s.before)}</del> <i class="fa-solid fa-arrow-right"></i> <ins>${escapeHTML(s.after)}</ins></span>`;
}

function rowHtml(key, label, meta, samples, note = "") {
  const shown = samples.slice(0, 3).map(changeHtml).join("");
  const more = samples.length > 3 ? `<span class="gs-meta">${escapeHTML(t("More", { n: samples.length - 3 }))}</span>` : "";
  return `<li><label><input type="checkbox" name="pick" value="${escapeHTML(key)}" checked> <strong>${escapeHTML(label)}</strong> <span class="gs-meta">${escapeHTML(meta)}</span></label>${note}<div class="gs-diffs">${shown}${more}</div></li>`;
}

/** The review: every record that changes, ticked; returns the ticked keys, or null when cancelled. */
async function review(action, plan) {
  const sections = [];
  if (plan.foundry.length) {
    sections.push(`<h4>${escapeHTML(t("Foundry", { n: plan.foundry.length }))}</h4><ul>${plan.foundry.map(g => rowHtml(g.key, g.label, g.type,
      g.changes.map(c => c.snippet), g.changes.some(c => c.lossy) ? `<p class="gs-warn">${escapeHTML(t("Lossy"))}</p>` : "")).join("")}</ul>`);
  }
  if (plan.nemesis?.records?.length) {
    sections.push(`<h4>${escapeHTML(t("Nemesis", { n: plan.nemesis.records.length }))}</h4><ul>${plan.nemesis.records.map(r => rowHtml(`n:${r.kind}:${r.id}`, r.name, r.kind,
      r.changes.map(c => snippet(c.before, c.after)))).join("")}</ul>`);
  }
  if (plan.nemesis?.error) sections.push(`<p class="gs-warn">${escapeHTML(t("NemesisFailed", { error: plan.nemesis.error }))}</p>`);
  if (plan.sessions.length) {
    sections.push(`<h4>${escapeHTML(t("Sessions", { n: plan.sessions.length }))}</h4><ul>${plan.sessions.map(s => rowHtml(`s:${s.session_id}`, s.title, t("SessionMeta", { n: s.count, files: s.files.map(f => f.file).join(", ") }),
      s.files.flatMap(f => f.samples))).join("")}</ul>`);
  }
  if (!sections.length) {
    ui.notifications.info(t("Nothing"));
    return null;
  }
  const rules = parseRules(action);
  const what = [...rules.names.map(r => `${r.from} → ${r.to}`), ...rules.details.map(r => `"${r.before}" → "${r.after}"`)];
  return foundry.applications.api.DialogV2.prompt({
    window: { title: t("Title"), icon: "fa-solid fa-spell-check" },
    position: { width: 680 },
    classes: ["georgios-scribbler", "gs-correct-review"],
    content: `<p>${escapeHTML(what.join("; "))}</p><p class="gs-meta">${escapeHTML(t("Hint"))}</p><div class="gs-correct-list">${sections.join("")}</div>`,
    ok: { label: t("Apply"), icon: "fa-solid fa-check", callback: (_e, button) => new FormData(button.form).getAll("pick").map(String) },
    rejectClose: false
  });
}

/**
 * Reviews a "correct" action and applies what the GM ticks. Returns { id, label } (the correction's
 * id, for undo, and what changed), or null when nothing was applied.
 */
export async function reviewAndApply(action) {
  const rules = parseRules(action);
  if (!rules.names.length && !rules.details.length) return null;
  const [foundryPlan, nemesis, sessions] = await Promise.all([
    Promise.resolve(planFoundry(rules)),
    planNemesis(rules),
    companion.request("POST", "/corrections/preview", { json: { world_id: game.world.id, ...rules } }).then(r => r.sessions ?? [])
  ]);
  const picked = await review(action, { foundry: foundryPlan, nemesis, sessions });
  if (!picked) return null;
  const tick = new Set(picked);
  // The companion first: it keeps the old session files and gives the correction its id.
  const manifest = await companion.request("POST", "/corrections/apply", {
    json: { world_id: game.world.id, ...rules, sessions: sessions.filter(s => tick.has(`s:${s.session_id}`)).map(s => s.session_id) }
  });
  const saved = { foundry: [], nemesis: null };
  const save = () => companion.request("PUT", `/corrections/${manifest.id}/foundry`, { json: saved });
  try {
    saved.foundry = await applyFoundry(foundryPlan.filter(g => tick.has(g.key)));
    const only = (nemesis?.records ?? []).filter(r => tick.has(`n:${r.kind}:${r.id}`)).map(r => `${r.kind}:${r.id}`);
    if (only.length && nemesis.world) {
      const done = await game.modules.get(NEMESIS).api.correct({ ...rules, apply: true, only });
      saved.nemesis = { world: done.world, records: done.undo ?? [] };
    }
  } finally {
    await save();
  }
  const docs = foundryPlan.filter(g => tick.has(g.key)).length;
  const label = t("Done", { docs, people: saved.nemesis?.records.length ?? 0, sessions: Object.keys(manifest.sessions ?? {}).length });
  return { id: manifest.id, label };
}

/** Undoes a correction everywhere it reached. */
export async function undoCorrection(id) {
  const saved = await companion.request("GET", `/corrections/${id}/foundry`);
  await undoFoundry(saved.foundry);
  if (saved.nemesis?.records?.length) {
    const api = game.modules.get(NEMESIS)?.active ? game.modules.get(NEMESIS).api : null;
    if (api?.restore) await api.restore(saved.nemesis);
    else ui.notifications.warn(t("NemesisOff"));
  }
  await companion.request("POST", `/corrections/${id}/undo`);
}
