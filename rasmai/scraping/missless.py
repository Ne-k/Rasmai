from datetime import datetime, timezone
from html import unescape
from typing import Any, Dict, Optional
from urllib.parse import quote, unquote
import json
import re
import time

from rasmai.config import USER_AGENT
from rasmai.scraping.dxdata import DIFFICULTIES
from rasmai.scraping.kamaitachi import FC_FOR, TIERS
from rasmai.scraping.private import COMBO, ServerError, ask, relink
from rasmai.storage.db import MISSLESS
from rasmai.storage.db.servers import UNSAFE

HOST = "https://mai.missless.net"
COOKIE = "UserSession"
SESSION = re.compile(r"s:[\w-]{20,64}\.[A-Za-z0-9+/]{43}(?![A-Za-z0-9+/])", re.ASCII)      # a session id and its signature, as Express signs a cookie
PLAYER = re.compile(r'class="name_block[^"]*">([^<]*)<')
MAX_BYTES = 25 * 1024 * 1024        # the export is every play at once, about 250 bytes each
NAME_CHARS = 32
AHEAD = 86400                       # seconds a play may be dated past now before its time counts as wrong
NUMBERS = {tier: number for number, tier in DIFFICULTIES.items()}
MARKS = {mark: number for number, mark in COMBO.items()}


def link(pasted: str) -> str:
    """The cookie header behind what somebody copied out of their browser: Missless signs people in through Discord alone, so
    the session its site already gave them is the only thing there is to link with.

    :param pasted: The cookie's value, encoded or not, with or without its name.
    :type pasted: str
    :returns: The ``Cookie`` header value for later reads.
    :rtype: str
    :raises ServerError: ``no_such_player`` when there is no session in it.
    """
    found = SESSION.search(unquote(str(pasted or "")))
    if found is None:
        raise ServerError("no_such_player", f"That isn't a Missless sign-in. Copy the whole value of the {COOKIE} cookie.")
    return f"{COOKIE}={quote(found.group(0), safe='')}"


def _headers(cookie: str) -> Dict[str, str]:
    return {"User-Agent": USER_AGENT, "Cookie": cookie}


def verify(cookie: str) -> str:
    """Prove a session is live and name its player, without reading any plays.

    :param cookie: The cookie header :func:`link` returned.
    :type cookie: str
    :returns: The player's name on Missless; "" when the page does not show one.
    :rtype: str
    :raises ServerError: ``relink`` when Missless does not honour the session.
    """
    status, page = ask(MISSLESS, f"{HOST}/home", _headers(cookie))
    if 300 <= status < 400:         # signed out, every page leads to the Discord sign-in
        raise ServerError("relink", "Missless didn't accept that sign-in. Sign in there again and copy the new value.")
    if status != 200:
        raise ServerError("unread", f"Missless returned an error ({status}).")
    name = PLAYER.search(page.decode("utf-8", "replace"))
    return UNSAFE.sub("", unescape(name.group(1))).strip()[:NAME_CHARS] if name else ""


def _play(score: Any) -> Optional[Dict[str, Any]]:
    """One exported score as Mythos writes a play, which is what is stored from; None when it cannot be read.

    The export counts critical perfects as perfects and leaves sync out, so a play has no DX score and no sync mark.
    """
    try:
        when = float(score["timeAchieved"]) / 1000
        if not 0 < when <= time.time() + AHEAD:
            return None
        tier = TIERS.get(str(score["difficulty"]).removeprefix("DX "))
        return {"info": {"musicId": str(score["identifier"]), "difficulty": NUMBERS.get(tier), "score": round(float(score["percent"]) * 10000),
                         "comboStatus": MARKS.get(FC_FOR.get(str(score.get("lamp"))), 1),
                         "userPlayDate": datetime.fromtimestamp(when, timezone.utc).isoformat(timespec="milliseconds")}}
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def fetch_linked(cookie: str, until: str = "") -> Dict[str, Any]:
    """Every play of a linked Missless profile, from the export its own play log page offers.

    :param cookie: The cookie header :func:`link` returned.
    :type cookie: str
    :param until: Not used: the export is always whole, so there is no place to carry on from.
    :type until: str
    :returns: ``player``, "" since the export names nobody, ``newest``, always "", and ``plays``.
    :rtype: Dict[str, Any]
    :raises ServerError: ``relink`` once Missless stops accepting the session.
    """
    status, raw = ask(MISSLESS, f"{HOST}/rest/playlog/export", _headers(cookie), MAX_BYTES)
    try:
        answer = json.loads(raw)
    except ValueError:
        answer = None
    # only Missless's own refusal, a 200 with the real status inside, ends a sign-in: a firewall's block page or a maintenance redirect would
    # otherwise unlink everybody read while it was up
    if isinstance(answer, dict) and answer.get("status") in (401, 403):
        raise relink(MISSLESS)
    scores = answer.get("scores") if isinstance(answer, dict) else None
    if status != 200 or not isinstance(scores, list):
        raise ServerError("unread", f"Missless sent something Rasmai couldn't read ({status}).")
    return {"player": "", "newest": "", "plays": [play for play in map(_play, scores) if play]}
