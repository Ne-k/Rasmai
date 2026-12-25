from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import json
import logging
import re
import threading
import time

import requests

from rasmai.config import USER_AGENT
from rasmai.engine.analysis import loose_title
from rasmai.storage.db import source_state_get, source_state_set

logger = logging.getLogger(__name__)

URL = "https://raw.githubusercontent.com/gekichumai/dxrating/main/packages/dxdata/dxdata.json"      # dxrating, MIT; THIRD_PARTY_NOTICES.md
COVER_URL = "https://shama.dxrating.net/images/cover/v2/"
COVER = re.compile(r"[0-9a-f]{64}")       # what a jacket is called there; anything else never reaches a path or an address
MAX_COVER = 1024 * 1024
JACKETS = Path("otoge_cache/jackets")
SOURCE = "dxrating_dxdata"
TTL = timedelta(days=1)
TIMEOUT = 60

# the international version opens each release a season after Japan; a play is dated against
# the version that was actually on the cabinet
# the lag is one fixed length for every version; a per-version intl date table is the fix if a season's gap ever matters
INTL_LAG = timedelta(days=90)

_lock = threading.Lock()


def distil(payload: Dict[str, Any]) -> Dict[str, Any]:
    """The file reduced to what is used: aliases by folded title, constants per version by chart key, the version dates.

    The aliases are the community's short names ("lk" for Latent Kingdom). The constants are kept per
    version because they get revised, and a play from last year scored against last year's number.
    Each chart also keeps what otoge-db is thin on: who wrote it, whether the international version
    has it, its note split and the day it arrived. The keys are one letter because the table is
    every chart in the game and it is stored as one row.

    :param payload: The dxdata JSON as downloaded.
    :type payload: Dict[str, Any]
    :rtype: Dict[str, Any]
    """
    from rasmai.engine.plates import version_code
    aliases: Dict[str, List[str]] = {}
    constants: Dict[str, Dict[str, float]] = {}
    sheets: Dict[str, Dict[str, Any]] = {}
    # the game's own music id for a song and chart type, which is all a private server such as Mythos
    # reports a play under; dxrating is the only public table that carries it
    music: Dict[str, str] = {}
    # who each of those is by: the one thing that tells two songs called "Link" apart
    artists: Dict[str, str] = {}
    # the version a DX chart arrived in, for songs that also have a standard chart: otoge-db files the
    # whole song under the standard chart's version, and the plates count each chart under its own
    editions: Dict[str, str] = {}
    # the charts no official cabinet has any more, under the chart database's column names: it drops them, and a private server may still have them
    removed: List[Dict[str, Any]] = []
    # the Utage charts by music id, as [title, level]: they have no rating, and are only ever shown as plays
    utage: Dict[str, List[str]] = {}
    for song in payload.get("songs") or []:
        title = str(song.get("title") or "")
        folded = loose_title(title) or title      # "∀" and "+♂" fold to nothing
        if not folded:
            continue
        locked = bool(song.get("isLocked"))
        image = str(song.get("imageName") or "")
        names = [str(a) for a in (song.get("searchAcronyms") or []) if a]
        if names:
            aliases.setdefault(folded, []).extend(n for n in names if n not in aliases.get(folded, []))
        both = {"std", "dx"} <= {sheet.get("type") for sheet in song.get("sheets") or []}
        for sheet in song.get("sheets") or []:
            chart_type = str(sheet.get("type") or "")
            if chart_type.startswith("utage") and sheet.get("internalId") is not None:
                utage[str(sheet["internalId"])] = [title, str(sheet.get("level") or "")]
            if chart_type not in ("std", "dx"):
                continue
            key = f"{folded}|{chart_type}|{sheet.get('difficulty')}"
            if sheet.get("internalId") is not None:
                music[str(sheet["internalId"])] = f"{folded}|{chart_type}"
                artists[str(sheet["internalId"])] = str(song.get("artist") or "")
            if both and chart_type == "dx" and version_code(sheet.get("version")):
                editions[key] = version_code(sheet.get("version"))
            history = sheet.get("multiverInternalLevelValue") or {}
            if len(set(history.values())) > 1:
                constants[key] = {str(v): float(c) for v, c in history.items() if c}      # only a chart whose constant moved
            facts: Dict[str, Any] = {}
            designer = str(sheet.get("noteDesigner") or "").strip()
            if designer and designer != "-":
                facts["d"] = designer
            regions = sheet.get("regions") or {}
            if not regions.get("intl", True):
                facts["i"] = 0      # available everywhere is the common case, so only absence is written down
            # and which cabinets it is on at all, for a page that wants to say so rather than guess:
            # the initials of the regions that have it, "jic" for a song everyone can play
            where = "".join(letter for letter, key in (("j", "jp"), ("i", "intl"), ("c", "cn"))
                            if regions.get(key, True))
            if where != "jic":
                facts["g"] = where
            counts = sheet.get("noteCounts") or {}
            if not where and sheet.get("difficulty") in DIFFICULTIES.values():
                removed.append({"title": title, "artist": str(song.get("artist") or ""), "genre": str(song.get("category") or ""),
                                "bpm": song.get("bpm") or "", "version": version_code(sheet.get("version")), "type": chart_type,
                                "difficulty": sheet["difficulty"], "level": str(sheet.get("level") or ""),
                                "constant": sheet.get("internalLevelValue") or 0, "notes": int(counts.get("total") or 0),
                                "cover": f"{image}.jpg" if COVER.fullmatch(image) else ""})
            if counts.get("total"):
                facts["n"] = [int(counts.get(field) or 0) for field in ("tap", "hold", "slide", "touch", "break")]
            released = str(sheet.get("releaseDate") or "")
            if released:
                facts["r"] = released
            if locked:
                facts["k"] = 1      # still behind an unlock, so offering it as something to try is a dud
            if facts:
                sheets[key] = facts
    versions = [(str(v.get("version") or ""), str(v.get("releaseDate") or ""))
                for v in payload.get("versions") or [] if v.get("releaseDate")]
    shared = Counter(music.values())
    artists = {number: artist for number, artist in artists.items() if shared[music[number]] > 1}
    return {"aliases": aliases, "constants": constants, "versions": versions, "sheets": sheets,
            "editions": editions, "music": music, "artists": artists, "removed": removed, "utage": utage}


def fetch(etag: str = "") -> Tuple[str, Optional[Dict[str, Any]], str]:
    """One conditional request for the file: (status, distilled data or None, new etag).

    :param etag: The tag the site gave the copy already held.
    :type etag: str
    :rtype: Tuple[str, Optional[Dict[str, Any]], str]
    """
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if etag:
        headers["If-None-Match"] = etag
    try:
        response = requests.get(URL, headers=headers, timeout=TIMEOUT)
    except requests.RequestException as error:
        logger.info("dxrating fetch failed: %s", error)
        return "failed", None, etag
    if response.status_code == 304:
        return "unchanged", None, etag
    if response.status_code != 200:
        logger.info("dxrating answered %s", response.status_code)
        return "failed", None, etag
    try:
        return "changed", distil(response.json()), response.headers.get("ETag", "")
    except (ValueError, TypeError, AttributeError):
        logger.info("dxrating answered something that is not the expected JSON")
        return "failed", None, etag


def refresh(force: bool = False) -> bool:
    """Re-read the file when the stored copy is a day old; True when new data was stored. Never raises.

    :param force: Whether to act even when the stored copy is current.
    :type force: bool
    :rtype: bool
    """
    with _lock:
        state = source_state_get(SOURCE) or {}
        # a copy stored before the removed charts were kept is replaced now, whole, and not once its day is up
        if "removed" in _load(state) and not force:
            try:
                if datetime.now() - datetime.fromisoformat(state["checked_at"]) < TTL:
                    return False
            except (ValueError, KeyError):
                pass
        status, data, etag = fetch(str(state.get("etag") or "") if "removed" in _load(state) else "")
        if status == "changed" and data and data["aliases"]:
            source_state_set(SOURCE, etag=etag, payload=json.dumps(data, ensure_ascii=False, separators=(",", ":")))
            _forget()
            logger.info("dxrating: aliases for %d songs, %d charts with a revised constant", len(data["aliases"]), len(data["constants"]))
            return True
        if status == "unchanged":
            source_state_set(SOURCE)
        return False


def fetch_jackets() -> int:
    """Fetch the jackets of the removed songs, which the chart database has none of, once each; how many came. Never raises.

    :rtype: int
    """
    came = 0
    for name in sorted({row["cover"] for row in cached().get("removed") or [] if row["cover"]}):
        path = JACKETS / name
        if path.exists():
            continue
        try:
            with requests.get(COVER_URL + name, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, allow_redirects=False, stream=True) as response:
                body = b""
                for chunk in response.iter_content(65536):
                    body += chunk
                    if len(body) > MAX_COVER:
                        break
            if response.status_code != 200 or not body.startswith(b"\xff\xd8") or len(body) > MAX_COVER:
                logger.info("dxrating has no jacket %s: %s", name, response.status_code)
                continue
            JACKETS.mkdir(parents=True, exist_ok=True)
            part = path.with_suffix(".part")
            part.write_bytes(body)
            part.replace(path)          # whole or not at all: a half-written one would never be fetched again
            came += 1
        except (requests.RequestException, OSError) as error:
            logger.info("fetching the removed songs' jackets stopped: %s", error)
            break                       # the site or the disk is not answering: tomorrow's upkeep goes on from here
    return came


def _load(state: Dict[str, Any]) -> Dict[str, Any]:
    try:
        return json.loads(str(state.get("payload") or "")) or {}
    except ValueError:
        return {}


_memo: Tuple[float, Optional[Dict[str, Any]]] = (0.0, None)


def _forget() -> None:
    global _memo
    _memo = (0.0, None)


def cached() -> Dict[str, Any]:
    """The stored copy; never fetches. Re-read from the database at most every five minutes.

    :rtype: Dict[str, Any]
    """
    global _memo
    checked, data = _memo
    if data is not None and time.monotonic() - checked < 300:
        return data
    fresh = _load(source_state_get(SOURCE) or {})
    if fresh != data:           # the same object while nothing changed: every chart index is rebuilt for a new one
        data = fresh
    _memo = (time.monotonic(), data)
    return data


NOTE_FIELDS = ("t", "h", "s", "u", "b")      # tap, hold, slide, touch, break, the way mai-notes names them


def chart_facts(title: str, chart_type: str, difficulty: str) -> Dict[str, Any]:
    """What dxrating holds for one chart: ``d`` designer, ``i`` region, ``n`` note split, ``r`` release day.

    :param title: The song title.
    :type title: str
    :param chart_type: ``"std"`` or ``"dx"``.
    :type chart_type: str
    :param difficulty: The difficulty tier, such as ``"master"``.
    :type difficulty: str
    :rtype: Dict[str, Any]
    """
    folded = loose_title(title)
    return (cached().get("sheets") or {}).get(f"{folded}|{chart_type}|{difficulty}", {}) if folded else {}


def note_split(title: str, chart_type: str, difficulty: str) -> Optional[Dict[str, int]]:
    """A chart's notes by type, keyed the way mai-notes keys them, or None when dxrating has no count.

    :param title: The song title.
    :type title: str
    :param chart_type: ``"std"`` or ``"dx"``.
    :type chart_type: str
    :param difficulty: The difficulty tier, such as ``"master"``.
    :type difficulty: str
    :rtype: Optional[Dict[str, int]]
    """
    counts = chart_facts(title, chart_type, difficulty).get("n")
    if not counts or len(counts) != len(NOTE_FIELDS):
        return None
    row = {field: int(value) for field, value in zip(NOTE_FIELDS, counts)}
    row["n"] = sum(row.values())
    return row


def aliases_for(title: str) -> List[str]:
    """The community's short names for a song, by its title.

    :param title: The song title.
    :type title: str
    :rtype: List[str]
    """
    folded = loose_title(title)
    return list((cached().get("aliases") or {}).get(folded, [])) if folded else []


def constant_at(title: str, chart_type: str, difficulty: str, when: datetime, region: str = "intl") -> Optional[float]:
    """The constant a chart had when a play happened, or None when it has never been revised.

    :param title: The song title.
    :type title: str
    :param chart_type: ``"std"`` or ``"dx"``.
    :type chart_type: str
    :param difficulty: The difficulty tier, such as ``"master"``.
    :type difficulty: str
    :param when: When the play happened.
    :type when: datetime
    :param region: ``"intl"``, ``"jp"`` or ``"cn"``.
    :type region: str
    :rtype: Optional[float]
    """
    data = cached()
    history = (data.get("constants") or {}).get(f"{loose_title(title)}|{chart_type}|{difficulty}")
    if not history:
        return None
    day = (when.replace(tzinfo=None) - (INTL_LAG if region != "jp" else timedelta())).date().isoformat()
    current = None
    for version, released in data.get("versions") or []:
        if released > day:
            break
        if version in history:
            current = history[version]
    return current


# how Mythos numbers a play's difficulty: from one, with 6 for Utage, which has no rating
DIFFICULTIES = {1: "basic", 2: "advanced", 3: "expert", 4: "master", 5: "remaster"}


def chart_by_music_id(music_id: Any, difficulty: Any) -> Optional[Tuple[str, str, str]]:
    """The chart a game music id names: its folded title, ``"std"`` or ``"dx"``, and the difficulty tier.

    A song too new for anyone to have read its id yet has none here, so the answer is None until dxrating catches up.

    :param music_id: The id a play reports, such as 11504.
    :type music_id: Any
    :param difficulty: 1 basic through 5 re:master, as Mythos numbers them.
    :type difficulty: Any
    :rtype: Optional[Tuple[str, str, str]]
    """
    try:
        tier = DIFFICULTIES[int(difficulty)]
    except (TypeError, ValueError, KeyError):
        return None
    found = (cached().get("music") or {}).get(str(music_id))
    if not found or "|" not in found:
        return None
    folded, chart_type = found.rsplit("|", 1)
    return folded, chart_type, tier
