from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
import discord
from rasmai.bot.ui import cards, palette
from rasmai.bot.ui.components import MEDIUM
import asyncio

from rasmai.engine.analysis import ChartRef, calculate_rating, has_ap_bonus, rank_for
from rasmai.scraping import dxdata
from rasmai.bot.state.cache import CachedAnalysis
from rasmai.bot.ui.formatting import TIER_NAMES, image_files, stamp, today
from rasmai.bot.state.snapshots import chart_key
from rasmai.storage.db import load_chart_scores
from rasmai.images.cards import history_card_html
from rasmai.bot.ui import emoji
from rasmai.bot.core import try_render
from rasmai.images.render import cover_html_factory
from rasmai.bot.builders.charts.index import charts_for, jacket_file, song_for_chart, songs_by_loose_key
from rasmai.bot.builders.charts.page import last_play
from rasmai.bot.builders.charts.rows import _chart_rows
from rasmai.bot.builders.charts.song import _title_link, song_videos


def _history_points(cached: CachedAnalysis, ref: ChartRef) -> List[Dict[str, Any]]:
    """Stored scores for a chart, under both the database's and the scraped spelling of its title.

    :param cached: The player's analysis, held in memory.
    :type cached: CachedAnalysis
    :param ref: The chart being shown.
    :type ref: ChartRef
    :rtype: List[Dict[str, Any]]
    """
    index = cached.analyzer.chart_index
    keys = {"|".join(index.stored_as(ref.key, ref))} | (set() if index.own_name(ref) else {"|".join(ref.key)})
    song = song_for_chart(songs_by_loose_key(cached), ref)
    if song is not None:
        keys.add("|".join(chart_key(song)))
    points = []
    seen = set()
    for row in load_chart_scores(cached.user_id, sorted(keys), getattr(cached.analyzer, "server", "")):
        try:
            when = datetime.fromisoformat(str(row["played_at"]))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.astimezone()
        mark = (when.strftime("%Y-%m-%d %H:%M"), round(float(row["achievement"]), 4))
        if mark in seen:
            continue
        seen.add(mark)
        # a constant revised since then: the play scored against the number of its day, not today's
        constant = dxdata.constant_at(ref.title, ref.chart_type, ref.difficulty, when, cached.region) or ref.constant
        points.append({"when": when, "achievement": float(row["achievement"]), "dx": int(row["dx_score"] or 0),
                       "fc": row["fc"], "fs": row["fs"], "source": row["source"],
                       "constant": constant})
    points.sort(key=lambda p: p["when"])
    ap = False
    for point in points:
        ap = ap or has_ap_bonus(point["fc"])      # the lamp stays from the run that earned it
        point["rating"] = calculate_rating(point["constant"], point["achievement"], ap)
    return points


async def build_song_history(cached: Optional[CachedAnalysis], title: str, page: int, owner_id: Optional[int]
                             ) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    """Every score the bot has seen for one chart of a song, as a graph and a few numbers. With the graph drawn its tiles
    carry the numbers, and the card keeps how long ago the newest score landed; without it, every figure.

    :param cached: The player's analysis, held in memory.
    :type cached: Optional[CachedAnalysis]
    :param title: The song title.
    :type title: str
    :param page: Which page to show, counting from zero.
    :type page: int
    :param owner_id: The Discord user the components answer to.
    :type owner_id: Optional[int]
    :rtype: Tuple[None, List[discord.File], discord.ui.LayoutView]
    """
    from rasmai.bot.builders.charts.views import SongView
    if cached is None:
        return None, [], cards.notice(discord.utils.escape_markdown(title), "Run `/analyze` first so there is an account to read history for.")
    refs = charts_for(title, cached.analyzer.chart_index)
    if not refs:
        return None, [], cards.notice(discord.utils.escape_markdown(title), "The database lists this title but no playable charts.")
    rows = _chart_rows(cached, refs)
    page = max(0, min(page or 0, len(refs) - 1))
    ref = refs[page]
    points = await asyncio.to_thread(_history_points, cached, ref)
    player = cached.analyzer.player

    key = f"history:{title}:{page}:{len(points)}"
    if cached.images.get(key) is None:
        html = await asyncio.to_thread(history_card_html, title, ref.difficulty, ref.level, ref.chart_type, ref.cover,
                                       cover_html_factory(cached.analyzer.jacket_path), points, player.name,
                                       player.avatar_base64, today(), ref.constant)
        cached.images[key] = await try_render(html)
    shot = cached.images.get(key)

    was = points[0]["constant"] if points else ref.constant
    said: List[str] = []
    subtext = ""
    if not shot:
        said.append(f"**{TIER_NAMES.get(ref.difficulty, ref.difficulty.upper())} {ref.level} · {ref.chart_type.upper()}**\n"
                    f"const **{ref.constant:.1f}**" + (f" · {was:.1f} when first recorded" if abs(was - ref.constant) >= 0.05 else ""))
    if points and shot:
        # the picture's tiles carry the figures; how long ago is the one thing only Discord can say
        subtext = f"latest score {stamp(points[-1]['when'], 'R')}"
    elif points:
        values = [p["achievement"] for p in points]
        best = max(values)
        plays = [p for p in points if p["source"] != "best"]
        latest = points[-1]
        first = points[0]
        said.append(f"**Best**\n**{best:.4f}%** {emoji.rank(rank_for(best), rank_for(best))}")
        said.append(f"**Latest**\n**{latest['achievement']:.4f}%** {stamp(latest['when'], 'R')}")
        said.append(f"**Since**\n{first['achievement']:.4f}% {stamp(first['when'], 'D')}\n-# {best - first['achievement']:+.4f} to your best")
        if plays:
            recent = plays[-5:]
            average = sum(p["achievement"] for p in recent) / len(recent)
            said.append(f"**Plays seen**\n**{len(plays)}** · last {len(recent)} average **{average:.4f}%**")
        said.append(f"**Points**\n**{len(points)}** recorded")
    else:
        said.append("No scores recorded for this chart yet. History builds up from every analysis and from "
                    "the plays in your recent list, so it fills in as you play and run commands.")

    files = image_files(shot, "rasmai-history.png")
    thumb = jacket_file(cached, ref.cover)
    if thumb:
        files.append(thumb)
    newest = last_play(cached, ref)
    view = SongView(owner_id, title, refs, rows, page, history=True, videos=await song_videos(title, refs),
                    last_play=newest["position"] if newest else None, region=getattr(cached, "region", "intl")) if owner_id is not None else None
    box = cards.card(palette.difficulty(ref.difficulty), f"{_title_link(title, ref)} · score history", subtext,
                     thumbnail=f"attachment://{thumb.filename}" if thumb else "", size=MEDIUM)
    # after the texts: the graph, the footer and its line, and the buttons
    cards.listing(cards.add(box, discord.ui.Separator() if said else None), said, after=3 + (view.cost if view else 0))
    cards.image(box, "rasmai-history.png" if shot else None)
    cards.footer(box, "" if shot else f"chart {page + 1} of {len(refs)} · a point per play seen and per best that moved", view.HINT if view else "")
    return None, files, view.place(box) if view else cards.wrap(box)
