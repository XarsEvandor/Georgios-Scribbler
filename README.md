# George's Scribbler

A Foundry VTT module plus a companion app on the GM's PC. Together they:

- record each player's mic from their own Foundry tab while you keep talking on Discord,
- transcribe the session on your GPU with Whisper, with every line attributed to the right player,
- write a session journal (recap, scenes, GM notes, quotes, transcript) with your Claude subscription, an API key, or a local model,
- propose NPC, location, faction, item and quest journals for you to approve or merge,
- keep a Campaign Index of sessions, open quests and who's who,
- answer questions in a DM Assistant that searches your journals, transcripts, compendiums and PDFs, and can read the last minutes of the live session,
- put finished adventures on a hidden compendium **Shelf** and bring them back intact, by button, right-click or by asking the assistant.

```
georges-scribbler/
  module/       the Foundry module (Foundry 13)
  companion/    the Python companion app (FastAPI, faster-whisper, local search index)
```

## Why two parts

A Foundry module runs inside the browser. It can't record other apps, run Whisper on your GPU, or start the Claude CLI. The companion does those jobs on your PC and listens on `http://127.0.0.1:8765`. Only the GM's browser talks to it.

## Install

### 1. Companion

You need Python tooling from [uv](https://docs.astral.sh/uv/) (already on this PC) and an NVIDIA GPU for fast transcription.

```powershell
cd georges-scribbler\companion
uv sync
```

Start it with `start-companion.cmd`, or:

```powershell
uv run scribbler serve
```

The first start prints a **pairing token**. Print it again any time with `uv run scribbler token`.

Data lives in `%LOCALAPPDATA%\GeorgesScribbler`: config, sessions, models and the search index. The first transcription downloads Whisper large-v3 (about 3 GB). The first search downloads the embedding model (about 0.2 GB).

### 2. Module

The module folder is linked into Foundry's data folder as `Data\modules\georges-scribbler`. In Foundry:

1. Open your world, then **Game Settings › Manage Modules**, and enable **George's Scribbler**.
2. **Configure Settings › George's Scribbler**: paste the pairing token into *Companion pairing token*. It stays in your browser only.
3. Click **Configure companion** to choose LLM backends. The default sends session notes and assistant questions to your Claude subscription.

Two buttons appear at the top of the Journal sidebar, **George's Scribbler** and **DM Assistant**. The same tools sit in the Journal Notes scene controls.

### 3. Claude subscription

The companion runs the Claude Code CLI you are logged into, in headless mode (`claude -p --safe-mode`, no tools). It finds the CLI that ships with the VS Code extension automatically. If you install the standalone CLI, it uses that. It never reads or copies your login.

Heavy use draws on the same usage limits you code with. A 4-hour session's notes take one large request.

## Players' microphones need HTTPS

Browsers only allow microphone access on `https://` pages or on `localhost`. Your Foundry runs on plain HTTP, so your own mic works (you play on localhost), but players' browsers block theirs until Foundry is served over HTTPS. Pick one:

1. **Cloudflare Tunnel with your own domain (best).** Install `cloudflared`, create a named tunnel to `http://localhost:30000`, and give players a stable `https://dnd.yourdomain.com`. No port forwarding needed, and Foundry's camera chat works too.
2. **Cloudflare quick tunnel (fastest to try).** `cloudflared tunnel --url http://localhost:30000` prints a random `https://...trycloudflare.com` address. It changes every time you start it.
3. **Foundry's own SSL.** Point a domain at your IP, get a certificate (Let's Encrypt), and set `sslCert` and `sslKey` in Foundry's options.
4. **Per-player browser flag (last resort).** In Chrome, `chrome://flags/#unsafely-treat-insecure-origin-as-secure`, add `http://YOUR-IP:30000`, and relaunch.

Without HTTPS you can still record: your mic works, and the **Discord capture** (below) records everyone else from the Discord app, with speakers marked "Voice chat (unattributed)".

## Running a session

1. Start the companion. Open the **George's Scribbler** panel.
2. Click **Start recording**. Each player gets a consent prompt with a microphone list (they can choose *Always allow in this world*), and a banner at the top of the screen with **Pause** and a microphone button. Pausing turns their mic off completely.

   **Microphones:** each player records from their own Foundry tab while you all talk on Discord, so every line is attributed to the right player. They should pick the same microphone they use on Discord: in the consent prompt, with the microphone button on the banner (it takes effect immediately, mid-session too), or ahead of time under **Configure Settings › George's Scribbler › Choose microphone**. The picker shows a level bar that moves when they talk. Your panel shows which microphone each player is on.
3. The panel shows each player's mic state and when their last audio arrived. A red "last audio" time means a player's audio stopped arriving.
4. **Discord capture (optional):** tick *Also record the Discord app on this PC* for anyone who can't record from Foundry (a phone player, someone who declined). The companion records only Discord's audio, so your music stays out. Speech already on a player's own track gets removed, and only the missing voices remain.
5. While you play, the companion transcribes everyone's audio on your GPU and deletes each piece of audio once it's transcribed, so a five-hour session never piles up on disk. With **Live transcript** on (Configure Settings), it transcribes about every 30 seconds and the panel and assistant keep up with the table. With it off, it transcribes every 10 minutes. The panel shows how far it has got.
6. Click **Stop recording**, then **Process now**. Only the last few seconds still need transcribing, so the notes start almost at once.
7. The session journal appears in `Chronicle/Sessions`, and a **Review entities** window opens.

Add anything the audio can't show (secrets, spellings, what really happened off-screen) in *Notes for the chronicler* before you process. **Rewrite notes** reruns the notes step on the existing transcript, for example with another backend.

## Languages

Set these under **Configure companion › Languages**:

- **Table's main language** and **Also spoken.** For a Greek table that uses English game terms, pick Ελληνικά and English. Leave the main language on *Detect automatically* for a table that speaks one language.
- **People switch languages within a sentence.** Whisper then re-detects the language every 30 seconds and gets a hint showing that kind of speech. That keeps "initiative" and "perception check" in Latin letters inside Greek sentences, and character names stay spelled the way your journals spell them.
- **Write the notes in.** Pick any language for recaps, GM notes and entity journals. Quotes stay word for word in the language they were said.

The assistant answers in whatever language you write to it. Search works across languages, so a question in Greek finds notes written in English and the other way round.

To find the best setting for your table, record 30 seconds of yourselves talking (Windows Voice Recorder works) and run:

```powershell
uv run scribbler try-languages "C:\path\to\recording.m4a" --main el --second en
```

It prints the recording transcribed three ways: auto-detect, Greek only, and Greek plus English mixed.

## Journal layout

```
Chronicle/
  Campaign Index      sessions, quests by status, who's who, places, factions and items (rebuilt automatically)
  Sessions/
    S012 · 2026-10-28 · The Drowned Bell
      Recap              players can read it: what happened, loot, where we left off
      Scenes & Timeline  GM: scene by scene with timestamps
      GM Notes           GM: secrets, foreshadowing, promises, prep ideas, threads, rulings
      Quotes             players can read it
      Transcript         GM: every line, speaker-labeled and timestamped
  NPCs/  Locations/  Factions/  Items/  Quests/
    <entity>
      Overview    summary, status, aliases, relationships
      Chronicle   one section per session it appeared in, linked to that session
      GM Notes    yours; the module never touches it
  Handouts/       journals the assistant drafted for you
```

Names in session pages become links once their journals exist. Edit any generated page freely: the module notices the edit and stops regenerating that page. From then on it only appends.

### Reviewing entities

For each proposed NPC, place, faction, item or quest you can:

- **Apply** as a new journal,
- pick an existing journal in *Save as* to **merge**: new aliases and this session's facts are appended, and *Replace summary* swaps in the updated summary,
- **Reject** it.

The notes model already matches names it recognizes ("the innkeeper" becomes Bram), so most merges come preselected.

## LLM backends

Open **Configure companion**. Each task (session notes, assistant, live summaries) picks one backend.

| Type | What you enter |
|---|---|
| Claude subscription | model alias: `opus`, `sonnet`, `haiku` or `fable` |
| Anthropic API key | the key and a model, e.g. `claude-opus-5-5` |
| OpenAI-compatible server | base URL and model. Ollama: `http://127.0.0.1:11434/v1`. LM Studio: `http://127.0.0.1:1234/v1` |
| Local model file | path to a `.gguf` file. The companion starts `llama-server` from llama.cpp for you |

API keys are stored only in the companion's config. Foundry never sees them.

**Local model file:** download a Windows CUDA build of llama.cpp from its GitHub releases. Either put `llama-server.exe` on your PATH, unzip it into `%LOCALAPPDATA%\GeorgesScribbler\llama.cpp\`, or set its path in the backend settings. With 12 GB of VRAM, an 8B to 14B instruct model at Q4_K_M fits. The companion unloads Whisper before local note-writing to free memory. Long sessions get split into parts and merged, so a small context window still works, but notes from a small local model come out thinner than Claude's.

## DM Assistant

- **Presets** set the assistant's system prompt: Campaign assistant (default), Rules lookup, NPC improv, Encounter builder and Session prep. The sliders button edits the prompt and saves your own presets.
- **Notes** searches your journals, transcripts, indexed compendiums and PDFs. Answers cite sources as `[1]`, and the numbers link to the journal page.
- **Live** adds the last 20 minutes of the live transcript, so "what did the merchant just say his name was?" works mid-session.
- Ask it to create an NPC, place, item or handout, and a **Create journal** button appears under the answer.

### What the assistant can search

- **Journals** in this world sync automatically while you're logged in as GM.
- **Compendiums:** use the book button next to the sidebar buttons and pick packs, such as the SRD rules or spells.
- **PDFs:** list folders under *Assistant and search* in the companion settings and click *Save and index PDFs now*. The index stays on your PC.

## The Shelf

When an adventure, a chapter or a dungeon is done, put its scenes, actors, items, journals, tables, macros, playlists and cards on the shelf. They move into hidden compendiums named "Scribbler Shelf · Scenes", "Scribbler Shelf · Actors" and so on, grouped in a "Scribbler Shelf" compendium folder. Players can't see them. Your world loads faster and your sidebar stays tidy.

Ways to shelve:

- right-click a document or a whole folder in any sidebar tab and pick **Put on the shelf**,
- click **Shelf** at the top of a sidebar tab, tick what you want (ticking a folder ticks everything in it) and click **Shelve**,
- ask the assistant: "shelve everything from Chapter 1", "put the goblin actors away". It shows what it will move and waits for your click.

To bring things back, open the Shelf's **On the shelf** tab, or ask the assistant ("bring Bram back", "recover the lighthouse scenes").

What happens to your stuff:

- **Folders:** documents keep their folder structure inside the compendium and return to the same folders. The Shelf removes folders that end up empty and recreates them on the way back.
- **IDs:** documents keep their IDs. Tokens, map pins, hotbar macros and roll-table results reconnect by themselves when a document comes back.
- **Links:** journal links to a shelved document point at its compendium copy while it's away, and back at the world copy when it returns.
- **Search:** shelved journals stay searchable by the assistant.
- **Campaign Index:** shelved sessions stay in the index, marked "on the shelf".

The Shelf refuses to move a player's character or the active scene. Before anything moves, it warns you about tokens, map pins and hotbar slots that point at a document you're shelving while the thing pointing at it stays in the world.

## Privacy

- Players consent before their mic records, see a banner the whole time, and can pause.
- Audio, transcripts and the search index stay on your PC. Audio is deleted as soon as it's transcribed, during the session. To keep the raw recordings until the journal is published, tick that option in the companion settings.
- With a Claude backend, the transcript and campaign context go to Anthropic to write notes and answer questions. A local backend keeps everything on your PC.

## Troubleshooting

- **"Can't reach the companion":** start it, and check the address under Configure Settings (default `http://127.0.0.1:8765`).
- **"Not paired":** paste the token from `uv run scribbler token`.
- **A player shows "Needs HTTPS":** see the HTTPS section above.
- **Check the setup:** `uv run scribbler doctor` reports the GPU, the Claude CLI and the configured backends.
- **Process a session from the command line:** `uv run scribbler process <session-id>`.
- **Logs:** `%LOCALAPPDATA%\GeorgesScribbler\companion.log`.

## Development

```powershell
cd companion
uv run --group dev pytest                         # companion unit and API tests
uv run python scripts/make_synthetic_session.py   # 3-speaker test session from Windows TTS voices
node ..\module\test\smoke.test.mjs                # module import graph and helpers
```
