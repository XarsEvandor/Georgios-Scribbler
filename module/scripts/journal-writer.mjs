import { ENTITY_TYPES, MODULE_ID, escapeHTML, hashString, normalizeName, stripHTML } from "./constants.mjs";
import { setting } from "./settings.mjs";
import { findShelfPack } from "./shelf.mjs";

const OWN = () => CONST.DOCUMENT_OWNERSHIP_LEVELS;
const HTML_FORMAT = () => CONST.JOURNAL_ENTRY_PAGE_FORMATS.HTML;

/**
 * Everything the module writes into Foundry's journals.
 *
 * Folder layout (found by flag, so renaming a folder is safe):
 *   Chronicle/  Sessions/  NPCs/  Locations/  Factions/  Items/  Quests/  + "Campaign Index" journal
 *
 * Pages the module generates remember a hash of what it wrote. If you edit one
 * by hand, the module stops regenerating it and only appends.
 */
export class JournalWriter {
  // ------------------------------------------------------------ folders ---

  static async folder(key, name, parent = null) {
    let folder = game.folders.find(f => f.type === "JournalEntry" && f.getFlag(MODULE_ID, "folderKey") === key);
    if (!folder) {
      folder = await Folder.create({
        name, type: "JournalEntry", folder: parent?.id ?? null, sorting: "a",
        flags: { [MODULE_ID]: { folderKey: key } }
      });
    }
    return folder;
  }

  static async root() {
    return this.folder("root", setting("rootFolderName") || "Chronicle");
  }

  static async typeFolder(type) {
    const root = await this.root();
    if (type === "sessions") return this.folder("sessions", "Sessions", root);
    return this.folder(type, ENTITY_TYPES[type]?.folder ?? type, root);
  }

  // ------------------------------------------------------------ lookups ---

  static entityJournals() {
    return game.journal.filter(j => j.getFlag(MODULE_ID, "kind") === "entity");
  }

  static sessionJournals() {
    return game.journal.filter(j => j.getFlag(MODULE_ID, "kind") === "session")
      .sort((a, b) => (a.getFlag(MODULE_ID, "number") ?? 0) - (b.getFlag(MODULE_ID, "number") ?? 0));
  }

  static findSessionJournal(sessionId) {
    return game.journal.find(j => j.getFlag(MODULE_ID, "sessionId") === sessionId) ?? null;
  }

  /** name or alias (normalized) -> {uuid, name} for every entity journal. */
  static linkIndex() {
    const index = new Map();
    for (const j of this.entityJournals()) {
      for (const n of [j.name, ...(j.getFlag(MODULE_ID, "aliases") ?? [])]) {
        const key = normalizeName(n);
        if (key && !index.has(key)) index.set(key, { uuid: j.uuid, name: j.name });
      }
    }
    return index;
  }

  /** Turn [[Name]] markers into @UUID links where the entity exists, plain text otherwise. */
  static resolveLinks(html, index = this.linkIndex()) {
    return String(html ?? "").replace(/\[\[([^\]\n]{1,120})\]\]/g, (_m, name) => {
      const hit = index.get(normalizeName(name));
      const label = name.replace(/[{}]/g, "");
      return hit ? `@UUID[${hit.uuid}]{${label}}` : escapeHTML(name);
    });
  }

  /**
   * Record what Foundry actually stored. The server tidies HTML on save, so a hash of what the
   * module sent would never match and every page would look hand-edited.
   */
  static async stampHashes(entry, pageIds) {
    const updates = pageIds.map(id => entry.pages.get(id)).filter(Boolean)
      .map(p => ({ _id: p.id, [`flags.${MODULE_ID}.hash`]: hashString(p.text?.content ?? "") }));
    if (updates.length) await entry.updateEmbeddedDocuments("JournalEntryPage", updates);
  }

  static generatedPageIds(entry) {
    return entry.pages.filter(p => p.getFlag(MODULE_ID, "source") || p.getFlag(MODULE_ID, "key") === "overview").map(p => p.id);
  }

  // ----------------------------------------------------------- sessions ---

  static #pageData(page, index, sort) {
    const content = this.resolveLinks(page.html, index);
    const visible = page.visibility === "players";
    return {
      name: page.name,
      type: "text",
      sort,
      title: { show: true, level: 1 },
      text: { content, format: HTML_FORMAT() },
      ownership: { default: visible ? OWN().INHERIT : OWN().NONE },
      flags: { [MODULE_ID]: { key: page.key, source: page.html, hash: hashString(content) } }
    };
  }

  static async publishSession(journal, { overwrite = false } = {}) {
    const folder = await this.typeFolder("sessions");
    const index = this.linkIndex();
    const existing = this.findSessionJournal(journal.session.id);
    const pages = journal.pages.map((p, i) => this.#pageData(p, index, (i + 1) * 100_000));
    const flags = {
      kind: "session", sessionId: journal.session.id, number: journal.session.number, date: journal.session.date,
      title: journal.title, tagline: journal.tagline, threads: journal.threads ?? []
    };

    let entry;
    if (existing && overwrite) {
      const updates = [];
      const creates = [];
      for (const data of pages) {
        const page = existing.pages.find(p => p.getFlag(MODULE_ID, "key") === data.flags[MODULE_ID].key);
        if (page) updates.push({ _id: page.id, name: data.name, text: data.text, flags: data.flags });
        else creates.push(data);
      }
      await existing.updateEmbeddedDocuments("JournalEntryPage", updates);
      if (creates.length) await existing.createEmbeddedDocuments("JournalEntryPage", creates);
      await existing.update({ name: journal.journal_name, flags: { [MODULE_ID]: flags } });
      entry = existing;
      await this.stampHashes(entry, this.generatedPageIds(entry));
    } else if (existing) {
      entry = existing;
    } else {
      entry = await JournalEntry.create({
        name: journal.journal_name,
        folder: folder.id,
        ownership: { default: setting("recapVisible") ? OWN().OBSERVER : OWN().NONE },
        pages,
        flags: { [MODULE_ID]: flags }
      });
      await this.stampHashes(entry, this.generatedPageIds(entry));
    }
    await this.updateIndex();
    return entry;
  }

  /** Re-render generated pages after new entities exist, so their names become links. */
  static async relinkSession(entry) {
    const index = this.linkIndex();
    const updates = [];
    for (const page of entry.pages) {
      const source = page.getFlag(MODULE_ID, "source");
      if (!source) continue;
      if (hashString(page.text?.content ?? "") !== page.getFlag(MODULE_ID, "hash")) continue;  // edited by hand
      const content = this.resolveLinks(source, index);
      if (content === page.text.content) continue;
      updates.push({ _id: page.id, "text.content": content, [`flags.${MODULE_ID}.hash`]: hashString(content) });
    }
    if (updates.length) {
      await entry.updateEmbeddedDocuments("JournalEntryPage", updates);
      await this.stampHashes(entry, updates.map(u => u._id));
    }
  }

  // ----------------------------------------------------------- entities ---

  static #overviewHtml({ type, summaryHtml, aliases, status, relationships }) {
    const meta = [`<strong>Type:</strong> ${escapeHTML(ENTITY_TYPES[type]?.label ?? type)}`];
    if (status) meta.push(`<strong>Status:</strong> ${escapeHTML(status)}`);
    let html = `${summaryHtml || "<p><em>No summary yet.</em></p>"}\n<p class="gs-meta">${meta.join(" · ")}</p>`;
    if (aliases?.length) html += `\n<p class="gs-meta"><strong>Also known as:</strong> ${aliases.map(escapeHTML).join(", ")}</p>`;
    if (relationships?.length) {
      html += "\n<h2>Relationships</h2><ul>"
        + relationships.map(r => `<li>${escapeHTML(r.relation)}: [[${r.target}]]</li>`).join("") + "</ul>";
    }
    return html;
  }

  static #chronicleSection(sessionEntry, factsHtml) {
    if (!sessionEntry) return factsHtml || "";  // made outside a session: no session heading to show
    return `<h2>@UUID[${sessionEntry.uuid}]{${sessionEntry.name}}</h2>\n${factsHtml || "<p><em>Mentioned.</em></p>"}`;
  }

  /**
   * Apply one reviewed proposal.
   * @param {object} proposal   proposal from the companion, possibly edited in the review window
   * @param {object} opts
   * @param {string|null} opts.targetUuid  existing journal to merge into, or null to create one
   * @param {boolean} opts.updateSummary   replace the summary of an existing entity
   * @param {JournalEntry} opts.sessionEntry the session journal these facts came from
   */
  static async applyProposal(proposal, { targetUuid = null, updateSummary = false, sessionEntry = null } = {}) {
    const index = this.linkIndex();
    // An entity's own page doesn't need links to itself.
    const ownNames = new Set([proposal.name, ...(proposal.aliases ?? [])].map(normalizeName));
    const withoutSelf = String(proposal.facts_html ?? "").replace(/\[\[([^\]\n]{1,120})\]\]/g,
      (m, name) => (ownNames.has(normalizeName(name)) ? escapeHTML(name) : m));
    const factsHtml = this.resolveLinks(withoutSelf, index);
    const summaryHtml = proposal.summary_html || (proposal.summary ? `<p>${escapeHTML(proposal.summary)}</p>` : "");
    const sessionId = sessionEntry?.getFlag(MODULE_ID, "sessionId");

    if (!targetUuid) {
      const folder = await this.typeFolder(proposal.type);
      const state = {
        type: proposal.type, summaryHtml, aliases: proposal.aliases ?? [], status: proposal.status ?? "",
        relationships: proposal.relationships ?? []
      };
      const overview = this.resolveLinks(this.#overviewHtml(state), index);
      const chronicle = this.#chronicleSection(sessionEntry, factsHtml);
      const created = await JournalEntry.create({
        name: proposal.name,
        folder: folder.id,
        ownership: { default: OWN().NONE },
        pages: [
          { name: "Overview", type: "text", sort: 100_000, text: { content: overview, format: HTML_FORMAT() },
            flags: { [MODULE_ID]: { key: "overview", hash: hashString(overview) } } },
          { name: "Chronicle", type: "text", sort: 200_000, text: { content: chronicle, format: HTML_FORMAT() },
            flags: { [MODULE_ID]: { key: "chronicle" } } },
          { name: "GM Notes", type: "text", sort: 300_000, text: { content: "", format: HTML_FORMAT() },
            ownership: { default: OWN().NONE }, flags: { [MODULE_ID]: { key: "notes" } } }
        ],
        flags: { [MODULE_ID]: {
          kind: "entity", type: proposal.type, aliases: state.aliases, status: state.status,
          summaryHtml, relationships: state.relationships, sessions: sessionId ? [sessionId] : [],
          gmOnly: !!proposal.gm_only
        } }
      });
      await this.stampHashes(created, this.generatedPageIds(created));
      return created;
    }

    const entry = await fromUuid(targetUuid);
    if (!entry) throw new Error(`Journal not found: ${targetUuid}`);
    const managed = entry.getFlag(MODULE_ID, "kind") === "entity";
    // A spelling the GM corrected (the entity's "heard" list) never comes back as an alias.
    const heard = new Set((entry.getFlag(MODULE_ID, "heard") ?? []).map(normalizeName));
    const aliases = [...new Set([...(entry.getFlag(MODULE_ID, "aliases") ?? []), ...(proposal.aliases ?? []),
      ...(normalizeName(proposal.name) !== normalizeName(entry.name) ? [proposal.name] : [])])].filter(a => !heard.has(normalizeName(a)));
    const relationships = [...(entry.getFlag(MODULE_ID, "relationships") ?? [])];
    for (const r of proposal.relationships ?? []) {
      if (!relationships.some(x => x.target === r.target && x.relation === r.relation)) relationships.push(r);
    }
    const state = {
      type: entry.getFlag(MODULE_ID, "type") ?? proposal.type,
      summaryHtml: updateSummary && summaryHtml ? summaryHtml : (entry.getFlag(MODULE_ID, "summaryHtml") ?? ""),
      aliases, status: proposal.status || entry.getFlag(MODULE_ID, "status") || "", relationships
    };
    const sessions = [...new Set([...(entry.getFlag(MODULE_ID, "sessions") ?? []), ...(sessionId ? [sessionId] : [])])];
    await entry.update({ flags: { [MODULE_ID]: {
      kind: managed ? "entity" : entry.getFlag(MODULE_ID, "kind") ?? "entity",
      type: state.type, aliases, status: state.status, summaryHtml: state.summaryHtml, relationships, sessions
    } } });

    // Overview: regenerate only if nobody edited it since the module last wrote it.
    const overviewPage = entry.pages.find(p => p.getFlag(MODULE_ID, "key") === "overview");
    const overviewEdited = !overviewPage
      || hashString(overviewPage.text?.content ?? "") !== overviewPage.getFlag(MODULE_ID, "hash");
    if (!overviewEdited) {
      const overview = this.resolveLinks(this.#overviewHtml(state), index);
      await overviewPage.update({ "text.content": overview });
      await this.stampHashes(entry, [overviewPage.id]);
    }
    let section = this.#chronicleSection(sessionEntry, factsHtml);
    // A summary the module could not write into the Overview goes under this session's facts instead.
    if (updateSummary && summaryHtml && overviewEdited) {
      section += `\n<p><strong>Updated summary:</strong></p>\n${summaryHtml}`;
    }
    const chroniclePage = entry.pages.find(p => p.getFlag(MODULE_ID, "key") === "chronicle");
    if (chroniclePage) {
      await chroniclePage.update({ "text.content": `${chroniclePage.text?.content ?? ""}\n${section}` });
    } else {
      await entry.createEmbeddedDocuments("JournalEntryPage", [{
        name: "Chronicle", type: "text", text: { content: section, format: HTML_FORMAT() },
        flags: { [MODULE_ID]: { key: "chronicle" } }
      }]);
    }
    return entry;
  }

  /** A journal the assistant drafted and the GM chose to create. */
  static async createFromAssistant(draft) {
    const type = ENTITY_TYPES[draft.type] ? draft.type : "handout";
    const body = draft.body_html ?? "";
    if (type === "handout") {
      const root = await this.root();
      const folder = await this.folder("handouts", "Handouts", root);
      return JournalEntry.create({
        name: draft.name, folder: folder.id, ownership: { default: OWN().NONE },
        pages: [{ name: draft.name, type: "text", text: { content: body || draft.summary_html || "", format: HTML_FORMAT() } }],
        flags: { [MODULE_ID]: { kind: "handout" } }
      });
    }
    const entry = await this.applyProposal({
      type, name: draft.name, aliases: [], summary: "", summary_html: draft.summary_html ?? "",
      facts_html: "", status: draft.status ?? "", relationships: [], gm_only: true
    });
    if (body) {
      await entry.createEmbeddedDocuments("JournalEntryPage", [{
        name: "Details", type: "text", sort: 150_000, text: { content: body, format: HTML_FORMAT() },
        flags: { [MODULE_ID]: { key: "details" } }
      }]);
    }
    const chronicle = entry.pages.find(p => p.getFlag(MODULE_ID, "key") === "chronicle");
    await chronicle?.update({ "text.content": "<p><em>Drafted with the assistant. Session appearances will be added here.</em></p>" });
    await this.updateIndex();
    return entry;
  }

  // ------------------------------------------------------ campaign index ---

  static async updateIndex() {
    const root = await this.root();
    const sessions = this.sessionJournals();
    const entities = this.entityJournals();
    const link = j => `@UUID[${j.uuid}]{${j.name}}`;

    // Sessions on the shelf stay listed; their links open the compendium copy.
    const allSessions = sessions.map(j => ({ uuid: j.uuid, name: j.name, flags: j.flags[MODULE_ID] ?? {}, shelved: false }));
    const shelfPack = findShelfPack("JournalEntry");
    if (shelfPack) {
      const shelfIndex = await shelfPack.getIndex({ fields: [`flags.${MODULE_ID}`] });
      for (const e of shelfIndex) {
        const flags = e.flags?.[MODULE_ID] ?? {};
        if (flags.kind === "session") allSessions.push({ uuid: e.uuid ?? shelfPack.getUuid(e._id), name: e.name, flags, shelved: true });
      }
    }
    allSessions.sort((a, b) => (b.flags.number ?? 0) - (a.flags.number ?? 0));
    const sessionRows = allSessions.map(s => `<li>@UUID[${s.uuid}]{${s.name}}`
      + (s.flags.tagline ? ` · <em>${escapeHTML(s.flags.tagline)}</em>` : "")
      + (s.shelved ? ' <span class="gs-meta">(on the shelf)</span>' : "") + "</li>");

    const byType = type => entities.filter(e => e.getFlag(MODULE_ID, "type") === type)
      .sort((a, b) => a.name.localeCompare(b.name));
    const statusGroup = (list, order) => {
      const groups = new Map();
      for (const e of list) {
        const s = e.getFlag(MODULE_ID, "status") || "unknown";
        if (!groups.has(s)) groups.set(s, []);
        groups.get(s).push(e);
      }
      const rank = s => (order.includes(s) ? order.indexOf(s) : order.length);
      const keys = [...groups.keys()].sort((a, b) => rank(a) - rank(b));
      return keys.map(k => `<h2>${escapeHTML(k[0].toUpperCase() + k.slice(1))}</h2><ul>`
        + groups.get(k).map(e => `<li>${link(e)}${this.#oneLine(e)}</li>`).join("") + "</ul>").join("\n");
    };

    const openThreads = [];
    const latest = sessions.at(-1);
    for (const t of latest?.getFlag(MODULE_ID, "threads") ?? []) {
      if (["new", "advanced"].includes(t.status)) openThreads.push(`<li>${this.resolveLinks(escapeHTML(t.thread))} (${escapeHTML(t.status)})</li>`);
    }

    const note = "<p class=\"gs-meta\"><em>Georgios Scribbler rebuilds this journal after every session and review. Edit the linked journals instead.</em></p>";
    const pages = [
      { key: "sessions", name: "Sessions", html: `${note}<ul>${sessionRows.join("") || "<li>None yet.</li>"}</ul>` },
      { key: "quests", name: "Quests & Threads", html: `${note}${statusGroup(byType("quest"), ["open", "advanced", "completed", "failed"]) || "<p>No quests yet.</p>"}`
        + (openThreads.length ? `<h2>Open threads from the last session</h2><ul>${openThreads.join("")}</ul>` : "") },
      { key: "npcs", name: "Who's Who", html: `${note}${statusGroup(byType("npc"), ["alive", "missing", "unknown", "dead"]) || "<p>No NPCs yet.</p>"}` },
      { key: "places", name: "Places", html: `${note}<ul>${byType("location").map(e => `<li>${link(e)}${this.#oneLine(e)}</li>`).join("") || "<li>None yet.</li>"}</ul>` },
      { key: "factions", name: "Factions & Items", html: `${note}<h2>Factions</h2><ul>${byType("faction").map(e => `<li>${link(e)}${this.#oneLine(e)}</li>`).join("") || "<li>None yet.</li>"}</ul>`
        + `<h2>Items</h2><ul>${byType("item").map(e => `<li>${link(e)}${this.#oneLine(e)}</li>`).join("") || "<li>None yet.</li>"}</ul>` }
    ];

    let index = game.journal.find(j => j.getFlag(MODULE_ID, "kind") === "index");
    if (!index) {
      index = await JournalEntry.create({
        name: "Campaign Index", folder: root.id, sort: -1,
        ownership: { default: OWN().NONE },
        pages: pages.map((p, i) => ({ name: p.name, type: "text", sort: (i + 1) * 100_000,
          text: { content: p.html, format: HTML_FORMAT() }, flags: { [MODULE_ID]: { key: p.key } } })),
        flags: { [MODULE_ID]: { kind: "index" } }
      });
      return index;
    }
    const updates = [];
    for (const p of pages) {
      const page = index.pages.find(x => x.getFlag(MODULE_ID, "key") === p.key);
      if (page && page.text?.content !== p.html) updates.push({ _id: page.id, "text.content": p.html });
    }
    if (updates.length) await index.updateEmbeddedDocuments("JournalEntryPage", updates);
    return index;
  }

  static #oneLine(entry) {
    const text = stripHTML(entry.getFlag(MODULE_ID, "summaryHtml") ?? "");
    if (!text) return "";
    const first = text.split(/(?<=[.!?])\s/)[0];
    return ` · ${escapeHTML(first.length > 140 ? `${first.slice(0, 137)}...` : first)}`;
  }
}
