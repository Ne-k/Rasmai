from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote
import asyncio

import discord
from rasmai.bot.ui import cards, palette

from rasmai.bot.state.cache import CachedAnalysis
from rasmai.bot.ui.formatting import image_files, today
from rasmai.config import get_public_base_url
from rasmai.engine import wrapped as year_in
from rasmai.images.pages import wrapped_image_html
from rasmai.images.pages.wrapped import STYLES
from rasmai.images.render import cover_html_factory
from rasmai.storage.db import home_server, load_play_history, load_rating_history

DAILY_READ = "Turn on the daily read with `/settings history:True` and Rasmai keeps every play from then on."


def wrapped_data(user_id: str, cached: Optional[CachedAnalysis], year: Optional[int] = None, server: str = "",
                 name: str = "") -> Optional[Dict[str, Any]]:
    """A year of one player's stored plays, as the site and the picture read it; None for an asked year with no plays.

    :param user_id: The Discord user id.
    :param cached: The player's analysis, for titles and jackets; without it the chart database answers.
    :param year: The year asked for; None picks this year (last year during January), or the newest year with plays when that one is empty.
    :param server: A private server, or "" for the player's home.
    :param name: The player's name, when there is no analysis to read it from.
    :rtype: Optional[Dict[str, Any]]
    """
    from rasmai.bot.builders.charts import shared_index, songs_by_key, third_party_index
    side = server or home_server(user_id)
    plays = load_play_history(user_id, server=side)
    years = year_in.years_of(plays)
    now = datetime.now().date()
    if year is None:
        year = year_in.default_year(now)
        if years and year not in years:
            year = years[0]
    elif year not in years:
        return None
    index = cached.analyzer.chart_index if cached else third_party_index() if side else shared_index()
    scores = songs_by_key(cached) if cached else {}

    def chart_of(key: Tuple[str, str, str]) -> Dict[str, Any]:
        song, ref = scores.get(key), index.get(key)
        return {"title": song.shown if song else ref.title if ref else key[0], "type": key[1], "difficulty": key[2],
                "level": str((song.level if song else ref.level if ref else "") or ""),
                "constant": round(float(song.difficulty or 0) if song else ref.constant if ref else 0.0, 1),
                "cover": (song.cover_url if song else "") or (ref.cover if ref else "")}

    # the rating kept over time is the official one, so a private server's year has none
    return year_in.wrapped(plays, [] if side else load_rating_history(user_id), chart_of, year, now,
                           str(cached.analyzer.player.name or "") if cached else name)


async def build_wrapped(cached: CachedAnalysis, year: Optional[int] = None) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    from rasmai.bot.builders.results import _image
    a = cached.analyzer
    server = str(getattr(a, "server", "") or "")
    above = discord.utils.escape_markdown(str(a.player.name or ""))
    data = await asyncio.to_thread(wrapped_data, cached.user_id, cached, year, server)
    if data is None:
        plays = await asyncio.to_thread(load_play_history, cached.user_id, server=server or home_server(cached.user_id))
        held = ", ".join(map(str, year_in.years_of(plays)))
        return None, [], cards.wrap(cards.card(palette.RATING, f"Wrapped {year}", (
            f"Rasmai read no plays of yours in {year}." + (f" It has plays from {held}." if held else "")), above=above))
    title = f"Wrapped {data['year']}"
    so_far = " so far" if data["soFar"] else ""
    if not data["enough"]:
        return None, [], cards.wrap(cards.card(palette.RATING, title, (
            f"Rasmai has read **{data['plays']}** play{'' if data['plays'] == 1 else 's'} of yours in {data['year']}{so_far}, "
            f"and a look back needs at least {year_in.MIN_PLAYS}. maimai DX NET only shows your last 50 plays, "
            f"so the ones nobody read in time are gone.\n{DAILY_READ}"), above=above))
    shot = await _image(cached, f"wrapped:{data['year']}", lambda: wrapped_image_html(
        data, a.player.avatar_base64, cover_html_factory(a.jacket_path), date_text=today()))
    files = image_files(shot, f"rasmai-wrapped-{data['year']}.png")
    plays = f"**{data['plays']:,}** plays Rasmai read{so_far}, on **{data['days']:,}** day{'' if data['days'] == 1 else 's'}"
    box = cards.card(palette.RATING, title, plays, above=above)
    if shot is None:
        # the picture could not be drawn, so its figures are said here
        rows = ["**Most played**\n" + "\n".join(f"{n}. {discord.utils.escape_markdown(entry['chart']['title'])} · {entry['plays']} plays"
                                                 for n, entry in enumerate(data["top"], 1))]
        if data["rating"]:
            rows.append(f"**Rating**\n{data['rating']['from']} to {data['rating']['to']} (**{data['rating']['change']:+d}**)")
        rows.append(f"**New bests**\n**{data['newBests']}** · {data['charts']} charts played · "
                    f"{data['fullCombos']} full combos · {data['allPerfects']} all perfects")
        if data["style"] in STYLES:
            label, line = STYLES[data["style"]]
            rows.append(f"**{label}**\n{line(data)}")
        cards.listing(cards.add(box, discord.ui.Separator()), rows, after=3)
    site = get_public_base_url()
    link = f"{site}/me/wrapped/?year={data['year']}" + (f"&server={quote(server)}" if server else "")
    cards.image(box, *files)
    cards.footer(box, "only the plays Rasmai read count: maimai DX NET shows your last 50", "days are JST" if not server else "")
    cards.controls(box, discord.ui.Button(label="Open the full story", style=discord.ButtonStyle.link, url=link))
    return None, files, cards.wrap(box)
