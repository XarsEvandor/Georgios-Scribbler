/**
 * What the GM sees, for the assistant: the scene as the canvas shows it now (the map, tokens,
 * lighting, drawings; not Foundry's sidebars), as a JPEG at most 1568 pixels on its longer side
 * (what a vision model reads in full).
 */

export async function captureScene({ maxSide = 1568, quality = 0.85 } = {}) {
  if (!globalThis.canvas?.ready || !canvas.app?.renderer || !canvas.scene) throw new Error(game.i18n.localize("GS.Look.NoScene"));
  const renderer = canvas.app.renderer;
  // A fresh frame, read back before the browser clears it.
  renderer.render(canvas.stage);
  const shot = renderer.extract.canvas();
  const f = Math.min(1, maxSide / Math.max(shot.width, shot.height));
  const out = document.createElement("canvas");
  out.width = Math.max(1, Math.round(shot.width * f));
  out.height = Math.max(1, Math.round(shot.height * f));
  out.getContext("2d").drawImage(shot, 0, 0, out.width, out.height);
  const url = out.toDataURL("image/jpeg", quality);
  return { media_type: "image/jpeg", data: url.slice(url.indexOf(",") + 1), scene: canvas.scene.name, width: out.width, height: out.height };
}

/** Georgios' Map Maker's api when it is active and can measure routes, else null. */
export function mapApi() {
  const mod = game.modules.get("georgios-map-maker");
  return mod?.active && typeof mod.api?.route === "function" ? mod.api : null;
}
