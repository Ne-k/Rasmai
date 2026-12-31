from datetime import datetime
from typing import Any, Dict, List, Tuple, Optional
import asyncio
import csv
import io
import json
import logging
import time

import discord
from rasmai.bot.ui import cards, palette

from rasmai.engine.analysis import rank_for
from rasmai.bot.builders.aquanet import aquanet_file
from rasmai.bot.builders.kamaitachi import kamaitachi_file
from rasmai.bot.state.cache import CachedAnalysis
from rasmai.bot.ui.formatting import TIER_SHORT, _fit, image_files, level_text, chart_link, today
from rasmai.bot.state.prefs import NOTE_SPEEDS, TOUCH_SPEEDS, get_prefs, speed_label
from rasmai.bot.state.snapshots import compact_snapshot, snapshot_charts
from rasmai.bot.core import try_render
from rasmai.images.cards import compare_image_html, leaderboard_image_html
from rasmai.images.render import cover_html_factory
from rasmai.storage.db import accounts_with_setting, favorites_export, get_connected_account, is_discord_id, load_first_play_guesses, load_play_history, load_rating_history, quiet_read_status
from rasmai.bot.tasks.history_watch import describe_quiet_read
from rasmai.util import _json_safe

logger = logging.getLogger(__name__)


def _level_bucket(level: str) -> str:
    return str(level or "").strip()


# ---------------------------------------------------------------- /compare

async def build_compare(cached: CachedAnalysis, other: discord.abc.User) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    """Two players side by side. With the card drawn, the reply keeps the links to the three biggest leads a side;
    without it, every figure."""
    a = cached.analyzer
    me = a.player
    other_id = str(other.id)
    # a mention in a card's text pings, so the other player is named, not mentioned
    who = f"**{discord.utils.escape_markdown(other.display_name)}**"

    def said(text: str) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
        return None, [], cards.notice("Compare", text, colour=palette.PLAYER)

    if getattr(a, "server", ""):
        return said("Only official scores are compared, and yours are all from a private server.")
    if other_id == cached.user_id:
        return said("Pick someone else - comparing you with yourself is a draw.")
    if not get_prefs(other_id).get("compare"):
        return said(f"{who} hasn't opened their scores for comparison. They can switch it on with `/settings compare:True`.")
    account = get_connected_account(other_id)
    theirs = snapshot_charts((account or {}).get("latestSnapshot"))
    snapshot = (account or {}).get("latestSnapshot") or {}
    if snapshot.get("server"):
        return said(f"Only official scores are compared, and {who} has none yet.")
    if not theirs:
        return said(f"{who} hasn't run `/analyze` since linking, so there's nothing to compare yet.")

    mine_rows = snapshot_charts(compact_snapshot(a))
    mine = {(r["name"].casefold(), r["chart_type"], r["difficulty_type"]): r for r in mine_rows}
    them = {(r["name"].casefold(), r["chart_type"], r["difficulty_type"]): r for r in theirs}
    common = sorted(set(mine) & set(them))
    my_leads = [(mine[k]["accuracy"] - them[k]["accuracy"], k) for k in common if mine[k]["accuracy"] > them[k]["accuracy"]]
    their_leads = [(them[k]["accuracy"] - mine[k]["accuracy"], k) for k in common if them[k]["accuracy"] > mine[k]["accuracy"]]
    their_name = snapshot.get("name") or other.display_name
    their_rating = int(snapshot.get("rating") or 0)
    my_label, their_label = discord.utils.escape_markdown(me.name), discord.utils.escape_markdown(str(their_name))

    summary = (f"**{me.rating}** vs **{their_rating}** rating · "
               f"best-50 **{a.best50.total if a.best50 else 0}** vs **{snapshot.get('best50', 0)}**\n"
               f"**{len(common)}** charts in common · you lead **{len(my_leads)}**, they lead **{len(their_leads)}**, "
               f"{len(common) - len(my_leads) - len(their_leads)} tied")

    def side(rows: Dict[Any, Dict[str, Any]], name: str, rating: int, total_plays: int) -> str:
        played = len(rows)
        sss = sum(1 for r in rows.values() if r["accuracy"] >= 100.0)
        ss = sum(1 for r in rows.values() if 99.0 <= r["accuracy"] < 100.0)
        fc = sum(1 for r in rows.values() if str(r.get("fc_status") or "").upper() not in ("", "NONE"))
        hardest = max((float(r.get("constant") or 0) for r in rows.values() if r["accuracy"] >= 97.0), default=0.0)
        return (f"**{name}**\nrating **{rating}**\n{played} charts · {total_plays or '?'} plays\n"
                f"{sss} SSS · {ss} SS · {fc} FC\nhardest S: **{hardest:.1f}**")

    levels = ["12", "12+", "13", "13+", "14", "14+"]
    level_lines = []
    for level in levels:
        keys = [k for k in common if _level_bucket(mine[k]["level"]) == level]
        if len(keys) < 3:
            continue
        my_avg = sum(mine[k]["accuracy"] for k in keys) / len(keys)
        their_avg = sum(them[k]["accuracy"] for k in keys) / len(keys)
        arrow = "▲" if my_avg > their_avg else ("▼" if my_avg < their_avg else "=")
        level_lines.append(f"`{level:>3}` {my_avg:.2f} vs {their_avg:.2f} {arrow} · {len(keys)} charts")

    def title(key: Any, row: Dict[str, Any]) -> str:
        """The title as the chart database writes it: a stored row has it without its spaces."""
        ref = a.chart_index.get(key, str(row["level"]), max_dx=int(row.get("max_dx") or 0))
        return ref.title if ref else row["name"]

    def gaps(items: List[Tuple[float, Any]], source: Dict[Any, Dict[str, Any]], drawn: bool = False) -> str:
        items.sort(reverse=True)
        return _fit([
            f"{chart_link(title(k, source[k]), k[1], k[2], source[k].get('cover') or getattr(a.chart_index.get(k), 'cover', ''))} {TIER_SHORT.get(k[2], '')} {level_text(source[k]['level'], source[k].get('constant'))}"
            + ("" if drawn else f" · +{gap:.2f}")
            for gap, k in items[:3 if drawn else 5]
        ]) if items else "-"

    def stats(rows: Dict[Any, Dict[str, Any]], name: str, rating: int, best50: int, plays: int, leads: int) -> Dict[str, Any]:
        return {
            "name": name, "rating": rating, "best50": best50, "charts": len(rows), "plays": plays, "leads": leads,
            "sss": sum(1 for r in rows.values() if r["accuracy"] >= 100.0),
            "ss": sum(1 for r in rows.values() if 99.0 <= r["accuracy"] < 100.0),
            "fc": sum(1 for r in rows.values() if str(r.get("fc_status") or "").upper() not in ("", "NONE")),
            "hardest": max((float(r.get("constant") or 0) for r in rows.values() if r["accuracy"] >= 97.0), default=0.0),
        }

    def lead_rows(items: List[Tuple[float, Any]], source: Dict[Any, Dict[str, Any]], other: Dict[Any, Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for gap, k in sorted(items, reverse=True)[:6]:
            ref = a.chart_index.get(k)
            out.append({"title": title(k, source[k]), "difficulty": k[2], "level": source[k]["level"], "constant": source[k].get("constant"), "gap": gap,
                        "mine": mine[k]["accuracy"], "theirs": them[k]["accuracy"], "cover": ref.cover if ref else ""})
        return out

    level_stats = []
    for level in levels:
        keys = [k for k in common if _level_bucket(mine[k]["level"]) == level]
        if len(keys) >= 3:
            level_stats.append((level, sum(mine[k]["accuracy"] for k in keys) / len(keys), sum(them[k]["accuracy"] for k in keys) / len(keys), len(keys)))
    image_key = f"compare:{other_id}:{snapshot.get('recordedAt', '')}"
    if cached.images.get(image_key) is None:
        cached.images[image_key] = await try_render(compare_image_html(
            stats(mine, me.name, int(me.rating or 0), a.best50.total if a.best50 else 0, int(me.total_play_count or 0), len(my_leads)),
            stats(them, their_name, their_rating, int(snapshot.get("best50") or 0), int(snapshot.get("totalPlayCount") or 0), len(their_leads)),
            level_stats, lead_rows(my_leads, mine, them), lead_rows(their_leads, them, mine), len(common),
            cover_html_factory(a.jacket_path), me.avatar_base64, date_text=today(),
        ))
    files = image_files(cached.images[image_key], "rasmai-compare.png")
    # the card shows every figure and six leads a side; the reply keeps the links to the first three
    drawn = bool(files)
    box = cards.card(palette.PLAYER, f"{my_label} vs {their_label}", "" if drawn else summary)
    cards.add(box, discord.ui.Separator())
    rows = [] if drawn else [side(mine, my_label, int(me.rating or 0), int(me.total_play_count or 0)),
                             side(them, their_label, their_rating, int(snapshot.get("totalPlayCount") or 0))]
    if level_lines and not drawn:
        rows.append("**Average on shared charts**\n" + "\n".join(level_lines))
    for name, items, source in (("Your biggest leads", my_leads, mine), ("Their biggest leads", their_leads, them)):
        if items or not drawn:
            rows.append(f"**{name}**\n{gaps(items, source, drawn)}")
    cards.listing(box, rows, after=3)
    cards.image(box, *files)
    try:
        updated = f"Updated <t:{int(datetime.fromisoformat(str(snapshot.get('recordedAt'))).timestamp())}:R>"
    except ValueError:
        updated = ""
    cards.footer(box, "their scores as of their last /analyze", updated)
    return None, files, cards.wrap(box)


# ---------------------------------------------------------------- /leaderboard

LEADERBOARD_PAGE = 20
# Who in a server is on the board, kept three minutes: (asked at, the ids asked for, each member found and their name there).
# Finding them is one gateway request per hundred opted-in accounts across every server, and a page turn builds the board again.
MEMBERS_KEPT = 180.0
_board_members: Dict[int, Tuple[float, frozenset, List[Tuple[int, str]]]] = {}


async def build_leaderboard(guild: discord.Guild, owner_id: Optional[int] = None, page: int = 0
                            ) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    """The server's board, a page at a time. The image draws the page the reply is on, so with it drawn the card keeps
    only where the ratings come from; without it, the page as a list."""
    title = f"Rating leaderboard · {discord.utils.escape_markdown(guild.name)}"
    accounts = accounts_with_setting("leaderboard")
    if not accounts:
        return None, [], cards.notice(title, "Nobody has opted in yet. `/settings leaderboard:True` puts you on the board.", colour=palette.RATING)
    by_id = {acc["userId"]: acc for acc in accounts}
    ids = [i for i in by_id if is_discord_id(i)]       # an account made on the site is not a server member
    now = time.monotonic()
    kept = _board_members.get(guild.id)
    # the ids are part of it, so someone who opts in or out is on or off the board at the next look
    if kept and now - kept[0] < MEMBERS_KEPT and kept[1] == frozenset(ids):
        members = kept[2]
    else:
        members, whole = [], True
        for start in range(0, len(ids), 100):
            chunk = [int(i) for i in ids[start:start + 100]]
            try:
                members.extend((member.id, member.display_name) for member in await guild.query_members(user_ids=chunk, limit=100))
            except (discord.HTTPException, asyncio.TimeoutError) as error:
                logger.warning(f"query_members failed: {error}")
                whole = False
        for stale in [guild_id for guild_id, held in _board_members.items() if now - held[0] >= MEMBERS_KEPT]:
            del _board_members[stale]
        if whole:       # a failed request leaves people off the board, so that list is asked for again next time
            _board_members[guild.id] = (now, frozenset(ids), members)
    rows = []
    for member_id, display_name in members:
        acc = by_id.get(str(member_id))
        profile = (acc or {}).get("officialProfile") or {}
        rating = int(profile.get("rating") or 0)
        if rating <= 0 or profile.get("server"):        # a best 50 of private server scores is no rating to rank
            continue
        rows.append((rating, display_name, profile.get("name") or "", acc.get("region", "intl")))
    if not rows:
        return None, [], cards.notice(title, "Nobody in this server has opted in yet. `/settings leaderboard:True` puts you on the board.", colour=palette.RATING)
    rows.sort(key=lambda r: -r[0])
    pages = max(1, (len(rows) + LEADERBOARD_PAGE - 1) // LEADERBOARD_PAGE)
    page = max(0, min(page, pages - 1))
    start = page * LEADERBOARD_PAGE
    lines = []
    for position, (rating, display, maimai_name, region) in enumerate(rows[start:start + LEADERBOARD_PAGE], start + 1):
        tag = f"`{position:>2}`"
        # both names are whatever their owner typed: printed as text, never as a link, a heading or a spoiler
        who = f"**{discord.utils.escape_markdown(display)}**" + (f" · {discord.utils.escape_markdown(maimai_name)}" if maimai_name and maimai_name != display else "")
        lines.append(f"{tag} {who} · **{rating}**" + (f" ({region.upper()})" if region != "intl" else ""))
    shot = await try_render(leaderboard_image_html(guild.name, rows, date_text=today(), start=start, size=LEADERBOARD_PAGE))
    files = image_files(shot, "rasmai-leaderboard.png")
    box = cards.add(cards.card(palette.RATING, title), discord.ui.Separator())
    if shot:
        cards.image(box, *files)
        cards.footer(box, "ratings from each player's last /analyze")
    else:
        cards.listing(box, lines, after=2 + (4 if pages > 1 else 0))
        cards.footer(box, (f"page {page + 1}/{pages}" if pages > 1 else ""), f"{len(rows)} opted-in players in this server", "ratings from each player's last /analyze")
    from rasmai.bot.ui.views import paged_card

    async def draw(wanted: int):
        return await build_leaderboard(guild, owner_id, wanted)

    return None, files, paged_card(box, owner_id, page, pages, draw)


# ---------------------------------------------------------------- /settings

LAYOUT_LABELS = {"both": "Image + text", "image": "Image only", "embed": "Text only"}
CHALLENGE_LABELS = {"easy": "Easier", "balanced": "Balanced", "hard": "Challenging", "extreme": "Long shots"}
NEW_LABELS = {"any": "Expert and up", "master": "Master", "remaster": "Re:Master", "expert": "Expert", "advanced": "Advanced", "basic": "Basic"}


def settings_card(prefs: Dict[str, Any], changed: bool, user_id: str = "") -> discord.ui.LayoutView:
    if prefs.get("history"):
        status = describe_quiet_read(quiet_read_status(user_id)) if user_id else ""
        history = ("**On** - the bot reads your recent plays once a day so the per-chart history and the model check stay complete"
                   + (f"\n-# {status}" if status else ""))
    else:
        history = "**Off** - plays are recorded only when you run a command; maimai shows the last fifty, so busy weeks lose some"
    if prefs.get("notify"):
        note = "**On** - a DM when the daily read finds new bests or a moved rating" + ("" if prefs.get("history") else "\n-# needs the daily history read on to have anything to say")
    else:
        note = "**Off** - the daily read stays silent"
    box = cards.card(palette.PLAYER, "Your settings" + (" · saved" if changed else ""))
    cards.listing(cards.add(box, discord.ui.Separator()), [
        f"**Default layout**\n**{LAYOUT_LABELS.get(prefs['layout'], prefs['layout'])}**\n-# what `/analyze`, `/plan`, `/new` and `/profile` send unless you pick `output`",
        f"**Default targets**\n**{CHALLENGE_LABELS.get(prefs.get('challenge', 'balanced'), 'Balanced')}**\n-# easier: about a coin flip per target · balanced: one in four · challenging: one in six · long shots: one in ten",
        f"**Default /new difficulty**\n**{NEW_LABELS.get(prefs['new_difficulty'], prefs['new_difficulty'])}**",
        "**Open to /compare**\n" + ("**On** - anyone can compare their scores with yours" if prefs["compare"] else "**Off** - nobody can compare against you"),
        "**Server leaderboards**\n" + ("**On** - you appear on `/leaderboard` in servers you share with the bot" if prefs["leaderboard"] else "**Off** - you never appear on leaderboards"),
        f"**Daily history read**\n{history}",
        f"**Daily note**\n{note}",
        f"**Chart speeds**\n**Note {speed_label(prefs['note_speed'], NOTE_SPEEDS)} · Touch {speed_label(prefs['touch_speed'], TOUCH_SPEEDS)}**\n-# what chart videos and the site's chart viewer play at",
    ], after=2, show=8 if changed else None)       # a change stays in view, whichever setting it was
    cards.footer(box, "change any of these with the command's options · sharing and the daily read are off by default")
    return cards.wrap(box)


# ---------------------------------------------------------------- /export

def build_export(cached: CachedAnalysis, fmt: str) -> discord.File:
    a = cached.analyzer
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    if fmt == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["title", "chart_type", "difficulty", "level", "constant", "achievement", "rank", "rating",
                         "fc", "fs", "dx_score", "current_version", "plays"])
        for row in snapshot_charts(compact_snapshot(a)):
            key = (row["name"].casefold(), row["chart_type"], row["difficulty_type"])
            plays = a.play_counts.get(key, 0)
            ref = a.chart_index.get(key, row["level"], max_dx=row["max_dx"])
            writer.writerow([ref.title if ref else row["name"], row["chart_type"], row["difficulty_type"], row["level"], row["constant"],
                             row["accuracy"], rank_for(float(row["accuracy"])), row["rating"], row["fc_status"], row["fs_status"],
                             row["dx_score"], int(bool(row["is_new"])), plays if plays > 0 else ""])
        data = buffer.getvalue().encode("utf-8-sig")
        return discord.File(io.BytesIO(data), filename=f"rasmai-scores-{stamp}.csv")
    payload = compact_snapshot(a)
    payload["playCounts"] = {"|".join(k): v for k, v in a.play_counts.items() if v > 0}
    payload["recentPlays"] = list(a.recent_songs or [])
    payload["playHistory"] = load_play_history(cached.user_id)
    payload["ratingHistory"] = load_rating_history(cached.user_id)
    favorites = favorites_export(cached.user_id)
    if favorites:
        payload["favorites"] = favorites
    guesses = load_first_play_guesses(cached.user_id)
    if guesses:
        payload["firstPlayGuesses"] = guesses
    data = json.dumps(_json_safe(payload), ensure_ascii=False, indent=2).encode("utf-8")
    return discord.File(io.BytesIO(data), filename=f"rasmai-scores-{stamp}.json")


def build_kamaitachi_export(cached: CachedAnalysis) -> Tuple[discord.File, Dict[str, int]]:
    """The scores as a file Kamaitachi can import, and the counts that say what it holds and what was left out."""
    data, filename, counts = kamaitachi_file(cached)
    return discord.File(io.BytesIO(data), filename=filename), counts


def build_aquanet_export(cached: CachedAnalysis) -> Tuple[discord.File, Dict[str, int]]:
    """The bests as a file AquaNet can import, and the counts that say what it holds and what was left out."""
    data, filename, counts = aquanet_file(cached)
    return discord.File(io.BytesIO(data), filename=filename), counts
