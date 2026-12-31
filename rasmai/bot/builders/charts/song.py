from typing import Any, Dict, List, Optional, Tuple
import discord
from rasmai.bot.ui import cards, palette
from rasmai.bot.ui.components import MEDIUM
import asyncio
import logging

from rasmai.engine.analysis import ChartRef, loose_title
from rasmai.bot.state import cohort as cohort_state
from rasmai.bot.state.cache import CachedAnalysis
from rasmai.bot.ui.formatting import TIER_NAMES, chart_link, image_files
from rasmai.scraping import wiki
from rasmai.config import WIKI_VIDEOS
from rasmai.storage.db import scores_elsewhere
from rasmai.bot.builders.charts.index import (
    chart_designer, charts_for, jacket_file, resolve_title, shared_index, song_record, version_name,
)
from rasmai.bot.builders.charts.ladder import IN_BEST, _cutoffs, _version_label, chart_ladder, prediction_for
from rasmai.bot.builders.charts.details import _chart_credit, _note_split, _pattern_text, _song_chart_line, unlock_text
from rasmai.bot.builders.charts.page import _default_page, _page_texts, difficulty_page, ensure_play_counts, last_play
from rasmai.bot.builders.charts.rows import _chart_rows, _song_card

logger = logging.getLogger(__name__)


def _title_link(title: str, ref: ChartRef) -> str:
    """The song's whole title, linked to the chart's page on the site, as a card's heading."""
    return chart_link(title, ref.chart_type, ref.difficulty, ref.cover, limit=len(title))


def _resolve_song(cached: Optional[CachedAnalysis], query: str) -> Tuple[Optional[str], List[ChartRef], Optional[discord.ui.LayoutView]]:
    """Title and charts for a query, or the notice that says why there are none.

    :param cached: The player's analysis, held in memory.
    :type cached: Optional[CachedAnalysis]
    :param query: What the player typed.
    :type query: str
    :rtype: Tuple[Optional[str], List[ChartRef], Optional[discord.ui.LayoutView]]
    """
    index = cached.analyzer.chart_index if cached else shared_index()
    title = resolve_title(query, index)
    if not title:
        mine = [s for s in (cached.analyzer.songs if cached else []) if str(s.name).casefold() == str(query).casefold()]
        if mine:
            scores = ", ".join(f"{str(s.difficulty_type).title()} {s.level} at {float(s.accuracy):.4f}%" for s in mine)
            return None, [], cards.notice(
                f"{discord.utils.escape_markdown(str(mine[0].name))} is not in the chart database yet",
                "It is a new song. The database refreshes itself within a day of a read that meets it; the jacket, "
                "constants and this page arrive with it. Until then your score counts with a constant taken from the middle of its level.",
                hint=f"yours: {scores}")
        # the query is shown in a card, where a mention in it would ping
        return None, [], cards.notice("No song found", f"Nothing in the chart database matches **{discord.utils.escape_markdown(discord.utils.escape_mentions(str(query)))}**. "
                                                       "Try part of the title, or its reading in romaji.")
    refs = charts_for(title, index)
    if not refs:
        return title, [], cards.notice(discord.utils.escape_markdown(title), "The database lists this title but no playable charts.")
    return title, refs, None


def _elsewhere_text(cached: Optional[CachedAnalysis], ref: ChartRef) -> str:
    """The player's best on this chart on every other server, or "" with none.

    :param cached: The player's analysis, held in memory.
    :type cached: Optional[CachedAnalysis]
    :param ref: The chart being shown.
    :type ref: ChartRef
    :rtype: str
    """
    if cached is None:
        return ""
    a = cached.analyzer
    own = a.chart_index.own_name(ref)
    names = {own} if own else {ref.key[0], a._normalize_official_song_name(ref.title).casefold()}
    keys = {"|".join((name, *ref.key[1:])) for name in names}
    best = {}
    for row in scores_elsewhere(cached.user_id, getattr(a, "server", ""), sorted(keys)):       # best first
        best.setdefault(row["server"], row["best"])
    return "**On other servers**\n" + " · ".join(f"{discord.utils.escape_markdown(name) if name else 'Official'} **{score:.4f}%**"
                                                 for name, score in best.items()) if best else ""


async def build_song(cached: Optional[CachedAnalysis], query: str, page: Optional[int] = None,
                     owner_id: Optional[int] = None, difficulty: Optional[str] = None
                     ) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    """One page per chart of the song, with buttons to move between them; the picture shows them all.

    `difficulty` opens straight at that tier; otherwise the page is the chart that matters most. With the picture drawn, the
    card keeps what the picture does not show: the last play, the patterns, the unlock notes; without it, every figure.

    :param cached: The player's analysis, held in memory.
    :type cached: Optional[CachedAnalysis]
    :param query: What the player typed.
    :type query: str
    :param page: Which page to show, counting from zero.
    :type page: Optional[int]
    :param owner_id: The Discord user the components answer to.
    :type owner_id: Optional[int]
    :param difficulty: The difficulty tier, such as ``"master"``.
    :type difficulty: Optional[str]
    :rtype: Tuple[None, List[discord.File], discord.ui.LayoutView]
    """
    from rasmai.bot.builders.charts.views import SongView
    title, refs, problem = _resolve_song(cached, query)
    if problem is not None:
        return None, [], problem
    await ensure_play_counts(cached, refs)
    rows = _chart_rows(cached, refs)
    if page is None and difficulty:
        page = difficulty_page(refs, rows, difficulty)
    page = _default_page(rows) if page is None else max(0, min(page, len(refs) - 1))
    ref, row = refs[page], rows[page]
    play = last_play(cached, ref) if row.get("played") else None
    detail = None
    if play and play.get("idx"):
        from rasmai.bot.builders.history import play_detail
        try:
            detail = await asyncio.to_thread(play_detail, cached, play["idx"])
        except Exception as error:      # the judgement page is a bonus here; the chart page stands without it
            from rasmai.errors import expected
            (logger.info if expected(error) else logger.exception)("last play detail skipped for %s: %s", title, error)

    # how often players clear it, once enough have played it; the first call after a restart builds the cohort, so not on the loop
    observed = await asyncio.to_thread(cohort_state.observed_line, ref.key)
    tier = TIER_NAMES.get(ref.difficulty, ref.difficulty.upper())
    name = f"{tier} {ref.level} · {ref.chart_type.upper()}"
    flags = ("" if ref.intl or ref.deleted else " · **Japan only**") + (" · **removed from the game**" if ref.deleted else "")
    extra = _note_split(ref) + _chart_credit(ref) + (f"\n-# {observed}" if observed else "")
    # the card's own lines about the chart it opens on, and a note count on every row
    row["about"] = [f"{tier} {ref.level} {ref.chart_type.upper()}", *(() if ref.intl or ref.deleted else ("Japan only",)),
                    *(("removed from the game",) if ref.deleted else ()), *filter(None, extra.replace("**", "").split("\n-# "))]
    if cached and not row["played"] and cached.analyzer.play_profile:
        usual = cached.analyzer.play_profile.expected_for(ref.constant, ref.difficulty)
        if usual:
            row["about"].append(f"you'd usually land ~{usual:.1f}% here")
    for other, shown in zip(refs, rows):
        shown["notes"] = other.notes

    forecast = prediction_for(cached, ref, row)
    if forecast:
        forecast_parts = [f"a good run: about {forecast['expected']:.2f}% {forecast['rank']} ({forecast['low']:.1f} to {forecast['high']:.1f})"]
        if forecast.get("new_best") is not None:
            forecast_parts.append(f"{forecast['new_best'] * 100:.0f}% odds of a new best")
        else:
            forecast_parts.append("first pass, judged from how you play this level")
        if abs(forecast.get("tier_offset", 0.0)) >= 0.5:
            forecast_parts.append(f"your {tier.title()} runs sit {forecast['tier_offset']:+.1f} against your curve")
    else:
        forecast_parts = []
    shot = await _song_card(cached, title, refs, rows, highlight=f"{ref.chart_type} {ref.difficulty}",
                            ladder=chart_ladder(cached, ref, row), ladder_label=f"{tier} {ref.level}",
                            forecast=forecast_parts)
    drawn = shot is not None
    said = [] if drawn else [f"**{name}**\nconst **{ref.constant:.1f}**" + (f" · {ref.notes:,} notes" if ref.notes else "") + flags + extra]
    said += _page_texts(cached, ref, row, play, detail, drawn)
    said.append(await asyncio.to_thread(_elsewhere_text, cached, ref))
    said.append(_pattern_text(cached, ref))
    page_info = await song_page(title, refs)
    videos = page_info["videos"]
    unlock = unlock_text(page_info, cached)
    said = [text for text in said if text]

    files = image_files(shot, "rasmai-song.png")
    thumb = jacket_file(cached, ref.cover)
    if thumb:
        files.append(thumb)
    footer = "constants from otoge-db" if drawn else f"chart {page + 1} of {len(refs)} · constants from otoge-db"
    if cached and not drawn:
        footer += f" · your cutoffs {_cutoffs(cached)}"
    if (ref.chart_type, ref.difficulty) in videos:
        footer += " · video via SilentBlue RemyWiki"
    view = SongView(owner_id, title, refs, rows, page, videos=videos, last_play=play["position"] if play else None,
                    region=getattr(cached, "region", "intl")) if owner_id is not None else None
    # beside the picture, which shows the jacket too, the heading is one line and a large thumbnail would stand taller than it
    box = cards.card(palette.difficulty(ref.difficulty), _title_link(title, ref),
                     "" if drawn else f"{ref.artist}\n{ref.genre} · {_version_label(cached, ref)}",
                     thumbnail=f"attachment://{thumb.filename}" if thumb else "", size=MEDIUM if drawn else 0)
    # after the texts: the unlock notes and what folds them, the picture, the footer and its line, and the buttons
    cards.listing(cards.add(box, discord.ui.Separator() if said or unlock else None), said, after=(2 if unlock else 0) + 3 + (view.cost if view else 0))
    # how to unlock a song matters until it has been played, so it starts open only for a player who has not
    cards.fold(box, "How to unlock", unlock, expanded=not any(shown.get("played") for shown in rows))
    cards.footer(cards.image(box, "rasmai-song.png" if shot else None), footer, view.HINT if view else "")
    return None, files, view.place(box) if view else cards.wrap(box)


EMPTY_PAGE: Dict[str, Any] = {"page": "", "videos": {}, "unlock": []}


async def song_page(title: str, refs: List[ChartRef]) -> Dict[str, Any]:
    """What the wiki holds for the song (chart videos, unlock notes), within a short wait; a slow first fetch finishes in the background and is cached.

    :param title: The song title.
    :type title: str
    :param refs: Every chart the song has.
    :type refs: List[ChartRef]
    :rtype: Dict[str, Any]
    """
    if not WIKI_VIDEOS or not refs:
        return dict(EMPTY_PAGE)
    record = song_record(title)
    reading = str(record.get("alt_title", "") or "")
    types = [ref.chart_type for ref in refs]
    artist = str(record.get("artist", "") or "")
    task = asyncio.ensure_future(asyncio.to_thread(wiki.lookup_page, title, reading, artist, types))
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=8.0)
    except asyncio.TimeoutError:
        return dict(EMPTY_PAGE)
    except Exception as error:      # a wiki hiccup must never break /chart
        logger.info("wiki lookup failed for %r: %s", title, error)
        return dict(EMPTY_PAGE)


async def song_videos(title: str, refs: List[ChartRef]) -> Dict[Tuple[str, str], str]:
    return (await song_page(title, refs))["videos"]


async def build_song_details(cached: Optional[CachedAnalysis], query: str, owner_id: Optional[int] = None
                             ) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    """The song itself: who made it, when it landed, and every chart it has, with your scores where they exist. With the
    picture drawn, the card is the unlock notes over a button for each chart; without it, every figure.

    :param cached: The player's analysis, held in memory.
    :type cached: Optional[CachedAnalysis]
    :param query: What the player typed.
    :type query: str
    :param owner_id: The Discord user the components answer to.
    :type owner_id: Optional[int]
    :rtype: Tuple[None, List[discord.File], discord.ui.LayoutView]
    """
    from rasmai.bot.builders.charts.views import SongDetailsView, row_cost
    title, refs, problem = _resolve_song(cached, query)
    if problem is not None:
        return None, [], problem
    first = refs[0]
    record = song_record(title, first)
    await ensure_play_counts(cached, refs)
    rows = _chart_rows(cached, refs)

    reading = str(record.get("alt_title", "") or "").strip()
    facts: List[str] = []
    if reading and loose_title(reading) != loose_title(title):
        facts.append(reading)
    facts.append(first.genre or "genre unknown")
    bpm = str(record.get("bpm", "") or "").strip()
    if bpm:
        facts.append(f"BPM {bpm}")
    version = version_name(record) or _version_label(cached, first)
    if version:
        facts.append(version)
    if cached and cached.analyzer.current_version and first.version == cached.analyzer.current_version:
        facts.append("current version")
    if not first.intl and not first.deleted:
        facts.append("not on the international version")
    if first.deleted:
        facts.append("removed from the game")
    played = [r for r in rows if r.get("played")]
    for ref, row in zip(refs, rows):
        row.update(notes=ref.notes, designer=chart_designer(record, ref))
    # the card takes what the description says, less the genre and version it prints already
    shot = await _song_card(cached, title, refs, rows, eyebrow="Song lookup", version=version_name(record),
                            facts=[f for f in facts if f not in (first.genre or "genre unknown", version)])
    drawn = shot is not None
    page_info = await song_page(title, refs)
    videos = page_info["videos"]
    wiki_url = str(record.get("wiki_url", "") or "").strip()
    view = SongDetailsView(owner_id, title, refs, rows, official=videos.get(("", "official")), wiki_url=wiki_url,
                           region=getattr(cached, "region", "intl")) if owner_id is not None else None
    both_types = len({ref.chart_type for ref in refs}) > 1
    # the picture has a row for every chart, so under it the charts are their buttons alone, in rows under the card
    lines = [] if drawn and view else [
        _song_chart_line(ref, row, chart_designer(record, ref), stats=not drawn, kind=ref.chart_type.upper() if both_types else "")
        for ref, row in zip(refs, rows)]
    said: List[str] = []
    if not cached:
        said.append("**You**\n-# /login to see your scores here")
    elif not drawn:     # the picture's header counts the charts played and names the best rating
        if played:
            best = max(played, key=lambda r: r["rating"])
            summary = f"**{len(played)}** of {len(rows)} charts played · best rating **{best['rating']}** on {TIER_NAMES.get(best['difficulty'], best['difficulty'].upper())}"
            if cached.analyzer.best50 is not None:
                inside = sum(1 for r in played if r.get("note") == IN_BEST)
                if inside:
                    summary += f" · {inside} {IN_BEST}"
        else:
            summary = "none of its charts played yet"
        said.append(f"**You**\n{summary}")
    unlock = unlock_text(page_info, cached)
    said = [text for text in said if text]
    footer = "levels, constants and note counts from otoge-db · title links to the dashboard"
    if videos.get(("", "official")) or page_info.get("unlock"):
        footer += " · video and unlock notes via SilentBlue RemyWiki"

    files = image_files(shot, "rasmai-song.png")
    thumb = jacket_file(cached, first.cover)
    if thumb:
        files.append(thumb)
    box = cards.card(palette.difficulty(max(refs, key=lambda r: r.constant).difficulty), _title_link(title, first),
                     "" if drawn else f"{first.artist or 'artist unknown'}\n{' · '.join(facts)}",
                     thumbnail=f"attachment://{thumb.filename}" if thumb else "")
    if lines or said or unlock:       # the footer brings its own line
        cards.add(box, discord.ui.Separator())
    # after the rows: the unlock notes and what folds them, the picture, the footer and its line, and the row of links
    after = (2 if unlock else 0) + (1 if shot else 0) + 2 + (1 + len(view.links) if view else 0)
    # each chart's button sits beside its row, three components a row, and a bar over the later ones is one more; a song with more
    # charts than that leaves room for keeps them in rows under the card
    beside = view is not None and bool(lines) and sum(1 for _ in box.walk_children()) + 3 * len(lines) + len(said) + 1 + after < cards.COMPONENTS_MAX
    if view is not None and not beside:
        after += row_cost(view.openers)
    cards.listing(box, [(line, view.openers[at] if beside else None) for at, line in enumerate(lines)] + said, after=after)
    cards.fold(box, "How to unlock", unlock, expanded=not played)
    cards.footer(cards.image(box, "rasmai-song.png" if shot else None), footer)
    if view is None:
        return None, files, cards.wrap(box)
    cards.controls(box, *([] if beside else view.openers))
    cards.controls(box, *view.links)
    return None, files, view.add_item(box)
