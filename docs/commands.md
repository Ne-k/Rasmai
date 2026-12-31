# Commands

Options in `[brackets]` are optional.

## Accounts

| Command | What it does |
|---|---|
| `/login [region]` | Links maimai DX NET (International or Japan), Mythos, Missless or Kamaitachi. It takes about a minute. |
| `/accounts` | Shows what you have linked, and which scores count as official. |
| `/refresh` | Forces a full read of your scores. |
| `/settings` | Your daily reads, notifications and sharing options. |
| `/export [json\|csv\|kamaitachi\|aquanet]` | Sends you your scores as a file. |
| `/delete-account` | Removes one linked account with its scores, or deletes everything stored about you. |

## What to play

| Command | What it does |
|---|---|
| `/analyze [challenge] [level]` | What to grind right now and the route to the next thousand. |
| `/plan [target] [difficulty] [min_level]` | The full route to a rating target. |
| `/session [credits]` | Where to spend tonight's credits. |
| `/new [difficulty] [level] [focus]` | Unplayed charts around your level. |
| `/random [level] [difficulty] [unplayed]` | Picks something for you. |

The `level` option of `/analyze` takes a level like `13+`, a constant like `13.2`, or a range like `13.0-13.4`.

When your best 50 is nearly maxed and the grind list runs short, `/analyze` adds charts you have never played that would raise your rating or drill a pattern that costs you points.

## Your scores

| Command | What it does |
|---|---|
| `/b50` or `/top` | The 50 charts that make your rating. |
| `/scores [level] [difficulty] [rank] [lamp] [song] [sort]` | Searches your own scores. |
| `/recent [play]` | Your recent plays. |
| `/profile` | How you play and how well the model predicts you. The Traits button shows what your own scores confirm. |
| `/progress` | Your rating over time, and when the next thousand lands. |
| `/wrapped [year]` | A year looked back on, from the plays Rasmai read: most played charts, new bests and rating, as a picture to share. December and January only. |
| `/dxscore`, `/area`, `/plates`, `/favorites` | Your DX scores, area travel, plates and DX NET favorites. |

![/scores set to Master 14: twelve jackets with the achievement and rating of each](screenshots/discord-scores.png)

A long reply shows its first rows and keeps the rest under a bar you can open.

`/b50`, `/top`, `/profile`, `/recent`, `/wrapped` and `/refresh` take a `server` option for your Mythos or Missless scores.

## Charts

| Command | What it does |
|---|---|
| `/chart <name> [difficulty]` | Your score, the prediction, what each rank is worth, the patterns in the chart, unlock info and video. |
| `/charts [pattern] [level] [difficulty]` | Lists charts by pattern (streams, hand swaps, slow rotations, in Japanese or English) or by level, with your scores beside them. |

On `/chart`, the Song button opens the whole song. The Friends button shows your DX NET friends' scores on the chart in a message only you can see.

## Friends and servers

| Command | What it does |
|---|---|
| `/friends [friend] [level] [difficulty] [song]` | A DX NET friend's scores beside yours. |
| `/compare <user>` | Your scores against another Discord user's, if they allow it. |
| `/leaderboard` | The server's ratings, for members who opted in. |
| `/news subscribe`, `/news unsubscribe` | Starts or stops maimai news in a channel. |
| `/server` | Turns `/leaderboard` on or off for the server. Needs Manage Server. |

The commands work in servers, DMs and group DMs. If you add Rasmai to your own account, they follow you anywhere.
