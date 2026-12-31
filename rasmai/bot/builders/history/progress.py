from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
import asyncio
import logging

import discord
from rasmai.bot.ui import cards, palette

from rasmai.engine.insights import plan_credits, rating_forecast
from rasmai.bot.state.cache import CachedAnalysis
from rasmai.bot.ui.formatting import image_files, stamp, today
from rasmai.storage.db import load_rating_history
from rasmai.images.pages import progress_image_html

logger = logging.getLogger(__name__)


def _point_before(points: List[Dict[str, Any]], moment: datetime) -> Optional[Dict[str, Any]]:
    best = None
    for p in points:
        try:
            when = datetime.fromisoformat(str(p["recorded_at"]))
        except ValueError:
            continue
        if when <= moment:
            best = p
    return best


async def build_progress(cached: CachedAnalysis) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    from rasmai.bot.builders.results import _image
    a = cached.analyzer
    player = a.player
    points = load_rating_history(cached.user_id)
    above = discord.utils.escape_markdown(player.name)
    if len(points) < 2:
        return None, [], cards.wrap(cards.card(palette.RATING, "Progress", (
            f"Rating **{player.rating}** recorded today as your first reading. "
            "Every `/analyze` after a session adds a point - come back after your next one to see the line."), above=above))
    now = datetime.now()
    latest = points[-1]
    deltas: List[Tuple[str, str]] = []
    for label, reference in (("vs last reading", points[-2]),
                             ("vs 7 days ago", _point_before(points, now - timedelta(days=7))),
                             ("vs 30 days ago", _point_before(points, now - timedelta(days=30))),
                             ("since first", points[0])):
        if reference is None or reference is latest:
            continue
        deltas.append((label, f"{int(latest['rating']) - int(reference['rating']):+d}"))
    forecast = rating_forecast(points, now)
    outlook: List[Tuple[str, str, str]] = []
    forecast_lines: List[str] = []
    if forecast:
        pace = f"{forecast['perWeek']:+.0f} a week"
        if forecast.get("flat"):
            outlook.append(("Pace", "flat", f"over the last {forecast['spanDays']} days"))
            forecast_lines.append(f"Your rating has held flat over the last **{forecast['spanDays']}** days. "
                                  f"`/session` or `/plan` is where the next points are.")
        else:
            outlook.append(("Pace", pace, f"{forecast['perMonth']:+.0f} a month"))
            for target in forecast["targets"][:2]:
                when = datetime.fromisoformat(target["date"])
                outlook.append((str(target["rating"]), f"{when.day} {when:%b %Y}", f"about {target['days']} days at this pace"))
                forecast_lines.append(f"**{target['rating']}** around {stamp(when, 'D')} at **{pace}**")
    plan = await asyncio.to_thread(cached.plan_for, None, False, "balanced")
    if plan.steps:
        credits = plan_credits(plan)
        forecast_lines.append(f"the balanced route to **{plan.goal_rating}** is about **{credits}** credits at its odds"
                              + ("" if plan.reached else f", and covers +{plan.total} of the +{plan.needed}"))
        outlook.append((f"Road to {plan.goal_rating}", f"~{credits} credits", "the balanced route at its odds" if plan.reached else f"covers +{plan.total} of +{plan.needed}"))
    shot = await _image(cached, "progress", lambda: progress_image_html(
        points, deltas, player.name, player.avatar_base64, date_text=today(), forecast=outlook,
    ))
    files = image_files(shot, "rasmai-progress.png")
    first = points[0]
    try:
        since = stamp(datetime.fromisoformat(str(first["recorded_at"])), "D")
    except ValueError:
        since = ""
    if shot is not None:
        # the image has the line, the changes and the outlook; the reply keeps the live date and where to go from flat
        lines = [f"First reading {since}"] if since else []
        if forecast and forecast.get("flat"):
            lines.append("`/session` or `/plan` is where the next points are.")
        box = cards.card(palette.RATING, "Progress", "\n".join(lines), above=above)
        cards.add(box, discord.ui.Separator())
        cards.footer(cards.image(box, *files), "a reading is taken on every /analyze")
        return None, files, cards.wrap(box)
    summary = (f"**{latest['rating']}** now · **{int(latest['rating']) - int(first['rating']):+d}** since {since or 'the first reading'} "
                f"over **{max(0, int(latest['plays']) - int(first['plays']))}** plays · {len(points)} readings")
    box = cards.card(palette.RATING, "Progress", summary, above=above)
    rows = [f"**{label}**\n**{value}**" for label, value in deltas]
    rows.append(f"**Best-50 now**\n**{latest['best50']}** · {latest['new_total']} new + {latest['old_total']} old")
    if forecast_lines:
        rows.append("**At this pace**\n" + "\n".join(f"- {line}" for line in forecast_lines))
    cards.listing(cards.add(box, discord.ui.Separator()), rows, after=2)
    cards.footer(box, "a reading is taken on every /analyze · the line is in the image")
    return None, files, cards.wrap(box)
