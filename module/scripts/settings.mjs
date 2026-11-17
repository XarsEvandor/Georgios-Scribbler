import { MODULE_ID } from "./constants.mjs";
import { CompanionConfig } from "./apps/companion-config.mjs";
import { MicSetup } from "./apps/mic-setup.mjs";
import { SetupWizard } from "./apps/setup-wizard.mjs";

export function registerSettings() {
  const s = (key, data) => game.settings.register(MODULE_ID, key, data);

  // Client scope: stays in this browser only. The token never reaches other players.
  s("companionUrl", {
    name: "GS.Settings.CompanionUrl.Name", hint: "GS.Settings.CompanionUrl.Hint",
    scope: "client", config: true, type: String, default: "http://127.0.0.1:8765"
  });
  s("companionToken", {
    name: "GS.Settings.CompanionToken.Name", hint: "GS.Settings.CompanionToken.Hint",
    scope: "client", config: true, type: String, default: ""
  });
  s("micDeviceId", { scope: "client", config: false, type: String, default: "" });
  s("consentWorlds", { scope: "client", config: false, type: Object, default: {} });
  s("assistantHistory", { scope: "client", config: false, type: Array, default: [] });
  s("indicatorLayout", { scope: "client", config: false, type: Object, default: {} });  // {left, top, collapsed}

  s("rootFolderName", {
    name: "GS.Settings.RootFolder.Name", hint: "GS.Settings.RootFolder.Hint",
    scope: "world", config: true, type: String, default: "Chronicle"
  });
  s("recapVisible", {
    name: "GS.Settings.RecapVisible.Name", hint: "GS.Settings.RecapVisible.Hint",
    scope: "world", config: true, type: Boolean, default: true
  });
  s("autoPublish", {
    name: "GS.Settings.AutoPublish.Name", hint: "GS.Settings.AutoPublish.Hint",
    scope: "world", config: true, type: Boolean, default: true
  });
  s("requireConsent", {
    name: "GS.Settings.RequireConsent.Name", hint: "GS.Settings.RequireConsent.Hint",
    scope: "world", config: true, type: Boolean, default: true
  });
  s("liveTranscript", {
    name: "GS.Settings.LiveTranscript.Name", hint: "GS.Settings.LiveTranscript.Hint",
    scope: "world", config: true, type: Boolean, default: true
  });
  s("ragSync", {
    name: "GS.Settings.RagSync.Name", hint: "GS.Settings.RagSync.Hint",
    scope: "world", config: true, type: Boolean, default: true
  });
  // The assistant's system prompt and saved presets. GM-editable from the assistant window.
  s("assistantPrompt", { scope: "world", config: false, type: String, default: "" });
  s("assistantPresets", { scope: "world", config: false, type: Array, default: [] });
  // Bookkeeping, not shown in the settings window.
  // Foundry syncs and persists this for every client, so it doubles as the recording state channel.
  s("activeSession", {
    scope: "world", config: false, type: Object, default: {},
    onChange: value => Hooks.callAll(`${MODULE_ID}.activeChanged`, value)
  });
  // Set once this world's data from George's Scribbler (the old name) has moved over.
  s("legacyMigrated", { scope: "world", config: false, type: Boolean, default: false });

  game.settings.registerMenu(MODULE_ID, "setupWizard", {
    name: "GS.Settings.SetupMenu.Name", label: "GS.Settings.SetupMenu.Label", hint: "GS.Settings.SetupMenu.Hint",
    icon: "fa-solid fa-list-check", type: SetupWizard, restricted: true
  });

  // Every user picks their own microphone, ahead of a session or during one.
  game.settings.registerMenu(MODULE_ID, "micSetup", {
    name: "GS.Settings.MicMenu.Name", label: "GS.Settings.MicMenu.Label", hint: "GS.Settings.MicMenu.Hint",
    icon: "fa-solid fa-microphone", type: MicSetup, restricted: false
  });

  game.settings.registerMenu(MODULE_ID, "companionConfig", {
    name: "GS.Settings.CompanionMenu.Name", label: "GS.Settings.CompanionMenu.Label",
    hint: "GS.Settings.CompanionMenu.Hint", icon: "fa-solid fa-server", type: CompanionConfig, restricted: true
  });
}

export const setting = key => game.settings.get(MODULE_ID, key);
export const setSetting = (key, value) => game.settings.set(MODULE_ID, key, value);
