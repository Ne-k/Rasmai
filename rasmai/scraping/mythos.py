from typing import Any, Dict, List
from urllib.parse import quote
import json
import logging
import re
import time

import requests

from rasmai.config import USER_AGENT
from rasmai.scraping.private import TIMEOUT, ServerError, ask, body, relink
from rasmai.storage.db import MYTHOS

logger = logging.getLogger(__name__)

HOST = "https://solips.app"
PATH = "/api/trpc/{}?batch=1"
ACCESS_CODE = re.compile(r"\d{20}")      # as uni.mythos.fun shows it; often not the number printed on the card
READ_DEADLINE = 300      # seconds for the whole of fetch_linked, which is fifty-odd calls and would otherwise be their sum
MAX_PLAYLOG_PAGES = 50   # 20 plays a page: the playlog is the only place Mythos gives a score, so a first read takes as much of it as it can
NAME_CHARS = 32


def _envelope(payload: Any) -> str:
    """tRPC's one-call batch input; a query that takes nothing has to say so, or the server reads it as a missing argument."""
    if payload is None:
        return json.dumps({"0": {"json": None, "meta": {"values": ["undefined"], "v": 1}}}, separators=(",", ":"))
    return json.dumps({"0": {"json": payload}}, separators=(",", ":"))


def _parsed(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _call(procedure: str, payload: Any = None, cookie: str = "") -> Any:
    """One tRPC call; raises ServerError for anything wrong, and ``relink`` when the stored session is no longer accepted.

    solips returns its server's stack trace in an error, so only the message is ever read or logged.
    """
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if cookie:
        headers["Cookie"] = cookie
    url = HOST + PATH.format(quote(procedure, safe="."))
    status, raw = ask(MYTHOS, url + "&input=" + quote(_envelope(payload), safe=""), headers)
    if 300 <= status < 400:
        raise ServerError("unread", "Mythos sent Rasmai to a different page, so nothing was read.")
    answer = _parsed(raw)
    if not isinstance(answer, list) or not answer:
        raise ServerError("unread", f"Mythos sent something Rasmai couldn't read ({status}).")
    first = answer[0]
    error = first.get("error") if isinstance(first, dict) else None
    if error is not None:
        said = str(((error.get("json") or {}).get("message")) or "")[:200]
        if status in (401, 403):
            raise relink(MYTHOS) if cookie else ServerError("unread", "That part of Mythos needs a linked account.")
        if status == 404:
            raise ServerError("no_such_player", "Mythos has nothing there.")
        logger.info("Mythos refused %s: %s %s", procedure, status, said)
        raise ServerError("unread", f"Mythos returned an error ({status}).")
    try:
        return first["result"]["data"]["json"]
    except (KeyError, TypeError):
        raise ServerError("unread", "Mythos sent something Rasmai couldn't read.")


def link(access_code: str) -> str:
    """Trade a Mythos access code for a session, and hand back the cookie header that session needs.

    The access code stands for the Aime card and opens the whole Mythos account, so it is never stored or logged:
    only the session this returns is kept, and Mythos can end that at any time.

    :param access_code: The twenty digits uni.mythos.fun shows for the card.
    :type access_code: str
    :returns: The ``Cookie`` header value for later reads.
    :rtype: str
    :raises ServerError: ``no_such_player`` for a code Mythos does not know, ``mythos`` for anything else.
    """
    code = re.sub(r"[^0-9]", "", str(access_code or ""))          # the site shows it in groups, so a paste often carries spaces or dashes
    if not ACCESS_CODE.fullmatch(code):
        raise ServerError("no_such_player", "A Mythos access code is twenty digits.")
    started = time.monotonic()
    try:
        response = requests.post(
            HOST + PATH.format("card.link"),
            headers={"User-Agent": USER_AGENT, "Accept": "application/json", "Content-Type": "application/json",
                     "Origin": HOST, "Referer": f"{HOST}/maimai/"},
            data=_envelope(code).encode(), timeout=TIMEOUT, allow_redirects=False, stream=True,
        )
    except requests.RequestException as error:
        logger.info("Mythos unreachable while linking: %s", error)
        raise ServerError("unread", "Couldn't reach Mythos. Try again in a few minutes.")
    cookies = requests.utils.dict_from_cookiejar(response.cookies)
    answer = _parsed(body(MYTHOS, response, started))
    if response.status_code == 404:
        raise ServerError("no_such_player", "Mythos has no card with that access code.")
    if response.status_code != 200 or not isinstance(answer, list) or not answer or "error" in (answer[0] or {}):
        logger.info("Mythos refused a link: %s", response.status_code)
        raise ServerError("unread", "Mythos didn't accept that access code.")
    if not cookies:
        raise ServerError("unread", "Mythos took the code but didn't sign Rasmai in. Try again.")
    return "; ".join(f"{name}={value}" for name, value in cookies.items())


def _player(profile: Any) -> str:
    from rasmai.storage.db.servers import UNSAFE
    return UNSAFE.sub("", str(profile.get("userName") or "")).strip()[:NAME_CHARS] if isinstance(profile, dict) else ""


def verify(cookie: str) -> str:
    """Prove a session is live and name its player, without reading the playlog.

    Linking goes through this rather than :func:`fetch_linked` so a sign-in answers in one round trip; the scores are
    read afterwards, the way a SEGA account's are.

    :param cookie: The session cookie header.
    :type cookie: str
    :returns: The player's name on Mythos.
    :rtype: str
    :raises ServerError: ``relink`` when Mythos does not honour the session.
    """
    # a session Mythos has ended answers this False rather than 401, so it is the honest test of the two
    if not _call("maimai.hasAccount", cookie=cookie):
        raise ServerError("relink", "Mythos didn't accept that sign-in, or it has no maimai account.")
    name = _player(_call("maimai.profile", cookie=cookie))
    if not name:
        raise ServerError("relink", "That Mythos sign-in has no player on it.")
    return name


def fetch_linked(cookie: str, until: str = "") -> Dict[str, Any]:
    """A linked Mythos profile: the name and the recent plays.

    Mythos has no endpoint for a player's best score on every chart, so there is no score table to read and no best 50
    to work out: the recent plays are the only scores it will hand over.

    :param cookie: The session :func:`link` returned.
    :type cookie: str
    :param until: The newest play an earlier read got to, as Mythos dates it; the pages past it are not asked for again.
    :type until: str
    :rtype: Dict[str, Any]
    :raises ServerError: ``relink`` once Mythos stops accepting the session.
    """
    started = time.monotonic()
    name = _player(_call("maimai.profile", cookie=cookie))
    plays: List[Dict[str, Any]] = []
    whole = True
    for page in range(1, MAX_PLAYLOG_PAGES + 1):
        # whatever has been read by now is kept: a part of the playlog beats holding the thread for the sum of every call
        if time.monotonic() - started > READ_DEADLINE:
            logger.info("Mythos playlog stopped at page %s on the read deadline", page)
            whole = False
            break
        batch = _call("maimai.playlog", {"page": page}, cookie=cookie)
        items = (batch or {}).get("items") if isinstance(batch, dict) else None
        if not isinstance(items, list) or not items:
            whole = isinstance(items, list)
            break
        plays.extend(entry for entry in items if isinstance(entry, dict))
        dates = [str((entry.get("info") or {}).get("userPlayDate") or "") for entry in items if isinstance(entry, dict)]
        # only while the page runs newest first, as it does today: in any other order there would be no telling what is left
        if until and dates and dates[0] >= dates[-1] and dates[-1] <= until:
            break
        if page >= int((batch or {}).get("totalPages") or 0):
            break
    return {"player": name,
            # a walk cut short leaves a gap below what it read, so the next one has to come this far again
            "newest": max([until, *(str((play.get("info") or {}).get("userPlayDate") or "") for play in plays)]) if whole else until,
            "plays": plays}
