from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Tuple
import logging
import threading
import time

import requests

from rasmai.config import MAX_CONCURRENT_SCRAPES
from rasmai.storage.db import LINKED

logger = logging.getLogger(__name__)

TIMEOUT = 20
DEADLINE = 60            # seconds for one call: the timeout alone is per chunk, and a slow trickle never trips it
MAX_BYTES = 4 * 1024 * 1024

# Reading one account can take fifty-odd requests, so one read per account and server at a time, and all of a server's on a few
# threads of their own: one that hangs then holds up nobody else's command, nor the other server's reads.
_reading: set = set()
_reading_lock = threading.Lock()
READS = {server: ThreadPoolExecutor(max(2, MAX_CONCURRENT_SCRAPES // 4), thread_name_prefix=server) for server in LINKED}


class ServerError(Exception):
    """What went wrong reading a private server: ``kind`` is ``no_such_player``, ``relink`` or ``unread``, and the message is for the person."""

    def __init__(self, kind: str, message: str = "") -> None:
        super().__init__(message)
        self.kind = kind


def relink(server: str) -> ServerError:
    return ServerError("relink", f"{server} stopped accepting the sign-in Rasmai had. Run `/login` and pick {server} to link it again.")


def client(server: str) -> Any:
    """The module that signs in to one server and reads it: ``link``, ``verify`` and ``fetch_linked``."""
    from rasmai.scraping import missless, mythos
    from rasmai.storage.db import MISSLESS, MYTHOS
    return {MYTHOS: mythos, MISSLESS: missless}[server]


def body(server: str, response: requests.Response, started: float, limit: int = MAX_BYTES) -> bytes:
    """The response read with a byte cap and a wall-clock deadline."""
    chunks: List[bytes] = []
    size = 0
    try:
        for chunk in response.iter_content(65536):
            size += len(chunk)
            if size > limit or time.monotonic() - started > DEADLINE:
                raise ServerError("unread", f"{server} sent too much or took too long.")
            chunks.append(chunk)
    except requests.RequestException as error:
        logger.info("%s stopped answering: %s", server, type(error).__name__)
        raise ServerError("unread", f"{server} stopped answering.")
    finally:
        response.close()
    return b"".join(chunks)


def ask(server: str, url: str, headers: Dict[str, str], limit: int = MAX_BYTES) -> Tuple[int, bytes]:
    """One GET, as its status and what came back. A redirect could lead anywhere, so none is followed and the caller sees its status."""
    started = time.monotonic()
    try:
        response = requests.get(url, headers=headers, timeout=TIMEOUT, allow_redirects=False, stream=True)
    except requests.RequestException as error:
        logger.info("%s unreachable: %s", server, type(error).__name__)       # the message can quote the cookie
        raise ServerError("unread", f"Couldn't reach {server}. Try again in a few minutes.")
    return response.status_code, body(server, response, started, limit)


# how a play ended, as Mythos numbers it; 1 is a play that earned neither
COMBO = {2: "FC", 3: "FC+", 4: "AP", 5: "AP+"}
SYNC = {2: "FS", 3: "FS+", 4: "FDX", 5: "FDX+"}
WAIT_DAYS = 30           # how long a play on a song dxrating does not know yet is asked for again


def store_plays(user_id: str, server: str, plays: List[Dict[str, Any]], session: str) -> Dict[str, Any]:
    """Store a read of the playlog beside the player's other scores, under the names maimai DX NET would have given the charts.

    Neither server hands over a player's best on every chart, so the bests are built up out of these, a read at a time.

    :param user_id: The Rasmai account the profile belongs to.
    :type user_id: str
    :param server: The server the plays are from.
    :type server: str
    :param plays: The plays, as Mythos writes the ``items`` of its playlog pages.
    :type plays: List[Dict[str, Any]]
    :param session: The sign-in they were read with; nothing is stored once the account no longer has it.
    :type session: str
    :returns: ``seen`` plays read, ``bests`` charts whose stored best went up, ``unmatched`` plays whose music id is not known yet, and
        ``waiting``, the date of the oldest of those worth reading again, or None.
    :rtype: Dict[str, Any]
    """
    from rasmai.scraping.dxdata import cached, chart_by_music_id
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    from rasmai.storage.db import holds_session, load_play_history, record_chart_scores, server_bests
    analyzer = MaimaiRatingAnalyzer()
    analyzer.server = server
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
                     COMBO.get(combo, ""), SYNC.get(sync, ""), "play", 3 * ref.notes if dx_score else 0))
    held = server_bests(user_id, server)
    reached: Dict[str, float] = {}
    for row in rows:
        reached[row[0]] = max(reached.get(row[0], 0.0), row[2])
    bests = sum(1 for key, score in reached.items() if score > held.get(key, {}).get("achievement", 0.0) + 0.00005)
    # Missless sends every play each time: writing them all again would hold the database up for nothing
    stored = {(play["key"], play["played_at"]) for play in load_play_history(user_id, server=server)}
    record_chart_scores(user_id, [row for row in rows if row[:2] not in stored], imported=True, server=server, third_party=True,
                        only_if=lambda connection: holds_session(connection, user_id, server, session))
    return {"seen": seen, "bests": bests, "unmatched": unmatched, "waiting": min(waiting, default=None)}


def refresh(user_id: str, server: str) -> Dict[str, int]:
    """Read a linked player's scores from a private server and store them.

    The session is read from storage rather than passed in, so nothing but this module ever handles one. A session
    the server no longer honours, or one this install can no longer open, is dropped here: that is what makes the account
    ask to be linked again instead of reading nothing for good. A read already running for this account wins, and the
    caller is told nothing was read.

    :param user_id: The Rasmai account the profile belongs to.
    :type user_id: str
    :param server: The server to read.
    :type server: str
    :returns: What :func:`store_plays` counted, or zeroes when there was nothing to read.
    :rtype: Dict[str, int]
    :raises ServerError: ``unread`` when the server could not be read; ``relink`` once the stored session is spent.
    """
    from rasmai.bot.state.cache import forget_analysis
    from rasmai.storage.db import drop_session, get_linked, linked_session, save_linked
    cookie = linked_session(user_id, server)
    if not cookie:
        # a stored session this install cannot open, after a key change, would otherwise read as linked for good
        drop_session(user_id, server, cookie)
        return {"seen": 0, "bests": 0}
    with _reading_lock:
        if (user_id, server) in _reading:
            return {"seen": 0, "bests": 0}
        _reading.add((user_id, server))
    try:
        try:
            held = get_linked(user_id, server) or {}
            found = client(server).fetch_linked(cookie, str((held.get("profile") or {}).get("newest") or ""))
        except ServerError as error:
            if error.kind == "relink":
                drop_session(user_id, server, cookie)
            raise
        # the plays first: how far the playlog was read is only true once what was read is stored
        counted = store_plays(user_id, server, found.get("plays") or [], cookie)
        waiting = counted.pop("waiting")
        newest = found["newest"] if waiting is None else min(found["newest"], waiting)
        save_linked(user_id, server, {"player": found["player"] or held.get("player"), "newest": newest}, cookie)
        if counted["bests"]:
            forget_analysis(user_id)
        return counted
    finally:
        with _reading_lock:
            _reading.discard((user_id, server))
