from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Any
import logging
import threading
import time

from rasmai.bot.state.cache import CachedAnalysis
from rasmai.bot.state.prefs import get_prefs
from rasmai.engine.insights import rating_forecast
from rasmai.engine.wrapped import open_year
from rasmai.storage.db import (
    LINKED, count_play_history, get_linked, home_server, load_rating_history, score_servers, account_deletes_at, sign_in_providers, since_last_look,
    third_party_servers,
)
from rasmai.util import _json_safe, zoned
from rasmai.web.dashboard.analysis import analysis_for_user
from rasmai.web.dashboard.picks import _englished, trait_practice
from rasmai.web.dashboard.refresh import refresh_jobs

logger = logging.getLogger(__name__)


def notice_payload() -> Dict[str, Any]:
    """The banner every visitor should see, whoever they are.

    Public and player-free. Until someone sets one from Discord there is no stored notice and the
    built-in one stands; once set, what they set is the whole truth, empty text included.

    :rtype: Dict[str, Any]
    """
    from rasmai.config import DEFAULT_NOTICE
    from rasmai.storage.db import site_notice_get
    # a planned maintenance close by matters more to every visitor than whatever the band said before
    planned = planned_maintenance()
    if planned:
        return planned
    stored = site_notice_get()
    notice = dict(DEFAULT_NOTICE) if stored is None else stored
    # whoever set it is nobody's business but ours
    return {key: value for key, value in notice.items() if key != "setBy"}


def holiday_payload() -> Dict[str, Any]:
    """The holiday theme every page wears now: what the developer forced, today's under auto, or none.

    :rtype: Dict[str, Any]
    """
    from rasmai.storage.db import holiday_now
    return {"holiday": holiday_now()}


_STATUS_PAGE: Dict[str, Any] = {"at": 0.0, "page": "", "maintenances": []}
_STATUS_LOCK = threading.Lock()
_STATUS_EVERY = 120          # seconds between asks; the site holds the band 30 more on top
_WARN_AHEAD = timedelta(days=3)


def _maintenances() -> List[Dict[str, Any]]:
    """The status page's maintenances, asked of Instatus at most every two minutes; the last answer stands when it fails."""
    import requests
    from rasmai.config import INSTATUS_API
    if not INSTATUS_API:
        return []
    with _STATUS_LOCK:
        if time.monotonic() - _STATUS_PAGE["at"] < _STATUS_EVERY:
            return _STATUS_PAGE["maintenances"]
        _STATUS_PAGE["at"] = time.monotonic()       # set first, so a failing Instatus is asked once per window, not per visitor
        headers = {"Authorization": f"Bearer {INSTATUS_API}"}
        try:
            if not _STATUS_PAGE["page"]:
                pages = requests.get("https://api.instatus.com/v2/pages", headers=headers, timeout=5)
                pages.raise_for_status()
                _STATUS_PAGE["page"] = str((pages.json() or [{}])[0].get("id") or "")
            answer = requests.get(f"https://api.instatus.com/v2/{_STATUS_PAGE['page']}/maintenances?per_page=20", headers=headers, timeout=5)
            answer.raise_for_status()
            found = answer.json()
            _STATUS_PAGE["maintenances"] = found if isinstance(found, list) else []
        except Exception as error:
            from rasmai.errors import expected
            (logger.info if expected(error) else logger.exception)("could not read maintenances from the status page: %s", type(error).__name__)
        return _STATUS_PAGE["maintenances"]


def _when(value: Any) -> Optional[datetime]:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def planned_maintenance(now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """The band for a planned maintenance on the status page: one under way, or the next one starting within three days.

    ``at`` is when it starts or, once under way, when it should end; the site writes it in the reader's own time.

    :param now: The time to judge by, for the checks; now when left out.
    :type now: Optional[datetime]
    :rtype: Optional[Dict[str, Any]]
    """
    from rasmai.config import STATUS_URL
    now = now or datetime.now(timezone.utc)
    choices = []
    for item in _maintenances():
        start = _when(item.get("start"))
        if start is None or str(item.get("status", "")).upper() == "COMPLETED":
            continue
        end = _when(item.get("end")) if item.get("end") else None
        if end is None and isinstance(item.get("duration"), (int, float)) and item["duration"] > 0:
            end = start + timedelta(minutes=item["duration"])
        if end is not None and end <= now:
            continue
        under_way = str(item.get("status", "")).upper() == "INPROGRESS" or start <= now
        if under_way or start - now <= _WARN_AHEAD:
            choices.append((not under_way, start, end, item))
    if not choices:
        return None
    later, start, end, item = min(choices, key=lambda choice: choice[:2])      # one under way first, then the soonest
    name = item.get("name")
    if isinstance(name, dict):        # a translated page keeps the name per language
        name = name.get("en") or next(iter(name.values()), "")
    name = " ".join(str(name or "").split())[:120]
    about = f" ({name})" if name else ""
    if later:
        text, at = f"Heads up - I'm going down for planned maintenance{about}, starting", start
    elif end is not None:
        text, at = f"I'm down for planned maintenance right now{about}. Should be back around", end
    else:
        text, at = f"I'm down for planned maintenance right now{about}.", None
    return {"text": text, "at": at.isoformat() if at else "", "tone": "warning", "link": STATUS_URL,
            "id": f"maintenance-{item.get('id', '')}-{'soon' if later else 'now'}"}


def servers_payload(region: str = "intl") -> Dict[str, Any]:
    """Whether a region's maimai DX NET can be read right now, from the presence watch: maintenance on the schedule, or a site that does not answer.

    Public and player-free, so the site can show a band saying that what it shows is the last read.
    The watch only probes its own region's site, so another region is judged on its schedule alone.

    :param region: ``"intl"``, ``"jp"`` or ``"cn"``.
    :type region: str
    :rtype: Dict[str, Any]
    """
    from rasmai.bot.tasks.presence import maintenance_at
    from rasmai.config import PRESENCE_REGION
    window = maintenance_at(region=region)
    try:
        from rasmai.bot.core import watch
        reachable = bool(getattr(watch, "reachable", True)) if region == PRESENCE_REGION else True
        checked = getattr(watch, "checked_at", None) if region == PRESENCE_REGION else None
    except Exception:
        reachable, checked = True, None
    return {
        "maintenance": bool(window.active),
        "reachable": reachable,
        "until": window.moment.isoformat() if window.active else None,
        "next": None if window.active else window.moment.isoformat(),
        "checkedAt": checked.isoformat() if checked else None,
    }


def servers_down_note(region: str = "intl") -> str:
    """Why a region's maimai DX NET cannot be read right now, in plain words; "" when it can be.

    SEGA's Aime gateway is a separate site that stays up through maintenance, so someone can sign in
    there and still not be able to link an account. Saying which site is down is the whole point.

    :param region: ``"intl"``, ``"jp"`` or ``"cn"``.
    :type region: str
    :rtype: str
    """
    state = servers_payload(region)
    if state["maintenance"]:
        until = ""
        try:
            until = f" until {datetime.fromisoformat(str(state['until'])).strftime('%H:%M')} JST" if state.get("until") else ""
        except ValueError:
            until = ""
        return f"maimai DX NET is in maintenance{until}"
    if not state["reachable"]:
        return "maimai DX NET is not answering right now"
    return ""


def favorites_payload(user_id: str) -> Dict[str, Any]:
    """Where the favorites feature stands, for the account's own Account tab: a count of the songs Rasmai added, never their titles.

    :param user_id: The signed-in person's id.
    :type user_id: str
    :returns: ``{"on", "agreedAt", "added", "stale", "termsVersion"}``; ``stale`` is an agreement to older wording, which counts as off.
    :rtype: Dict[str, Any]
    """
    from rasmai.storage.db import FAVORITES_TERMS, favorites_added, favorites_agreed, favorites_agreement
    agreement = favorites_agreement(user_id)
    on = favorites_agreed(user_id)
    return {"on": on, "agreedAt": agreement["agreedAt"] if on and agreement else "", "added": len(favorites_added(user_id)),
            "stale": agreement is not None and not on, "termsVersion": FAVORITES_TERMS}


def _history(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{"recordedAt": row.get("recorded_at"), "rating": row.get("rating"), "best50": row.get("best50"),
             "newTotal": row.get("new_total"), "oldTotal": row.get("old_total"), "charts": row.get("charts"), "plays": row.get("plays")}
            for row in rows]


def _analysis(cached: CachedAnalysis) -> Dict[str, Any]:
    summary = cached.analyzer.analysis_summary or {}
    return _json_safe({"profile": _englished(summary.get("profile")), "best50": summary.get("best50"),
                       "reachableGain": summary.get("reachableGain"), "traitPractice": trait_practice(cached)})


def server_payload(user: Dict[str, Any], account: Optional[Dict[str, Any]], cached: Optional[CachedAnalysis], server: str) -> Dict[str, Any]:
    """What the overview says about the player on one private server, in the same fields, and where its scores come from.

    :param user: The signed-in person.
    :type user: Dict[str, Any]
    :param account: The linked maimai or Kamaitachi account; None for somebody with only private servers.
    :type account: Optional[Dict[str, Any]]
    :param cached: The analysis of the scores on that server, or None when there are none yet.
    :type cached: Optional[CachedAnalysis]
    :param server: The server's name.
    :type server: str
    :returns: The overview's fields for that server, with ``live`` while its own sign-in works, ``relink`` once it has stopped working,
        ``readable`` when it can be read again from here, and ``stale`` when it should be.
    :rtype: Dict[str, Any]
    """
    from rasmai.bot.builders.results.servers import due
    account = account or {}
    held = get_linked(user["id"], server) if server in LINKED else None
    live = bool(held and held["linked"])
    best50 = ((cached.analyzer.analysis_summary or {}).get("best50") if cached else None) or {}
    return {
        "server": server, "live": live, "relink": held is not None and not live, "readable": live or bool(account.get("kamaitachi")),
        "stale": due(user["id"], server, held), "readAt": zoned(held["updatedAt"]) if live else "",
        "profile": {
            "name": (held or {}).get("player") or (account.get("officialProfile") or {}).get("name") or account.get("kamaitachi") or user.get("name") or "",
            "rating": best50.get("total", 0), "dan": "", "title": "", "totalPlayCount": 0,
            "updatedAt": cached.created.isoformat() if cached else "",
        },
        "snapshot": {"best50": best50.get("total", 0), "newTotal": best50.get("newTotal", 0), "oldTotal": best50.get("oldTotal", 0),
                     "charts": len(cached.analyzer.songs) if cached else 0},
        # only a player with no official score has a history made of a private server's
        "history": _history(load_rating_history(user["id"])) if home_server(user["id"]) == server else [],
        "analysis": _analysis(cached) if cached else None, "playHistory": count_play_history(user["id"], server),
        "wrapped": open_year(datetime.now().date()),
        "judgements": None, "sinceLast": None, "settings": get_prefs(user["id"]),
    }


def overview_payload(user: Dict[str, Any], account: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    from rasmai.storage.db import touch_account
    from rasmai.web.dashboard.admin import is_admin
    from rasmai.web.dashboard.beta import beta_state
    from rasmai.web.dashboard.public_profile import nameplate_src, sharing_payload
    if account is not None:
        touch_account(user["id"])
    # the sign-ins are for the account section, which any signed-in person sees, linked to maimai or not
    payload: Dict[str, Any] = {"user": user, "linked": account is not None, "admin": is_admin(user["id"]),
                               "providers": sign_in_providers(user["id"]),
               # what the page can be switched to; `home` is the server it shows first, for a player with no official score at all
               "servers": third_party_servers(user["id"]), "home": home_server(user["id"]),
               # the private servers linked here, whose sign-in may have ended: each can be removed by itself
               "linkedServers": [server for server in LINKED if get_linked(user["id"], server)],
               # none while any source still reads: that account is never deleted for its maimai sign-in
               "sessionDeletesAt": account_deletes_at(user["id"])}
    if account is None:
        return payload
    history = load_rating_history(user["id"])
    profile = account.get("officialProfile") or {}
    snapshot = account.get("latestSnapshot") or {}
    payload.update({
        "region": account.get("region", "intl"),
        # the two links an account can have at once: a maimai DX NET sign-in, and a Kamaitachi profile it follows
        "maimai": bool(account.get("token")), "kamaitachi": account.get("kamaitachi") or "",
        "kamaitachiKeyed": bool(account.get("kamaitachiKeyed")),
        "sources": score_servers(user["id"]),
        "hasAreas": any((snapshot.get("areas") or {}).get(kind) for kind in ("areaEvents", "eventAreaEvents")),
        "profile": {
            "name": profile.get("name", ""), "rating": int(profile.get("rating") or 0), "dan": profile.get("dan", ""),
            "title": profile.get("title", ""), "totalPlayCount": int(profile.get("totalPlayCount") or 0),
            "updatedAt": zoned(profile.get("updatedAt") or snapshot.get("recordedAt") or account.get("updatedAt")),
            "nameplate": nameplate_src(profile),
        },
        "snapshot": {
            "recordedAt": snapshot.get("recordedAt"), "best50": snapshot.get("best50", 0),
            "newTotal": snapshot.get("newTotal", 0), "oldTotal": snapshot.get("oldTotal", 0),
            "charts": len(snapshot.get("charts") or []),
        },
        "history": _history(history),
        "settings": get_prefs(user["id"]),
        "refresh": refresh_jobs.status(user["id"]),
        "sessionExpired": account.get("sessionExpired") or "",
        "sharing": sharing_payload(user["id"], account),
        "beta": beta_state(user["id"]),
        "favorites": favorites_payload(user["id"]),
    })
    payload["forecast"] = rating_forecast(history)
    cached = analysis_for_user(user["id"])
    if cached is not None:
        payload["analysis"] = _analysis(cached)
    payload["playHistory"] = count_play_history(user["id"])
    payload["wrapped"] = open_year(datetime.now().date())
    from rasmai.engine.judgements import judgement_profile
    from rasmai.storage.db import load_judgements
    payload["judgements"] = judgement_profile(load_judgements(user["id"]))
    try:
        payload["sinceLast"] = since_last_look(user["id"], int(profile.get("rating") or 0), int(profile.get("totalPlayCount") or 0))
    except Exception:
        logger.exception("the since-last-look stat failed")      # the page goes on without it, but it is a bug, not the network
        payload["sinceLast"] = None
    return payload
