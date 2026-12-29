from typing import Any, Callable, Dict, List, Optional, Tuple
import asyncio
import math

import discord

from rasmai.bot.builders.charts.index import LEVEL_PATTERN, search_titles, songs_by_key
from rasmai.bot.builders.charts.scores import score_entry
from rasmai.bot.state.cache import CachedAnalysis, cache_get
from rasmai.bot.ui import cards, palette
from rasmai.bot.ui.formatting import TIER_NAMES, TIER_SHORT, chart_link, image_files, level_text, today
from rasmai.bot.ui.views import PagedLayout, from_cache
from rasmai.engine.analysis import constant_span
from rasmai.images.pages import found_scores_image_html
from rasmai.images.render import cover_html_factory

SEARCH_PAGE = 12     # two rows of six on the image
SCORE_SORTS: Dict[str, Tuple[str, Callable[[Dict[str, Any]], Any]]] = {
    "rating": ("highest rating first", lambda row: (-row["rating"], -row["accuracy"])),
    "strongest": ("highest score first", lambda row: (-row["accuracy"], -row["rating"])),
    "weakest": ("lowest score first", lambda row: (row["accuracy"], -row["constant"])),
    "hardest": ("highest constant first", lambda row: (-row["constant"], -row["accuracy"])),
    "easiest": ("lowest constant first", lambda row: (row["constant"], -row["accuracy"])),
    "plays": ("most played first", lambda row: (-row["plays"], -row["rating"])),
    "dx": ("highest DX score first", lambda row: (-(row["dx"] / row["max_dx"] if row["max_dx"] else 0), -row["rating"])),
}
NO_LAMP = ("", "NONE")
LAMPS: Dict[str, Tuple[str, Callable[[Dict[str, Any]], bool]]] = {
    "fc": ("FC or better", lambda row: row["fc"] not in NO_LAMP),
    "ap": ("AP or better", lambda row: str(row["fc"]).startswith("AP")),
    "fdx": ("FDX or better", lambda row: str(row["fs"]).startswith("FDX")),
    "nofc": ("no FC yet", lambda row: row["fc"] in NO_LAMP),
}


def valid_level(level: str) -> bool:
    """Whether typed text is a level, a constant or a range of constants."""
    return level in LEVEL_PATTERN or constant_span(level) is not None


def find_scores(cached: CachedAnalysis, asked: Dict[str, str]) -> List[Dict[str, Any]]:
    """The player's scores that match a search, in its order.

    :param cached: The player's analysis, held in memory.
    :type cached: CachedAnalysis
    :param asked: Any of ``level`` (a level, a constant or a range of constants), ``difficulty``, ``rank``, ``lamp`` (one of ``LAMPS``),
        ``song`` and ``sort`` (one of ``SCORE_SORTS``); one left out or "" narrows nothing.
    :type asked: Dict[str, str]
    :rtype: List[Dict[str, Any]]
    """
    level, song = asked.get("level", ""), asked.get("song", "")
    span = constant_span(level) if level and level not in LEVEL_PATTERN else None
    titles = set(search_titles(song, 100)) if song else set()
    rows = []
    for key, held in songs_by_key(cached).items():
        if key[2] == "utage":
            continue
        row = score_entry(cached, key, held, int(held.rating or 0))
        if level and not (span[0] < row["constant"] < span[1] if span else str(row["level"]).strip() == level):
            continue
        if asked.get("difficulty") and row["difficulty"] != asked["difficulty"] or asked.get("rank") and row["rank"] != asked["rank"]:
            continue
        if asked.get("lamp") and not LAMPS[asked["lamp"]][1](row):
            continue
        if song and row["title"] not in titles and song.casefold() not in row["title"].casefold():
            continue
        rows.append({**row, "plays": max(0, cached.analyzer.play_counts.get(key, 0))})
    return sorted(rows, key=SCORE_SORTS[asked.get("sort") or "rating"][1])


def asked_text(asked: Dict[str, str]) -> str:
    """A search in words, not yet escaped for Discord: ``Master 13+ · SSS · FC or better``, or ``every score``."""
    tier = " ".join(filter(None, (TIER_NAMES.get(asked.get("difficulty", ""), "").title(), asked.get("level", ""))))
    song = asked.get("song", "")
    return " · ".join(filter(None, (tier, asked.get("rank", ""), LAMPS[asked["lamp"]][0] if asked.get("lamp") else "", f"“{song[:40]}”" if song else ""))) or "every score"


def _note(row: Dict[str, Any], sort: str) -> str:
    """The line under a score: its level, and what the order goes by when the tile does not show that already."""
    said = f"level {row['level']}"
    if sort == "dx" and row["max_dx"]:
        return f"{said} · {row['dx'] / row['max_dx'] * 100:.1f}% DX"
    return f"{said} · {row['plays']} play{'' if row['plays'] == 1 else 's'}" if row["plays"] else said


async def build_search(cached: CachedAnalysis, owner_id: int, asked: Dict[str, str], page: int = 0) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    """One page of the player's own scores that match a search, as an image, or in words when it can't be drawn.

    :param cached: The player's analysis, held in memory.
    :type cached: CachedAnalysis
    :param owner_id: The Discord user the buttons answer to.
    :type owner_id: int
    :param asked: The search, as `find_scores` takes it.
    :type asked: Dict[str, str]
    """
    from rasmai.bot.builders.results import _image
    player, sort = cached.analyzer.player, asked.get("sort") or "rating"
    words = asked_text(asked)
    title = discord.utils.escape_markdown(f"Your scores · {words}")
    rows = await asyncio.to_thread(find_scores, cached, asked)
    if not rows:
        return None, [], cards.notice(title, "You have no scores there. Try fewer filters.", colour=palette.LOOKUP)
    pages = math.ceil(len(rows) / SEARCH_PAGE)
    page = max(0, min(page, pages - 1))
    start = page * SEARCH_PAGE
    shown = rows[start:start + SEARCH_PAGE]
    average = sum(row["accuracy"] for row in rows) / len(rows)
    key = "search:" + "|".join(asked.get(name, "") for name in ("level", "difficulty", "rank", "lamp", "song", "sort")) + f":{page}"
    shot = await _image(cached, key, lambda: found_scores_image_html(
        [{**row, "score": row["accuracy"], "note": _note(row, sort)} for row in shown], f"Your scores, {words}", player.name, player.avatar_base64,
        cached.start_rating, SCORE_SORTS[sort][0].capitalize(), cover_html_factory(cached.analyzer.jacket_path),
        [("Scores", len(rows)), ("Average", f"{average:.4f}%"), ("Page", f"{page + 1} / {pages}")], start + 1, len(rows), today()))
    files = image_files(shot, "rasmai-scores.png")
    view = SearchView(owner_id, asked, page, pages)
    box = cards.card(palette.LOOKUP, title, "" if shot else f"{len(rows)} scores · average {average:.4f}%", above=discord.utils.escape_markdown(player.name))
    if shot:
        cards.image(box, *files)
    else:
        cards.add(box, discord.ui.Separator())
        cards.listing(box, [
            f"{number} · {chart_link(row['title'], row['chart_type'], row['difficulty'], row['cover'])} {TIER_SHORT.get(row['difficulty'], '')} "
            f"{level_text(row['level'], row['constant'])}\n-# **{row['accuracy']:.4f}** {row['rank']} · {row['rating']} · {_note(row, sort)}"
            for number, row in enumerate(shown, start + 1)], after=2 + (1 + len(view.pager) if view.pager else 0) + 2)
    cards.footer(box, f"Scores {start + 1}-{start + len(shown)} of {len(rows)}")
    cards.controls(box, *view.pager)
    cards.controls(box, view.sort_menu)
    return None, files, view.add_item(box)


class SearchView(PagedLayout):
    def __init__(self, owner_id: int, asked: Dict[str, str], page: int, pages: int):
        super().__init__(owner_id, page, pages, from_cache(owner_id, lambda cached, at: build_search(cached, owner_id, asked, at)))
        self.sort_menu = discord.ui.Select(placeholder="Sort", options=[
            discord.SelectOption(label=label.capitalize(), value=value, default=value == (asked.get("sort") or "rating")) for value, (label, _key) in SCORE_SORTS.items()])

        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            cached: Optional[CachedAnalysis] = cache_get(str(owner_id))
            if cached is None:
                await interaction.followup.send("Those results have expired - run the command again.", ephemeral=True)
                return
            _, files, view = await build_search(cached, owner_id, {**asked, "sort": self.sort_menu.values[0]})
            await cards.edit(interaction, files, view)
        self.sort_menu.callback = callback
