from typing import Any, Dict, List, Tuple
import math
import re
import discord
from rasmai.bot.ui import cards, palette

from rasmai.engine.analysis import DIFFICULTY_ORDER, rank_for
from rasmai.bot.state.cache import CachedAnalysis
from rasmai.bot.ui.formatting import TIER_SHORT, chart_link, image_files, today
from rasmai.bot.ui.views import PagedLayout, from_cache
from rasmai.web.links import chart_url
from rasmai.images.render import cover_html_factory
from rasmai.images.pages import level_image_html
from rasmai.bot.builders.charts.index import loose_key, songs_by_key, songs_by_loose_key
from rasmai.bot.builders.charts.ladder import entry_note


LEVEL_SORTS = {"weakest": "weakest first", "strongest": "strongest first", "unplayed": "unplayed first", "rating": "highest rating first"}


LEVEL_PAGE = 9      # a row with its button is three components: nine, the pager and the menu fill a card


def is_constant(level: str) -> bool:
    """Whether a level as typed is a constant like ``13.8`` rather than a level like ``13+``."""
    return bool(re.fullmatch(r"\d{1,2}\.\d", level.strip()))


def level_rows(cached: CachedAnalysis, level: str, sort: str) -> List[Dict[str, Any]]:
    a = cached.analyzer
    by_key = songs_by_key(cached)
    rows: List[Dict[str, Any]] = []
    seen = set()
    constant = float(level) if is_constant(level) else None

    def at_level(shown: Any, value: float) -> bool:
        return abs(value - constant) < 0.05 if constant is not None else str(shown or "").strip() == level

    for key, song in by_key.items():
        ref = a.chart_index.get(key)
        if not at_level(song.level, float(song.difficulty or (ref.constant if ref else 0))) or str(song.difficulty_type).lower() == "utage":
            continue
        ref = a.chart_index.get(key)
        seen.add(key)
        rows.append({
            "title": song.name, "difficulty": key[2], "chart_type": key[1], "level": level,
            "constant": float(song.difficulty or (ref.constant if ref else 0)),
            "accuracy": float(song.accuracy or 0), "rank": song.current_rank or rank_for(float(song.accuracy or 0)),
            "rating": int(song.rating or 0), "fc": song.fc_status, "fs": song.fs_status, "unplayed": False,
            "cover": song.cover_url or (ref.cover if ref else ""),
            "note": entry_note(cached, ref, song) if ref else "",
        })
    played_loose = set(songs_by_loose_key(cached))
    for ref in a.chart_index.values():
        if not at_level(ref.level, ref.constant) or ref.difficulty not in DIFFICULTY_ORDER:
            continue
        if ref.key in seen or loose_key(ref.title, ref.chart_type, ref.difficulty) in played_loose:
            continue
        if not a.chart_index.playable(ref):
            continue
        rows.append({
            "title": ref.title, "difficulty": ref.difficulty, "chart_type": ref.chart_type, "level": level,
            "constant": ref.constant, "accuracy": 0.0, "rank": "", "rating": 0, "fc": "", "fs": "",
            "unplayed": True, "cover": ref.cover, "note": entry_note(cached, ref, None),
        })
    if sort == "unplayed":
        rows.sort(key=lambda r: (not r["unplayed"], r["accuracy"], -r["constant"]))
    elif sort == "rating":
        rows.sort(key=lambda r: (r["unplayed"], -r["rating"], -r["accuracy"]))
    elif sort == "strongest":
        rows.sort(key=lambda r: (r["unplayed"], -r["accuracy"], -r["constant"]))
    else:
        rows.sort(key=lambda r: (r["unplayed"], r["accuracy"], -r["constant"]))
    return rows


async def build_level(cached: CachedAnalysis, owner_id: int, level: str, sort: str, page: int) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    from rasmai.bot.builders.results import _image
    a = cached.analyzer
    player = a.player
    level = level.strip()
    sort = sort if sort in LEVEL_SORTS else "weakest"
    rows = level_rows(cached, level, sort)
    pages = max(1, math.ceil(len(rows) / LEVEL_PAGE))
    page = max(0, min(page, pages - 1))
    played = sum(1 for r in rows if not r["unplayed"])
    shot = None
    if rows:
        # the image carries this page's charts as big cards, so it is drawn again on every page turn
        shot = await _image(cached, f"level:{level}:{sort}:{page}", lambda: level_image_html(
            rows[page * LEVEL_PAGE:(page + 1) * LEVEL_PAGE], level, LEVEL_SORTS[sort], player.name, cached.start_rating,
            player.avatar_base64, cover_html_factory(a.jacket_path), len(rows), played, start=page * LEVEL_PAGE + 1, date_text=today(),
            page=page + 1, pages=pages,
        ))
    files = image_files(shot, "rasmai-level.png")
    drawn = shot is not None
    title = f"{'Constant' if is_constant(level) else 'Level'} {level} · {LEVEL_SORTS[sort]}"
    if not rows:
        return None, files, cards.notice(title, f"No charts at {level} in the database. Levels look like `13` or `13+`, constants like `13.8`.",
                                         colour=palette.LOOKUP)
    view = LevelView(owner_id, level, sort, page, pages)
    shown = []
    for index, r in enumerate(rows[page * LEVEL_PAGE:(page + 1) * LEVEL_PAGE], page * LEVEL_PAGE + 1):
        short = TIER_SHORT.get(r["difficulty"], r["difficulty"][:3].upper())
        head = f"{index} · {chart_link(r['title'], r['chart_type'], r['difficulty'], r.get('cover', ''))} {short} {r['chart_type'].upper()}"
        # the image's cards carry each chart's figures under the same number
        if drawn:
            words = head
        elif r["unplayed"]:
            words = f"{head}\n-# never played · const {r['constant']:.1f}"
        else:
            words = f"{head}\n-# {r['constant']:.1f} · **{r['accuracy']:.4f}** {r['rank']} · {r['rating']} · {r['note']}"
        shown.append((words, discord.ui.Button(label="Song", url=chart_url(r["title"], r["chart_type"], r["difficulty"], r.get("cover", "")))))
    box = cards.card(palette.LOOKUP, title, f"**{played}** of **{len(rows)}** charts played" + (f" · {len(rows) - played} never played" if len(rows) > played else ""),
                     above=discord.utils.escape_markdown(player.name))
    # after the rows: the image, the footer and its line, the pager's row and the menu's
    # the image shows the page, so under it the card keeps the first three rows
    cards.listing(cards.add(box, discord.ui.Separator()), shown[:3] if drawn else shown, after=(1 if shot else 0) + 2 + (1 + len(view.pager) if view.pager else 0) + 2)
    cards.image(box, "rasmai-level.png" if shot else None)
    cards.footer(box, f"Charts {page * LEVEL_PAGE + 1}-{min((page + 1) * LEVEL_PAGE, len(rows))} of {len(rows)}")
    cards.controls(box, *view.pager)
    cards.controls(box, view.sort_menu)
    return None, files, view.add_item(box)


class LevelView(PagedLayout):
    def __init__(self, owner_id: int, level: str, sort: str, page: int, pages: int):
        super().__init__(owner_id, page, pages, from_cache(owner_id, lambda cached, at: build_level(cached, owner_id, level, sort, at)))
        self.level, self.sort = level, sort
        self.sort_menu = discord.ui.Select(placeholder="Sort", options=[
            discord.SelectOption(label=label.capitalize(), value=value, default=value == sort) for value, label in LEVEL_SORTS.items()
        ])
        self.sort_menu.callback = self._sort

    async def _sort(self, interaction: discord.Interaction) -> None:
        from rasmai.bot.state.cache import cache_get
        await interaction.response.defer()
        cached = cache_get(str(self.owner_id))
        if cached is None:
            await interaction.followup.send("Those results have expired - run the command again.", ephemeral=True)
            return
        _, files, view = await build_level(cached, self.owner_id, self.level, self.sort_menu.values[0], 0)
        await cards.edit(interaction, files, view)
        view.message = self.message
