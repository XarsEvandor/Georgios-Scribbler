export const MODULE_ID = "georgios-scribbler";
export const SOCKET = `module.${MODULE_ID}`;
export const TEMPLATES = `modules/${MODULE_ID}/templates`;

/** Entity types the notes pipeline proposes, with their Chronicle folder and icon. */
export const ENTITY_TYPES = {
  npc: { folder: "NPCs", label: "NPC", icon: "fa-solid fa-user" },
  location: { folder: "Locations", label: "Location", icon: "fa-solid fa-location-dot" },
  faction: { folder: "Factions", label: "Faction", icon: "fa-solid fa-flag" },
  item: { folder: "Items", label: "Item", icon: "fa-solid fa-gem" },
  quest: { folder: "Quests", label: "Quest", icon: "fa-solid fa-scroll" }
};

export const CHUNK_MS = 5000;
export const MIC_BITRATE = 32000;

export function log(...args) {
  console.log(`${MODULE_ID} |`, ...args);
}

export function normalizeName(name) {
  return String(name ?? "")
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    // Leading articles: "The Gilded Eel" = "Gilded Eel", "ο Μπραμ" = "Μπραμ" (accents are already gone).
    .replace(/^(the|a|an|ο|η|το|οι|τα|του|της|των|τον|την|der|die|das|le|la|les|el|los|las|il|lo|gli)\s+/, "")
    .replace(/[^\p{L}\p{N}\s']/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/** Small stable hash, used to tell whether a page changed since the module wrote it. */
export function hashString(text) {
  let h = 5381;
  const s = String(text ?? "");
  for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) | 0;
  return (h >>> 0).toString(36);
}

export function escapeHTML(text) {
  return String(text ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

/** Token counts the way the companion page shows them: 950, 12.3k, 182k, 1.24M. */
export function formatTokens(n) {
  if (n < 1000) return String(n);
  if (n < 1e6) return `${(n / 1e3).toFixed(n < 1e4 ? 1 : 0)}k`;
  return `${(n / 1e6).toFixed(2)}M`;
}

/** One-line token summary of a usage block from the companion, or null. */
export function usageLabel(usage) {
  if (!usage?.total) return null;
  return `${formatTokens(usage.total)} tokens`;
}

export function stripHTML(html) {
  const div = document.createElement("div");
  div.innerHTML = html ?? "";
  return (div.textContent ?? "").replace(/\s+/g, " ").trim();
}

export function bufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(binary);
}

export function base64ToBytes(b64) {
  const binary = atob(b64);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) out[i] = binary.charCodeAt(i);
  return out;
}

export function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}
