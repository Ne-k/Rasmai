<div align="center">

<img src="brand/rasmai-avatar-transparent.png" width="112" alt="">

# Rasmai

All your maimai scores in one place, on Discord and on the web.

[![Checks](https://github.com/Ne-k/Rasmai/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/Ne-k/Rasmai/actions/workflows/checks.yml)
[![Licence: GPL-3.0](https://img.shields.io/badge/licence-GPL--3.0-blue)](LICENSE)

[Website](https://rasmai.lol) · [Add to Discord](https://rasmai.lol/invite/) · [Commands](docs/commands.md) · [Documentation](#documentation) · [Support server](https://discord.gg/EhfdWeK8Aq)

</div>

![The /analyze poster: the charts to play first, what to play after them, and the route to the next thousand](docs/screenshots/discord-analyze.png)

Rasmai reads your maimai DX scores, works out what you're good and bad at, and tells you which charts will raise your rating. It runs as a Discord bot with a web dashboard. The one at [rasmai.lol](https://rasmai.lol) is free to use, or you can [host your own](docs/self-hosting.md).

## Features

- Picks charts by the rating you'd gain and your odds of landing the score, based on [how you play](docs/how-it-works.md)
- Plans a full route to a rating target, or a set for tonight's credits
- Finds the patterns you lose points on, such as fast slides or long streams
- Keeps your rating history and every play it reads for as long as your account is linked
- Searches your scores by level, difficulty, rank, lamp or song
- Shows your DX NET friends' scores next to yours
- Posts maimai news to a Discord channel, translated into English
- Works in servers, DMs and group DMs

## Screenshots

| Best 50 | What to play |
|:---:|:---:|
| ![The charts that make the player's rating](docs/screenshots/dashboard-best50.png) | ![Picks with their target, odds and gain](docs/screenshots/dashboard-picks.png) |
| **Look up** | **Friends** |
| ![One chart with its patterns, score and prediction](docs/screenshots/dashboard-lookup.png) | ![A friend's scores beside the player's](docs/screenshots/dashboard-friends.png) |

The player and scores shown are made up. The [dashboard page](docs/dashboard.md) has a picture of each tab.

## Getting started

1. [Add Rasmai to Discord](https://rasmai.lol/invite/), to a server or to your own account.
2. Run `/login` and choose where your scores are.
3. Run `/analyze`.

| Scores from | You link with |
|---|---|
| maimai DX NET (International) | The [browser extension](docs/linking-accounts.md#the-browser-extension), or one cookie |
| maimai DX NET (Japan) | Your SEGA ID, password and Aime card number |
| Kamaitachi | Your Kamaitachi account |
| Mythos | An access code |
| Missless | The [browser extension](docs/linking-accounts.md#the-browser-extension), or a pasted sign-in |

Mythos and Missless scores never count toward your official rating or best 50.

## Documentation

- [Commands](docs/commands.md)
- [Linking accounts](docs/linking-accounts.md) and the browser extension
- [Dashboard](docs/dashboard.md), including how to install it on a phone
- [How Rasmai picks charts](docs/how-it-works.md)
- [Self-hosting](docs/self-hosting.md) and configuration
- [Developer docs](https://rasmai.lol/developers/docs/) for using a player's sign-in in your own app

## Development

You need Python 3.12 and Node.js 22.

```bash
git clone https://github.com/Ne-k/Rasmai.git
cd Rasmai
python dev.py setup     # installs everything and writes a starter .env
python dev.py run       # starts the bot and the site
python dev.py check     # the checks CI runs
```

Put your `DISCORD_TOKEN` in `.env` before `run`. [CONTRIBUTING.md](CONTRIBUTING.md) has the folder layout and what to do before a pull request.

## Privacy

Rasmai encrypts the sign-ins it stores and uses each one only on the site it belongs to. Another app gets a sign-in only if you approve it in the extension. `/delete-account` removes one linked account with its scores, or deletes everything stored about you. The [privacy policy](https://rasmai.lol/privacy/) lists what is kept, and [Self-hosting](docs/self-hosting.md#whats-stored) says where.

## Credits

- [tomomai](https://github.com/shedaniel/tomomai) by shedaniel, whose login flow is the one `/login` uses to link a maimai account.
- [otoge-db](https://github.com/zvuc/otoge-db) by zvuc, the chart database every constant and jacket here comes from.
- [dxrating](https://github.com/gekichumai/dxrating) by Gekichumai, for the community's song aliases in search, the constant each chart had in past versions, who wrote each chart, which regions have it, and the note counts otoge-db and maiノーツ lack.
- [maimai-score-details](https://github.com/SpiritsUnite/maimai-score-details) by SpiritsUnite, whose arithmetic Rasmai uses for what each note type cost a play.
- [maiノーツ](https://mai-notes.com), for the note mix and pattern tags.

Licence texts for the included work are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Licence

[GPL-3.0](LICENSE)
