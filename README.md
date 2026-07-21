# MTG Deck Manager

A local, self-hosted web app for managing your Magic: The Gathering card
inventory and building decks, with a local Ollama model used as an
assistant for deck suggestions and analysis.

- **Card database**: synced from [MTGJSON](https://mtgjson.com/) on startup
  (and re-synced automatically whenever MTGJSON publishes a new version).
- **Inventory**: track what you own (manual entry or CSV import), export to
  CSV any time.
- **Decks**: build/edit decks in-browser, import from Arena / MTGO `.dek` /
  plain text, export back out to any of those formats.
- **AI assistant**: uses your local Ollama model (default `gemma4:12b`) to
  suggest decklists and analyze existing decks. The AI never gets to decide
  what cards exist or are legal on its own — it only picks from a
  pre-validated pool of real, format-legal cards, and its output is
  re-validated (unknown/hallucinated card names are dropped, quantities are
  clamped to format rules) before you see it.

Everything runs locally: FastAPI backend, PostgreSQL database, and your own
Ollama install. No cards data or deck data leaves your machine (MTGJSON
downloads are the only outbound traffic, aside from Ollama running fully
locally).

## Option A: Docker (recommended, works on Linux/macOS/Windows)

This is the easiest way to run the app yourself or share it with others —
it packages the API, the frontend, and PostgreSQL into containers you
manage with one command. **Ollama itself still runs natively on your host**
(not in a container) so it can use your GPU/drivers normally; the container
just talks to it over the network.

### A1. Prerequisites

- **Docker Desktop** ([Windows](https://docs.docker.com/desktop/install/windows-install/)/[macOS](https://docs.docker.com/desktop/install/mac-install/)) or **Docker Engine + Compose plugin** (Linux — `sudo dnf install docker docker-compose-plugin` on Fedora, or [docs.docker.com](https://docs.docker.com/engine/install/) for other distros).
- [Ollama](https://ollama.com/) installed on the same machine, with a model pulled (`ollama pull gemma4:12b` or whatever tag you plan to use).

### A2. Make Ollama reachable from the container

By default Ollama only listens on `127.0.0.1`, which containers can't reach
even via `host.docker.internal`. You need to make it listen on all
interfaces (`0.0.0.0`) instead. Pick your OS:

**Linux (systemd service install)**
```bash
sudo mkdir -p /etc/systemd/system/ollama.service.d
printf '[Service]\nEnvironment="OLLAMA_HOST=0.0.0.0"\n' | sudo tee /etc/systemd/system/ollama.service.d/override.conf
sudo systemctl daemon-reload
sudo systemctl restart ollama
```

**Linux/macOS (running `ollama serve` manually, no systemd)**
```bash
OLLAMA_HOST=0.0.0.0 ollama serve
```

**macOS (Ollama.app)**
```bash
launchctl setenv OLLAMA_HOST "0.0.0.0"
# then quit and reopen the Ollama app from the menu bar
```

**Windows (Ollama app)**
1. Search Windows for "Edit environment variables for your account".
2. Add a new **User** variable: `OLLAMA_HOST` = `0.0.0.0`.
3. Quit Ollama from the system tray and reopen it (or restart the Ollama service) so it picks up the change.

Note: this makes Ollama reachable by anything on your LAN, not just Docker.
If you're on an untrusted network, keep your firewall on and only open the
port to the container as needed.

### A3. Configure and run

```bash
cp .env.example .env
# optional: edit .env and uncomment/adjust OLLAMA_MODEL, APP_PORT, etc.
# under the "Docker Compose overrides" section at the bottom

docker compose up --build
```

Open [http://localhost:8420](http://localhost:8420) (or your custom
`APP_PORT`). The `db` container (Postgres) and `app` container (API +
frontend) both start automatically; the app waits for the database to be
ready before booting, and kicks off the same background MTGJSON sync as
the native install.

Stop with `Ctrl+C`, or run in the background with `docker compose up -d
--build` and stop later with `docker compose down`. Your card database and
deck/inventory data persist across restarts in a Docker volume; to wipe
them and start fresh, use `docker compose down -v`.

To share this with someone else, just hand them the project folder (or a
zip/git repo) — they need Docker + their own local Ollama with a model
pulled, then `docker compose up --build` from a copy of this same folder.
Each person's data stays local to their own machine.

### A4. Troubleshooting

- **`Permission denied` writing to `/app/data/mtgjson_cache/...`** — on Fedora/RHEL/CentOS this is SELinux blocking the container from writing to the bind-mounted `./data` folder (normal Unix permissions allow it, SELinux's separate policy layer still denies it). The `docker-compose.yml` in this project already mounts it as `./data:/app/data:z` to relabel it for container access; if you edited that line, restore the `:z` suffix and run `docker compose up --build` again. You can also just `rm -rf ./data && docker compose up --build` to let it get recreated correctly.
- **AI features fail / "can't connect to Ollama"** — revisit A2 above; Ollama must be listening on `0.0.0.0`, not just `127.0.0.1`.

### A5. Updating after a code change

```bash
docker compose up --build   # rebuilds the app image, keeps your data
```

## Option B: Native install (Fedora/Linux)

## 1. Prerequisites (Fedora)

```bash
sudo dnf install python3.12 python3.12-devel postgresql postgresql-server postgresql-devel

# First-time Postgres initialization (skip if already initialized)
sudo postgresql-setup --initdb
sudo systemctl enable --now postgresql
```

You'll also need [Ollama](https://ollama.com/) already installed, with a
model pulled. This app defaults to `gemma4:12b` — check what you actually
have with:

```bash
ollama list
```

If your tag differs (e.g. `gemma3:12b`, `gemma2:12b`, or anything else),
you'll set `OLLAMA_MODEL` to match in step 3 below.

## 2. Create the database

```bash
sudo -u postgres psql -c "CREATE USER mtg WITH PASSWORD 'mtg';"
sudo -u postgres psql -c "CREATE DATABASE mtg_manager OWNER mtg;"
```

(Use a different user/password/db name if you like — just make sure it
matches `DATABASE_URL` in the next step.)

## 3. Configure the app

From the project root:

```bash
cp .env.example .env
```

Edit `.env` and at minimum confirm/adjust:

- `DATABASE_URL` — matches the Postgres user/db you created above.
- `OLLAMA_MODEL` — matches the exact tag from `ollama list`.

`.env` is always read from the project root regardless of which directory
you launch the app from, so you only need one copy.

## 4. Install Python dependencies

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

(`psycopg2-binary` needs a Python version with prebuilt wheels available —
3.12 and 3.13 both work well. Very new Python releases may not have wheels
yet, in which case fall back to an already-installed 3.11/3.12/3.13.)

## 5. Run it

```bash
ollama serve &          # if not already running as a service
./run.sh                # from the project root
```

`run.sh` automatically activates `.venv` if present and starts the API +
web UI on `http://localhost:8420` (change with `APP_PORT` in `.env`).

Equivalent manual command, if you prefer not to use `run.sh`:

```bash
cd backend
python -m uvicorn app.main:app --host 0.0.0.0 --port 8420
```

Open [http://localhost:8420](http://localhost:8420) in your browser.

### First run

On first startup, the app kicks off a background MTGJSON sync
automatically (`AtomicCards.json`, `SetList.json`, `Keywords.json`,
`CardTypes.json`) — this is roughly 150-200MB and can take a few minutes
depending on your connection. Card search and AI deck-building won't have
useful results until it finishes. Check progress any time under the
**Settings** tab, or force a re-sync there once it's done.

## Using the app

- **Decks tab**: create a new deck, or import a decklist (Arena, MTGO
  `.dek`, or plain text — paste it in and the format is auto-detected, or
  pick one explicitly). Click a deck to open the editor: search-as-you-type
  to add cards, adjust quantities/board (commander/main/side) inline, then
  **Save Changes**. **What am I missing?** compares the deck against your
  inventory. **Export** downloads the deck in your chosen format.
- **Grouped deck layout (Moxfield-style)**: the main deck is split into
  type-based sections (Planeswalker, Creature, Battle, Instant, Sorcery,
  Artifact, Enchantment, Land, then "Other" for anything without recognized
  type data yet). Each card's section is decided by the first matching type,
  so an "Artifact Creature" lands under Creature. Section headers show a card
  count. Commander(s) get their own **Command Zone** panel in the sidebar and
  are never mixed into the main groups; Sideboard/Maybeboard are their own
  sections. A small lazy-loaded card thumbnail appears next to each card
  (hover to enlarge).
- **AI Suggest a Deck**: describe a theme (optional), choose whether to
  restrict suggestions to cards you already own, and the model proposes a
  full decklist built only from real, format-legal cards. Review the diff
  and warnings, then **Apply** to load it into the editor (still requires
  **Save Changes** to persist).
- **Compare Optimized Build**: fetches an AI suggestion and renders it in a
  side-by-side comparison against your current deck, both using the same
  type-grouped layout. Cards to **add** (in the suggestion, not your deck)
  and to **cut** (in your deck, not the suggestion) are marked with +/−
  styling. For any card to add that you don't already own enough copies of,
  a small **find** link opens a Scryfall exact-name search in a new tab. This
  view is for comparing without committing, but **Apply Optimized Build** is
  still available if you want to load it into the editor.
- **AI Analyze Current Deck**: sends your current decklist to the model for
  a written analysis, and renders a mana curve chart.
- **Inventory tab**: add cards manually, or **Import CSV** (columns: Card
  Name, Set, Collector Number, Qty, Foil, Condition — header names are
  matched loosely, extra columns are ignored). **Export CSV** any time.
- **Card Database tab**: search MTGJSON's full card database directly by
  name/text or format legality.
- **Settings tab**: MTGJSON sync status + manual re-sync, and Ollama
  connection/model health check.
- **Card images**: MTGJSON has no image URLs, so images are fetched on
  demand from [Scryfall](https://scryfall.com/) the first time a given card
  is shown, downloaded to `data/card_images/<card-name>.jpg`, and served from
  disk thereafter. Nothing is bulk pre-fetched — only cards you actually view
  are cached. Outbound Scryfall calls send a descriptive User-Agent and are
  rate-limited (≤10/sec, with backoff on errors) per Scryfall's API etiquette.
  If an image can't be fetched (offline, unknown card, Scryfall error) a
  placeholder is shown so the UI never breaks. A footer attributes Scryfall as
  the image source, as their terms request.

## Known limitations

- MTGO `.dek` export always writes `CatID="0"` for every card. MTGO
  resolves cards by name on import regardless, so this doesn't affect
  re-importing the deck, but the IDs won't match MTGO's own internal
  catalog IDs.
- The `legalities` (and similar) columns use SQLAlchemy's generic `JSON`
  type rather than Postgres-specific `JSONB`, so they're portable but don't
  get JSONB's indexing/performance benefits. Fine at MTGJSON's card-count
  scale (~30k unique cards).
- The AI assistant is a suggestion tool, not a legality authority: all of
  its output is checked against a real, freshly-synced card pool before
  being shown to you, but always double check bans/rotations for your own
  playgroup or event before showing up with a new list.

## Project structure

```
mtg-manager/
  .env.example          # copy to .env and edit
  requirements.txt
  run.sh                # convenience launcher (native run)
  Dockerfile            # app image (Option A)
  docker-compose.yml    # app + Postgres containers (Option A)
  docker/entrypoint.sh  # waits for db before starting uvicorn
  backend/app/
    main.py             # FastAPI app + startup sync trigger
    config.py            # settings (.env loading)
    db.py, models.py, schemas.py
    mtgjson_sync.py      # MTGJSON download + upsert
    image_cache.py       # on-demand Scryfall image fetch + local cache
    ollama_client.py     # thin Ollama HTTP client
    deck_ai.py           # candidate-pool building + prompt + validation
    importers/           # plaintext / MTGO .dek / CSV parsers+exporters
    routers/              # cards, inventory, decks, ai, sync endpoints
  frontend/
    index.html, static/css/style.css, static/js/*.js
```

## Data sources

- Card, set, keyword, and type data: [MTGJSON](https://mtgjson.com/) (see
  [mtgjson.com/downloads/all-files](https://mtgjson.com/downloads/all-files/)
  and [mtgjson.com/api/v5](https://mtgjson.com/api/v5/)).
- Card images: [Scryfall](https://scryfall.com/) (`/cards/named` endpoint),
  fetched on demand and cached locally under `data/card_images/`.
