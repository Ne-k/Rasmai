from datetime import datetime
from typing import List, Optional, Tuple
import asyncio
import re
import discord
from rasmai.bot.ui import cards, palette

from rasmai.engine import analysis, insights
from rasmai.images import posters
from rasmai.bot.state.cache import CachedAnalysis
from rasmai.bot.state.snapshots import moved_by_recent
from rasmai.bot.core import try_render
from rasmai.bot.ui.formatting import (
    stamp, today,
    chart_link, TIER_NAMES, TIER_SHORT, _fit, format_picks_markdown,
    format_plan_markdown, format_plan_verdict, format_try_markdown, image_files, level_text, profile_text, progress_bar,
)
from rasmai.images.render import cover_html_factory, generate_poster_html
from rasmai.storage.db import load_judgements, since_last_look
from rasmai.engine.judgements import judgement_profile
from rasmai.bot.builders.traits import judgement_summary


async def _image(cached: CachedAnalysis, key: str, html_factory) -> Optional[bytes]:
    if key not in cached.images:
        cached.images[key] = await try_render(await asyncio.to_thread(html_factory))
    return cached.images[key]


# the most text one run of links takes, so the rest of a card's words still fit in the message
RUN_ROOM = 1200


def _card(colour: discord.Colour, title: str, player, subtext: str = "") -> discord.ui.Container:
    return cards.card(colour, title, subtext, above=discord.utils.escape_markdown(str(player.name or "")))


def _own(files: List[discord.File]) -> int:
    """The components a results card adds under its list: the line over the footer, the footer, and the picture when it has one."""
    return 2 + bool(files)


def _run(name: str, lines: List[str], room: int = RUN_ROOM) -> str:
    """Link lines as one run under a bold name, each cut back to what leads up to its link: its number. Beside a poster that
    shows the rest, a run reads across the card; a link that would take it past `room` is left off whole, never cut in two."""
    # a number padded to line up down a column has nothing to line up with in a run
    links = [re.sub(r"^` +", "`", match.group(0)) for match in (re.match(r".*?\]\([^)]*\)", line) for line in lines) if match]
    block = f"**{name}**\n"
    for at, link in enumerate(links):
        if len(block) + len(link) + 3 > room:
            break
        block += (" · " if at else "") + link
    return block if links else ""


def _entries(markdown: str) -> List[str]:
    """A formatted list split back into its entries: each a numbered line, and the small line under it when it has one."""
    return re.split(r"\n(?=`)", markdown) if markdown else []


def _open(title: str, chart_type: str, difficulty: str, cover: str) -> discord.ui.Button:
    from rasmai.web.links import chart_url
    return discord.ui.Button(label="Open", style=discord.ButtonStyle.link, url=chart_url(title, chart_type, difficulty, cover))


def since_last_line(cached: CachedAnalysis) -> str:
    """One small line under the headline: rating change, plays and new bests since the previous read that differed.

    :param cached: The player's analysis, held in memory.
    :type cached: CachedAnalysis
    :rtype: str
    """
    player = cached.analyzer.player
    try:
        moved = since_last_look(cached.user_id, int(player.rating or 0), int(player.total_play_count or 0))
    except Exception:
        return ""
    if not moved or (not moved["plays"] and not moved["ratingDelta"]):
        return ""
    try:
        when = stamp(datetime.fromisoformat(moved["since"]), "R")
    except ValueError:
        when = "last time"
    bits = [f"rating {moved['ratingDelta']:+}" if moved["ratingDelta"] else "rating unchanged"]
    if moved["plays"]:
        bits.append(f"{moved['plays']} play{'s' if moved['plays'] != 1 else ''}")
    if moved["newBests"]:
        bits.append(f"{moved['newBests']} new best{'s' if moved['newBests'] != 1 else ''}")
    return f"since {when}: " + " · ".join(bits)


async def build_analyze(cached: CachedAnalysis, challenge: str = "balanced", level: Optional[str] = None,
                        text_only: bool = False, after: int = 0) -> Tuple[discord.ui.Container, List[discord.File]]:
    """The picks, as a poster and the card around it. Either way the first six picks are rows with their chart's link beside
    them. With the poster drawn, the route is a run of links numbered as the poster's steps; without one (`text_only`, or a
    render that failed) the card carries every figure. `after` is the components the controls put under the card will take."""
    a = cached.analyzer
    player = a.player
    scope = analysis.describe_span(level) if level else ""
    recs, summary = await asyncio.to_thread(cached.analysis_for, challenge, level if scope else None)     # a level not asked for before is computed: off the loop
    summary = summary or {}
    cached.extras[PAGE_TITLES] = [r.song for r in recs if r.category not in ("near", "try")][:15]
    plan = await asyncio.to_thread(cached.plan_for, None, False, challenge)
    counts = f"{len(a.songs)} charts · {len(a.recent_songs)} recent plays"
    shot = None
    if recs and not text_only:
        shot = await _image(cached, f"analyze:{challenge}:{scope}", lambda: generate_poster_html(
            recs, player.name, player.rating, player.fc, player.fc_plus, player.clears,
            player.avatar_base64, a.jacket_path, plan=plan, image_gain=summary.get("reachableGain"), scope=scope,
            summary=summary, counts=counts,
        ))
    files = image_files(shot, "rasmai.png")

    if not recs:
        box = _card(palette.RATING, f"Rating {player.rating}", player)
        return cards.add(box, (
            f"Nothing at **{scope}** moves your best-50 at the {analysis.challenge_for(challenge).label.lower()} level. "
            "Try a bolder level, a wider range, or drop the filter." if scope else
            "I couldn't find anything worth recommending yet. That usually means very few scores on the account - play a few more charts and try again.")), files

    movers = summary.get("ratingMoves", 0)
    reachable = summary.get("reachableGain", 0)
    drawn = shot is not None
    subtext = "\n".join(part for part in (
        f"**+{reachable}** within reach today across **{movers}** charts"
        + (f" · **+{plan.total}** on the road to **{plan.goal_rating}**" if plan and plan.steps else ""),
        "no easier step moves your best-50 right now, so these are the balanced targets" if summary.get("fallbackFrom") else "",
        since_last_line(cached),
    ) if part)
    box = cards.add(_card(palette.RATING, f"Rating {player.rating}", player, subtext), discord.ui.Separator())
    picks = f"Play these now · {analysis.challenge_for(challenge).label.lower()}" + (f" · {scope}" if scope else "")
    to_try = format_try_markdown(recs, limit=4) if any(r.category == "try" for r in recs) else ""
    try_block = f"**Worth a first run · more in /new**\n{to_try}" if to_try else ""
    ranked = [r for r in recs if r.category not in ("near", "try")]
    rows = [(entry, _open(r.song, r.chart_type, r.difficulty_type, r.cover_url))
            for entry, r in zip(_entries(format_picks_markdown(recs, limit=6)), ranked)]
    # what follows the picks shares one text; a row with its button is three components, so with the poster and the favorites
    # menu taking room the picks are cut to the rows that keep their buttons
    cards.add(box, f"**{picks}**")
    room = (cards.COMPONENTS_MAX - 1 - sum(1 for _ in box.walk_children()) - (after + _own(files) + 1)) // 3
    cards.listing(box, rows[:room] if room > 0 else rows, after=after + _own(files) + 1)
    if drawn:
        # the poster shows the route's figures and the profile, so the card keeps the route's links, numbered as the poster's steps
        rest = [_run(f"Road to {plan.goal_rating}", format_plan_markdown(plan, limit=16, stats=False).split("\n")) if plan and plan.steps else "",
                try_block]
    else:
        rest = [try_block,
                f"**Road to {plan.goal_rating}**\n" + _fit([format_plan_verdict(plan), format_plan_markdown(plan, limit=6)]) if plan and plan.steps else "",
                profile_text(summary)]
    cards.listing(box, [part for part in rest if part], after=after + _own(files))
    return cards.footer(cards.image(box, *files), counts + ("" if text_only or drawn else " · poster unavailable right now")), files


PLAN_PAGE = 12
# where each results page leaves the titles it shows, in order, for the favorites menu under it
PAGE_TITLES = "page_titles"


async def build_plan(cached: CachedAnalysis, target: Optional[int], stretch: bool, page: int,
                     challenge: str = "balanced", difficulty: Optional[str] = None,
                     min_level: Optional[str] = None, text_only: bool = False,
                     after: int = 0) -> Tuple[discord.ui.Container, List[discord.File], int]:
    """The route to a rating, a page of it at a time. With the poster drawn the card is the page's links, numbered as the poster's
    rows are, and what only it says; without one (`text_only`, or a render that failed) it carries every figure. `after` is
    the components the controls put under the card will take."""
    a = cached.analyzer
    player = a.player
    plan = await asyncio.to_thread(cached.plan_for, target, stretch, challenge, difficulty, min_level)    # a new target is a new route, built off the loop
    limits = [TIER_NAMES.get(difficulty, str(difficulty).title())] if difficulty else []
    if min_level:
        limits.append(f"level {min_level} and up")
    limit_label = " · ".join(limits)
    # a route that falls short is worth little on its own, so name the bolder level that covers it
    bolder = "" if plan.reached else (await asyncio.to_thread(cached.bolder_level, target, stretch, challenge, difficulty, min_level) or "")
    bolder_label = analysis.challenge_for(bolder).label if bolder else ""
    steps = plan.steps
    pages = max(1, (len(steps) + PLAN_PAGE - 1) // PLAN_PAGE)
    page = max(0, min(page, pages - 1))
    cached.extras[PAGE_TITLES] = [step.option.title for step in steps[page * PLAN_PAGE:(page + 1) * PLAN_PAGE]]
    credits = insights.plan_credits(plan) if steps else 0
    shot = None if text_only else await _image(
        cached, f"plan:{target}:{stretch}:{challenge}:{difficulty or ''}:{min_level or ''}",
        lambda: posters.plan_poster_html(
            plan, player.name, cached.start_rating, player.avatar_base64,
            cover_html_factory(a.jacket_path), stretch=stretch, date_text=today(),
            bolder_label=bolder_label, limit_label=limit_label, credits=credits,
        ))
    files = image_files(shot, "rasmai-route.png")
    drawn = shot is not None

    bar = progress_bar(plan.total, plan.needed)
    pct = 100 if plan.reached else (100 * plan.total // max(1, plan.needed))
    said = "" if drawn else (
        f"`{bar}` **{pct}%**\n"
        f"**+{plan.total}** of **+{plan.needed}** across **{len(steps)}** charts"
        + ("" if plan.reached else f" · **{plan.shortfall}** short")
        + (f"\n-# only **{limit_label}**" if limit_label else "")
        + f"\n-# {'stretch targets' if stretch else 'grind targets, 25% odds or better'} · "
        f"about **{plan.average_stretch:+.1f}%** above your usual · worth ~+{plan.expected_gain:.0f} by odds"
    )
    if getattr(plan, "fallback_from", None):
        said += "\n-# no easier step moves your best-50 right now, so this is the balanced route"
    if bolder_label:
        said += (f"\n-# switch to **{bolder_label}** targets with the Targets menu below" if drawn else
                 f"\n-# **{bolder_label}** targets cover the full **+{plan.needed}** on charts you"
                 f" already play · switch with the Targets menu below")
    box = cards.add(_card(palette.RATING, f"Road to {plan.goal_rating}", player), said.strip(), discord.ui.Separator())
    if steps:
        start = page * PLAN_PAGE + 1
        if drawn:
            rows = [_run(f"Steps {start}-{min(start + PLAN_PAGE - 1, len(steps))}",
                         format_plan_markdown(plan, limit=PLAN_PAGE, start=start, stats=False).split("\n"), 2 * RUN_ROOM)]
        else:
            rows = [f"**Steps {start}-{min(start + 5, len(steps))}**\n" + format_plan_markdown(plan, limit=6, start=start)]
            if len(steps) >= start + 6:
                rows.append(f"**Steps {start + 6}-{min(start + 11, len(steps))}**\n" + format_plan_markdown(plan, limit=6, start=start + 6))
    elif limit_label:
        rows = [f"**Nothing on the route yet**\nNo **{limit_label}** chart moves your best-50 at this level. Widen the filter or pick bolder targets."]
    else:
        rows = ["**Nothing on the route yet**\nPlay a few more charts and try again."]
    cards.listing(box, rows, after=after + _own(files))
    cards.image(box, *files)
    if not drawn:
        cards.footer(box, f"Σ = running total · page {page + 1}/{pages}" + (f" · about {credits} credits at these odds" if credits else "") + " · full route in the image")
    elif pages > 1:
        cards.footer(box, f"page {page + 1}/{pages}")
    return box, files, page


FOCUS_LABELS = {"weak": "where you lose points", "strong": "where you shine"}


NEW_PAGE = 12
NEW_PAGES = 3


async def build_new(cached: CachedAnalysis, difficulty: Optional[str], challenge: str = "balanced",
                    focus: Optional[str] = None, level: Optional[str] = None, page: int = 0,
                    text_only: bool = False, after: int = 0) -> Tuple[discord.ui.Container, List[discord.File], int]:
    """Charts never played, a page of twelve at a time. With the poster drawn, which shows that page, the card is its links and what
    only it says; without one (`text_only`, or a render that failed) it carries every figure. `after` is the components the
    controls put under the card will take."""
    a = cached.analyzer
    player = a.player
    profile = a.play_profile
    mode = analysis.challenge_for(challenge)
    focus = focus if focus in FOCUS_LABELS else None
    level_span = analysis.level_range(level)
    level = str(level).strip() if level_span else None
    picks = analysis.recommend_unplayed(a.songs, profile, a.best50, a.chart_index, a.current_version,
                                        difficulty=difficulty, limit=NEW_PAGE * NEW_PAGES, challenge=mode.key, focus=focus, level=level)
    pages = max(1, (len(picks) + NEW_PAGE - 1) // NEW_PAGE)
    page = max(0, min(page, pages - 1))
    cached.extras[PAGE_TITLES] = [pick.title for pick in picks[page * NEW_PAGE:(page + 1) * NEW_PAGE]]
    labels = [TIER_NAMES.get(difficulty, "EXPERT AND UP") if difficulty else "EXPERT AND UP"]
    if level:
        labels.append(f"LV {level}")
    if focus:
        labels.append(FOCUS_LABELS[focus].upper())
    label = " · ".join(labels)
    lower, upper = level_span if level_span else analysis.unplayed_window(profile, mode.key)
    leaning = ""
    if focus:
        traits = [tr for tr in (profile.traits or []) if (float(tr["offset"]) < 0) == (focus == "weak")]
        if traits:
            leaning = f"aimed at {FOCUS_LABELS[focus]}: " + ", ".join(f"{tr['label']} ({float(tr['offset']):+.1f})" for tr in traits[:3])
    shot = None
    if picks and not text_only:
        shot = await _image(cached, f"new:{difficulty}:{level or ''}:{challenge}:{focus or ''}:{page}", lambda: posters.new_poster_html(
            picks[page * NEW_PAGE:(page + 1) * NEW_PAGE], player.name, cached.start_rating, player.avatar_base64,
            cover_html_factory(a.jacket_path), labels, lower, upper, date_text=today(),
            start=page * NEW_PAGE + 1, note=leaning, known=len(a.songs),
        ))
    files = image_files(shot, "rasmai-new.png")
    drawn = shot is not None

    said = "" if drawn else (
        (f"Never played · level **{level}** ({lower:.1f} to {upper:.1f}) · first-pass estimates\n" if level else
         f"Never played · lv **{lower:.1f}** to **{upper:.1f}** · first pass should land AAA or better\n")
        + "-# charts that would enter your best-50 come first"
        + (f"\n-# {leaning}" if leaning else "")
    )
    box = cards.add(_card(palette.LOOKUP, f"New charts to try · {label}", player), said, discord.ui.Separator())
    if not picks and focus:
        rows = ["**Nothing fits this focus**\nNo unplayed chart in your range carries the traits you " + ("lose" if focus == "weak" else "gain") + " points on. Try without a focus, or another difficulty."]
    elif not picks and level:
        rows = [f"**Nothing left**\nEvery level {level} chart at this difficulty has been played already, or none exists. Try another level or difficulty."]
    elif not picks:
        rows = ["**Nothing in range**\nEvery chart at this difficulty inside your range has been played already, or would land below AAA on a first pass. Try another difficulty, or ask for a level."]
    else:
        lines: List[str] = []
        for index, pick in enumerate(picks[page * NEW_PAGE:(page + 1) * NEW_PAGE], page * NEW_PAGE + 1):
            short = TIER_SHORT.get(pick.difficulty, pick.difficulty[:3].upper())
            worth = f"**+{pick.rating_gain}**" if pick.rating_gain > 0 else "banks"
            lines.append(
                f"`{index:>2}` {chart_link(pick.title, pick.chart_type, pick.difficulty, pick.cover)} {short} {level_text(pick.level, pick.constant)} {pick.chart_type.upper()}"
                + ("" if drawn else f"\n-# ~{pick.expected_accuracy:.1f}% {pick.expected_rank} · {worth} · {pick.odds_of_s * 100:.0f}% S")
            )
        if drawn:
            rows = [_run("Start with these", lines, 2 * RUN_ROOM)]
        else:
            rows = ["**Start with these**\n" + _fit(lines[:6])]
            if len(lines) > 6:
                rows.append("**Then**\n" + _fit(lines[6:12]))
    cards.listing(box, rows, after=after + _own(files))
    cards.image(box, *files)
    if not drawn:
        cards.footer(box, (f"page {page + 1}/{pages} · " if pages > 1 else "") + f"{len(a.songs)} charts known · first-pass estimates · the first twelve have jackets in the image")
    elif pages > 1:
        cards.footer(box, f"page {page + 1}/{pages}")
    return box, files, page


def _highlight(chart) -> str:
    """One chart from the profile's lists, linked to its page; a bare title when it came from an analysis made before they carried the chart."""
    if isinstance(chart, str):
        return chart
    return (f"{chart_link(chart['title'], chart['chart_type'], chart['difficulty'], chart.get('cover', ''))} "
            f"{TIER_SHORT.get(chart['difficulty'], '')} {level_text(chart.get('level', ''), chart.get('constant'))}")


async def build_profile(cached: CachedAnalysis, text_only: bool = False, after: int = 0) -> Tuple[discord.ui.Container, List[discord.File]]:
    """How the player plays. With the poster drawn the card is the charts worth a look, linked, and the commands that go further;
    without one (`text_only`, or a render that failed) it carries every figure. `after` is the components the controls put
    under the card will take."""
    a = cached.analyzer
    player = a.player
    summary = a.analysis_summary or {}
    judged = judgement_profile(load_judgements(cached.user_id))
    # keyed by the judgement pages read so far: they arrive in the background, after a poster may already have been made
    shot = None if text_only else await _image(cached, f"profile:{judged['plays'] if judged else 0}", lambda: posters.profile_poster_html(
        summary, a.play_profile, a.songs, player.name, cached.start_rating, player.avatar_base64,
        len(a.recent_songs), date_text=today(), moved=moved_by_recent(a), judged=judged,
    ))
    files = image_files(shot, "rasmai-profile.png")
    drawn = shot is not None
    traits = (summary.get("profile") or {}).get("traits") or []
    weak = [tr for tr in traits if float(tr["offset"]) < 0][:4]
    strong = [tr for tr in reversed(traits) if float(tr["offset"]) > 0][:4]
    hints: List[str] = []
    said: List[str] = []        # the card's texts under the heading, each a bold name over its lines
    if drawn:
        hints = ["`/new focus` picks charts to work on where you lose points"] if weak else []
        if judged:
            hints.append("the Traits button has the full judgement table")
    else:
        said.append(profile_text(summary))
    if weak and not drawn:
        said.append("**Where you lose points**\n"
                    + "\n".join(f"- **{float(tr['offset']):+.1f}** on {tr['label']} · {tr['count']} charts" for tr in weak)
                    + "\n-# against your own curve · `/new focus` picks charts to work on them")
    if strong and not drawn:
        said.append("**Where you shine**\n" + "\n".join(f"- **{float(tr['offset']):+.1f}** on {tr['label']} · {tr['count']} charts" for tr in strong))
    if not traits and not drawn:
        said.append("**Traits**\nNothing confirmed yet · the Traits button shows what's still a guess")
    if judged and not drawn:
        said.append("**Judgements, measured**\n" + judgement_summary(judged))
    calibration = (summary.get("profile") or {}).get("calibration") or {}
    if calibration.get("plays", 0) >= 15 and not drawn:
        predicted = calibration.get("newBestPredicted")
        actual = calibration.get("newBestActual")
        odds_line = (f" · new-best odds said **{predicted * 100:.0f}%**, **{actual * 100:.0f}%** happened"
                     if predicted is not None and actual is not None else "")
        said.append(f"**Model check**\n**{calibration['coverage'] * 100:.0f}%** of your last {calibration['plays']} recorded plays landed inside the predicted range{odds_line}"
                    f"\n-# centre shifted {calibration['shift']:+.2f}: the odds you see already include this")
    quick_wins = summary.get("quickWins") or []
    stretch = summary.get("stretchGoals") or []
    unplayed = summary.get("newChartsToTry") or []
    if quick_wins:
        said.append("**Quick wins**\n" + _fit([f"- {_highlight(c)}" for c in quick_wins[:6]]))
    if stretch:
        said.append("**Stretch goals**\n" + _fit([f"- {_highlight(c)}" for c in stretch[:6]]))
    if unplayed:
        said.append("**Never played, worth a shot**\n" + _fit([f"- {_highlight(c)}" for c in unplayed[:6]]))
    if not (quick_wins or stretch or unplayed):
        said.append("**Nothing easy left**\nEvery chart in your best-50 is already near your ceiling. Pushing your skill curve up is the only way forward.")
    box = cards.add(_card(palette.PLAYER, "Play profile", player, " · ".join(hints)), discord.ui.Separator())
    cards.listing(box, said, after=after + _own(files))
    cards.image(box, *files)
    if not drawn:
        cards.footer(box, f"Based on {len(a.songs)} charts and {len(a.recent_songs)} recent plays · skill curve in the image")
    return box, files


SESSION_DEFAULT = 6


def session_for(cached: CachedAnalysis, credits: int, challenge: str, difficulty: Optional[str]):
    key = f"session:{credits}:{challenge}:{difficulty or ''}"
    if key not in cached.extras:
        a = cached.analyzer
        cached.extras[key] = insights.build_session(
            a.songs, a.play_profile, a.best50, a.chart_index, a.current_version, cached.start_rating,
            credits=credits, challenge=challenge, difficulty=difficulty,
        )
    return cached.extras[key]


async def build_session(cached: CachedAnalysis, credits: int, challenge: str = "balanced",
                        difficulty: Optional[str] = None, text_only: bool = False,
                        after: int = 0) -> Tuple[discord.ui.Container, List[discord.File]]:
    """Tonight's credits, each spent where it is worth the most rating. With the poster drawn the card is the links to its charts, in
    its order; without one (`text_only`, or a render that failed) it carries every figure.

    :param cached: The player's analysis, held in memory.
    :type cached: CachedAnalysis
    :param credits: How many credits the session is worth.
    :type credits: int
    :param challenge: How bold the targets are: ``"easy"``, ``"balanced"``, ``"hard"`` or ``"extreme"``.
    :type challenge: str
    :param difficulty: The difficulty tier, such as ``"master"``.
    :type difficulty: Optional[str]
    :param text_only: Leave the poster out, and say everything in the card.
    :type text_only: bool
    :param after: The components the controls put under the card will take.
    :type after: int
    :rtype: Tuple[discord.ui.Container, List[discord.File]]
    """
    a = cached.analyzer
    player = a.player
    credits = max(1, min(20, int(credits or SESSION_DEFAULT)))
    session = await asyncio.to_thread(session_for, cached, credits, challenge, difficulty)
    cached.extras[PAGE_TITLES] = [play.option.title for play in session.plays]
    mode = analysis.challenge_for(challenge)
    limit_label = TIER_NAMES.get(difficulty, str(difficulty).title()) if difficulty else ""
    target_kind = f"{mode.label.lower()} targets"
    shot = None
    if session.plays and not text_only:
        shot = await _image(cached, f"session:{credits}:{challenge}:{difficulty or ''}", lambda: posters.session_poster_html(
            session, player.name, player.avatar_base64, cover_html_factory(a.jacket_path),
            date_text=today(), mix=mode.label.lower(), limit_label=limit_label,
        ))
    files = image_files(shot, "rasmai-session.png")
    drawn = shot is not None
    said = "" if drawn else (
        f"Worth about **+{session.expected_total:.0f}** rating · **{session.any_lands * 100:.0f}%** chance at least one target lands"
        f" · {session.distinct_charts} chart{'s' if session.distinct_charts != 1 else ''}"
        + (f"\n-# only **{limit_label}**" if limit_label else "")
        + "\n-# each credit goes where gain × odds is highest · a repeat is worth it only if the first try missed · warm-ups first"
    )
    box = cards.add(_card(palette.PLAYER, f"Tonight's session · {credits} credit{'s' if credits != 1 else ''}", player),
                    said, discord.ui.Separator())
    if not session.plays:
        rows = ["**Nothing tonight**\nNo chart moves your best-50 at these odds. Try bolder targets, or `/new` for fresh charts."]
    else:
        lines: List[str] = []
        for index, play in enumerate(session.plays, 1):
            o = play.option
            short = TIER_SHORT.get(o.difficulty_type, o.difficulty_type[:3].upper())
            now = "new" if o.is_unplayed else f"{o.current_accuracy:.2f}"
            retry = f" · try {play.attempt}" if play.attempt > 1 else ""
            lines.append(
                f"`{index:>2}` {chart_link(o.title, o.chart_type, o.difficulty_type, o.cover)} {short} {level_text(o.level, o.constant)}"
                + ("" if drawn else f"{retry}\n-# {now} → **{o.target_accuracy:.2f}** {o.target_rank} · {o.feasibility * 100:.0f}% · "
                                    f"**+{play.gain}** if it lands · worth +{play.expected:.1f}")
            )
        if drawn:
            rows = [_run("Play order", lines, 2 * RUN_ROOM)]
        else:
            rows = ["**Play order**\n" + _fit(lines[:7])]
            if len(lines) > 7:
                rows.append("**Then**\n" + _fit(lines[7:14]))
            if len(lines) > 14:
                rows.append("**And**\n" + _fit(lines[14:20]))
    cards.listing(box, rows, after=after + _own(files))
    cards.image(box, *files)
    if not drawn:
        cards.footer(box, f"{target_kind} · odds from your own history · full list in the image")
    return box, files
