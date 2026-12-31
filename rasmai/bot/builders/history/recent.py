from typing import Any, Dict, List, Optional, Tuple

import discord
from rasmai.bot.ui import cards, palette

from rasmai.bot.state.cache import CachedAnalysis, cache_get
from rasmai.bot.ui.formatting import TIER_SHORT, chart_link, image_files, level_text, stamp, today
from rasmai.bot.ui import emoji
from rasmai.bot.ui.views import PagedLayout, from_cache
from rasmai.storage.db import count_play_history
from rasmai.images.render import cover_html_factory
from rasmai.images.pages import recent_image_html, recent_pages
from rasmai.bot.builders.history.lastplay import build_lastplay, play_failed
from rasmai.bot.builders.history.plays import _day_label, _short_day, recent_plays


async def build_recent(cached: CachedAnalysis, owner_id: Optional[int] = None, page: int = 0
                       ) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    from rasmai.bot.builders.results import _image
    a = cached.analyzer
    player = a.player
    plays = recent_plays(cached)
    days: List[Tuple[str, List[Dict[str, Any]]]] = []
    for play in plays:
        if days and days[-1][0] == play["day"]:
            days[-1][1].append(play)
        else:
            days.append((play["day"], [play]))
    pbs = sum(1 for p in plays if p["pb"])
    labelled = [(_day_label(day), group) for day, group in days]
    # pages follow the image's split, so a page's fields, menu and image show the same plays; the site's download, which has
    # no owner and no buttons, gets every play on one page
    split = recent_pages(labelled) if owner_id is not None else recent_pages(labelled, max(1, len(plays)))
    pages = max(1, len(split))
    page = max(0, min(page, pages - 1))
    shown = [p for chunk in split[page] for p in chunk[1]] if split else []
    shot = None
    if plays:
        shot = await _image(cached, f"recent:{page}" if owner_id is not None else "recent:all", lambda: recent_image_html(
            split[page], player.name, cached.start_rating, player.avatar_base64, cover_html_factory(a.jacket_path), pbs, date_text=today(),
            page=page, pages=pages, total=len(plays), span=len(days),
        ))
    files = image_files(shot, "rasmai-recent.png")
    drawn = shot is not None
    above = discord.utils.escape_markdown(player.name)
    if not plays:
        return None, files, cards.wrap(cards.card(palette.LOOKUP, "Recent plays", "No recent plays on the account yet.", above=above))
    scored = [p["achievement"] for p in plays if p["achievement"] is not None]
    average = sum(scored) / len(scored) if scored else 0.0
    b50_hits = sum(1 for p in plays if p["in_b50"])
    summary = "" if drawn else (f"**{len(plays)}** plays across **{len(days)}** day{'s' if len(days) != 1 else ''} · "
                                f"**{pbs}** new best{'s' if pbs != 1 else ''} · {b50_hits} on best-50 charts · average **{average:.2f}%**")
    box = cards.card(palette.LOOKUP, "Recent plays", summary, above=above)
    cards.add(box, discord.ui.Separator())
    rows: List[str] = []
    held: List[int] = []        # plays in each row, to count what the rows left off held
    for label, group, _whole in split[page]:
        lines = []
        for p in group:
            short = TIER_SHORT.get(p["difficulty"], p["difficulty"][:3].upper())
            score = f"{p['achievement']:.4f} {emoji.rank(p['rank'], p['rank'])}" if p["achievement"] is not None else "—"
            flags = " ".join(tag for tag in ("`PB`" if p["pb"] else "", "`B50`" if p["in_b50"] else "") if tag)
            clock = stamp(p["when"], "t") if p["when"] else f"`{p['time']}`"
            if drawn:
                # the image has the play's figures and flags; the clock stays, since only here does it follow the reader's zone
                lines.append(f"{clock} {chart_link(p['title'], p['chart_type'], p['difficulty'], p.get('cover', ''), limit=16)} {short}")
                continue
            lines.append(f"{clock} {chart_link(p['title'], p['chart_type'], p['difficulty'], p.get('cover', ''), limit=16)} {flags}\n-# {short} {level_text(p['level'], p.get('constant'))} · {score}")
        name = f"{_short_day(label)} · {len(group)}"
        # with the image drawn the newest three plays stay in view and the rest of the page goes under the bar
        first = 3 if drawn and not rows else 0
        if first:
            rows.append(f"**{name}**\n" + "\n".join(lines[:first]))
            held.append(len(lines[:first]))
        # six plays to a row, so a page too long for one message loses a few plays at its end rather than a whole day
        for at in range(first, len(lines), 6):
            rows.append(f"**{name if not at else f'{_short_day(label)} · continued'}**\n" + "\n".join(lines[at:at + 6]))
            held.append(len(lines[at:at + 6]))
    server = getattr(a, "server", "")
    stored = count_play_history(cached.user_id, server)
    notes = " · ".join(filter(None, ("" if drawn else "PB = matches your current best · B50 = counts toward your rating", "" if server else "days are JST",
                                     f"{stored} plays kept in your history" if stored else "")))
    draw = from_cache(owner_id, lambda c, p: build_recent(c, owner_id, p)) if owner_id is not None else None
    view = RecentView(owner_id, shown, page, pages, draw) if owner_id is not None else cards.wrap()
    missed = sum(held[cards.listing(box, rows, after=1 + 2 + (4 if pages > 1 else 0) + 2, show=1 if drawn else None,
                                    label="More plays on this page"):])
    cards.image(box, *files)
    cards.footer(box, (f"page {page + 1}/{pages} · " if pages > 1 else "") + notes,
                 f"{missed} more play{'s' if missed != 1 else ''} not shown" if missed else "")
    if owner_id is None:
        view.add_item(box)
        return None, files, view
    cards.controls(box, *view.pager)
    if not server:      # a judgement page is maimai DX NET's; no other server hands one over
        cards.controls(box, view.menu)
    view.add_item(box)
    return None, files, view


class RecentView(PagedLayout):
    """Pages of the recent list, and a menu to open any play on the page in full, judgements and all."""

    def __init__(self, owner_id: int, plays: List[Dict[str, Any]], page: int, pages: int, draw):
        super().__init__(owner_id, page, pages, draw)
        options = []
        for p in plays[:25]:
            short = TIER_SHORT.get(p["difficulty"], p["difficulty"][:3].upper())
            score = f"{p['achievement']:.4f}% {p['rank']}" if p["achievement"] is not None else "—"
            options.append(discord.SelectOption(label=f"{p['position']}. {p['title']}"[:100], value=str(p["position"]),
                                                description=f"{short} {p['level']} · {score} · {p['day']} {p['time']}"[:100]))
        menu = discord.ui.Select(placeholder="Open a play in full: judgements and what each note type cost", options=options, )
        menu.callback = self._open(menu)
        self.menu = menu

    def _open(self, menu: discord.ui.Select):
        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            cached = cache_get(str(self.owner_id))
            if cached is None:
                await interaction.followup.send("Those results have expired - run the command again.", ephemeral=True)
                return
            try:
                _, files, view = await build_lastplay(cached, self.owner_id, int(menu.values[0]))
            except Exception as error:
                await play_failed(interaction, self.owner_id, error, "playlog detail failed")
                return
            await cards.edit(interaction, files, view)
        return callback
