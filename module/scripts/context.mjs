import { MODULE_ID, stripHTML } from "./constants.mjs";
import { JournalWriter } from "./journal-writer.mjs";

/** Campaign context the notes pipeline needs: who plays whom, what already exists, what happened last time. */
export async function buildContext({ gmContext = "" } = {}) {
  const party = [];
  for (const user of game.users) {
    if (user.isGM || !user.character) continue;
    const actor = user.character;
    const classes = actor.items.filter(i => i.type === "class")
      .map(i => `${i.name} ${i.system?.levels ?? ""}`.trim()).join(", ");
    party.push({ player: user.name, character: actor.name, class: classes });
  }

  const entities = JournalWriter.entityJournals().map(j => ({
    id: j.uuid,
    type: j.getFlag(MODULE_ID, "type"),
    name: j.name,
    aliases: j.getFlag(MODULE_ID, "aliases") ?? [],
    // Spellings the transcript got wrong before (corrected): the notes writer matches them to this
    // entity; the glossary below leaves them out, so the transcriber is not taught them.
    heard: j.getFlag(MODULE_ID, "heard") ?? [],
    status: j.getFlag(MODULE_ID, "status") ?? "",
    summary: stripHTML(j.getFlag(MODULE_ID, "summaryHtml") ?? "").slice(0, 300)
  }));

  const previous = JournalWriter.sessionJournals().at(-1);
  const recapPage = previous?.pages.find(p => p.getFlag(MODULE_ID, "key") === "recap");
  const previousRecap = recapPage ? stripHTML(recapPage.text?.content ?? "").slice(0, 4000) : "";

  const glossary = [
    ...party.map(p => p.character),
    ...entities.flatMap(e => [e.name, ...e.aliases])
  ].filter(Boolean);

  return {
    world: { id: game.world.id, title: game.world.title, system: game.system.id },
    party,
    entities,
    previous_recap: previousRecap,
    gm_context: gmContext,
    glossary: [...new Set(glossary)].slice(0, 120)
  };
}
