# Self-hosting

Rasmai is two programs, the Discord bot and the website. The bot runs without the website, but linking a maimai account finishes on the site.

You need a Discord application with a bot token. In the Developer Portal, turn on both install contexts: `bot` and `applications.commands` for servers, `applications.commands` for users.

- [With Podman](#with-podman), for a server that stays up
- [Without containers](#without-containers), to try it or work on it
- [Configuration](#configuration)
- [What's stored](#whats-stored)

## With Podman

Two containers from one Dockerfile, `bot` and `web`, run with rootless Podman. A third, [Anubis](https://github.com/TecharoHQ/anubis), stands in front of the site and is the only one published, on `127.0.0.1:8765` of the host. Put your https in front of it (Cloudflare tunnel, Caddy, nginx).

Anubis has a browser solve a short proof of work before a sign-in, an account link page or the feedback form, and remembers it for a week. `anubis.yaml` lists those paths; every other request goes straight to the site. It reads that file only when it starts, so after a change to it run `podman compose restart anubis`. It needs three things from you:

- `ANUBIS_REDIRECT_DOMAINS` in `.env` set to your own host, or nobody gets past the check
- an https address, since a browser drops its cookie over plain http
- `X-Forwarded-For` from whatever is in front. A Cloudflare tunnel and Caddy send it; in nginx add `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`

Opening `127.0.0.1:8765` directly gives an error page, because the request has no public address in it.

On a Mac, Podman runs the containers in a small Linux VM, the machine. You set it up once. Keep the checkout under your home folder, which the machine shares:

```bash
brew install podman docker-compose      # podman compose hands the compose file to docker-compose
podman machine init --disk-size 40 --now
# brings back every container with restart: always when the machine boots
podman machine ssh 'sudo loginctl enable-linger $USER && systemctl --user enable podman-restart.service'
```

To start the machine when you log in, save this as `~/Library/LaunchAgents/lol.rasmai.podman.plist` and run `launchctl load ~/Library/LaunchAgents/lol.rasmai.podman.plist`. Keep `AbandonProcessGroup`: `podman machine start` exits once the VM is up, and without that key launchd kills the VM too. Check the path with `which podman` (`/usr/local/bin/podman` on an Intel Mac).

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>lol.rasmai.podman</string>
  <key>ProgramArguments</key><array><string>/opt/homebrew/bin/podman</string><string>machine</string><string>start</string></array>
  <key>RunAtLoad</key><true/>
  <key>AbandonProcessGroup</key><true/>
</dict>
</plist>
```

Then:

```bash
cp .env.example .env            # DISCORD_TOKEN, MAIMAI_PUBLIC_URL, RASMAI_INTERNAL_SECRET, RASMAI_SESSION_SECRET
podman compose up -d --build
```

Pushes to `main` build `ghcr.io/ne-k/rasmai` and `ghcr.io/ne-k/rasmai-web`, so on the server you run:

```bash
git pull && podman compose pull && podman compose up -d && podman image prune -f
```

The prune drops the images the update replaced, so they don't fill the machine's disk.

`./data` (accounts, scores, history) and `./otoge_cache` (chart database and jackets) persist across rebuilds. `./songs` holds the song previews Wrapped plays and has to exist before the first start; left empty, Wrapped plays in silence.

### A beta bot, to test on

`docker-compose.beta.yml` runs a second copy of the bot, built from your checkout, on its own Discord application and its own data under `./beta`, with no website. Make a second application in the Discord developer portal for it, and never give it production's token.

```bash
cp .env.beta.example .env.beta          # DISCORD_TOKEN of the beta application, MAIMAI_GUILD_ID of your test server
podman compose -f docker-compose.beta.yml up -d --build
podman compose -f docker-compose.beta.yml logs -f
podman compose -f docker-compose.beta.yml down       # stop it; every command needs the -f, or Compose reads production's file
```

With no website there is nowhere for `/login` to finish, so the beta cannot link a maimai account. Commands that need your scores will not work on it; `/news`, `/ping` and looking a chart up will. It does not touch `./data`, and it publishes no port.

## Without containers

The commands below are for Windows.

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
playwright install chromium
copy .env.example .env          # fill in DISCORD_TOKEN
python -m rasmai
```

That draws the images with Chromium. The Docker image draws most of them with [Blitz](https://github.com/DioxusLabs/blitz), about four times faster; `rust/blitz/vendor` holds the patched crates as source. To use it locally too, with Rust installed:

```bash
cargo build --release --manifest-path rust/blitz/Cargo.toml
```

and set `RASMAI_RENDERER` to `rust/blitz/target/release/blitz` (`.exe` on Windows). Chromium still draws any page Blitz fails on.

The site is a Next.js app in `web/`, run as its own server:

```bash
cd web
npm ci
npm run dev                     # http://localhost:3000, set MAIMAI_PUBLIC_URL to match in .env
```

The bot keeps an internal JSON API on `127.0.0.1:8765` that the site calls with `RASMAI_INTERNAL_SECRET`. Nothing in the bot process listens to the internet.

### With dev.py

`dev.py` does the steps above for you and runs both halves:

```bash
python dev.py setup             # .venv, pip and npm installs, Chromium, a starter .env
python dev.py run               # bot + site together; --bot-only / --web-only for one half
python dev.py check             # the Python checks CI runs, plus the site's type-check
python dev.py sample export.json   # run a /export file through the model without a Discord account
```

Put your `DISCORD_TOKEN` in `.env` after `setup`; for the site's sign-in you also need `DISCORD_CLIENT_ID` and `DISCORD_CLIENT_SECRET` from the Developer Portal with `http://localhost:3000/auth/callback` as a redirect. `MAIMAI_GUILD_ID` set to your server makes new slash commands appear there at once, without Discord's global delay. Edits to the site reload in the browser. Restart the bot by hand (`python dev.py bot`).

## Configuration

Settings go in `.env`; `.env.example` has the full list. The main ones:

| Variable | What it does |
|---|---|
| `DISCORD_TOKEN` | Bot token. Required. |
| `MAIMAI_PUBLIC_URL` | The https address people reach the site at. |
| `MAIMAI_TUNNEL` | `quick`, or the name of a Cloudflare tunnel. |
| `RASMAI_INTERNAL_SECRET` | Shared secret between the site and the bot. Any long random string. The compose file won't start without it. |
| `RASMAI_SESSION_SECRET` | Signs the dashboard's session cookies. The compose file won't start without it. |
| `DISCORD_CLIENT_ID` / `DISCORD_CLIENT_SECRET` | Dashboard sign-in. Add `<MAIMAI_PUBLIC_URL>/auth/callback` as a redirect in the portal. |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | The same sign-in with Google. The button is hidden when empty. |
| `KAMAITACHI_CLIENT_ID` / `KAMAITACHI_CLIENT_SECRET` | Linking a Kamaitachi account. Off when empty. |
| `ANUBIS_REDIRECT_DOMAINS` | The hosts Anubis may send a visitor back to after its check: your site's own, without `https://`. |
| `MAIMAI_GUILD_ID` | Your server id, so new commands show up there at once. |
| `DISCORD_BOT_INVITE` | The install link `/invite` sends people to. |
| `DISCORD_SUPPORT_INVITE` | The support server link `/support` sends people to. Defaults to the Rasmai server. |
| `MAIMAI_SNAPSHOT_MAX_AGE_HOURS` | How long a stored read is reused before a full read. Default 720. |
| `MAIMAI_RECHECK_MINUTES` | How old an in-memory analysis gets before a command checks the site again. Default 3. |
| `MAIMAI_MAX_CONCURRENT` | Score reads at once. Default 24. |
| `RASMAI_RENDERER` | Where the `blitz` binary is, or `chromium` to draw every image with Chromium. The bot's image sets it to its own copy; unset elsewhere, Chromium draws everything. |
| `MAIMAI_EMOJI` / `MAIMAI_PRESENCE` | Emoji pack upload, status tracking maintenance. Both on by default. |
| `USER_AGENT` | How the bot names itself to the wikis and chart databases. Empty is `rasmai/1.0 (+MAIMAI_PUBLIC_URL)`; a contact address is polite to add. |
| `MAIMAI_TRANSLATE_URL` | An Ollama server that translates Japanese `/news` posts. Empty uses Google Translate. See [Translating Japanese posts](#translating-japanese-posts). |
| `MAIMAI_TRANSLATE_MODEL` / `MAIMAI_TRANSLATE_KEEP_ALIVE` | The model it asks for (default `hf.co/unsloth/Hy-MT2-7B-GGUF:Q4_K_M`) and how long it stays in memory after a post (default `2m`). |
| `MAIMAI_OTOGE_WEBHOOK_URL` | A Discord webhook that gets a list of what changed in the maimai charts (songs added and removed, level, constant, note count and designer changes) when the bot fetches otoge-db. Empty sends nothing. |
| `MAIMAI_DEBUG` / `MAIMAI_DEBUG_EXPORT_JSON` | Verbose scraper logs and per-analysis JSON dumps. Leave off on a public bot. |

### Translating Japanese posts

`/news` translates Japanese posts with Google Translate unless you give it a model of your own. On a Mac (an M4 mini with 16 GB is plenty), run [Ollama](https://ollama.com) on the Mac itself, since a container cannot use its GPU.

```bash
brew install ollama && brew services start ollama
ollama pull hf.co/unsloth/Hy-MT2-7B-GGUF:Q4_K_M     # Tencent's translation model, about half the size of translategemma:12b (8.1 GB), which also works but is weaker on Japanese names
```

Then in `.env`, and `podman compose up -d`:

```
MAIMAI_TRANSLATE_URL=http://host.docker.internal:11434
```

Ollama loads the model for a post and drops it two minutes later, so the memory comes back. If Ollama is down or answers badly, Google translates the post. If that fails too, the post goes out as written and Rasmai tries again later. If the container cannot reach it, start Ollama with `OLLAMA_HOST=0.0.0.0`.

## What's stored

All local, in `data/`:

- linked accounts: Discord or Google id and region, plus what signs in for you, encrypted: the maimai session cookie for an international account (no password), the SEGA ID, password and Aime card number for a Japan account, the API key Kamaitachi gave for a Kamaitachi link, or the sign-in for a linked Mythos or Missless account
- your scores, play history, rating history, area readings and play counts
- apps you register on the developer pages
- your `/settings`, including the compare and leaderboard opt-ins (off by default)
- a server's `/news` subscriptions, until `/news unsubscribe`

`/delete-account` removes one linked account with its scores, or deletes everything stored about you. An account with nothing linked that can still be read is deleted after 60 days (`MAIMAI_EXPIRED_ACCOUNT_DAYS`, 0 to keep them). Its owner gets a Discord message 14 and 2 days before (`MAIMAI_EXPIRED_ACCOUNT_WARN_DAYS`, 0 to send none). Rasmai sends your sign-ins only to the sites they belong to: SEGA's maimai DX NET and, if you link them, Kamaitachi, Mythos and Missless. An app you approve in the extension gets the sign-in it asked for. Privacy policy and terms are at `/privacy/` and `/terms/`.
