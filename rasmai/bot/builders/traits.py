from typing import Any, Dict, List, Tuple

import discord
from rasmai.bot.ui import cards, palette

from rasmai.bot.state.cache import CachedAnalysis
from rasmai.bot.ui.formatting import TIER_SHORT, _fit, chart_link, image_files, today
from rasmai.engine import insights
from rasmai.engine.judgements import judgement_profile
from rasmai.storage.db import load_judgements
from rasmai.images.pages import traits_image_html
from rasmai.scraping.mai_notes import english_label

PRACTICE_TRAITS = 2       # weak patterns that get a practice list in the card
PRACTICE_CHARTS = 3       # charts named for each
GUESS_HEADING = f"{insights.GUESS_HEADING}: {insights.GUESS_NOTE}"


def _lines(items: List[Dict[str, Any]]) -> str:
    # a chart trait is counted in charts; a note type is counted in the plays its judgements came from
    return _fit([f"`{float(t['offset']):+.2f}` **{english_label(str(t['label']))}** · {t['count']} "
                 + ("plays" if t.get("dimension") == "judgement" else "charts") for t in items])


def _practice_lines(axis: Dict[str, Any], rows: List[Dict[str, Any]]) -> List[str]:
    tag = str(axis["label"]).split(" (")[0]
    lines = [f"**{english_label(str(axis['label']))}** `{float(axis['offset']):+.2f}` · `/charts pattern:{tag}` for all of them"
             + ("" if axis.get("verified") else " · a guess")]
    for r in rows:
        short = TIER_SHORT.get(r["difficulty"], r["difficulty"][:3].upper())
        if r.get("accuracy") is None:
            mine = "not played yet"
        elif r.get("stale"):
            # a couple of plays a long way under the curve, from a while ago: worth saying so
            mine = f"an old **{r['accuracy']:.2f}**"
        else:
            mine = f"you hold **{r['accuracy']:.4f}**"
        lines.append(f"{chart_link(r['title'], r['chart_type'], r['difficulty'], r.get('cover', ''))} {short} {r['chart_type'].upper()} {r['constant']:.1f} · {mine}")
    return lines


async def traits_card(cached: CachedAnalysis, text_only: bool = False) -> Tuple[discord.ui.Container, List[discord.File]]:
    """Where the player loses points and where they shine, what to practice, and what they play like everything else.

    Confirmed traits beat shuffled tags and keep their sign in both halves of the player's charts:
    they are findings, the only ones counted in a headline and the only ones the model acts on.
    The rest of what is listed has too little data behind it and is shown as a guess, under its
    own heading, so a player always has something to work on and knows how far to trust it. Even
    traits sit inside the noise: knowing that streams are not a weakness is information too.

    With the picture drawn, the card leaves to it what it shows: the counts, the two lists and the judgements. Without one
    (`text_only`, or a render that failed) the card carries every figure.

    :param cached: The player's analysis, held in memory.
    :type cached: CachedAnalysis
    :param text_only: Leave the picture out, and say everything in the card.
    :type text_only: bool
    :returns: The card, for the results view to put its buttons in, and the picture it shows.
    :rtype: Tuple[discord.ui.Container, List[discord.File]]
    """
    from rasmai.bot.builders.results import _image
    a = cached.analyzer
    player = a.player
    profile = a.play_profile
    axes = list(getattr(profile, "trait_axes", []) or []) if profile else []
    sample = profile.sample_size if profile else 0
    confirmed = insights.notable(axes)
    unsure = len(insights.leaning(axes)) + len(insights.watching(axes))
    even = insights.even(axes)
    # the lists and the wheel are picked the way the dashboard picks them, so the picture and the page name the same traits
    weak, strong = insights.two_sides(confirmed, axes)

    # the bracketed band is dropped here: "light charts (under 620 notes) and tap notes" reads as one tangled name
    level = [english_label(str(t["label"])).split(" (")[0] for t in even[:2]]
    among = f", among them {' and '.join(level)}" if level else ""
    counts = [f"**{len(confirmed)}** confirmed" if confirmed else "**Nothing confirmed yet**",
              f"**{unsure}** not sure yet", f"**{len(even)}** where you score as usual{among}",
              f"from **{sample}** scored charts and every recorded play"] if weak or strong else []
    counted = " · ".join(counts)
    judged = judgement_profile(load_judgements(cached.user_id))
    shot = None
    families = [{"dimension": "family", "label": f["label"], "offset": f["offset"], "count": f["charts"], "verified": f["verified"], "leaning": not f["verified"]}
                for f in insights.family_axes(axes)]
    wheel = families if len(families) >= 3 else insights.radar_axes(axes)
    if len(wheel) >= 3 and not text_only:
        # the judgement pages arrive in the background after the first reply, so a picture made before them is not kept for after
        shot = await _image(cached, f"traits:{judged['plays'] if judged else 0}", lambda: traits_image_html(
            wheel, weak, strong, player.name, cached.start_rating, player.avatar_base64, sample, date_text=today(),
            summary=counts,
            judgements=[*_judgement_lines(judged).split("\n"), f"read from **{judged['plays']}** plays' judgement pages"] if judged else (),
        ))
    files = image_files(shot, "rasmai-traits.png")
    drawn = shot is not None
    said: List[str] = []         # the card's texts under the heading, each a bold name over its lines

    if not weak and not strong:
        largest = sorted(axes, key=lambda t: -abs(float(t["offset"])))[:4]
        said.append(f"Nothing separates from noise yet: **{len(axes)}** groups measured over **{sample}** scored charts, "
                    f"none far enough from your usual score to trust.\n-# more plays sharpen this: every recorded play counts, not only your bests")
        if largest:
            # the note types come from the judgement pages, not from shuffling tags across charts,
            # so they are counted in plays and carry no shuffle statistic to quote
            def _measured(t):
                if t["dimension"] == "judgement":
                    return f"`{float(t['offset']):+.2f}` {t['label']} · over {t['count']} plays"
                odds = max(1, round(1 / max(float(t["p"]), 1 / (insights.TRAIT_PERMUTATIONS + 1))))
                return f"`{float(t['offset']):+.2f}` {t['label']} · {t['count']} charts · 1 in {odds} shuffles matched it"

            said.append("**Largest measured, none confirmed**\n" + _fit([_measured(t) for t in largest]))
    elif not drawn:
        for name, side in (("Where you lose points", weak), ("Where you're strong", strong)):
            found = [t for t in side if t.get("verified")]
            if found:
                said.append(f"**{name}**\n{_lines(found)}")
        guesses = [t for t in weak + strong if not t.get("verified")]
        if guesses:
            said.append(f"**{GUESS_HEADING}**\n{_lines(guesses)}")
    elif not confirmed:
        said.append(f"**Nothing confirmed yet.** Everything in the picture is under \"{GUESS_HEADING}\".")

    practice: List[str] = []
    # under the picture one trait's charts are enough; `/charts pattern:` has the rest
    for axis in [t for t in weak if t["dimension"] == "pattern"][:1 if drawn else PRACTICE_TRAITS]:
        rows = insights.practice_for(axis, a.chart_index, profile, a.songs, PRACTICE_CHARTS)
        if rows:
            practice.extend(_practice_lines(axis, rows))
    if practice:
        said.append("**Work on**\n" + _fit(practice))
    if judged and not drawn:
        said.append("**Judgements, measured**\n" + _judgement_lines(judged))
    footer = "against your own curve · confirmed holds up against shuffled tags, the rest is a guess · tags via maiノーツ"
    if any(t["dimension"] == "judgement" for t in weak + strong):
        footer += " · note types measured from your judgement pages"
    if judged and not drawn:
        footer += f" · judgements from {judged['plays']} plays"
    # the counts are the heading's small line where the picture does not already say them
    box = cards.card(palette.LOOKUP, "Your traits", counted if not drawn else "", above=discord.utils.escape_markdown(player.name))
    # after the texts: the picture, the line over the footer and the footer
    cards.listing(cards.add(box, discord.ui.Separator() if said else None), said, after=3)
    return cards.footer(cards.image(box, *files), footer), files


async def build_traits(cached: CachedAnalysis, text_only: bool = False) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    """The traits card as a reply of its own, with no buttons under it.

    :param cached: The player's analysis, held in memory.
    :type cached: CachedAnalysis
    :param text_only: Leave the picture out, and say everything in the card.
    :type text_only: bool
    :rtype: Tuple[None, List[discord.File], discord.ui.LayoutView]
    """
    box, files = await traits_card(cached, text_only)
    return None, files, cards.wrap(box)


def judgement_summary(judged: Dict[str, Any]) -> str:
    """One line of the judgement profile for /profile: the type costing most, and early or late.

    :param judged: The judgement profile.
    :type judged: Dict[str, Any]
    :rtype: str
    """
    top = max(judged["types"], key=lambda t: t["lossShare"])
    parts = [f"**{top['kind']}{'es' if top['kind'] == 'touch' else 's'}** carry {top['lossShare'] * 100:.0f}% of what you lose on {top['share'] * 100:.0f}% of the notes"]
    share = judged.get("lateShare")
    if share is not None and (share >= 0.6 or share <= 0.4):
        parts.append(f"hits land **{'late' if share >= 0.6 else 'early'} {max(share, 1 - share) * 100:.0f}%** of the time")
    return " · ".join(parts) + f"\n-# read from {judged['plays']} plays' judgement pages · the Traits button has the full table"


def _judgement_lines(judged: Dict[str, Any]) -> str:
    """What the judgement pages say: the note types the points go to, and whether the hits land early or late.

    :param judged: The judgement profile.
    :type judged: Dict[str, Any]
    :rtype: str
    """
    top = next((t for t in judged["types"] if t["kind"] == judged.get("weak")), None) or max(judged["types"], key=lambda t: t["lossShare"])
    mark = " · **costs you most**" if judged.get("weak") else ""
    lines = [f"**{top['kind']}** {top['lossShare'] * 100:.0f}% of what you lose on {top['share'] * 100:.0f}% of the notes · {top['per100']:.2f} pts per 100{mark}"]
    share = judged.get("lateShare")
    if share is not None:
        if share >= 0.6:
            lines.append(f"off-timing hits land **late {share * 100:.0f}%** of the time: a touch behind the beat")
        elif share <= 0.4:
            lines.append(f"off-timing hits land **early {(1 - share) * 100:.0f}%** of the time: a touch ahead of the beat")
        else:
            lines.append("off-timing hits split evenly between fast and late")
    return "\n".join(lines)
