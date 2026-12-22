# reel-vault

Turn your Instagram saves into a searchable Obsidian second brain.

reel-vault pulls the posts and reels you have saved, transcribes them, has Claude write a short note for each one (summary, key takeaways, tags, search keywords, a category), looks up any tools or GitHub repos the reel mentions, and writes everything as plain Markdown into your Obsidian vault. Type `job`, `climbing` or `claude skill` into Obsidian search and the relevant reels come up with the tips already pulled out.

> **Account risk.** This reads your own Instagram account through a browser you log in to, which Instagram's terms don't allow. It never posts, likes or changes your saves, and it paces its requests, but use it at your own risk.

## How it works

```
Instagram saved list
   │  fetch     a logged-in browser walks your saves, newest first → state.db
   ▼
pull       download thumbnail + video, ffmpeg → mono 16 kHz audio + 3–6 still frames
           transcribe the audio on this machine (Whisper large-v3-turbo)
   ▼
analyze    claude -p (Sonnet) reads caption, hashtags, transcript, cover and frames
           → title, summary, key points, tags, keywords, category (+ up to 2 related)
   ▼
enrich     if a tool/repo is mentioned: a second claude -p call that may only run
           agent-reach (GitHub + web search) finds the link and install command
   ▼
write      Markdown note + thumbnail into the vault, category index pages rebuilt
```

- **Categories emerge from your saves.** Claude sees the current category list for every post, reuses one when it fits and creates a new one only when nothing does. `categories merge` tidies them up later.
- **Everything is resumable.** Each post moves `pending → transcribed → analyzed → written`, and every step is saved in a local SQLite file (`state.db`) before the next one starts. Stop it at any point and it carries on where it left off; nothing is downloaded or analyzed twice.
- **Downloads are temporary.** Video is never kept; audio and frames are deleted once the note is written. What's kept in `state.db` (caption, transcript, analysis) is enough to rebuild every note for free with `rerender`.
- **Your notes stay yours.** Anything you write under `## My notes` survives re-analysis and re-rendering.
- **Fast where it can be.** Downloading is deliberately paced (a few seconds between Instagram requests). Analysis runs several Claude calls at once (`analyze --workers 4`) and can follow a running pull.

### Tech stack

| Part | Tool |
|---|---|
| Language | Python 3.11+, managed with [uv](https://docs.astral.sh/uv/) |
| Instagram | [Playwright](https://playwright.dev/python/) driving Microsoft Edge (or Chromium) on its own saved profile; API calls run inside the page, as the website makes them |
| Media | `requests`, `ffmpeg` / `ffprobe` |
| Transcription | Whisper `large-v3-turbo` on your own machine: [mlx-whisper](https://github.com/ml-explore/mlx-examples/tree/main/whisper) on the GPU of an Apple Silicon Mac, [faster-whisper](https://github.com/SYSTRAN/faster-whisper) on the CPU anywhere else (picked automatically) |
| Analysis | [Claude Code](https://docs.anthropic.com/en/docs/claude-code) headless (`claude -p`) on your own Claude subscription, structured JSON output |
| Repo lookup | [agent-reach](https://github.com/Panniantong/Agent-Reach) |
| State | SQLite + a JSON category list |
| Output | Markdown with YAML front matter, read by Obsidian |

### Code layout

```
src/reel_vault/
├── cli.py              all commands
├── config.py           profile TOML → secrets/.env → environment overrides
├── profiles/           local.toml (default), homelab.toml
├── state.py            SQLite: one row per saved post
├── pipeline.py         runs posts through the steps (sequential and parallel)
├── fetch/              browser session (login, API calls) + saved-list walk
├── media.py            downloads, audio, frames
├── transcribe/         mlx.py (Apple Silicon GPU) and local.py (faster-whisper, CPU), same interface
├── analyze/            claude -p wrapper, analysis + repo-lookup prompts
├── categories.py       the emergent category list
└── vault/writer.py     notes, index pages, file names
```

## Security and privacy

- **Keys and cookies stay on your machine.** The Claude token and the Instagram login (a browser profile in `.dev/secrets/ig-browser/`) live only in `.dev/secrets/` (git-ignored). They are never committed, never sent anywhere except to the service they belong to, and never printed: `doctor` only reports whether each one is set. On Linux/macOS the browser profile folder is created with `chmod 700`.
- **No server, no telemetry.** reel-vault runs entirely on your computer and writes plain files into a folder you choose. There is no reel-vault backend.
- **Transcription is fully local.** The audio is transcribed on your own machine by Whisper and never leaves it.
- **What does leave your machine, and to whom:**
  - Instagram: requests for your own saved posts, using your session.
  - Anthropic: caption, transcript and frames for analysis, through your own Claude Code login (the same as using Claude yourself).
  - GitHub / web search: tool or repo names, only for posts that mention one.
- **Claude runs locked down.** Each call gets a short custom system prompt and only the tool it needs (`Read` for the images, or `agent-reach` commands for repo lookup). Your Claude Code settings, hooks, plugins and MCP servers are not loaded, and no session history is kept.

## Setup

Requirements: Python 3.11+, [uv](https://docs.astral.sh/uv/), `ffmpeg` on PATH, Microsoft Edge (or run `uv run playwright install chromium` once), [Claude Code](https://docs.anthropic.com/en/docs/claude-code) logged in to your subscription, and optionally [agent-reach](https://github.com/Panniantong/Agent-Reach) for repo lookups.

```bash
git clone <this repo> && cd reel-vault
uv sync                      # installs mlx-whisper on an Apple Silicon Mac, faster-whisper elsewhere
```

Create `.dev/secrets/.env` (it's git-ignored):

```ini
CLAUDE_CODE_OAUTH_TOKEN=...            # from `claude setup-token`
REEL_VAULT_VAULT_DIR=C:/path/to/YourVault/Saved Reels
```

Transcription picks its engine at startup: mlx-whisper on the GPU of an Apple Silicon Mac (about 0.6 s per reel), faster-whisper on the CPU anywhere else. The model is set in the profile (`src/reel_vault/profiles/local.toml`, or a copy passed with `-p my.toml`) and downloads once (about 1.6 GB), then runs offline:

```toml
[transcribe]
model = "large-v3-turbo"   # or tiny | base | small | medium | large-v3
```

Log in to Instagram. A browser window opens; you type the password and 2FA there yourself, and the login is kept in its own browser profile for later runs (which run without a window):

```bash
uv run reel-vault login
uv run reel-vault login --add      # optional: more accounts, saved as ig-browser-<username>
uv run reel-vault doctor           # checks tools, secrets, Claude login and every Instagram login
```

With several accounts, `fetch`, `pull` and `run` go through each in turn into the same vault folder, and each post's media is fetched through the account that saved it.

Why a browser: since November 2026 Instagram answers scripted clients that carry a valid session with its logged-out page, even when the same cookies work in a browser ([instaloader#2804](https://github.com/instaloader/instaloader/issues/2804)). On a machine without a screen (the homelab) the login window can't open, and a profile copied from a Mac won't work there (macOS encrypts its cookies with the keychain), so the homelab needs a display for `login`, for example over VNC.

## Running it

```bash
uv run reel-vault pull                           # fetch saves, download, transcribe, frames
uv run reel-vault analyze --workers 4 --follow   # Claude notes, in parallel, following the pull
uv run reel-vault status                         # counts per stage
```

Run `pull` and `analyze --follow` in two terminals to process a large backlog. For a few new saves, `uv run reel-vault run` does everything one post at a time.

What gets a full note is set in the profile:

```toml
[vault]
keep = ["AI Tools", "Dev Tools & Software", "Games"]   # full notes; empty = every category
subfolders = ["AI Tools"]                                # split into Claude-picked subfolders
```

Every other reel is still analyzed but gets no note file: it is a line on its category's index page (`_index/Reels - <category>.md`) with title, author, date, Instagram link, summary and keywords, so Obsidian search still finds it.

| Command | What it does |
|---|---|
| `pull [--no-fetch] [--limit N]` | fetch the saved list, then download + transcribe (no Claude) |
| `analyze [--workers N] [--follow] [--limit N]` | Claude analysis + repo lookup + notes (no Instagram) |
| `run [--no-fetch] [--limit N]` | everything, one post at a time |
| `reanalyze [SHORTCODE ...]` | re-run Claude from the saved transcript and rewrite the notes |
| `rerender` | rewrite every note from `state.db` (no API calls), e.g. after a template change |
| `categories merge plan.json` | merge/rename categories, move notes, rebuild index pages |
| `skip --after N` / `skip --undo` | leave saves below position N out (e.g. an old block of memes) |
| `retry` | send failed posts back to the queue |
| `prune` | after changing the keep list: replace full notes outside it with index lines (notes with something under My notes are left alone) |
| `sort-subfolders` | sort existing notes of the `subfolders` categories into Claude-picked subfolders (one Claude call) |
| `seed-from-vault` | on a new machine without the old `state.db`: record the notes already in the vault as done, so `fetch` stops at the last run instead of redoing everything. Those notes are never re-rendered or re-analyzed, and `categories merge` refuses while they exist |
| `fetch --dry-run --limit 20` | list your newest saves without recording anything |
| `doctor` | check the setup |

### What a note looks like

```markdown
---
category: "AI Tools"
related_categories: ["Career & Skills"]
tags: ["saved-reel", "claude-code", "job-hunting"]
keywords: ["job hunting tool", "resume scoring", "cv tailoring"]
author: "@creator"
url: "https://www.instagram.com/reel/…/"
posted: "2026-10-18"
---
![[<shortcode>.jpg|300]]
# CareerOps: Claude tool that scores jobs against your CV
## Summary · ## Key points · ## Resources (link + install command)
## Caption · ## Transcript · ## My notes
```

Files are named `<title> DD-MM-YYYY.md` and grouped in one folder per category (`AI Tools/<subfolder>/` for subfolder categories), with generated index pages in `_index/`. Every note folder (and AI Tools subfolder) also gets `_<folder> summary.md` at the top: each reel in it on one line, linked to its note, with a one-sentence summary and the tool/repo links it mentions. Summaries and index pages are rebuilt after every run.

## Cost and speed

Measured on about 1200 reels with a Claude Max plan:

- **Pull:** ~4.5 posts a minute (the pause between Instagram requests is the bottleneck). Transcription takes about a second per reel on an Apple Silicon Mac.
- **Analysis:** ~16 s per Claude call; 4 workers can do ~900 posts an hour.
- **Usage:** about 0.14% of the 5-hour window and 0.012% of the weekly limit per post. 1200 reels used roughly 12% of a week's allowance (≈ $0.07 per post if it were billed at API prices).

## Development

```bash
uv run pytest                    # every outside service is faked
uv run reel-vault doctor --offline
```

See [PLAN.md](PLAN.md) for the design decisions, measured numbers and what's next (including the idea of turning this into an installable Claude Code skill: `/reel-vault-setup` and `/reel-vault`).
