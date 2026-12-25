from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List
from urllib.parse import quote
import json
import logging
import re
import threading
import time

import requests

from rasmai.config import MAX_CONCURRENT_SCRAPES, USER_AGENT

logger = logging.getLogger(__name__)

HOST = "https://solips.app"
PATH = "/api/trpc/{}?batch=1"
ACCESS_CODE = re.compile(r"\d{20}")      # the number on the back of an Aime card, as uni.mythos.fun shows it
TIMEOUT = 20
DEADLINE = 60            # seconds for one call: the timeout alone is per chunk, and a slow trickle never trips it
READ_DEADLINE = 300      # seconds for the whole of fetch_linked, which is fifty-odd calls and would otherwise be their sum
MAX_BYTES = 4 * 1024 * 1024
MAX_PLAYLOG_PAGES = 50   # 20 plays a page: the playlog is the only place Mythos gives a score, so a first read takes as much of it as it can
NAME_CHARS = 32

# A playlog walk is fifty-odd requests, and both the bot and the site start one the moment an account is linked. One
# read per account at a time, and no more at once than the SEGA reads allow themselves.
_reading: set = set()
_reading_lock = threading.Lock()
_slots = threading.BoundedSemaphore(max(2, MAX_CONCURRENT_SCRAPES // 4))

RELINK = "Mythos stopped accepting the sign-in Rasmai had. Run `/login` and pick Mythos to enter your access code again."


class MythosError(Exception):
    """What went wrong reading a profile: ``kind`` is ``no_such_player``, ``relink`` or ``mythos``, and the message is for the person."""

    def __init__(self, kind: str, message: str = "") -> None:
        super().__init__(message)
        self.kind = kind


def valid_access_code(code: Any) -> bool:
    return isinstance(code, str) and ACCESS_CODE.fullmatch(code.strip()) is not None


def _envelope(payload: Any) -> str:
    """tRPC's one-call batch input; a query that takes nothing has to say so, or the server reads it as a missing argument."""
    if payload is None:
        return json.dumps({"0": {"json": None, "meta": {"values": ["undefined"], "v": 1}}}, separators=(",", ":"))
    return json.dumps({"0": {"json": payload}}, separators=(",", ":"))


def _body(response: requests.Response, started: float) -> Any:
    """The response read with a byte cap and a wall-clock deadline, parsed; None when it is not JSON."""
    chunks: List[bytes] = []
    size = 0
    try:
        for chunk in response.iter_content(65536):
            size += len(chunk)
            if size > MAX_BYTES or time.monotonic() - started > DEADLINE:
                raise MythosError("mythos", "Mythos sent too much or took too long.")
            chunks.append(chunk)
    except requests.RequestException as error:
        logger.info("Mythos stopped answering: %s", error)
        raise MythosError("mythos", "Mythos stopped answering.")
    finally:
        response.close()
    try:
        return json.loads(b"".join(chunks))
    except ValueError:
        return None


def _call(procedure: str, payload: Any = None, cookie: str = "") -> Any:
    """One tRPC call; raises MythosError for anything wrong, and ``relink`` when the stored session is no longer accepted.

    solips returns its server's stack trace in an error, so only the message is ever read or logged.
    """
    started = time.monotonic()
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if cookie:
        headers["Cookie"] = cookie
    url = HOST + PATH.format(quote(procedure, safe="."))
    try:
        # a redirect could lead anywhere, so none is followed; this host answers where it is asked
        response = requests.get(url + "&input=" + quote(_envelope(payload), safe=""), headers=headers, timeout=TIMEOUT, allow_redirects=False, stream=True)
    except requests.RequestException as error:
        logger.info("Mythos unreachable: %s", error)
        raise MythosError("mythos", "Couldn't reach Mythos. Try again in a few minutes.")
    if 300 <= response.status_code < 400:
        response.close()
        raise MythosError("mythos", "Mythos sent Rasmai to a different page, so nothing was read.")
    answer = _body(response, started)
    if not isinstance(answer, list) or not answer:
        raise MythosError("mythos", f"Mythos sent something Rasmai couldn't read ({response.status_code}).")
    first = answer[0]
    error = first.get("error") if isinstance(first, dict) else None
    if error is not None:
        said = str(((error.get("json") or {}).get("message")) or "")[:200]
        if response.status_code in (401, 403):
            raise MythosError("relink" if cookie else "mythos", RELINK if cookie else "That part of Mythos needs a linked account.")
        if response.status_code == 404:
            raise MythosError("no_such_player", said)
        logger.info("Mythos refused %s: %s %s", procedure, response.status_code, said)
        raise MythosError("mythos", said or f"Mythos returned an error ({response.status_code}).")
    try:
        return first["result"]["data"]["json"]
    except (KeyError, TypeError):
        raise MythosError("mythos", "Mythos sent something Rasmai couldn't read.")


def link(access_code: str) -> str:
    """Trade a Mythos access code for a session, and hand back the cookie header that session needs.

    The access code is the number on the Aime card and opens the whole Mythos account, so it is never stored or logged:
    only the session this returns is kept, and Mythos can end that at any time.

    :param access_code: The twenty digits uni.mythos.fun shows for the card.
    :type access_code: str
    :returns: The ``Cookie`` header value for later reads.
    :rtype: str
    :raises MythosError: ``no_such_player`` for a code Mythos does not know, ``mythos`` for anything else.
    """
    code = str(access_code or "").strip()
    if not valid_access_code(code):
        raise MythosError("no_such_player", "A Mythos access code is twenty digits.")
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
        raise MythosError("mythos", "Couldn't reach Mythos. Try again in a few minutes.")
    cookies = requests.utils.dict_from_cookiejar(response.cookies)
    answer = _body(response, started)
    if response.status_code == 404:
        raise MythosError("no_such_player", "Mythos has no card with that access code.")
    if response.status_code != 200 or not isinstance(answer, list) or not answer or "error" in (answer[0] or {}):
        logger.info("Mythos refused a link: %s", response.status_code)
        raise MythosError("mythos", "Mythos didn't accept that access code.")
    if not cookies:
        raise MythosError("mythos", "Mythos took the code but didn't sign Rasmai in. Try again.")
    return "; ".join(f"{name}={value}" for name, value in cookies.items())


# a session handed over by the sign-in helper: one or more `name=value` pairs, as a Cookie header is written
SESSION = re.compile(r"[A-Za-z0-9_.-]+=[^;,\s]+(?:;\s?[A-Za-z0-9_.-]+=[^;,\s]+)*")
MAX_SESSION = 4096


def valid_session(cookie: str) -> bool:
    """Whether a value is shaped like the Cookie header a Mythos session needs.

    Shape only; whether Mythos still honours it is :func:`verify`.

    :param cookie: The candidate header value.
    :type cookie: str
    :rtype: bool
    """
    text = str(cookie or "").strip()
    return 0 < len(text) <= MAX_SESSION and bool(SESSION.fullmatch(text))


def verify(cookie: str) -> str:
    """Prove a session is live and name its player, without reading the playlog.

    Linking goes through this rather than :func:`fetch_linked` so a sign-in answers in one round trip; the scores are
    read afterwards, the way a SEGA account's are.

    :param cookie: The session cookie header.
    :type cookie: str
    :returns: The player's name on Mythos.
    :rtype: str
    :raises MythosError: ``relink`` when Mythos does not honour the session.
    """
    # a session Mythos has ended answers this False rather than 401, so it is the honest test of the two
    if not _call("maimai.hasAccount", cookie=cookie):
        raise MythosError("relink", "Mythos didn't accept that sign-in, or it has no maimai account.")
    profile = _call("maimai.profile", cookie=cookie)
    name = str((profile or {}).get("userName") or "").strip()[:NAME_CHARS] if isinstance(profile, dict) else ""
    if not name:
        raise MythosError("relink", "That Mythos sign-in has no player on it.")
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
    :raises MythosError: ``relink`` once Mythos stops accepting the session.
    """
    started = time.monotonic()
    profile = _call("maimai.profile", cookie=cookie)
    name = str((profile or {}).get("userName") or "").strip()[:NAME_CHARS] if isinstance(profile, dict) else ""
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


# a Mythos play says how it ended with these; 1 is a play that earned neither
COMBO = {2: "FC", 3: "FC+", 4: "AP", 5: "AP+"}
SYNC = {2: "FS", 3: "FS+", 4: "FDX", 5: "FDX+"}


WAIT_DAYS = 30           # how long a play on a song dxrating does not know yet is asked for again


def store_plays(user_id: str, plays: List[Dict[str, Any]], session: str) -> Dict[str, Any]:
    """Store a read of the playlog beside the player's other scores, under the names maimai DX NET would have given the charts.

    Mythos has no endpoint for a player's best on every chart, so the bests are built up out of these, a read at a time.

    :param user_id: The Rasmai account the Mythos profile belongs to.
    :type user_id: str
    :param plays: The ``items`` of one or more playlog pages.
    :type plays: List[Dict[str, Any]]
    :param session: The sign-in they were read with; nothing is stored once the account no longer has it.
    :type session: str
    :returns: ``seen`` plays read, ``bests`` charts whose stored best went up, ``unmatched`` plays whose music id is not known yet, and
        ``waiting``, the date of the oldest of those worth reading again, or None.
    :rtype: Dict[str, Any]
    """
    from rasmai.scraping.dxdata import cached, chart_by_music_id
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    from rasmai.storage.db import MYTHOS, holds_session, record_chart_scores, server_bests
    analyzer = MaimaiRatingAnalyzer()
    analyzer.server = MYTHOS
    rows: List[tuple] = []
    waiting: List[str] = []
    recent = (datetime.now(timezone.utc) - timedelta(days=WAIT_DAYS)).isoformat()[:19]
    seen = unmatched = 0
    for play in plays:
        info = play.get("info") if isinstance(play, dict) else None
        try:
            score = int(info["score"]) / 10000.0
            when = datetime.fromisoformat(str(info["userPlayDate"])).astimezone().isoformat(timespec="seconds")
            dx_score, combo, sync = (int(info.get(field) or 0) for field in ("dxScore", "comboStatus", "syncStatus"))
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
        if not 0 < score <= 101:
            continue
        seen += 1
        utage = (cached().get("utage") or {}).get(str(info.get("musicId")))
        if utage:
            rows.append((f"{analyzer._normalize_official_song_name(utage[0]).casefold()}|dx|utage", when, score, max(0, min(dx_score, 10000)),
                         COMBO.get(combo, ""), SYNC.get(sync, ""), "play", 0))
            continue
        key = chart_by_music_id(info.get("musicId"), info.get("difficulty"))
        ref = analyzer.chart_index.get(key, artist=(cached().get("artists") or {}).get(str(info.get("musicId")), "")) if key else None
        if ref is None:
            unmatched += 1
            if not cached().get("music"):
                waiting.append("")          # no ids at all on this install yet: every play is read again
            elif str(info["userPlayDate"]) > recent and str(info.get("difficulty")) in tuple("12345"):
                waiting.append(str(info["userPlayDate"]))
            continue
        name = analyzer.chart_index.own_name(ref) or analyzer._normalize_official_song_name(ref.title).casefold()
        rows.append((f"{name}|{ref.chart_type}|{ref.difficulty}", when, score, max(0, min(dx_score, 10000)),
                     COMBO.get(combo, ""), SYNC.get(sync, ""), "play", 3 * ref.notes))
    held = server_bests(user_id, MYTHOS)
    reached: Dict[str, float] = {}
    for row in rows:
        reached[row[0]] = max(reached.get(row[0], 0.0), row[2])
    bests = sum(1 for key, score in reached.items() if score > held.get(key, {}).get("achievement", 0.0) + 0.00005)
    record_chart_scores(user_id, rows, imported=True, server=MYTHOS, third_party=True,
                        only_if=lambda connection: holds_session(connection, user_id, session))
    return {"seen": seen, "bests": bests, "unmatched": unmatched, "waiting": min(waiting, default=None)}


def refresh(user_id: str) -> Dict[str, int]:
    """Read a linked player's Mythos scores and store them, as the bot and the site both do after a sign-in.

    The session is read from storage rather than passed in, so nothing but this module ever handles one. A session
    Mythos no longer honours, or one this install can no longer open, is dropped here: that is what makes the account
    ask to be linked again instead of reading nothing for good. A read already running for this account wins, and the
    caller is told nothing was read.

    :param user_id: The Rasmai account the Mythos profile belongs to.
    :type user_id: str
    :returns: What :func:`store_plays` counted, or zeroes when there was nothing to read.
    :rtype: Dict[str, int]
    :raises MythosError: ``mythos`` when Mythos could not be read; ``relink`` once the stored session is spent.
    """
    from rasmai.bot.state.cache import forget_analysis
    from rasmai.storage.db import drop_mythos_session, get_mythos_account, mythos_session, save_mythos_profile
    cookie = mythos_session(user_id)
    if not cookie:
        # a stored session this install cannot open, after a key change, would otherwise read as linked for good
        drop_mythos_session(user_id, cookie)
        return {"seen": 0, "bests": 0}
    with _reading_lock:
        if user_id in _reading:
            return {"seen": 0, "bests": 0}
        _reading.add(user_id)
    try:
        with _slots:
            try:
                found = fetch_linked(cookie, str(((get_mythos_account(user_id) or {}).get("profile") or {}).get("newest") or ""))
            except MythosError as error:
                if error.kind == "relink":
                    drop_mythos_session(user_id, cookie)
                raise
            # the plays first: how far the playlog was read is only true once what was read is stored
            counted = store_plays(user_id, found.get("plays") or [], cookie)
            waiting = counted.pop("waiting")
            newest = found["newest"] if waiting is None else min(found["newest"], waiting)
            save_mythos_profile(user_id, {"player": found["player"], "newest": newest}, cookie)
            if counted["bests"]:
                forget_analysis(user_id)
            return counted
    finally:
        with _reading_lock:
            _reading.discard(user_id)
