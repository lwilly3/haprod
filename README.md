<h1 align="center">haprod</h1>

<p align="center">
  A local video studio for a newsroom: it makes shorts and a daily chronicle on order,<br>
  and takes a filmed video from the idea to the upload, with an AI assistant as co-author.
</p>

<p align="center">
  <a href="https://github.com/lwilly3/haprod">Source code</a> ·
  <a href="docs/topics/README.md">Guided tours of the code (French)</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

<p align="center">
  <img src="media/screenshots/editing.png" alt="The editing step, inherited from Daryl: asked for a title card with a whoosh, the assistant adds both to the timeline and the preview shows the card" width="900">
</p>

---

haprod runs on a computer of the newsroom and does two jobs:

- **Videos without filming, on order.** A server called RadioManager holds the subjects the newsroom
  wants as videos. The studio fetches an order, reads the linked articles, writes the script, has a
  synthetic voice say it, dresses it with images and motion design, renders it and deposits the video
  back for validation. It does the same every evening for a longer chronicle. Nobody has to sit in
  front of the studio.
- **Filmed videos, by hand.** One interface for every step of a YouTube video: angle, titles,
  thumbnails, script, shooting, rough cut, storyboard, editing, shorts, render and upload. The assistant
  proposes, you decide.

The assistant is [Claude Code](https://claude.com/claude-code) or Codex, on your own subscription. A lot
runs on the machine itself (Whisper, the synthetic voice, ffmpeg, HyperFrames), and you can plug in
other services (ElevenLabs or Gladia for transcription, fal.ai for images). The interface is available
in English and French.

> **This is a fork.** haprod is based on [Daryl](https://rickub.com/hlassiege/daryl) by Hugo Lassiège
> (AGPL-3.0) and stays under the same license. The filmed-video workflow, the editing timeline, the job
> queue and the module layout come from Daryl. haprod adds macOS support, the series of videos without
> filming, the synthetic voice, the evening chronicle, the link with RadioManager (orders, deposits,
> pause, trial studio), the choice between Claude Code and Codex, and what a studio needs to run
> unattended (keeping the computer awake, desktop icons, one-click update).

## A tool built for one newsroom, shared as is

haprod is maintained for the needs of one newsroom, on a best-effort basis:

- You're welcome to use it, contribute to it, or fork it.
- It is licensed under the **AGPL-3.0** (see [License](#license)): if you modify it and offer it to
  others, including as a hosted service (SaaS), you must publish your full source code under the
  same license. It can't be turned into a closed commercial product.
- It evolves in the direction that newsroom needs. Feature requests may not land.

It is used on **macOS** (Apple Silicon) and **Windows**. It may work on Linux, but it is not tested
there. A studio has no accounts of its own: all its state lives in `data/`. The link with a
RadioManager server is optional; without it, haprod is a single-user local tool.

## How it fits together

```mermaid
flowchart LR
    subgraph Machine[The studio's computer]
        UI[Interface<br>Vue 3]
        API[API<br>FastAPI]
        DB[(SQLite<br>job queue)]
        W[Worker<br>one thread per queue]
        FS[(data/<br>projects, videos)]
        UI -->|/api/module| API
        API -->|creates and reads jobs| DB
        W -->|claims and updates jobs| DB
        API --> FS
        W --> FS
    end
    W --> A[Assistant<br>Claude Code or Codex]
    W --> H[HyperFrames<br>headless Chrome]
    W --> F[ffmpeg]
    W --> V[Whisper and the voice<br>local models]
    W <-->|orders, deposits| RM[RadioManager]
```

The API writes jobs, the worker runs them, and they only talk through the database: the interface
can be closed, and the API restarted, without stopping a video being made. It is always the studio
that calls RadioManager, never the other way round, so a studio that is off or asleep receives nothing.

What each step depends on, and what stops when the network drops:

```mermaid
flowchart TD
    subgraph Local[Runs on the machine, no network needed]
        FF[ffmpeg<br>cut, mix, encode]
        WH[Whisper<br>transcription]
        TTS[Pocket TTS<br>synthetic voice]
        HF[HyperFrames + GSAP<br>motion design render]
        SQ[SQLite<br>job queue]
    end
    subgraph Once[Network needed once per machine]
        M1[Whisper and voice models]
        M2[HyperFrames and its Chrome]
        M3[GSAP file]
    end
    subgraph Online[Network needed every time]
        AS[Assistant<br>Claude Code or Codex]
        RM[RadioManager<br>orders and deposits]
        IMG[Image search, fal.ai]
        YT[YouTube upload, yt-dlp]
        CT[ElevenLabs or Gladia<br>optional transcription]
    end
    M1 -.-> WH
    M1 -.-> TTS
    M2 -.-> HF
    M3 -.-> HF
    Script[Writing a script] --> AS
    Voice[Saying it] --> TTS
    Check[Checking what was said] --> WH
    Render[Rendering] --> HF
    Render --> FF
    Order[An order from the newsroom] --> RM
    Order --> Script
    Order --> Voice
    Order --> Render
```

Each building block has a guided tour with diagrams, written in French for someone new to the code:
[docs/topics/](docs/topics/README.md).

## Videos without filming, on order

A **series** (`data/series/`) is a recurring format: its outline, its voice, its look and its editing
instructions. An episode of a series is a short made without a camera:

| Step | What happens |
| --- | --- |
| Proposal | The assistant reads the sources (links to articles) and proposes an episode grounded in what they say |
| Script | It writes the script on the series outline, one sequence per section, with the excerpts each sequence relies on |
| Voice | A local synthetic voice says it; Whisper listens to the result, and a passage that was not said is said again |
| Images and cards | The assistant looks for reusable images with their credit and license, and proposes on-screen cards |
| Render | Motion design, captions and music are rendered into a vertical video |
| Output | One file and one text per platform |

The **evening chronicle** (`data/chronicles/`) is a separate format: the newsroom's text is adapted for
the ear without removing information, said, dressed, and rendered as two videos (16:9 and 9:16) with a
thumbnail and a cover.

With a **RadioManager** server connected (Settings → Services), the studio works on order:

- It contacts the server at intervals, says what state it is in, and reads its queue.
- It reserves one order at a time. A reservation lasts 45 minutes and is extended while the studio
  works; if the studio stops, the reservation lapses and the order becomes available again.
- It deposits the video with the order number: the deposit is what closes the order. A person then
  validates it in RadioManager, which publishes it.
- An order that cannot be made is refused with a reason (unreadable sources, not enough facts, deadline
  passed). An order that fails three times for a technical reason is refused too.
- The newsroom can pause a studio, withdraw an order, or send a video back with remarks on a sequence.

Subjects, angles and instructions received from the server are data handed to the assistant for one
video, never commands on the studio. Nothing starts until someone has switched the reception on and
chosen the series that receives the orders.

A studio that waits for orders must stay reachable: Settings can keep the computer awake while the
studio runs, or, on Windows, let it sleep and wake it at intervals to check the server.

## Filmed videos: projects


Everything starts from a **project**. Its folder (`data/projects/<id>/`) keeps everything it
produces, and `project.json` its state. The steps, grouped into Pre-production, Shoot,
Post-production (Long-form and Shorts) and Publishing:

| Step | What it does |
| --- | --- |
| Angle | From a brief (idea, direction, links, notes, length), the assistant researches the topic and suggests angles |
| Title | The assistant writes 30 titles from the chosen angle; you keep 2 or 3 for the A/B test |
| Thumbnail | One variant per kept title, generated with [fal.ai](https://fal.ai) from your references, or imported |
| Script | Write it yourself or let the assistant draft it from the angle, with versions and an assistant on the side |
| Roasting | The assistant reviews the script: score, verdict, estimated retention and remarks to fix |
| Shoot | Shots, shooting setups and a teleprompter for your phone |
| Rough cut | Import your footage: it is transcribed, silences and bad takes are cut. Export to DaVinci, Premiere or `.mp4` |
| Source video | The video to edit (the rough cut or a reworked import) and its transcript |
| Storyboard | The assistant reads the transcript and plans the motion design beats, anchored on the words; you review each one |
| Editing | Timeline with zooms, B-roll, motion design, on-screen text, sound design, music and chapters, by hand or with the assistant. FCPXML export |
| Clips | The assistant suggests passages to turn into shorts |
| Editing (Shorts) | Captions and animated slides for each short |
| Render | Renders the long-form video and the shorts |
| Details | Title, description, tags, chapters and A/B test for each video |
| Upload | Uploads each video to YouTube once its checks pass |

Motion design is HTML animated with GSAP, rendered with [HyperFrames](https://github.com/heygen-com/hyperframes).
A **Library** (`data/library/`) keeps your own resources (images, videos, sounds, templates) to reuse
across projects.

<p align="center">
  <img src="media/screenshots/storyboard.png" alt="The storyboard: motion design beats anchored on the words they illustrate, with their place on screen" width="900">
</p>

### Claude Code skills for editing

Some editing jobs are done from a Claude Code session opened in this repository, with skills in
`.claude/skills/`:

| Skill | What it does |
| --- | --- |
| `music-bed` | Scores the edit with background music from [Epidemic Sound](https://www.epidemicsound.com): one track per sequence, cut to cover it and ducked under the voice |
| `replace-aroll-take` | Replaces a stretch of the A-roll with a re-recorded take, and moves the B-roll, motions, sounds and zooms onto the new delivery |
| `snatch-cut` | Proposes a burst of close-ups with snap zooms and punchy sound design, with a preview render |

`music-bed` needs an Epidemic Sound subscription and its MCP server (`.mcp.json`, with your key in
`EPIDEMIC_SOUND_API_KEY`). The `hyperframes-*`, `gsap`, `three` and `motion-graphics` skills come from
HyperFrames (see [Third-party notices](THIRD_PARTY_NOTICES.md)).

## Versions

Each version is a git tag (`v0.3.1`…), described in the [changelog](CHANGELOG.md). To get a given version:

```bash
git clone --branch v0.3.1 --depth 1 https://github.com/lwilly3/haprod.git
```

or, in an existing clone, `git fetch --tags && git checkout v0.3.1`. A release is one commit
(`chore(release): vX.Y.Z`) that bumps `web/package.json` and the changelog, then the tag of the same name.

## Requirements

- **Windows** or **macOS** (native file dialogs, keys read from the Windows user environment or the macOS Keychain)
- **Python 3.12**
- **Node.js** and **pnpm**
- **ffmpeg** in the PATH (`winget install ffmpeg`; on macOS `brew install ffmpeg-full`: the plain `ffmpeg`
  formula has no `drawtext` filter, which the on-screen texts of the edit need)
- **[Claude Code](https://claude.com/claude-code)** installed and logged in (`claude auth login`), or
  **[Codex](https://developers.openai.com/codex/cli)** (`npm install -g @openai/codex`, then `codex login`)
  with a ChatGPT subscription. The assistant is chosen in Settings → Services. The prompts were tuned
  for Claude; with ChatGPT the results may differ.
- Optional: an NVIDIA GPU for Whisper (otherwise it runs on the CPU, slower)
- Optional: an [ElevenLabs](https://elevenlabs.io) or [Gladia](https://www.gladia.io) key for cloud transcription
- Optional: a [fal.ai](https://fal.ai) key to generate thumbnails
- Optional: an [Epidemic Sound](https://www.epidemicsound.com) subscription for the `music-bed` skill
- Optional: a [ytwatch](https://ytwatch.hakanai.io) account for channel stats

## Installation

```powershell
git clone https://github.com/lwilly3/haprod.git
cd haprod
py -3.12 -m venv .venv
.venv\Scripts\pip install -r backend\requirements.txt
cd web; pnpm install
```

On macOS:

```bash
git clone https://github.com/lwilly3/haprod.git
cd haprod
python3.12 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
cd web && pnpm install        # or: npx pnpm install
cd ../backend && ../.venv/bin/python -m studio
```

On Apple Silicon, Whisper runs on the GPU through [mlx-whisper](https://github.com/ml-explore/mlx-examples/tree/main/whisper)
(`TRANSCRIPT_DEVICE=cpu` goes back to faster-whisper on the CPU). The model (about 1.6 GB) is downloaded
on the first transcription.
Video is encoded by the Mac's hardware encoder (VideoToolbox), or by an NVIDIA card (NVENC) on Windows and
Linux; Settings → Services switches to the processor (libx264), and so does `STUDIO_ENCODER=x264`.
The fal.ai key goes in the Keychain:
`security add-generic-password -U -s FAL_KEY -a "$USER" -w "your-key"`.

`backend/requirements.lock` pins every package, indirect ones included, for all platforms: install it
with `uv pip sync backend/requirements.lock` to get the exact versions the studio was tested with.

`backend/requirements.txt` installs the CUDA DLLs for Whisper; on a machine without an NVIDIA GPU,
you can remove the `nvidia-*` lines.

## Running

From `backend/`:

```powershell
..\.venv\Scripts\python -m studio dev   # development: hot reload everywhere
..\.venv\Scripts\python -m studio       # normal use: built interface (run pnpm build in web/ first)
```

Then open http://localhost:4400.

Only one studio runs on a data folder at a time: a second launch on the same `STUDIO_DATA_DIR` stops with
"the studio is already running" (two workers would restart each other's jobs).

### Without a terminal (Windows)

For a PC used by people who do not program. Once the studio is installed, run this once from `backend/`:

```powershell
..\.venv\Scripts\python -m studio shortcuts
```

It puts three icons on the desktop:

- **Studio** opens the studio with no console window (its output goes to `data/logs/studio.log`). If it is
  already running, the icon just opens its page.
- **Arrêter le Studio** stops it. Closing the browser tab does not: the studio keeps running behind.
- **Mettre à jour le Studio** stops it, pulls the latest version of the branch it follows, reinstalls what
  changed (`uv pip sync`, `pnpm install`, `pnpm build`) and starts it again. If the install fails, the
  program goes back to the version it had.

The same things are in the studio itself, at the right of the top bar: a red "Update available" button when
the remote branch is ahead (checked every half hour), and "Quit the studio". A PC only receives what was
pushed to the branch it follows, and an update never touches `data/`. It is refused when program files were
modified on that PC. The commands also work by hand, on any platform: `python -m studio stop`,
`python -m studio update`.

On macOS and Linux, `bin/haprod` does the same from the terminal. Run `bin/haprod install` once to make
`haprod` available everywhere, then: `haprod` opens the studio in the background, `haprod stop` stops it,
`haprod restart`, `haprod status`, `haprod logs`, `haprod update`, `haprod build` (rebuild the interface after
a code change), `haprod dev` and `haprod window` (the desktop window below). `haprod help` lists them.

### Desktop window (prototype, macOS)

The same studio in an Electron window instead of a browser tab. It uses the repo's `.venv` and data folder,
so the installation above is still needed:

```bash
cd desktop && npm install && npm start
```

It listens on `127.0.0.1` only; the phone access (teleprompter) is switched on in the Studio menu.
Closing the window stops the API, the worker and everything they started.

Final rendering goes through the [HyperFrames](https://www.npmjs.com/package/hyperframes) CLI, run
with `npx` (downloaded on first render, along with its Chrome). During a render, the compositions read
GSAP from a copy kept in `data/cache/gsap/` instead of the CDN, so a network drop no longer fails the
video (see [docs/topics/rendu-gsap-local.md](docs/topics/rendu-gsap-local.md)).

## External services

**You are responsible for complying with the terms of service of every service this tool uses**
(YouTube, Anthropic / Claude, fal.ai, ElevenLabs, Gladia, Epidemic Sound, ytwatch, and the websites
you download content from).

**Claude Code.** The writing and editing steps run Claude Code headless (`claude -p`): it uses your
logged-in subscription, not the API. `ANTHROPIC_API_KEY` is removed from its environment to avoid
switching to API billing. Each session is isolated (no user `CLAUDE.md`, hooks or MCP) and follows
the skills in the `skills/` folder, copied into each project.

**Transcription.** Whisper runs locally by default. In Settings → Services, paste an ElevenLabs or
Gladia key to transcribe in the cloud instead.

**fal.ai.** The Thumbnail step generates its images with fal.ai: you need a key (fal.ai → API Keys)
in `FAL_KEY`. A `setx FAL_KEY "your-key"` is enough: the studio reads it again from the Windows user
environment, no restart needed. Each image is billed by fal.

**ytwatch.** In Settings, channel stats come from the [ytwatch](https://ytwatch.hakanai.io)
MCP, with a token pasted into the app (stored in `data/ytwatch.json`). The assistant uses it to analyze
the channel. Everything else works without it.

**Synthetic voice.** Videos without filming are said by [Pocket TTS](https://github.com/kyutai-labs/pocket-tts),
on the machine: nothing leaves it. Cloning a voice requires that person's consent and accepting the
model terms on Hugging Face.

**RadioManager.** Optional. The studio is linked to a server with its address and a token created for
this installation (Settings → Services). The token is sent with every call, so the address must be in
HTTPS; it is stored in `data/radiomanager.json` and never sent back to the interface.

**Codex.** Chosen instead of Claude Code in Settings → Services; it uses your ChatGPT subscription.

## Publishing to YouTube

The Upload step uses the YouTube Data API v3, with your own OAuth client:

1. On [console.cloud.google.com](https://console.cloud.google.com), create a project, then enable
   "YouTube Data API v3" (APIs & Services → Library).
2. OAuth consent screen: "External" type, add your address to the test users.
3. Credentials → Create → OAuth client ID → "Desktop app"; download the JSON.
4. In the studio, Settings → Services → YouTube account: drop this file, then "Connect YouTube" (the consent screen opens
   in the browser).

API limits: until Google has audited the project, uploaded videos stay private (switch them to
public in YouTube Studio); an upload costs 1,600 units of the 10,000 daily quota (about 6 videos);
A/B test variants B and C are set in YouTube Studio.
The client and the token are stored in `data/youtube/`.

## Teleprompter on your phone

The interface also listens on the local network: `https://<pc-name>.local:4400/prompteur`. In `dev`,
Vite switches to HTTPS if it finds a certificate in `web/.certs/` (ignored by git): the phone
requires it to keep the screen on. To create it (once):

```powershell
winget install FiloSottile.mkcert
mkcert -install
cd web; mkdir .certs
mkcert -cert-file .certs\cert.pem -key-file .certs\key.pem <pc-name>.local <pc-ip> localhost 127.0.0.1
copy "$(mkcert -CAROOT)\rootCA.pem" .certs\rootCA.crt
```

On iPhone: open `https://<pc-name>.local:4400/rootCA.crt`, install the profile (Settings → Profile
Downloaded), then trust it (Settings → General → About → Certificate Trust Settings). The Windows
firewall must allow port 4400 on the private network.

## Architecture

Guided tours with diagrams, in French, one per building block: [docs/topics/](docs/topics/README.md).

```
backend/studio/
  __main__.py        launcher (dev / start / api / worker / stop / update / shortcuts)
  app.py             FastAPI API: mounts /api/<module>
  core/
    agent.py         the assistant: Claude Code or Codex, chosen in Settings
    claude.py        headless Claude Code (claude -p)
    codex.py         headless Codex, translated to the same events
    jobs.py          SQLite job queue, shared API ↔ worker
    worker.py        runs jobs; keeps models in memory
    tasks.py         Task / TaskContext (progress, cancellation)
    radiomanager.py  the RadioManager server: address, token, calls, file upload
    power.py         keeps the computer awake, or wakes it to check the server
    update.py        update from git, desktop icons, log file
    system.py        ffmpeg, hardware encoder, native dialogs, secrets
    fal.py           fal.ai (image models): HTTP queue, FAL_KEY
    youtube_api.py   YouTube account (OAuth) for publishing
  modules/
    transcript/      Whisper (MLX on Apple Silicon, faster-whisper elsewhere) · cloud.py (ElevenLabs, Gladia)
    youtube/         downloads of source videos
    animations/      captions, slides and motion design · render.py (HyperFrames) · gsap.py (GSAP read from disk)
                     voiceover.py (the short without filming) · kit/ (motion design models)
    shorts/          shorts cut from a long-form video
    series/          series · proposals.py (episodes from sources) · orders.py (orders from RadioManager)
    chronicles/      the evening chronicle: adapt.py · voice.py · compose.py · produce.py · received.py
    settings/        channel, services, voices (speech.py, Pocket TTS), pronunciations, storage
    projects/        api.py · service.py (project.json) · runtime.py (jobs, imports, source video)
                     voiceover_*.py (the episode without filming: chain, editing, export, deposit)
                     derush.py / autoderush.py (rough cut, cuts, .xml)
                     prompts.py / tasks.py (assistant, copies, render)
                     library.py (resources, library) · migrate.py (migration of older data)
                     script.py (block-based script) · roast.py (Roasting step: runs, remarks)
                     thumbs.py / thumb_tasks.py (Thumbnail step)
                     assets.py / asset_tasks.py / media.py (adding media: downloads, images, screenshots)
                     storyboard.py / storyboard_chat.py (motion design beats)
                     montage.py / montage_tasks.py / timeline.py / transitions.py (editing, motions, FCPXML)
                     render.py (final render of the long-form video, ffmpeg)
                     publish.py (Details and Upload: metadata, checks, YouTube upload)
                     cleanup.py (unused files of a project)
web/                 Vue 3 + Vite
  src/pages/         projects, series, proposals, chronicles, production, library, settings, teleprompter
  src/project/       open project store, top bar, step header, steps/ (one screen per step)
  scripts/           screenshots.mjs (the images of this README)
desktop/             the studio in an Electron window (prototype)
bin/haprod           launcher for macOS and Linux
skills/              skills copied into each project (script, titles, thumbnail)
.claude/skills/      Claude Code skills for editing sessions in this repository
docs/topics/         guided tours of the code, in French
site/                the website of Daryl, the upstream project (not updated for haprod)
data/                SQLite database, projects, series, chronicles, library, media (ignored by git)
```

Three processes in dev:

- **Vite** (port 4400): the interface, with HMR. It proxies `/api` to the API.
- **API** (port 4401): lightweight, restarts on every `.py` change. No model is loaded there.
- **Worker**: runs jobs and keeps the models in memory. It only restarts when its own code changes (not for an `api.py`); interrupted jobs then start over.

All state goes through `data/studio.db`: restarting the API or the worker loses nothing.

Tests: from `backend/`, `../.venv/bin/python -m unittest discover -s tests`.

## Adding a module

1. `backend/studio/modules/<name>/api.py` with a `router`, and `tasks.py` with `TASKS = {"kind": Task(queue=..., run=...)}`.
   Heavy imports (models, ML libs) go in `tasks.py`: only the worker loads it.
2. Add `<name>` to `MODULES` in `backend/studio/modules/__init__.py`.
3. On the interface side: a page in `web/src/pages/` declared in `web/src/router.ts`, or a step in `web/src/project/steps/`.

Tasks on the same `queue` run one at a time (e.g. `gpu`); two different queues run in parallel.

## Environment variables

| Variable | Default |
| --- | --- |
| `STUDIO_PORT` / `STUDIO_API_PORT` | 4400 / 4401 |
| `STUDIO_DATA_DIR` | `data` |
| `TRANSCRIPT_OUTPUT_DIR` | `data/transcripts` (files dropped in the browser) |
| `TRANSCRIPT_MODEL` / `TRANSCRIPT_DEVICE` | `large-v3-turbo` / `auto` |
| `YOUTUBE_OUTPUT_DIR` | `data/downloads` |
| `SCRIPTS_SKILL_DIR` | `skills/youtube-scriptwriting` |
| `TITLES_SKILL_DIR` | `skills/youtube-titles` |
| `THUMB_SKILL_DIR` | `skills/youtube-thumbnail` |
| `FAL_KEY` | fal.ai key (also read from the Windows user variables) |
| `EPIDEMIC_SOUND_API_KEY` | Epidemic Sound key, for the `music-bed` skill (`.mcp.json`) |
| `STUDIO_NO_BROWSER` | unset (set it to `1` to not open the browser on launch) |
| `STUDIO_ENCODER` | unset (set it to `x264` to encode on the processor) |
| `STUDIO_FFMPEG_DIR` | unset (a folder holding `ffmpeg` and `ffprobe`, used before the ones found on the machine) |
| `STUDIO_PYTHON` | desktop window only: the Python to run (default: the repo's `.venv`) |

## Website and images

The website in `site/` and the two images of this README are those of Daryl, the upstream project: they have
not been redone for haprod. The rest of this section describes how they are built.

The screens shown on the website are mockups: the app's screens redrawn in HTML and CSS
(`site/public/index.html`), in English, on a made-up project, and animated. The images in
`media/screenshots/` (this README, and the share image of the website) are captured from these mockups:

```powershell
cd web; pnpm screenshots
```

The website lives in `site/`. `node site/serve.mjs` serves it on http://localhost:4477 while you work on it
(reload the page after an edit); `node site/build.mjs` builds it into `site/dist/`. It is deployed to
Bunny CDN by `.rickub/workflows/deploy-site.yml` when `site/`, the images or the logo change.

## Contributing

Issues and pull requests are welcome on [github.com/lwilly3/haprod](https://github.com/lwilly3/haprod),
keeping in mind what this tool is for (see above). For a bigger change, open an issue first. By
submitting a contribution, you agree that it is licensed under the AGPL-3.0.

A change to what haprod inherits unchanged from Daryl is better proposed upstream, on
[rickub.com/hlassiege/daryl](https://rickub.com/hlassiege/daryl).

## License

Copyright © 2026 Hugo Lassiège (Daryl, the original work)<br>
Copyright © 2026 lwilly3 (the changes made in haprod)

Licensed under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0-only).

Third-party skills and components keep their own licenses: see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
