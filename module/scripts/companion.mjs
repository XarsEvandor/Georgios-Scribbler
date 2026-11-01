import { MODULE_ID } from "./constants.mjs";

export class CompanionError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

/** HTTP client for the companion app on the GM's PC. Only the GM's browser uses it. */
export class CompanionClient {
  get baseUrl() {
    return String(game.settings.get(MODULE_ID, "companionUrl") || "").replace(/\/+$/, "");
  }

  get token() {
    return game.settings.get(MODULE_ID, "companionToken") || "";
  }

  async request(method, path, { json, body, query, signal, raw = false } = {}) {
    const url = new URL(`${this.baseUrl}/api${path}`);
    for (const [k, v] of Object.entries(query ?? {})) if (v !== undefined && v !== null) url.searchParams.set(k, v);
    const headers = { "X-Scribbler-Token": this.token };
    let payload = body;
    if (json !== undefined) {
      headers["Content-Type"] = "application/json";
      payload = JSON.stringify(json);
    } else if (body) {
      headers["Content-Type"] = "application/octet-stream";
    }
    let res;
    try {
      res = await fetch(url, { method, headers, body: payload, signal });
    } catch (err) {
      if (err.name === "AbortError") throw err;
      throw new CompanionError(0, game.i18n.format("GS.Errors.Unreachable", { url: this.baseUrl }));
    }
    if (raw) {
      if (!res.ok) throw new CompanionError(res.status, await this.#detail(res));
      return res;
    }
    if (!res.ok) throw new CompanionError(res.status, await this.#detail(res));
    const type = res.headers.get("content-type") ?? "";
    return type.includes("json") ? res.json() : res.text();
  }

  async #detail(res) {
    try {
      const data = await res.json();
      return typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      return res.statusText;
    }
  }

  health() { return this.request("GET", "/health"); }
  languages() { return this.request("GET", "/languages"); }

  // One-click pairing: the companion's page on this PC approves, then the token comes back here.
  pairRequest(world, user) { return this.request("POST", "/pair/request", { json: { world, user } }); }
  pairPoll(id) { return this.request("GET", `/pair/request/${id}`); }
  pairPageUrl(id) { return `${this.baseUrl}/pair/${id}`; }

  setupOverview() { return this.request("GET", "/setup/overview"); }
  setupDownload(what, model) { return this.request("POST", "/setup/download", { json: { what, model } }); }
  setupModel(model) { return this.request("POST", "/setup/whisper", { json: { model } }); }
  claudeInstall() { return this.request("POST", "/setup/claude/install"); }
  claudeLogin() { return this.request("POST", "/setup/claude/login"); }
  claudeRefresh() { return this.request("POST", "/setup/claude/refresh"); }
  status() { return this.request("GET", "/status"); }
  getConfig() { return this.request("GET", "/config"); }
  putConfig(config) { return this.request("PUT", "/config", { json: config }); }
  testProvider(provider) { return this.request("POST", "/llm/test", { json: { provider } }); }

  listSessions(worldId) { return this.request("GET", "/sessions", { query: { world_id: worldId } }); }
  createSession(data) { return this.request("POST", "/sessions", { json: data }); }
  getSession(id) { return this.request("GET", `/sessions/${id}`); }
  patchSession(id, data) { return this.request("PATCH", `/sessions/${id}`, { json: data }); }
  deleteSession(id) { return this.request("DELETE", `/sessions/${id}`); }
  stopSession(id) { return this.request("POST", `/sessions/${id}/stop`); }
  addParticipant(id, participant) { return this.request("POST", `/sessions/${id}/participants`, { json: participant }); }
  process(id, steps, context) { return this.request("POST", `/sessions/${id}/process`, { json: { steps, context } }); }
  transcript(id) { return this.request("GET", `/sessions/${id}/transcript`); }
  journal(id) { return this.request("GET", `/sessions/${id}/journal`); }
  updateProposal(id, proposalId, status, entityUuid) {
    return this.request("POST", `/sessions/${id}/proposals/${proposalId}`, { json: { status, entity_uuid: entityUuid } });
  }
  published(id, journalUuid) { return this.request("POST", `/sessions/${id}/published`, { json: { journal_uuid: journalUuid } }); }

  uploadChunk(sessionId, trackId, segmentId, seq, startMs, mime, data) {
    return this.request("POST", `/sessions/${sessionId}/audio/${trackId}/${segmentId}`, {
      body: data, query: { seq, start_ms: Math.round(startMs), mime }
    });
  }

  liveSince(sessionId, since) { return this.request("GET", `/sessions/${sessionId}/live`, { query: { since } }); }
  loopback(sessionId, enabled) { return this.request("POST", `/sessions/${sessionId}/loopback`, { json: { enabled } }); }
  audioApps() { return this.request("GET", "/capture/apps"); }

  ragUpsert(documents) { return this.request("POST", "/rag/documents", { json: { documents } }); }
  ragDelete(ids) { return this.request("POST", "/rag/delete", { json: { ids } }); }
  ragSync(world_id, ids) { return this.request("POST", "/rag/sync", { json: { world_id, ids } }); }
  ragStats(worldId) { return this.request("GET", "/rag/stats", { query: { world_id: worldId } }); }
  ragIngestPdfs(worldId) { return this.request("POST", "/rag/pdfs", { json: { world_id: worldId } }); }
  ragSearch(world_id, query, k = 8) { return this.request("POST", "/rag/search", { json: { world_id, query, k } }); }

  /** Streams assistant text. Calls onText for each piece; resolves with {sources, done} at the end. */
  async chat(payload, { onText, onSources, onDone, signal } = {}) {
    const res = await this.request("POST", "/assistant/chat", { json: payload, signal, raw: true });
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let sources = [];
    let done = null;
    for (;;) {
      const { value, done: finished } = await reader.read();
      if (finished) break;
      buffer += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        const event = /^event: (.*)$/m.exec(block)?.[1] ?? "message";
        const data = block.split("\n").filter(l => l.startsWith("data: ")).map(l => l.slice(6)).join("\n");
        if (!data) continue;
        const parsed = JSON.parse(data);
        if (event === "sources") { sources = parsed; onSources?.(parsed); }
        else if (event === "error") throw new CompanionError(502, parsed.message);
        else if (event === "text") onText?.(parsed.text);
        else if (event === "done") { done = parsed; onDone?.(parsed); }
      }
    }
    return { sources, done };
  }
}

export const companion = new CompanionClient();
