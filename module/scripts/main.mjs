import { AssistantApp, openAssistant } from "./apps/assistant.mjs";
import { CompanionConfig } from "./apps/companion-config.mjs";
import { MicSetup } from "./apps/mic-setup.mjs";
import { ControlPanel } from "./apps/control-panel.mjs";
import { ReviewQueue } from "./apps/review-queue.mjs";
import { SetupWizard } from "./apps/setup-wizard.mjs";
import { ShelfApp, recoverWithConfirm, shelveWithConfirm } from "./apps/shelf-app.mjs";
import { companion } from "./companion.mjs";
import { MODULE_ID, TEMPLATES } from "./constants.mjs";
import { JournalWriter } from "./journal-writer.mjs";
import { offerStartCompanion } from "./launcher.mjs";
import { migrateClientSettings, migrateWorld } from "./migrate.mjs";
import { RagSync } from "./rag-sync.mjs";
import { SessionManager } from "./session.mjs";
import { SHELF_TYPES, folderDocuments, resolveTargets, shelfContents } from "./shelf.mjs";
import { registerSettings } from "./settings.mjs";

const manager = new SessionManager();
const rag = new RagSync();

function openPanel() {
  if (!game.user.isGM) return;
  const existing = foundry.applications.instances.get("georgios-scribbler-panel");
  if (existing) return existing.render({ force: true });
  new ControlPanel(manager).render({ force: true });
}

function openReview(sessionId) {
  if (!game.user.isGM || !sessionId) return;
  // The review usually opens while the panel is up; it should land on top, not underneath.
  const app = foundry.applications.instances.get(`georgios-scribbler-review-${sessionId}`) ?? new ReviewQueue(sessionId);
  app.render({ force: true }).then(() => app.bringToFront?.());
}

function openShelf(options = {}) {
  if (!game.user.isGM) return;
  const existing = foundry.applications.instances.get("georgios-scribbler-shelf");
  if (existing) {
    Object.assign(existing, options);
    return existing.render({ force: true });
  }
  new ShelfApp({ rag, ...options }).render({ force: true });
}

async function indexCompendiums() {
  const packs = game.packs.filter(p => ["JournalEntry", "Item"].includes(p.documentName));
  const rows = packs.map(p => `<label class="gs-check"><input type="checkbox" name="${p.collection}"> ${p.title}
    <span class="gs-meta">(${p.documentName}, ${p.index.size})</span></label>`).join("");
  const result = await foundry.applications.api.DialogV2.wait({
    window: { title: game.i18n.localize("GS.Compendium.Title") },
    content: `<p>${game.i18n.localize("GS.Compendium.Body")}</p><div class="gs-pack-list">${rows}</div>`,
    buttons: [{
      action: "ok", label: game.i18n.localize("GS.Compendium.Index"), default: true,
      callback: (_event, button) => [...button.form.querySelectorAll("input:checked")].map(i => i.name)
    }, { action: "cancel", label: game.i18n.localize("Cancel") }],
    rejectClose: false
  });
  if (!Array.isArray(result) || !result.length) return;
  ui.notifications.info(game.i18n.localize("GS.Compendium.Working"));
  const count = await rag.indexCompendiums(result).catch(err => ui.notifications.error(err.message));
  if (typeof count === "number") ui.notifications.info(game.i18n.format("GS.Compendium.Done", { count }));
}

Hooks.once("init", () => {
  migrateClientSettings();
  registerSettings();
  foundry.applications.handlebars.loadTemplates([
    `${TEMPLATES}/control-panel.hbs`, `${TEMPLATES}/review-queue.hbs`,
    `${TEMPLATES}/companion-config.hbs`, `${TEMPLATES}/assistant.hbs`, `${TEMPLATES}/shelf.hbs`, `${TEMPLATES}/mic-setup.hbs`,
    `${TEMPLATES}/setup-wizard.hbs`
  ]);
  manager.init();
  game.modules.get(MODULE_ID).api = {
    manager, companion, JournalWriter, rag, openPanel, openReview, openShelf, openSetup: () => SetupWizard.open(),
    openAssistant: () => openAssistant(manager), indexCompendiums,
    shelf: {
      shelve: docs => shelveWithConfirm(docs, { rag }),
      recover: entries => recoverWithConfirm(entries, { rag }),
      contents: shelfContents,
      resolve: resolveTargets
    }
  };
});

Hooks.once("ready", async () => {
  // Before anything reads world data saved under the module's old name.
  await migrateWorld().catch(err => console.error(`${MODULE_ID} | moving data from the old module id failed`, err));
  await manager.ready();
  if (game.user.isGM) {
    rag.registerHooks();
    rag.fullSync();
    // First run in this browser, or a companion that no longer knows it: walk the GM through setup.
    // A companion that is installed but not running only gets a reminder.
    if (!game.settings.get(MODULE_ID, "companionToken")) SetupWizard.open();
    else companion.health()
      .then(health => { if (!health.paired) SetupWizard.open(); })
      // Not running: offer to start it through Georgios' launcher, then check the pairing again.
      .catch(async () => {
        if (await offerStartCompanion()) {
          companion.health().then(health => { if (!health.paired) SetupWizard.open(); }).catch(() => {});
        } else ui.notifications.warn(game.i18n.localize("GS.Notify.NotRunning"));
      });
  }
});

Hooks.on(`${MODULE_ID}.activeChanged`, value => manager.onActiveChanged(value));
Hooks.on(`${MODULE_ID}.openPanel`, openPanel);
Hooks.on(`${MODULE_ID}.openReview`, openReview);
Hooks.on(`${MODULE_ID}.openAssistant`, () => game.user.isGM && openAssistant(manager));
Hooks.on(`${MODULE_ID}.openSettings`, () => new CompanionConfig().render({ force: true }));

// The left toolbar: one "Georgios' Modules" group shared with Georgios' Map Maker (whichever
// module loads first makes it; fixed orders keep the buttons in place either way).
Hooks.on("getSceneControlButtons", controls => {
  if (!game.user.isGM) return;
  const group = controls.georgios ??= {
    name: "georgios", title: "Georgios' Modules", icon: "fa-solid fa-dragon", visible: true, tools: {},
    order: Math.max(0, ...Object.values(controls).map(c => c.order ?? 0)) + 1
  };
  group.tools.georgiosScribbler = {
    name: "georgiosScribbler", title: "GS.Controls.Panel", icon: "fa-solid fa-feather-pointed",
    order: 10, button: true, visible: true, onChange: () => openPanel()
  };
  group.tools.scribblerAssistant = {
    name: "scribblerAssistant", title: "GS.Controls.Assistant", icon: "fa-solid fa-hat-wizard",
    order: 11, button: true, visible: true, onChange: () => openAssistant(manager)
  };
});

// Buttons at the top of the Journal sidebar: works even when no scene is active.
Hooks.on("renderJournalDirectory", (_app, element) => {
  if (!game.user.isGM) return;
  const html = element instanceof HTMLElement ? element : element[0];
  const actions = html?.querySelector(".header-actions");
  if (!actions || actions.querySelector(".gs-dir-buttons")) return;
  const wrap = document.createElement("div");
  wrap.className = "gs-dir-buttons flexrow";
  wrap.innerHTML = `
    <button type="button" data-ck="panel"><i class="fa-solid fa-feather-pointed"></i> ${game.i18n.localize("GS.Controls.Panel")}</button>
    <button type="button" data-ck="assistant"><i class="fa-solid fa-hat-wizard"></i> ${game.i18n.localize("GS.Controls.Assistant")}</button>
    <button type="button" data-ck="compendium" data-tooltip="${game.i18n.localize("GS.Compendium.Title")}"><i class="fa-solid fa-book-atlas"></i></button>`;
  wrap.addEventListener("click", event => {
    const which = event.target.closest("button")?.dataset.ck;
    if (which === "panel") openPanel();
    if (which === "assistant") openAssistant(manager);
    if (which === "compendium") indexCompendiums();
  });
  actions.after(wrap);
});

// "Shelve" on every document's right-click menu, and on folders of shelvable types.
for (const type of Object.keys(SHELF_TYPES)) {
  Hooks.on(`get${type}ContextOptions`, (app, options) => {
    options.push({
      name: "GS.Shelf.MenuShelve", icon: '<i class="fa-solid fa-box-archive"></i>',
      condition: () => game.user.isGM,
      callback: li => {
        const doc = app.collection?.get(li.closest("[data-entry-id]")?.dataset.entryId);
        if (doc) shelveWithConfirm([doc], { rag });
      }
    });
  });
}

Hooks.on("getFolderContextOptions", (_app, options) => {
  const folderOf = header => fromUuidSync(header.closest(".directory-item")?.dataset.uuid);
  options.push({
    name: "GS.Shelf.MenuShelveFolder", icon: '<i class="fa-solid fa-box-archive"></i>',
    condition: header => game.user.isGM && !!SHELF_TYPES[folderOf(header)?.type] && !folderOf(header)?.pack,
    callback: header => {
      const folder = folderOf(header);
      if (folder) shelveWithConfirm(folderDocuments(folder), { rag });
    }
  });
});

// A Shelf button at the top of every sidebar tab that holds shelvable documents.
Hooks.on("renderDocumentDirectory", (app, element) => {
  if (!game.user.isGM || !SHELF_TYPES[app.documentName]) return;
  const html = element instanceof HTMLElement ? element : element[0];
  const actions = html?.querySelector(".header-actions");
  if (!actions || html.querySelector(".gs-shelf-button")) return;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "gs-shelf-button";
  button.innerHTML = `<i class="fa-solid fa-box-archive"></i> ${game.i18n.localize("GS.Shelf.Button")}`;
  button.addEventListener("click", () => openShelf({ type: app.documentName, tab: "world" }));
  actions.append(button);
});

Hooks.on(`${MODULE_ID}.openShelf`, options => openShelf(options));
Hooks.on(`${MODULE_ID}.openMic`, () => MicSetup.open());
Hooks.on(`${MODULE_ID}.openSetup`, () => SetupWizard.open());
// Once the setup wizard connects, send the journals to the assistant's index right away.
Hooks.on(`${MODULE_ID}.connected`, () => game.user.isGM && rag.fullSync());

export { AssistantApp };
