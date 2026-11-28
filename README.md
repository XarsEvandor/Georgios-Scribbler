# Georgios Scribbler

A Foundry VTT module plus a companion app on the GM's PC. Together they:

- record each player's mic from their own Foundry tab while you keep talking on Discord,
- transcribe the session on your PC with Whisper, with every line attributed to the right player,
- write a session journal (recap, scenes, GM notes, quotes, transcript) with your Claude subscription, an API key, or a local model,
- propose NPC, location, faction, item and quest journals for you to approve or merge,
- keep a Campaign Index of sessions, open quests and who's who,
- answer questions in a DM Assistant that searches your journals, transcripts, compendiums and PDFs, and can read the last minutes of the live session,
- put finished adventures on a hidden compendium **Shelf** and bring them back intact, by button, right-click or by asking the assistant.

![The setup wizard in Foundry](docs/screenshots/s2-setup-wizard.png)

## Quick start

You need:

- Foundry VTT 13,
- a Windows 10 or 11 PC for the GM. An NVIDIA graphics card makes transcription fast; without one it runs on the processor and takes longer,
- a Claude Pro or Max subscription for the notes. An Anthropic API key or a model on your PC works too.

Setup takes about 15 minutes, most of it downloads.

1. **Install the companion on the GM's PC.** Download [**Setup-GeorgiosScribbler.cmd**](https://github.com/XarsEvandor/Georgios-Scribbler/releases/latest/download/Setup-GeorgiosScribbler.cmd) and double-click it. If the browser asks, choose *Keep*. If Windows asks, choose *Run*, or *More info › Run anyway* on a blue screen.

   Prefer PowerShell? Paste this instead:

   ```powershell
   irm https://github.com/XarsEvandor/Georgios-Scribbler/releases/latest/download/install.ps1 | iex
   ```

   The installer fetches Python and the libraries, then downloads the speech model that suits your PC (the best one, 3.1 GB, on an NVIDIA card with 6 GB or more) and the assistant's search model. That comes to about 5.5 GB on an NVIDIA PC. It adds Georgios Scribbler to the Start menu and desktop, starts it with Windows, and opens its page in your browser. It needs no administrator rights.

2. **Finish on the companion's page.** Click **Sign in to Claude**. If Claude Code isn't on the PC yet, **Install Claude Code** runs Anthropic's official installer and signs you in. The page also lets you switch to a faster or lighter speech model.

   ![The companion's page](docs/screenshots/s1-companion-page.png)

3. **Install the module in Foundry.** On Foundry's setup screen, open **Add-on Modules › Install Module**, paste this into **Manifest URL** and click **Install**:

   ```
   https://github.com/XarsEvandor/Georgios-Scribbler/releases/latest/download/module.json
   ```

4. **Turn it on in your world.** Launch the world, open **Game Settings › Manage Modules**, tick **Georgios Scribbler** and save. The setup wizard opens for the GM. Click **Connect**, then **Allow** in the small window that pops up. Pick your table's languages. Done.

5. **Players install nothing.** When you start recording, each player's browser asks to use their microphone. Their browsers only allow that on an `https://` address; see [Players' microphones need HTTPS](#players-microphones-need-https).

Reopen the wizard any time with the **Setup** button in the panel, or under **Configure Settings › Georgios Scribbler › Open the setup wizard**.

### Updating

- **Companion:** run the installer again. It keeps your sessions, settings and models.
- **Module:** Foundry's **Add-on Modules** tab shows the update.

**Coming from George's Scribbler 0.2.0?** That was this project's old name. Run the new installer: it removes the old program, shortcuts and entries, and moves your data from `%LOCALAPPDATA%\GeorgesScribbler` to `%LOCALAPPDATA%\GeorgiosScribbler`. In Foundry, install the module from the manifest URL above, turn on **Georgios Scribbler** and turn off **George's Scribbler** in each world. The first time the GM loads a world, Georgios Scribbler moves its settings, Chronicle links and Shelf records over. Then uninstall George's Scribbler from **Add-on Modules**.

### Uninstalling

Open **Settings › Apps › Installed apps**, find **Georgios Scribbler** and click **Uninstall**, or use **Uninstall Georgios Scribbler** in the Start menu. It closes the companion and removes:

- the program folder, `%LOCALAPPDATA%\GeorgiosScribbler\app`, with its Python, libraries and download cache,
- the Start menu and desktop shortcuts,
- the start-with-Windows entry and the entry in Settings › Apps.

Then it asks whether to delete your data too, and shows how much space that frees: recordings, transcripts, notes, settings and the speech models. Choose **Yes** and the whole `%LOCALAPPDATA%\GeorgiosScribbler` folder goes, leaving nothing of Georgios Scribbler on the PC. Choose **No** to keep the data for a later reinstall. Journals already in Foundry stay either way.

Two things belong to other programs, so the uninstaller leaves them:

- **Claude Code**, if the setup installed it for you. Other tools use it too. Remove it with [Anthropic's instructions](https://code.claude.com/docs/en/setup#uninstall-claude-code).
- **The Foundry module.** Remove it from Foundry's **Add-on Modules** tab.

## How it fits together

A Foundry module runs inside the browser. It can't record other apps, run Whisper on your GPU, or start the Claude CLI. The companion does those jobs on the GM's PC and listens on `http://127.0.0.1:8765`. Only the GM's browser talks to it.

The companion waits behind the feather icon by the clock. Right-click it to open its page, open the log, turn off *Start with Windows*, or quit.

Everything lives in one folder, `%LOCALAPPDATA%\GeorgiosScribbler`:

```
GeorgiosScribbler\
  app\            the program: its own Python, the libraries, uv and the uninstaller
  config.json     settings and API keys (Foundry never sees the keys)
  sessions\       transcripts and notes
  models\         Whisper and the search model
  cache\          the download and GPU caches the libraries keep
  rag.db          the assistant's search index
  companion.log   the log
```

Outside that folder the installer adds only the shortcuts and two registry entries, one to start with Windows and one for Settings › Apps. Python isn't registered with Windows or added to PATH.

## Players' microphones need HTTPS

Browsers only allow microphone access on `https://` pages or on `localhost`. If your players reach Foundry through an `http://` address, your own mic works on this PC but theirs stays blocked. The setup wizard checks the address you're on. Pick one way to get HTTPS:

1. **Cloudflare Tunnel with your own domain (best).** Install `cloudflared`, create a named tunnel to `http://localhost:30000`, and give players a stable `https://dnd.yourdomain.com`. No port forwarding needed, and Foundry's camera chat works too.
2. **Cloudflare quick tunnel (fastest to try).** `cloudflared tunnel --url http://localhost:30000` prints a random `https://...trycloudflare.com` address. It changes every time you start it.
3. **Foundry's own SSL.** Point a domain at your IP, get a certificate (Let's Encrypt), and set `sslCert` and `sslKey` in Foundry's options.
4. **Per-player browser flag (last resort).** In Chrome, `chrome://flags/#unsafely-treat-insecure-origin-as-secure`, add `http://YOUR-IP:30000`, and relaunch.

Without HTTPS you can still record: your mic works, and the **Discord capture** (below) records everyone else from the Discord app, with speakers marked "Voice chat (unattributed)".

## Running a session

1. Check that the feather icon sits by the clock. Open the **Georgios Scribbler** panel from the **Georgios' Modules** group in the left toolbar (the dragon), or from the buttons at the top of the Journal sidebar.
2. Click **Start recording**. Each player gets a consent prompt with a microphone list (they can choose *Always allow in this world*), and a banner at the top of the screen with **Pause** and a microphone button. Pausing turns their mic off completely. Anyone can drag the banner out of the way or fold it down to the red dot with its arrow button; their browser remembers both.

   **Microphones:** each player records from their own Foundry tab while you all talk on Discord, so every line is attributed to the right player. They should pick the microphone they use on Discord: in the consent prompt, with the microphone button on the banner (it switches at once, mid-session too), or ahead of time under **Configure Settings › Georgios Scribbler › Choose microphone**. The picker shows a level bar that moves when they talk. Your panel shows which microphone each player is on.
3. The panel shows each player's mic state and when their last audio arrived. A red "last audio" time means a player's audio stopped arriving.
4. **Discord capture (optional):** tick *Also record the Discord app on this PC* for anyone who can't record from Foundry (a phone player, someone who declined). The companion records only Discord's audio, so your music stays out. Speech already on a player's own track gets removed, and only the missing voices remain.
5. While you play, the companion transcribes everyone's audio and deletes each piece of audio once it's transcribed, so a five-hour session never piles up on disk. With **Live transcript** on (Configure Settings), it transcribes about every 30 seconds and the panel and assistant keep up with the table. With it off, it transcribes every 10 minutes. The panel shows how far it has got.
6. Click **Stop recording**, then **Process now**. Only the last few seconds still need transcribing, so the notes start almost at once.
7. The session journal appears in `Chronicle/Sessions`, and a **Review entities** window opens.

Add anything the audio can't show (secrets, spellings, what happened off-screen) in *Notes for the chronicler* before you process. **Rewrite notes** reruns the notes step on the existing transcript, for example with another backend.

## Languages

Set these in the setup wizard, or under **Configure companion › Languages**:

- **Main language** and **Also spoken.** For a Greek table that uses English game terms, pick Greek and English. Leave the main language on *Detect automatically* for a table that speaks one language.
- **People switch languages mid-sentence.** Whisper then re-detects the language every 30 seconds and gets a hint showing that kind of speech. That keeps "initiative" and "perception check" in Latin letters inside Greek sentences, and character names stay spelled the way your journals spell them.
- **Write the notes in.** Pick any language for recaps, GM notes and entity journals. Quotes stay word for word in the language they were said.

The assistant answers in whatever language you write to it. Search works across languages, so a question in Greek finds notes written in English and the other way round.

To find the best setting for your table, record 30 seconds of yourselves talking (Windows Voice Recorder works) and run this in PowerShell:

```powershell
& "$env:LOCALAPPDATA\GeorgiosScribbler\app\env\Scripts\scribbler.exe" try-languages "C:\path\to\recording.m4a" --main el --second en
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

- **Apply** it as a new journal,
- pick an existing journal in *Save as* to **merge**: new aliases and this session's facts are appended, and *Replace summary* swaps in the updated summary,
- **Reject** it.

The notes model matches names it recognizes ("the innkeeper" becomes Bram), so most merges come preselected.

## LLM backends

Open **Configure companion**. Each task (session notes, assistant, live summaries) picks one backend.

| Type | What you enter |
|---|---|
| Claude subscription | model alias: `opus`, `sonnet`, `haiku` or `fable` |
| Anthropic API key | the key and a model, e.g. `claude-opus-5-5` |
| OpenAI-compatible server | base URL and model. Ollama: `http://127.0.0.1:11434/v1`. LM Studio: `http://127.0.0.1:1234/v1` |
| Local model file | path to a `.gguf` file. The companion starts `llama-server` from llama.cpp for you |

API keys are stored only in the companion's config. Foundry never sees them.

**Claude subscription:** the companion runs the Claude Code CLI you're signed into, in headless mode (`claude -p --safe-mode`, no tools). It finds a standalone install or the copy inside the VS Code extension. It never reads or copies your login. Heavy use draws on the same usage limits as the rest of your Claude use; a 4-hour session's notes take one large request.

### How much of your plan it uses

The companion counts the tokens of every call to Claude, and to any other backend that reports them:

- The companion's page (right-click the feather icon by the clock) shows the last 7 days by task, and each recent notes run and question.
- In Foundry, every session in the panel shows its total, and every assistant answer shows its own.

Claude Code adds a small helper call to every request, about 1,200 tokens on Haiku in our tests. The counts include it.

Anthropic doesn't publish plan limits in tokens. To learn what a session costs on your plan:

1. Open claude.ai › Settings › Usage and note the weekly percentage.
2. Process a session and wait for its notes.
3. Look at the percentage again, and divide the tokens of that notes run by the change.

Chat and Claude Code draw on the same limit, so don't use them in between. The page also shows what the same work would cost at API prices, as Claude Code reports it. Your subscription doesn't charge you that amount.

**Local model file:** download a Windows CUDA build of llama.cpp from its GitHub releases. Either put `llama-server.exe` on your PATH, unzip it into `%LOCALAPPDATA%\GeorgiosScribbler\llama.cpp\`, or set its path in the backend settings. With 12 GB of VRAM, an 8B to 14B instruct model at Q4_K_M fits. The companion unloads Whisper before local note-writing to free memory. Long sessions get split into parts and merged, so a small context window still works, but notes from a small local model come out thinner than Claude's.

## DM Assistant

- **Presets** set the assistant's system prompt: Campaign assistant (default), Rules lookup, NPC improv, Encounter builder and Session prep. The sliders button edits the prompt and saves your own presets.
- **Notes** searches your journals, transcripts, indexed compendiums and PDFs. Answers cite sources as `[1]`, and the numbers link to the journal page.
- **Live** adds the last 20 minutes of the live transcript, so "what did the merchant just say his name was?" works mid-session.
- Ask it to create an NPC, place, item or handout, and a **Create journal** button appears under the answer.
- **Sheets** sends the open scene's tokens and the sheets of the tokens you selected or named. The assistant can also read any actor or journal in full by itself.
- Ask it to change a sheet ("give the bull fighter more strength", "give Vinnet fire resistance", "add a Greataxe to the sergeant") and a card shows each change, old value and new, with an **Apply** button and then **Undo**. A change to an unlinked token stays on that token. A change to the actor reaches every token made from it.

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
- The companion only answers on `127.0.0.1`. Foundry connects with a token it receives once, after you click **Allow** on this PC. The companion's own page refuses requests from any other website.

## Troubleshooting

- **"Can't reach the companion":** start **Georgios Scribbler** from the Start menu and look for the feather icon by the clock. The setup wizard turns green once it answers.
- **The browser asks whether the site may connect to apps or devices on this computer:** choose *Allow*. That's Foundry reaching the companion.
- **Connect opens no window:** allow pop-ups for your Foundry address, or click *Open that window again* in the wizard. As a last resort, copy the token from the companion's page (*More options › Show pairing token*) into **Configure Settings › Georgios Scribbler › Companion pairing token**.
- **"Not connected" after it worked before:** someone clicked *Disconnect every Foundry browser* on the companion's page. Click **Connect** in the wizard again.
- **A player shows "Needs HTTPS":** see [the HTTPS section](#players-microphones-need-https).
- **The model download stopped partway:** the companion's page offers it again, or run `& "$env:LOCALAPPDATA\GeorgiosScribbler\app\env\Scripts\scribbler.exe" download-models`.
- **Check the setup from PowerShell:** `& "$env:LOCALAPPDATA\GeorgiosScribbler\app\env\Scripts\scribbler.exe" doctor` reports the GPU, the Claude CLI and the configured backends.
- **Logs:** right-click the feather icon › *Open log*.

## Development

```
georgios-scribbler/
  module/      the Foundry module (Foundry 13)
  companion/   the Python companion (FastAPI, faster-whisper, local search index, tray app, setup page)
  installer/   install.ps1 and the double-click Setup-GeorgiosScribbler.cmd
  tools/       build_release.py
```

Run the companion from a checkout:

```powershell
cd companion
uv sync --extra cuda      # drop --extra cuda without an NVIDIA GPU
uv run scribbler serve    # console; or: uv run scribbler-app for the tray version
```

Link the module into Foundry instead of installing it:

```powershell
cmd /c mklink /J "$env:LOCALAPPDATA\FoundryVTT\Data\modules\georgios-scribbler" "$PWD\module"
```

Tests:

```powershell
cd companion
uv run pytest                                      # companion unit and API tests
uv run python scripts/make_synthetic_session.py    # 3-speaker test session from Windows TTS voices
node ..\module\test\smoke.test.mjs                 # module import graph and helpers
```

`installer\Setup-GeorgiosScribbler.cmd` run from a checkout installs that checkout's companion.

**Releasing:** set the same version in `module/module.json`, `companion/pyproject.toml` and `companion/src/scribbler/__init__.py`, then push a tag such as `v0.2.1`. The Release workflow builds the module zip, the companion zip and the installer, and publishes them with a manifest whose download link points at that version. `python tools/build_release.py 0.2.1` builds the same files into `dist/` locally.

## Credits

The lion on the "Georgios' Modules" toolbar group is by Lorc, from [game-icons.net](https://game-icons.net), under [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
