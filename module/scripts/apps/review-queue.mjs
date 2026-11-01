import { companion } from "../companion.mjs";
import { ENTITY_TYPES, MODULE_ID, TEMPLATES, escapeHTML, normalizeName } from "../constants.mjs";
import { JournalWriter } from "../journal-writer.mjs";

const { ApplicationV2, HandlebarsApplicationMixin } = foundry.applications.api;

/**
 * Proposed NPCs, places, factions, items and quests from one session.
 * Each can be created, merged into an existing journal, or rejected.
 */
export class ReviewQueue extends HandlebarsApplicationMixin(ApplicationV2) {
  static DEFAULT_OPTIONS = {
    classes: ["georgios-scribbler", "gs-review"],
    window: { title: "GS.Review.Title", icon: "fa-solid fa-list-check", resizable: true },
    position: { width: 680, height: 760 },
    actions: {
      accept: ReviewQueue.#onAccept,
      reject: ReviewQueue.#onReject,
      acceptAll: ReviewQueue.#onAcceptAll,
      showDone: function () { this.showDone = !this.showDone; this.render(); }
    }
  };

  static PARTS = { body: { template: `${TEMPLATES}/review-queue.hbs`, scrollable: [".gs-scroll"] } };

  constructor(sessionId, options = {}) {
    super({ id: `georgios-scribbler-review-${sessionId}`, ...options });
    this.sessionId = sessionId;
    this.journal = null;
    this.showDone = false;
    this.busy = false;
  }

  get title() {
    const n = this.journal?.session?.number;
    return n ? game.i18n.format("GS.Review.TitleNumber", { number: n }) : game.i18n.localize("GS.Review.Title");
  }

  async _prepareContext() {
    this.journal = await companion.journal(this.sessionId);
    const sessionEntry = JournalWriter.findSessionJournal(this.sessionId);
    const entities = JournalWriter.entityJournals();
    const byName = new Map(entities.map(e => [normalizeName(e.name), e]));
    const proposals = this.journal.proposals.map(p => {
      const type = ENTITY_TYPES[p.type] ?? { label: p.type, icon: "fa-solid fa-circle" };
      // Prefer the model's match; fall back to an exact name match it missed.
      const matched = (p.existing_id && fromUuidSync(p.existing_id)) || byName.get(normalizeName(p.name)) || null;
      const options = [{ value: "", label: game.i18n.localize("GS.Review.CreateNew"), selected: !matched }];
      const sameType = entities.filter(e => e.getFlag(MODULE_ID, "type") === p.type);
      const others = entities.filter(e => e.getFlag(MODULE_ID, "type") !== p.type);
      for (const e of [...sameType, ...others]) {
        options.push({ value: e.uuid, label: `${e.name}${sameType.includes(e) ? "" : ` (${ENTITY_TYPES[e.getFlag(MODULE_ID, "type")]?.label ?? "?"})`}`,
          selected: matched?.uuid === e.uuid });
      }
      return {
        ...p, typeLabel: type.label, icon: type.icon, options, merging: !!matched,
        done: (p.review ?? "pending") !== "pending", aliasesText: (p.aliases ?? []).join(", "),
        factsHtml: (p.facts_html ?? "").replace(/\[\[([^\]]+)\]\]/g, "<strong>$1</strong>")
      };
    });
    return {
      session: this.journal.session, journalName: this.journal.journal_name, hasSessionJournal: !!sessionEntry,
      pending: proposals.filter(p => !p.done), done: proposals.filter(p => p.done), showDone: this.showDone,
      busy: this.busy
    };
  }

  #readCard(id) {
    const card = this.element.querySelector(`[data-proposal="${id}"]`);
    const proposal = this.journal.proposals.find(p => p.id === id);
    const name = card.querySelector("[name=name]").value.trim() || proposal.name;
    const summary = card.querySelector("[name=summary]").value.trim();
    const aliases = card.querySelector("[name=aliases]").value.split(",").map(s => s.trim()).filter(Boolean);
    const edited = summary !== (proposal.summary ?? "");
    return {
      proposal: {
        ...proposal, name, aliases, summary,
        summary_html: edited ? summary.split(/\n{2,}/).map(p => `<p>${escapeHTML(p)}</p>`).join("") : proposal.summary_html
      },
      targetUuid: card.querySelector("[name=target]").value || null,
      updateSummary: card.querySelector("[name=updateSummary]")?.checked ?? false
    };
  }

  async #apply(ids) {
    if (this.busy) return;
    this.busy = true;
    const sessionEntry = JournalWriter.findSessionJournal(this.sessionId);
    let count = 0;
    try {
      for (const id of ids) {
        const { proposal, targetUuid, updateSummary } = this.#readCard(id);
        const entry = await JournalWriter.applyProposal(proposal, { targetUuid, updateSummary, sessionEntry });
        await companion.updateProposal(this.sessionId, id, targetUuid ? "merged" : "accepted", entry.uuid);
        count++;
      }
    } catch (err) {
      ui.notifications.error(err.message);
    } finally {
      if (sessionEntry) await JournalWriter.relinkSession(sessionEntry);
      await JournalWriter.updateIndex();
      this.busy = false;
    }
    if (count) ui.notifications.info(game.i18n.format("GS.Review.Applied", { count }));
    this.render();
  }

  static async #onAccept(_event, target) {
    await this.#apply([target.closest("[data-proposal]").dataset.proposal]);
  }

  static async #onAcceptAll() {
    const ids = [...this.element.querySelectorAll("[data-proposal][data-pending]")].map(el => el.dataset.proposal);
    await this.#apply(ids);
  }

  static async #onReject(_event, target) {
    const id = target.closest("[data-proposal]").dataset.proposal;
    await companion.updateProposal(this.sessionId, id, "rejected").catch(err => ui.notifications.error(err.message));
    this.render();
  }
}
