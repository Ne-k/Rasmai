from typing import Any, Dict, List, Optional, Tuple
import logging
import secrets
import string

from rasmai.bot.state.prefs import (CARD_COLOURS, CARD_FIELDS, CARD_VISUALS, EMBED_FIELDS,
                                    PUBLIC_SECTIONS, VISUAL_NEEDS, clean_colour, clean_visual,
                                    get_prefs, update_prefs)
from rasmai.bot.state.snapshots import snapshot_charts
from rasmai.config import get_public_base_url
from rasmai.engine.analysis import build_play_profile, rank_for
from rasmai.storage.db import (account_by_share_slug, change_user_settings, get_user_settings, load_play_history, load_rating_history,
                               load_recorded_plays, scores_elsewhere, set_share_slug)
from rasmai.util import _json_safe
from rasmai.web.dashboard.analysis import StillBuilding

logger = logging.getLogger(__name__)

RECENT_ON_SHOW = 20


# Ten characters out of the letters and digits, which is 62^10 addresses: eighty-four quadrillion,
# so every player who will ever use this can have one and nobody can find another by guessing. Letters
# and digits only, no - or _, so a link can be read out or picked out of a message without trouble.
# The older 24-character slugs still answer; only new ones are short.
SLUG_CHARS = string.ascii_letters + string.digits
SLUG_LENGTH = 10


def _fresh_slug() -> str:
    """An address no account already has.

    :rtype: str
    """
    for _ in range(5):
        slug = "".join(secrets.choice(SLUG_CHARS) for _ in range(SLUG_LENGTH))
        if account_by_share_slug(slug) is None:
            return slug
    # five collisions in a row is not chance; take the long form rather than hand out a used address
    logger.warning("five share slugs in a row were taken; falling back to a long one")
    return secrets.token_urlsafe(18)


def share_url(slug: str) -> str:
    """The address a public profile lives at.

    :param slug: The account's share slug.
    :type slug: str
    :rtype: str
    """
    return f"{get_public_base_url()}/p/{slug}" if slug else ""


def sharing_payload(user_id: str, account: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What the Account tab shows about sharing: the link if there is one, and what it would carry.

    :param user_id: The Discord user id.
    :type user_id: str
    :param account: The linked account, as stored.
    :type account: Optional[Dict[str, Any]]
    :rtype: Dict[str, Any]
    """
    prefs = get_prefs(user_id)
    slug = str((account or {}).get("shareSlug") or "")
    return {
        "on": bool(prefs.get("public")) and bool(slug),
        "url": share_url(slug) if prefs.get("public") else "",
        "sections": {name: bool(prefs.get(f"public_{name}")) for name in PUBLIC_SECTIONS},
        "card": {name: bool(prefs.get(f"card_{name}")) for name in CARD_FIELDS},
        "embed": {name: bool(prefs.get(f"embed_{name}")) for name in EMBED_FIELDS},
        "colour": clean_colour(prefs.get("card_colour")),
        "colours": list(CARD_COLOURS),
        "visual": clean_visual(prefs.get("card_visual")),
        # a picture that needs a section the profile is not carrying cannot be drawn, so the window
        # says so rather than letting somebody choose an empty frame
        "visuals": [{"key": name, "needs": VISUAL_NEEDS.get(name, ""),
                     "ready": not VISUAL_NEEDS.get(name) or bool(prefs.get(f"public_{VISUAL_NEEDS[name]}"))}
                    for name in CARD_VISUALS],
        # whether the person's best scores count toward the anonymous statistics behind a chart's clear rate; on unless switched off
        "cohort": get_user_settings(user_id).get("cohort") is not False,
    }


def set_sharing(user_id: str, on: Optional[bool], sections: Optional[Dict[str, Any]] = None,
                rotate: bool = False, account: Optional[Dict[str, Any]] = None,
                card: Optional[Dict[str, Any]] = None, embed: Optional[Dict[str, Any]] = None,
                colour: Optional[str] = None, visual: Optional[str] = None,
                cohort: Optional[bool] = None) -> Dict[str, Any]:
    """Turn the public profile on or off, choose what it carries, or issue a fresh link.

    Turning it off leaves the slug in place but stops answering on it; asking for a new link
    replaces the slug, so anything already passed around stops working at once.

    :param user_id: The Discord user id.
    :type user_id: str
    :param on: Whether the profile should answer at all, or ``None`` to leave as is.
    :type on: Optional[bool]
    :param sections: Which parts to carry, by the names in ``PUBLIC_SECTIONS``.
    :type sections: Optional[Dict[str, Any]]
    :param rotate: Whether to replace the link with a new one.
    :type rotate: bool
    :param account: The linked account, as stored.
    :type account: Optional[Dict[str, Any]]
    :param cohort: Whether the person's scores count in the anonymous statistics, or ``None`` to leave as is.
    :type cohort: Optional[bool]
    :rtype: Dict[str, Any]
    """
    changes: Dict[str, Any] = {}
    # a group that is not one, a word or a number where the switches belong, is taken as not sent
    sections, card, embed = (group if isinstance(group, dict) else None for group in (sections, card, embed))
    if on is not None:
        changes["public"] = bool(on)
    for name in PUBLIC_SECTIONS:
        if sections is not None and name in sections:
            changes[f"public_{name}"] = bool(sections[name])
    for group, fields, prefix in ((card, CARD_FIELDS, "card_"), (embed, EMBED_FIELDS, "embed_")):
        for name in fields:
            if group is not None and name in group:
                changes[f"{prefix}{name}"] = bool(group[name])
    if colour is not None:
        # anything that is not a colour leaves the one they had, rather than drawing nothing
        changes["card_colour"] = clean_colour(colour, str(get_prefs(user_id).get("card_colour") or "#ff3d8f"))
    if visual is not None:
        changes["card_visual"] = clean_visual(visual, str(get_prefs(user_id).get("card_visual") or "curve"))
    if changes:
        update_prefs(user_id, **changes)
    if cohort is not None:
        change_user_settings(user_id, lambda settings: settings.update(cohort=bool(cohort)))
        if not cohort:
            from rasmai.bot.state import cohort as counted      # their scores leave the statistics now, not at the next hourly build
            counted.drop(user_id)
    slug = str((account or {}).get("shareSlug") or "")
    if rotate or (on and not slug):
        slug = set_share_slug(user_id, _fresh_slug()) or ""
    return sharing_payload(user_id, {**(account or {}), "shareSlug": slug})


def public_payload(slug: str) -> Optional[Dict[str, Any]]:
    """A profile as anyone holding the link may see it, or ``None`` when the link is not in use.

    Nothing here identifies the Discord account behind it. The header (name, title, dan, name plate, region, rating,
    play count and rating history) rides along whenever the profile is shared at all, as the privacy page says; every
    section beyond it has to have been opted into. A profile switched off answers as if it never existed.

    :param slug: The slug from the address.
    :type slug: str
    :rtype: Optional[Dict[str, Any]]
    """
    account = account_by_share_slug(slug)
    if account is None:
        return None
    user_id = str(account["userId"])
    prefs = get_prefs(user_id)
    if not prefs.get("public"):
        return None

    profile = account.get("officialProfile") or {}
    snapshot = account.get("latestSnapshot") or {}
    if profile.get("server") or snapshot.get("server"):
        return None         # nothing but private server scores, and a public profile is an official one
    charts = snapshot_charts(snapshot)
    shows = {name: bool(prefs.get(f"public_{name}")) for name in PUBLIC_SECTIONS}
    payload: Dict[str, Any] = {
        "name": str(profile.get("name") or "a maimai player"),
        "title": str(profile.get("title") or ""),
        "dan": str(profile.get("dan") or ""),
        "region": str(account.get("region") or "intl"),
        "rating": int(profile.get("rating") or snapshot.get("rating") or 0),
        "plays": int(profile.get("totalPlayCount") or 0),
        "charts": len(charts),
        "updatedAt": str(profile.get("updatedAt") or snapshot.get("recordedAt") or account.get("updatedAt") or ""),
        "shows": shows,
        # what its owner chose for the Discord card and the picture above it
        "card": {name: bool(prefs.get(f"card_{name}")) for name in CARD_FIELDS},
        "embed": {name: bool(prefs.get(f"embed_{name}")) for name in EMBED_FIELDS},
        "colour": clean_colour(prefs.get("card_colour")),
        "visual": clean_visual(prefs.get("card_visual")),
    }
    # part of the header, like the name, so it rides along whenever the profile is shared at all
    plate = nameplate_src(profile)
    if plate:
        payload["nameplate"] = plate

    covers =_covers() if (shows["best50"] or shows["recent"]) else None
    if shows["best50"]:
        pool = sorted((c for c in charts if c.get("rating")), key=lambda c: -int(c.get("rating") or 0))
        payload["best50"] = {
            "new": _charts_on_show([c for c in pool if c.get("is_new")][:15], covers),
            "old": _charts_on_show([c for c in pool if not c.get("is_new")][:35], covers),
        }
    if shows["recent"]:
        recent = []
        for play in (load_play_history(user_id, RECENT_ON_SHOW, "") or []):
            parts = (str(play.get("key") or "").split("|") + ["", "", ""])[:3]
            chart = covers.get(tuple(parts)) if covers is not None else None
            recent.append({"title": chart.title if chart else parts[0], "type": parts[1] or "std", "difficulty": parts[2],
                           "achievement": round(float(play.get("achievement") or 0), 4),
                           "rank": rank_for(float(play.get("achievement") or 0)),
                           "day": str(play.get("played_at") or "")[:10],
                           "cover": chart.cover if chart else ""})
        payload["recent"] = recent
    if shows["traits"]:
        try:
            payload["traits"], payload["traitAxes"], payload["traitFamilies"] = _traits_on_show(user_id, account)
        except StillBuilding as wait:
            # the page asks again by itself: left out without a word, a profile looked as though it shared no traits
            payload["retryIn"] = wait.seconds
    if shows["areas"]:
        payload["areas"] = _areas_on_show(user_id)
    payload["history"] = [
        {"recordedAt": row.get("recorded_at"), "rating": row.get("rating")}
        # a point from a file the player sent says whatever its owner wrote, so only what was read is shown to others
        for row in [row for row in load_rating_history(user_id) or [] if not row.get("imported")][-120:]
    ]
    return _json_safe(payload)


def nameplate_src(profile: Dict[str, Any]) -> str:
    """The site's address for the player's name plate, fetched on first need; "" when there is none to show.

    :param profile: The stored official profile.
    :type profile: Dict[str, Any]
    :rtype: str
    """
    from rasmai.scraping.scraper.nameplates import cache_nameplate
    key = cache_nameplate(str((profile or {}).get("nameplate_url") or ""))
    return f"/api/nameplate/{key}" if key else ""


def _covers() -> Optional[Any]:
    """The chart database, for looking a jacket up. ``None`` when it has not loaded yet.

    The index itself rather than a table taken off it: maimai stores a title with its spaces removed
    ("NewYorkBackRaise", "CustomizedJustice") and the database keeps them, so an exact lookup misses
    every song whose title has a space in it. The index falls back to a folded title, which matches.

    :rtype: Optional[Any]
    """
    try:
        from rasmai.bot.builders.charts.index import shared_index
        return shared_index()
    except Exception:
        logger.info("no chart index for a public profile's jackets", exc_info=False)
        return None


def _cover_for(covers: Optional[Any], title: str, chart_type: str, difficulty: str, level: str = "", max_dx: int = 0) -> str:
    if covers is None:
        return ""
    chart = covers.get((str(title), (chart_type or "std").lower(), (difficulty or "").lower()), level, max_dx=max_dx)
    return str(getattr(chart, "cover", "") or "") if chart else ""


def _charts_on_show(rows: List[Dict[str, Any]], covers: Optional[Any]) -> List[Dict[str, Any]]:
    return [{
        "title": str(row.get("name") or ""), "difficulty": str(row.get("difficulty_type") or "").lower(),
        "type": str(row.get("chart_type") or "std"), "level": str(row.get("level") or ""),
        "constant": round(float(row.get("constant") or row.get("difficulty") or 0), 1),
        "accuracy": round(float(row.get("accuracy") or 0), 4), "rank": rank_for(float(row.get("accuracy") or 0)),
        "rating": int(row.get("rating") or 0), "fc": str(row.get("fc_status") or ""), "fs": str(row.get("fs_status") or ""),
        "cover": _cover_for(covers, row.get("name") or "", str(row.get("chart_type") or ""), str(row.get("difficulty_type") or ""),
                            str(row.get("level") or ""), int(row.get("max_dx") or 0)),
    } for row in rows]


def _official_axes(user_id: str, cached: Any) -> List[Dict[str, Any]]:
    """The player's trait axes read from official scores alone; their own dashboard also learns from private servers.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param cached: The player's analysis, held in memory; what is worked out here is kept on it.
    :type cached: Any
    :rtype: List[Dict[str, Any]]
    """
    a = cached.analyzer
    if not scores_elsewhere(user_id):
        return list(a.play_profile.trait_axes or [])
    if "official_axes" not in cached.extras:
        cached.extras["official_axes"] = build_play_profile(
            a.songs, a.recent_songs, a.chart_index, a.current_version, play_counts=a.play_counts,
            recorded_plays=load_recorded_plays(user_id, official=True), judgements=a.judgements).trait_axes
    return list(cached.extras["official_axes"])


def _traits_on_show(user_id: str, account: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], ...]:
    """Everything the traits tab is built from, as the dashboard is handed it, less what private server scores add.

    :returns: ``(confirmed traits, every axis, the families)``, all empty when there is nothing to say.
    :rtype: Tuple[List[Dict[str, Any]], ...]
    """
    def shape(trait: Dict[str, Any]) -> Dict[str, Any]:
        # the label stays as it was written and the English reading rides beside it, exactly as the
        # dashboard is given it: two traits can share an English name, and folding them together here
        # would quietly drop one
        return {"label": str(trait["label"]), "english": english_label(str(trait["label"])),
                "offset": round(float(trait["offset"]), 2),
                "count": int(trait["count"]), "plays": int(trait.get("plays") or 0),
                "kind": str(trait["dimension"]), "dimension": str(trait["dimension"]),
                "verified": bool(trait.get("verified")), "leaning": bool(trait.get("leaning")),
                "p": float(trait.get("p") or 0)}

    try:
        from rasmai.engine import insights
        from rasmai.scraping.mai_notes import english_label
        from rasmai.web.dashboard.analysis import analysis_for_user
        cached = analysis_for_user(user_id)
        axes = _official_axes(user_id, cached) if cached else []
        # the confirmed traits and every axis behind them, which is what the dashboard is handed. The
        # page picks and draws from these itself, with the rules the dashboard uses, so one player
        # reads the same on both. Picking here as well is how the two came to disagree.
        # and the families the wheel is really drawn on: the dashboard draws those in preference to
        # single traits, so a shared profile drawing traits was a different picture of the same player
        families = [{"key": str(f["key"]), "label": str(f["label"]), "note": str(f.get("note") or ""),
                     "offset": round(float(f["offset"]), 2), "charts": int(f["charts"]),
                     "traits": int(f["traits"]), "plays": int(f.get("plays") or 0),
                     "verified": bool(f.get("verified"))}
                    for f in insights.family_axes(axes)]
        return [shape(t) for t in insights.notable(axes)], [shape(a) for a in axes], families
    except StillBuilding:
        raise
    except Exception:
        logger.exception("could not build traits for a public profile")
        return [], [], []


def _areas_on_show(user_id: str) -> List[Dict[str, Any]]:
    """Areas under way and finished, without the reward detail the dashboard shows."""
    try:
        from rasmai.scraping import wiki
        from rasmai.storage.db import load_area_progress
        # the table holds every reading over time, oldest first: the last one per area is where they are now
        latest: Dict[str, Dict[str, Any]] = {}
        for row in load_area_progress(user_id) or []:
            if str(row.get("kind") or "") == "area":
                latest[str(row.get("name") or "")] = row
        moving = [row for row in latest.values() if str(row.get("state") or "") != "not_started"]
        moving.sort(key=lambda row: -int(row.get("distance") or 0))
        out = []
        for row in moving[:24]:
            name = str(row.get("name") or "")
            known = wiki.area_lookup(name) or {}
            out.append({"name": name, "english": str(known.get("english") or ""),
                        "distance": int(row.get("distance") or 0), "state": str(row.get("state") or "")})
        return out
    except Exception:
        logger.exception("could not build areas for a public profile")
        return []
