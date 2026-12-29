<p align="center"><img src="brand/rasmai-avatar-transparent.png" width="128" alt="Rasmai"></p>

# Rasmai

Discord bot for maimai DX. It reads your scores from maimai DX NET and tells you what to play for the most rating, based on how you actually play. Comes with a web dashboard at [rasmai.lol](https://rasmai.lol).

## What it looks like

`/analyze` answers with a poster: what to grind, the route to the next thousand, and what sits just outside your best 50.

![The /analyze poster](docs/screenshots/discord-analyze.png)

The dashboard has the same analysis with every tab the bot's commands cover.

| | |
|---|---|
| **Overview**<br>Rating over time, and every chart you have scored plotted against your own curve.<br><br>![The overview tab: rating over time and the accuracy curve](docs/screenshots/dashboard-overview.png) | **How you play**<br>Where you are comfortable, what your best 50 costs to enter, and every rank you hold.<br><br>![The lower overview: how you play, best 50 cutoffs and ranks by band](docs/screenshots/dashboard-profile.png) |
| **What to play**<br>Charts ranked by the rating a run would actually bank, with the odds of landing it.<br><br>![The what-to-play tab: picks ranked by the rating a run would bank](docs/screenshots/dashboard-picks.png) | **New charts**<br>Charts you have never played, in the window your level searches reach.<br><br>![The new-charts tab: unplayed charts worth a first run](docs/screenshots/dashboard-new.png) |
| **Traits**<br>What your own scores say you are good at and what costs you points, and charts to practice on.<br><br>![The traits tab: strengths, weaknesses and charts to practice each on](docs/screenshots/dashboard-traits.png) | **Look up**<br>Any chart: your score, the prediction, what each rank is worth, and what it asks of you.<br><br>![The look-up tab: one chart in full, with its pattern tags and region](docs/screenshots/dashboard-lookup.png) |
| **Best 50**<br>The fifteen new and thirty-five old charts your rating is made of.<br><br>![The best-50 tab: the new and old pools side by side](docs/screenshots/dashboard-best50.png) | **All charts**<br>Everything you have scored, filtered by level, difficulty, rank or lamp.<br><br>![The all-charts tab: every scored chart with filters](docs/screenshots/dashboard-charts.png) |
| **Recent plays**<br>Every play the bot has seen, kept for as long as the account is linked.<br><br>![The recent tab: play history with new bests marked](docs/screenshots/dashboard-recent.png) | **Browse by pattern**<br>Every pattern in the game, in Japanese or English, and the charts that ask it.<br><br>![The pattern browser: every tag and the charts that carry it](docs/screenshots/dashboard-patterns.png) |

Any play opens what it actually cost, note by note:

![A play's judgement breakdown: criticals, perfects, greats and what each cost](docs/screenshots/dashboard-judgements.png)

## Commands

- `/login` link your maimai account, takes about a minute
- `/analyze [challenge] [level]` what to grind right now and the route to the next thousand; when your best 50 is nearly maxed and the grind list runs short it keeps going with charts you have never played, either because a good first run would bank rating or because they drill a pattern that costs you points; `level` holds the picks to a level like `13+`, a constant like `13.2`, or a range like `13.0-13.4`
- `/plan [target] [difficulty] [min_level]` full route to a rating target
- `/session [credits]` where to spend tonight's credits
- `/new [difficulty] [level] [focus]` unplayed charts around your level
- `/b50` or `/top` the 50 charts that make your rating
- `/chart <title> [difficulty]` your score, the prediction, what each rank is worth, what the chart asks of you, unlock info, video; a Song button opens the whole song
- `/charts [pattern] [level] [difficulty]` browse by pattern tag (streams, hand swaps, slow rotations, in Japanese or English) or by level, your scores beside each chart
- `/scores [level] [difficulty] [rank] [lamp] [song] [sort]` find your own scores
- `/random [level] [difficulty] [unplayed]` pick something
- `/profile` how you play and how well the model predicts you; the Traits button shows what your own scores confirm
- `/progress` rating over time and when the next thousand lands
- `/recent [play]`, `/dxscore`, `/area`, `/compare @user`, `/friends`, `/leaderboard`
- `/refresh` force a full read, `/settings`, `/export [json|csv]`, `/delete-account` (deletes everything stored about you)
- `/server` (Manage Server) turn `/leaderboard` off or on for a server

Works in servers, DMs and group DMs, and as a user install so the commands follow you anywhere. Turn on both install contexts in the Developer Portal (`bot` + `applications.commands` for guilds, `applications.commands` for users).

## How it picks charts

Every pick is scored by the rating you'd actually gain after your best 50 is recounted, at a target you land about one time in four. Targets come from your own accuracy curve, play counts and score history, and never ask for a rank you haven't shown at that level. `challenge` shifts them: easier lands about half the time, balanced one in four, challenging one in six, and long shots one in ten for the biggest gain on the board.

A few things the model does that most trackers don't:

- A best that was itself a dropped run, one or two plays that ended far under what you score at that level, is not read as the chart's difficulty for you. The chart is offered again at what a first pass would land, priced as a first pass, and the pick says so. A chart ground many times to the same low score is genuinely that hard for you, which is one more thing the play counts are for.
- The odds are the chance of **one** run landing the target, measured from how far your score moves between repeat plays of the same chart. How much charts differ from each other is a separate, much larger number, and using it here made every rank look reachable. A chart you have played once carries more uncertainty than one you have ground, and play counts sharpen it
- Expert and Master 13s are scored separately, since the same constant doesn't land the same on both
- The curve is capped at what you've actually scored at your hardest level, so it can't promise a 13+ score off your 12+ results. New-chart searches reach up from your hardest S, not from the hardest chart you ever attempted, so one failed 15 doesn't get a 12,000 player offered 15s
- Every recorded play is checked against the prediction made before it. With 15+ plays the model corrects its own spread and centre. `/profile` shows how well it's been predicting you
- Chart traits (streams, jacks, slides, tempo changes, note mix) come from [maiノーツ](https://mai-notes.com). Every tag is fitted together over your bests and every recorded play, with play count and difficulty held fixed, and a trait is only named once it beats what shuffled tags produce and keeps its sign in both halves of your own charts. Most players will see few confirmed traits at first; more plays sharpen it. The Traits view also shows the groups that lean one way but have not passed yet, marked as such, names charts in your own band to practice each weak pattern on, and lists the groups you play no differently from the rest. Only the confirmed ones feed `/new focus:` and the picks. Pattern tags are also a reading aid on their own: `/chart` lists what a chart asks of you and `/charts pattern:` finds every chart that asks it, so you can practice a pattern on purpose. maiノーツ has tagged about one chart in ten, nearly all Master and above, so every chart also carries what its own numbers say: note mix, tempo band and density, marked as measured rather than written by an editor. Where the chart's own notation is available the notes themselves are read for the techniques the community has names for - trills on the spot, anchored on one button and across the screen, jacks, streams, walks round the ring, delayed slides, fans, a trill over a slide, slides fired from one spot, a slide traced straight back - so a trait can be found on a chart no editor has tagged. Every one of those measures has to rise with a chart's level, and run higher on the charts the editors did tag for it, before it is named at all

It only reads maimai DX NET when something changed. A command signs in, checks the profile and recent plays (a few seconds), and rebuilds from the stored copy unless a new play, play count or rating shows up. A full read happens when it does, when the stored copy is a month old, or on `/refresh`. A read that meets a song the chart database doesn't know fetches the database again on the spot, so a new song gets its constants the first time you play it. Link your account and the first read starts in the background. `/settings history:true` reads your recent plays once a day so nothing falls off the 50-play list between commands, and `notify:true` DMs you what it found: new bests and a moved rating. Commands answer from the stored copy during maintenance instead of failing, and `/analyze` opens with what moved since your last read.

English titles and romaji come from [SilentBlue RemyWiki](https://silentblue.remywiki.com/), along with chart videos, unlock notes and area names. Search accepts either language: "telepathy" finds テレパシ. It also accepts the names people type instead of a title, so "+boy" finds `+♂`.

## Dashboard

`/me/` on the site has everything the bot has read: rating over time, best 50, every scored chart with filters, full play history, what to play at each target, new charts, traits, area travel, and a look up tab that shows any chart the way `/chart` does. Sign in is Discord (`identify` only). Light/dark switch in the header, saved in the browser. Charts your region has not had yet are left out of everything that suggests something to play; the look up searches every region and says where a chart it finds is playable.

### On your phone

The dashboard installs as a home screen app: it opens full screen with its own icon, and the shortcuts on the icon jump straight to What to play, Best 50, Recent plays and Traits.

**iPhone and iPad** (Safari, the only browser iOS lets do this)

1. Open [rasmai.lol/me](https://rasmai.lol/me/) and sign in.
2. Tap **Share** (the square with an arrow) in the toolbar.
3. Scroll the sheet and tap **Add to Home Screen**, then **Add**.

**Android** (Chrome, Edge, Samsung Internet)

1. Open [rasmai.lol/me](https://rasmai.lol/me/) and sign in.
2. Tap **install the app** when the dashboard offers it, or the browser's **⋮** menu → **Add to Home screen** / **Install app**.
3. Confirm with **Install**.

Sign-in is remembered for 30 days; the app reads nothing without it and stores no scores on the phone.

## Running it

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
playwright install chromium
copy .env.example .env          # fill in DISCORD_TOKEN
python -m rasmai
```

That draws the images with Chromium. The Docker image draws most of them with [Blitz](https://github.com/DioxusLabs/blitz) instead, about four times faster; `rust/blitz/vendor` holds the patched crates as source. To use it locally too, with Rust installed:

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

### Developing

`dev.py` does the steps above for you and runs both halves with reloading:

```bash
python dev.py setup             # .venv, pip and npm installs, Chromium, a starter .env
python dev.py run               # bot + site together; --bot-only / --web-only for one half
python dev.py check             # the verification sweep CI runs, plus the site's type-check
python dev.py sample export.json   # run a /export file through the model without a Discord account
```

Put your `DISCORD_TOKEN` in `.env` after `setup`; for the site's sign-in you also need `DISCORD_CLIENT_ID` and `DISCORD_CLIENT_SECRET` from the Developer Portal with `http://localhost:3000/auth/callback` as a redirect. `MAIMAI_GUILD_ID` set to your server makes new slash commands appear there at once instead of after Discord's global delay. Edits to the site reload in the browser; the bot is restarted by hand (`python dev.py bot`).

### Podman

Two containers from one Dockerfile, `bot` and `web`, run with rootless Podman. Only the site is published, on `127.0.0.1:8765` of the host. Put your https in front of it (Cloudflare tunnel, Caddy, nginx).

On a Mac, Podman runs the containers in a small Linux VM, the machine. Set it up once. The checkout has to be under your home folder, which is the folder the machine shares:

```bash
brew install podman docker-compose      # podman compose hands the compose file to docker-compose
podman machine init --disk-size 40 --now
# brings back every container with restart: always when the machine boots
podman machine ssh 'sudo loginctl enable-linger $USER && systemctl --user enable podman-restart.service'
```

To start the machine when you log in, save this as `~/Library/LaunchAgents/lol.rasmai.podman.plist` and run `launchctl load ~/Library/LaunchAgents/lol.rasmai.podman.plist`. `AbandonProcessGroup` matters: `podman machine start` exits once the VM is up, and without it launchd kills the VM along with it. Check the path with `which podman` (`/usr/local/bin/podman` on an Intel Mac).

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

Pushes to `main` build `ghcr.io/ne-k/rasmai` and `ghcr.io/ne-k/rasmai-web`, so on the server it's just:

```bash
podman compose pull && podman compose up -d && podman image prune -f
```

The prune drops the images the update replaced, which otherwise pile up in the machine's disk.

`./data` (accounts, scores, history) and `./otoge_cache` (chart database and jackets) persist across rebuilds.

#### A beta bot, to test on

`docker-compose.beta.yml` runs a second copy of the bot, built from whatever is checked out, on its own Discord application and its own data under `./beta`, with no website. Make a second application in the Discord developer portal for it, and never give it production's token.

```bash
cp .env.beta.example .env.beta          # DISCORD_TOKEN of the beta application, MAIMAI_GUILD_ID of your test server
podman compose -f docker-compose.beta.yml up -d --build
podman compose -f docker-compose.beta.yml logs -f
podman compose -f docker-compose.beta.yml down       # stop it; every command needs the -f, or Compose reads production's file
```

With no website there is nowhere for `/login` to finish, so the beta cannot link a maimai account: commands that need your scores will not work on it, and the ones that do not (`/news`, `/ping`, looking a chart up) will. It does not touch `./data`, and it publishes no port.

## Configuration

Everything is in `.env`, see `.env.example` for the full list. The ones that matter:

| Variable | What it does |
|---|---|
| `DISCORD_TOKEN` | Bot token. Required. |
| `MAIMAI_PUBLIC_URL` | The https address people reach the site at. |
| `MAIMAI_TUNNEL` | `quick`, or the name of a Cloudflare tunnel. |
| `RASMAI_INTERNAL_SECRET` | Shared secret between the site and the bot. Any long random string. |
| `RASMAI_SESSION_SECRET` | Signs the dashboard's session cookies. Docker Compose won't start without it. |
| `DISCORD_CLIENT_ID` / `DISCORD_CLIENT_SECRET` | Dashboard sign-in. Add `<MAIMAI_PUBLIC_URL>/auth/callback` as a redirect in the portal. |
| `CF_KEY` / `CF_SECRET` | Cloudflare Turnstile on both sign-ins. Off when empty. |
| `MAIMAI_GUILD_ID` | Your server id, so new commands show up instantly instead of in an hour. |
| `DISCORD_BOT_INVITE` | The install link `/invite` sends people to. |
| `DISCORD_SUPPORT_INVITE` | The support server link `/support` sends people to. Defaults to the Rasmai server. |
| `MAIMAI_SNAPSHOT_MAX_AGE_HOURS` | How long a stored read is reused before a full read. Default 720. |
| `MAIMAI_RECHECK_MINUTES` | How old an in-memory analysis gets before a command checks the site again. Default 3. |
| `MAIMAI_MAX_CONCURRENT` | Score reads at once. Default 24. |
| `RASMAI_RENDERER` | Where the `blitz` binary is, or `chromium` to draw every image with Chromium. The bot's image sets it to its own copy; unset elsewhere, Chromium draws everything. |
| `MAIMAI_EMOJI` / `MAIMAI_PRESENCE` | Emoji pack upload, status tracking maintenance. Both on by default. |
| `USER_AGENT` | How the bot names itself to the wikis and chart databases. Empty is `rasmai/1.0 (+MAIMAI_PUBLIC_URL)`; adding a contact address is the polite thing. |
| `MAIMAI_TRANSLATE_URL` | An Ollama server that translates Japanese `/news` posts. Empty uses Google Translate. See below. |
| `MAIMAI_TRANSLATE_MODEL` / `MAIMAI_TRANSLATE_KEEP_ALIVE` | The model it asks for (default `hf.co/unsloth/Hy-MT2-7B-GGUF:Q4_K_M`) and how long it stays in memory after a post (default `2m`). |
| `MAIMAI_OTOGE_WEBHOOK_URL` | A Discord webhook that gets a list of what changed in the maimai charts (songs added and removed, level, constant, note count and designer changes) every time otoge-db is fetched. Empty sends nothing. |
| `MAIMAI_DEBUG` / `MAIMAI_DEBUG_EXPORT_JSON` | Verbose scraper logs and per-analysis JSON dumps. Leave off on a public bot. |

### Translating Japanese posts

`/news` translates Japanese posts with Google Translate unless you give it a model of your own. On a Mac (an M4 mini with 16 GB is plenty), run [Ollama](https://ollama.com) on the Mac itself, not in a container: it uses the GPU there and a container cannot.

```bash
brew install ollama && brew services start ollama
ollama pull hf.co/unsloth/Hy-MT2-7B-GGUF:Q4_K_M     # Tencent's translation model, about half the size of translategemma:12b (8.1 GB), which also works but is weaker on Japanese names
```

Then in `.env`, and `podman compose up -d`:

```
MAIMAI_TRANSLATE_URL=http://host.docker.internal:11434
```

The model is loaded for a post and dropped two minutes later, so it only holds memory while it works. If Ollama is down or answers badly, the post is translated by Google instead, and failing that is sent as written. If the container cannot reach it, start Ollama with `OLLAMA_HOST=0.0.0.0`.

## What's stored

All local, in `data/`:

- linked accounts: Discord id and region, plus what signs in for you, encrypted: the maimai session cookie for an international account (no password), the SEGA ID, password and Aime card number for a Japan account, or the API key Kamaitachi gave for a Kamaitachi link
- your scores, play history, rating history, area readings and play counts
- your `/settings`, including the compare and leaderboard opt-ins (off by default)

`/delete-account` deletes all of it. Your data goes only to SEGA's maimai DX NET sites and, for accounts linked through it, Kamaitachi. Privacy policy and terms are at `/privacy/` and `/terms/`.

## Code layout

```
rasmai/
  bot/          commands, builders (one per reply), ui, tasks, state
  engine/       the model: skill curve, traits, area pace
  images/       rendered posters and cards
  scraping/     maimai DX NET, otoge-db, the wiki, mai-notes
  storage/      SQLite
  web/          the internal API the site calls
web/            the Next.js site
rust/           blitz (the patched Blitz that draws most of the images) and cohort-fit (the difficulty fit)
brand/          avatar, icons, emoji pack 
dev.py          set up and run both halves
```

## Special thanks

- [tomomai](https://github.com/shedaniel/tomomai) by shedaniel, whose login flow is the one `/login` uses to link a maimai account.
- [otoge-db](https://github.com/zvuc/otoge-db) by zvuc, the chart database every constant and jacket here comes from.
- [dxrating](https://github.com/gekichumai/dxrating) by Gekichumai, for the community's song aliases in search, the constant each chart had in past versions, who wrote each chart, which regions have it, and the note counts otoge-db and maiノーツ do not reach.
- [maimai-score-details](https://github.com/SpiritsUnite/maimai-score-details) by SpiritsUnite, whose arithmetic says what each note type cost a play.
- [maiノーツ](https://mai-notes.com), for the note mix and pattern tags.

Licence texts for the included work are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
