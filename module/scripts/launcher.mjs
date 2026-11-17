/**
 * Georgios' launcher (a small helper on the GM's PC, started at login) starts companions on
 * request, since a browser cannot start programs. Here: the offer to start this module's
 * companion when it does not answer.
 */

const DEFAULT_URL = "http://127.0.0.1:47100";
const L = (key, data) => (data ? game.i18n.format(`GS.Launcher.${key}`, data) : game.i18n.localize(`GS.Launcher.${key}`));

/** The launcher's address: Georgios' Map Maker's setting when that module is on, else the default. */
function base() {
  try {
    const url = game.settings.get("georgios-map-maker", "launcherUrl");
    if (url) return url.replace(/\/+$/, "");
  } catch {
    /* Map Maker not installed */
  }
  return DEFAULT_URL;
}

async function call(path, body) {
  const res = await fetch(`${base()}${path}`, body
    ? { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }
    : { signal: AbortSignal.timeout(4000) });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error ?? `launcher answered ${res.status}`);
  return data;
}

/** Asks the GM, starts the companion through the launcher, waits until it answers. True when it runs. */
export async function offerStartCompanion() {
  const yes = await foundry.applications.api.DialogV2.confirm({
    window: { title: "Georgios Scribbler" },
    content: `<p>${L("NotRunning")}</p>`,
    yes: { label: L("Start"), icon: "fa-solid fa-play" },
    no: { label: L("NotNow") },
    rejectClose: false,
  });
  if (!yes) return false;
  try {
    await call("/start", { service: "scribbler" });
  } catch {
    ui.notifications.error(L("NoLauncher"), { permanent: true });
    return false;
  }
  ui.notifications.info(L("Starting"));
  const until = Date.now() + 180_000;
  while (Date.now() < until) {
    await new Promise(r => setTimeout(r, 2000));
    try {
      if ((await call("/status")).services?.scribbler?.up) {
        ui.notifications.info(L("Ready"));
        return true;
      }
    } catch {
      /* ask again */
    }
  }
  ui.notifications.warn(L("Slow"));
  return false;
}
