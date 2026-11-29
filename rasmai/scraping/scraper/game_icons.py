from pathlib import Path
from typing import Dict, Optional
import logging
import os
import threading
import time

import requests

from rasmai.config import BROWSER_USER_AGENT, DATABASE_PATH
from rasmai.scraping.tls import verify_for

logger = logging.getLogger(__name__)


GAME_ICON_DIR = DATABASE_PATH.parent / "game_icons"


_RANK_FILES = {"sssp": "sssplus", "sss": "sss", "ssp": "ssplus", "ss": "ss", "sp": "splus", "s": "s", "aaa": "aaa", "aa": "aa", "a": "a",
               "bbb": "bbb", "bb": "bb", "b": "b", "c": "c", "d": "d"}
_PLATE_FILES = {"white": "normal", "blue": "blue", "green": "green", "yellow": "orange", "red": "red", "purple": "purple",
                "bronze": "bronze", "silver": "silver", "gold": "gold", "platinum": "platinum", "rainbow": "rainbow"}

# our name to its path under maimai DX NET's /maimai-mobile/img/; only these are fetched or served, so a request key can only pick one
GAME_ICONS: Dict[str, str] = {
    **{f"rank-{key}": f"playlog/{name}.png" for key, name in _RANK_FILES.items()},
    **{f"fc-{key}": f"music_icon_{key}.png" for key in ("fc", "fcp", "ap", "app")},
    **{f"sync-{key}": f"music_icon_{key}.png" for key in ("fs", "fsp", "fdx", "fdxp", "sync")},
    **{f"diff-{key}": f"diff_{key}.png" for key in ("basic", "advanced", "expert", "master", "remaster", "utage")},
    "type-dx": "music_dx.png", "type-std": "music_standard.png",
    **{f"dxstar-{n}": f"music_icon_dxstar_{n}.png" for n in range(1, 6)},
    **{f"plate-{key}": f"rating_base_{name}.png" for key, name in _PLATE_FILES.items()},
}


_HOSTS = ("https://maimaidx-eng.com", "https://maimaidx.jp")

# the largest of these is a few tens of kilobytes; anything far past that is not one
_MAX_BYTES = 512 * 1024

_RETRY_AFTER = 600.0        # seconds before a picture that could not be had is asked for again

_lock = threading.Lock()
_failed: Dict[str, float] = {}


def game_icon_path(key: str) -> Optional[Path]:
    """The cached picture for one of the names in ``GAME_ICONS``, or None. Never fetches.

    :param key: Our name for the picture, such as ``"rank-sssp"``.
    :type key: str
    :rtype: Optional[Path]
    """
    if key not in GAME_ICONS:
        return None
    path = GAME_ICON_DIR / f"{key}.png"
    return path if path.is_file() else None


def ensure_game_icon(key: str) -> Optional[Path]:
    """The cached picture, fetched from maimai DX NET when it is not there yet; None for a name outside the table or a picture that cannot be had.

    Fetched bare, with no session, and redirects are refused so the request stays on the game's own site.

    :param key: Our name for the picture, such as ``"rank-sssp"``.
    :type key: str
    :rtype: Optional[Path]
    """
    if key not in GAME_ICONS:
        return None
    path = game_icon_path(key)
    # a request that meets a fetch under way gets the text fallback rather than holding one of the web server's workers behind it
    if path is not None or not _lock.acquire(blocking=False):
        return path
    try:
        path = game_icon_path(key)
        if path is not None or time.monotonic() - _failed.get(key, -_RETRY_AFTER) < _RETRY_AFTER:
            return path
        unreachable = 0
        for host in _HOSTS:
            url = f"{host}/maimai-mobile/img/{GAME_ICONS[key]}"
            try:
                response = requests.get(url, headers={"User-Agent": BROWSER_USER_AGENT}, timeout=8, allow_redirects=False,
                                        stream=True, verify=verify_for(url))
                body = response.raw.read(_MAX_BYTES + 1, decode_content=True) if response.status_code == 200 else b""
                response.close()
            except Exception as error:
                logger.info(f"Game icon fetch failed: {error}")
                unreachable += 1
                continue
            if not body.startswith(b"\x89PNG") or len(body) > _MAX_BYTES:
                logger.info(f"Game icon {url} answered {response.status_code} ({len(body)} bytes)")
                continue
            try:
                GAME_ICON_DIR.mkdir(parents=True, exist_ok=True)
                scratch = GAME_ICON_DIR / f"{key}.{os.getpid()}.tmp"
                scratch.write_bytes(body)
                os.replace(scratch, GAME_ICON_DIR / f"{key}.png")
            except OSError as error:
                logger.info(f"Game icon could not be saved: {error}")
                break
            return game_icon_path(key)
        # with the site itself unreachable every other picture would time out the same way, one request at a time
        _failed.update(dict.fromkeys(GAME_ICONS if unreachable == len(_HOSTS) else (key,), time.monotonic()))
        return None
    finally:
        _lock.release()


def warm_game_icons() -> int:
    """Fetch every picture in the table that is not cached yet, so no image has to wait for one; returns how many are cached.

    :rtype: int
    """
    return sum(1 for key in GAME_ICONS if ensure_game_icon(key) is not None)
