from datetime import datetime
from typing import List, Dict, Optional, Tuple, Any
import discord
from rasmai.bot.ui import palette
from rasmai.config import get_public_base_url
import io

from rasmai.bot.ui import cards, emoji
from rasmai.engine import analysis
from rasmai.storage.models import Recommendation


def stamp(moment: datetime, style: str = "f") -> str:
    """A Discord timestamp: rendered in each reader's own timezone, daylight saving included.

    Styles are Discord's: t/T time, d/D date, f/F date and time, R relative.

    :param moment: The moment to show.
    :type moment: datetime
    :param style: Which of Discord's timestamp styles to use.
    :type style: str
    :rtype: str
    """
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return f"<t:{int(moment.timestamp())}:{style}>"


def image_files(image: Optional[bytes], image_name: str) -> List[discord.File]:
    """The attachments of a reply that is a card: the image alone. A card shows only the files it names, and it names the
    player in its heading, so the avatar is not sent with it.

    :param image: The rendered image, as PNG bytes.
    :type image: Optional[bytes]
    :param image_name: The file name to attach the image under.
    :type image_name: str
    :rtype: List[discord.File]
    """
    return [discord.File(io.BytesIO(image), filename=image_name)] if image else []


def progress_bar(done: int, needed: int, width: int = 12) -> str:
    filled = 0 if needed <= 0 else max(0, min(width, round(width * done / needed)))
    return "▰" * filled + "▱" * (width - filled)


TIER_NAMES = {"basic": "BASIC", "advanced": "ADVANCED", "expert": "EXPERT",
              "master": "MASTER", "remaster": "Re:MASTER", "utage": "UTAGE"}


def _fit(lines: List[str], limit: int = 1000) -> str:
    """Join lines, stopping before Discord's 1024-character field cap.

    :param limit: Most entries to return.
    :type limit: int
    :param lines: The lines to join.
    :type lines: List[str]
    :rtype: str
    """
    out = ""
    for line in lines:
        if len(out) + len(line) + 1 > limit:
            break
        out += line + "\n"
    return out.rstrip() or "-"


TIER_SHORT = {"basic": "BAS", "advanced": "ADV", "expert": "EXP", "master": "MAS", "remaster": "ReM", "utage": "UTG"}


def level_text(level: Any, constant: Any) -> str:
    """The level with its chart constant: `13+ · 13.8`. A 13+ can be a 13.7 or a 13.9, and the constant is what rating is made of.

    :param level: A displayed level such as ``"13"`` or ``"13+"``.
    :type level: Any
    :param constant: The chart's internal difficulty constant.
    :type constant: Any
    :rtype: str
    """
    try:
        value = float(constant or 0)
    except (TypeError, ValueError):
        value = 0.0
    return f"{level} · {value:.1f}" if value > 0 else str(level)


def _short_title(title: str, limit: int = 22) -> str:
    return title if len(title) <= limit else title[: limit - 1] + "…"


def chart_link(title: str, chart_type: str = "", difficulty: str = "", cover: str = "", limit: int = 22) -> str:
    """A chart's name in bold, linked to its page on the site; brackets in the title are escaped so the link survives.

    :param title: The song title.
    :type title: str
    :param chart_type: ``"std"`` or ``"dx"``.
    :type chart_type: str
    :param difficulty: The difficulty tier, such as ``"master"``.
    :type difficulty: str
    :param cover: The jacket file name.
    :type cover: str
    :param limit: Most entries to return.
    :type limit: int
    :rtype: str
    """
    from rasmai.web.links import chart_url
    label = _short_title(str(title), limit).replace("[", "［").replace("]", "］")
    return f"[**{label}**]({chart_url(title, chart_type, difficulty, cover)})"


def format_picks_markdown(recommendations: List[Recommendation], limit: int = 8, start: int = 1, stats: bool = True) -> str:
    """The 'play these now' list, one line per chart, numbered from `start` as the image numbers them. Without `stats` a line
    is the chart's link alone, for a reply whose image already shows the figures, and every line is returned.

    :param recommendations: The charts worth playing, best first.
    :type recommendations: List[Recommendation]
    :param limit: Most entries to return.
    :type limit: int
    :rtype: str
    """
    lines: List[str] = []
    movers = [r for r in recommendations if r.category not in ("near", "try")][start - 1:start - 1 + limit]
    for index, rec in enumerate(movers, start):
        tier = emoji.difficulty(rec.difficulty_type) or TIER_SHORT.get(rec.difficulty_type, rec.difficulty_type[:3].upper())
        played = "new" if rec.is_unplayed else f"{rec.current_accuracy:.2f}"
        name = f"`{index:>2}` {chart_link(rec.song, rec.chart_type, rec.difficulty_type, rec.cover_url)} {tier} {level_text(rec.level, rec.difficulty)}"
        if not stats:
            lines.append(name)
            continue
        lines.append(
            f"{name}\n"
            f"-# {played} → **{rec.target_accuracy:.2f}** · **+{rec.potential_gain}** · {rec.feasibility * 100:.0f}%"
            + (" · constant estimated, not in the database yet" if getattr(rec, "estimated", False) else "")
            + (" · one run, far under your usual here" if "one run" in str(rec.value_chart_reason or "") else "")
        )
    return _fit(lines) if stats else "\n".join(lines)


def format_try_markdown(recommendations: List[Recommendation], limit: int = 6) -> str:
    """Charts never played that are worth a run, with why each earned its place.

    :param recommendations: The charts worth playing, best first.
    :type recommendations: List[Recommendation]
    :param limit: Most entries to return.
    :type limit: int
    :rtype: str
    """
    lines: List[str] = []
    for rec in [r for r in recommendations if r.category == "try"][:limit]:
        tier = emoji.difficulty(rec.difficulty_type) or TIER_SHORT.get(rec.difficulty_type, rec.difficulty_type[:3].upper())
        why = str(rec.value_chart_reason or "").replace("never played · ", "")
        lines.append(
            f"{chart_link(rec.song, rec.chart_type, rec.difficulty_type, rec.cover_url)} {tier} {level_text(rec.level, rec.difficulty)}\n"
            f"-# aim **{rec.target_accuracy:.2f}** · {rec.feasibility * 100:.0f}% · {why}"
        )
    return _fit(lines)


def format_plan_markdown(plan: Optional["analysis.Plan"], limit: int = 12, start: int = 1, stats: bool = True) -> str:
    """Compact route: one line per step with a running total, numbered from `start`.

    :param plan: The route to a rating target.
    :type plan: Optional['analysis.Plan']
    :param limit: Most entries to return.
    :type limit: int
    :param start: Where to start from.
    :type start: int
    :rtype: str
    """
    if not plan or not plan.steps:
        return "Nothing on the route yet - play a few more charts and try again."
    lines: List[str] = []
    for index, step in enumerate(plan.steps[start - 1:start - 1 + limit], start):
        option = step.option
        tier = TIER_SHORT.get(option.difficulty_type, option.difficulty_type[:3].upper())
        mark = emoji.emoji("new")
        flag = (f" {mark} **NEW**" if mark else " **NEW**") if option.is_unplayed else ""
        lines.append(
            f"`{index:>2}` {chart_link(option.title, option.chart_type, option.difficulty_type, option.cover)}{flag} {tier} {level_text(option.level, option.constant)}"
            + (f"\n-# → **{option.target_accuracy:.2f}** · +{step.gain} · {option.feasibility * 100:.0f}% · Σ **{step.cumulative}**" if stats else "")
        )
    return _fit(lines) if stats else "\n".join(lines)


def profile_text(summary: Dict[str, Any]) -> str:
    """How the player plays: style, levels and best-50, each a bold name over its lines.

    :param summary: The figures the analysis produced.
    :type summary: Dict[str, Any]
    :rtype: str
    """
    profile = summary.get("profile", {})
    best50 = summary.get("best50", {})
    style = (
        f"**{str(profile.get('style', 'unknown')).title()}**\n"
        f"{profile.get('fcRate', 0) * 100:.0f}% FC · {profile.get('apRate', 0) * 100:.0f}% AP\n"
        f"{profile.get('dxScoreRate', 0) * 100:.0f}% DX score\n"
        f"leans {str(profile.get('favoriteChartType', '?')).upper()}"
    )
    levels = (
        f"comfort **{profile.get('comfortConstant', 0)}**\n"
        f"reach **{profile.get('reachConstant', 0)}** · hardest S **{profile.get('hardestS', 0)}**\n"
        f"{profile.get('expectedAt13', 0)}% on 13s\n"
        f"{profile.get('expectedAt14', 0)}% on 14s"
    )
    open_slots = best50.get("newSlotsOpen", 0) + best50.get("oldSlotsOpen", 0)
    slots = f"\n**{open_slots} slots empty**" if open_slots else ""
    best = (
        f"**{best50.get('total', 0)}**\n"
        f"{best50.get('newTotal', 0)} new + {best50.get('oldTotal', 0)} old\n"
        f"cutoffs {best50.get('newCutoff', 0)} / {best50.get('oldCutoff', 0)}{slots}"
    )
    return f"**Style**\n{style}\n**Levels**\n{levels}\n**Best-50**\n{best}"


def format_plan_verdict(plan: Optional["analysis.Plan"]) -> str:
    if not plan:
        return ""
    if plan.reached:
        head = f"**{plan.goal_rating}** is covered: **+{plan.total}** across {len(plan.steps)} charts."
    else:
        head = (
            f"Route to **{plan.goal_rating}** covers **+{plan.total}** of the **+{plan.needed}** needed "
            f"across {len(plan.steps)} charts · **{plan.shortfall} short**."
        )
    tail = f"\n-# about **{plan.average_stretch:+.1f}%** above your usual · worth ~+{plan.expected_gain:.0f} by odds"
    fresh = plan.gap_steps
    if not fresh and not plan.reached:
        tail += ("\n-# no unplayed chart would clear your best-50 on a first pass either, "
                 "so the rest has to come from scores you already hold")
    if fresh:
        mark = emoji.emoji("new")
        tail += (f"\n-# {mark + ' ' if mark else ''}**{len(fresh)}** of these are charts you have never played, worth "
                 f"**+{plan.gap_gain}** - your played charts could not cover the rest on their own")
    return f"{head}{tail}"


REGION_LABELS = {"intl": "International", "jp": "Japan", "cn": "China", "kamaitachi": "Kamaitachi"}


NOT_CONNECTED_MESSAGE = "It seems like you haven't created an account yet - run `/login` to get started."


def build_login_walkthrough_pages(region: str, login_info: Dict[str, str]) -> List[List[str]]:
    """The login card's words, one way of linking to a page, in the order the site's link page has them: the two with the Aime sign-in helper where there is a link for it, then by hand.

    :param region: ``"intl"``, ``"jp"`` or ``"cn"``.
    :type region: str
    :param login_info: What ``build_login_link_payload`` made for this person.
    :type login_info: Dict[str, str]
    :returns: Each page as the card's texts in order: its heading, what to do, and last its small closing line.
    :rtype: List[List[str]]
    """
    expires = stamp(datetime.fromisoformat(login_info["expiresAt"]), "R")
    last = f"Region: {REGION_LABELS.get(region, region)} · Link expires {expires} · This card updates itself once you are connected"

    def page(title: str, description: str, *fields: Tuple[str, str]) -> List[str]:
        return [cards.heading(title), description, *(f"**{name}**\n{value}" for name, value in fields), last]

    opening = "Press the button below to open the setup page."
    if region == "jp":
        return [page(
            "Connect your maimai account", opening,
            ("What you'll do there",
             "1. Pass a quick check\n"
             "2. Enter the SEGA ID and password you use on [maimaidx.jp](https://maimaidx.jp/maimai-mobile/)\n"
             "3. That's it: Rasmai signs in and links the account"),
            ("Your SEGA ID",
             "Rasmai keeps your SEGA ID and password, encrypted, and uses them only to read your scores. `/delete-account` deletes them."),
        )]
    by_hand = page(
        "By hand, from the developer tools",
        "1. Press **Open setup** below, on a computer\n"
        "2. Sign in at the Aime gateway with **auto login** ticked\n"
        "3. Copy one value from developer tools and paste it on the page",
    )
    if not login_info.get("helperLink"):
        return [by_hand]
    extension = (f"1. Add the extension to [Chrome]({login_info['helperInstall']}) or [Firefox]({login_info['helperFirefox']})\n"
                 "2. Sign in at the Aime gateway with **auto login** ticked\n")
    return [
        page("Approve in the extension",
             extension + "3. Press **Link with the extension** below, pass the check, then approve in the extension's window"),
        page("Paste your link into the extension",
             extension + "3. Press **Open setup** below and pass the check\n"
             f"4. Paste this link into the extension:\n||`{login_info['helperLink']}`||"),
        by_hand,
    ]


def build_login_done_card(name: str, region: str) -> discord.ui.LayoutView:
    """What the /login message turns into once the account is linked.

    :param name: The name to look up.
    :type name: str
    :param region: ``"intl"``, ``"jp"`` or ``"cn"``.
    :type region: str
    :rtype: discord.ui.LayoutView
    """
    # a Japan account is the one that gives its password: it is what Rasmai signs in with
    kept = "Your SEGA ID and password are kept encrypted" if region == "jp" else "Your password never reached the bot"
    return cards.notice(
        "Connected", f"Signed in as **{discord.utils.escape_mentions(name) or 'your maimai account'}** · {REGION_LABELS.get(region, region)}.",
        "**Next**\n`/analyze` for what to play, `/plan` for the route to your next thousand, `/chart` to look anything up.",
        hint=f"{kept}; /delete-account removes everything at any time", colour=palette.OK)


def build_kamaitachi_card(expires: datetime) -> discord.ui.Container:
    """The /login card for Kamaitachi, laid out as the maimai one is.

    :param expires: When the link under it stops working.
    :type expires: datetime
    :rtype: discord.ui.Container
    """
    site = get_public_base_url()
    box = cards.add(
        cards.card(palette.WAIT, "Connect your Kamaitachi account"), "Press the button below to open Kamaitachi.",
        "**What you'll do there**\n"
        f"1. Sign in to [{site.split('://', 1)[-1]}]({site}/me/) with this Discord account, in the browser the button opens\n"
        "2. Sign in to Kamaitachi, if it asks\n"
        "3. Approve Rasmai. Rasmai then reads the maimai DX scores on your profile, beside your maimai account or without one",
        "**Keep this link to yourself**\nIt works once, and only in a browser signed in to the site as you.")
    return cards.footer(box, f"Link expires {stamp(expires, 'R')}", "This card updates itself once you are connected")


def build_kamaitachi_done_card(username: str, counts: Dict[str, int]) -> discord.ui.LayoutView:
    """What the Kamaitachi card turns into once the profile is linked and read.

    :param username: The Kamaitachi username.
    :type username: str
    :param counts: What the read found, as ``record_pbs`` returns it.
    :type counts: Dict[str, int]
    :rtype: discord.ui.LayoutView
    """
    seen, new = int(counts.get("seen") or 0), int(counts.get("bests") or 0) + int(counts.get("plays") or 0)
    read = f"Read **{seen}** {'score' if seen == 1 else 'scores'}; " + (f"**{new}** were new to Rasmai." if new else "none were new to Rasmai.")
    return cards.notice(
        "Connected", f"Following **{discord.utils.escape_mentions(discord.utils.escape_markdown(username))}** on Kamaitachi.", read,
        "**Next**\n`/analyze` for what to play, `/b50` for your best 50, `/refresh` to read Kamaitachi again.",
        hint="Rasmai only reads your Kamaitachi scores; /delete-account removes everything at any time", colour=palette.OK)


def today() -> str:
    """Today's date as the images print it.

    :returns: The date, such as ``"07 September 2026"``.
    :rtype: str
    """
    return datetime.now().strftime("%d %B %Y")
