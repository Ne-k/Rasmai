from datetime import datetime
from typing import List, Dict, Optional
import re
import threading
import time
import hashlib
from pathlib import Path
import logging

from rasmai.config import DATABASE_PATH
from rasmai.scraping.scraper.session import _image_suffix, fetch_maimai_image
from rasmai.util import write_whole

logger = logging.getLogger(__name__)


AREA_IMAGE_DIR = DATABASE_PATH.parent / "area_images"


# the site names each picture by a hex stem: areas at /img/Map/Body/<stem>.png, event banners at /img/EventMap/Banner/<stem>.png
_AREA_IMAGE_STEM = re.compile(r"/img/(Map/Body|EventMap/Banner)/([0-9a-f]{6,40})\.(?:png|jpg|jpeg|webp|gif)(?:\?.*)?$", re.I)


_AREA_IMAGE_HOSTS = ("https://maimaidx-eng.com", "https://maimaidx.jp")


AREA_IMAGE_KEY = re.compile(r"(?:banner_)?[0-9a-f]{6,40}")


def area_image_key(image_url: str) -> str:
    """The key a picture is cached under: the site's own file stem (banners prefixed) when the address has one, else a hash.

    A stem key can be turned back into the address, so a picture missing from the cache
    can be fetched when it is first asked for.

    :param image_url: The address the picture is served from.
    :type image_url: str
    :rtype: str
    """
    if not image_url:
        return ""
    match = _AREA_IMAGE_STEM.search(image_url)
    if match:
        return ("banner_" if match.group(1).lower().startswith("eventmap") else "") + match.group(2).lower()
    return hashlib.sha1(image_url.split("?")[0].encode("utf-8")).hexdigest()


def _period_bounds(text: str) -> Optional[List[int]]:
    """[start, end] in milliseconds since the epoch from "YYYY/MM/DD HH:MM～YYYY/MM/DD HH:MM" anywhere in `text`, JST."""
    match = re.search(r"(\d{4})/(\d{2})/(\d{2})\s+(\d{2}):(\d{2})\s*～\s*(\d{4})/(\d{2})/(\d{2})\s+(\d{2}):(\d{2})", text or "")
    if not match:
        return None
    sy, sm, sd, sh, smin, ey, em, ed, eh, emin = match.groups()
    try:
        start = datetime.fromisoformat(f"{sy}-{sm}-{sd}T{sh}:{smin}:00+09:00")
        end = datetime.fromisoformat(f"{ey}-{em}-{ed}T{eh}:{emin}:00+09:00")
    except ValueError:      # digits in the right places that are no date, such as month 13
        return None
    return [int(start.timestamp() * 1000), int(end.timestamp() * 1000)]


# one registry for the whole process: a picture found on disk is remembered, and a picture being
# fetched holds a lock so a second asker (another user's read, the site, the bot) waits instead of fetching too
_area_images_known: Dict[str, Path] = {}


_area_images_lock = threading.Lock()


_area_image_fetching: Dict[str, threading.Lock] = {}


# Every miss is two requests to maimai DX NET, so a key the site did not have is not asked for again for a
# while, and a run of misses stops every fetch by key until they age out. Only the bot fetches by key, with
# keys from pages that were read, so they rarely miss; the site's visitors get cached pictures only.
_RETRY_AFTER = 600.0

_MAX_MISSES = 32

_missed: Dict[str, float] = {}


def area_image_path(key: str) -> Optional[Path]:
    """The cached picture of an area by its key, or None.

    :param key: The chart, as ``(title, chart type, difficulty)``.
    :type key: str
    :rtype: Optional[Path]
    """
    if not AREA_IMAGE_KEY.fullmatch(key or ""):
        return None
    with _area_images_lock:
        known = _area_images_known.get(key)
    if known is not None and known.exists():
        return known
    for suffix in (".png", ".jpg", ".webp", ".gif"):
        candidate = AREA_IMAGE_DIR / f"{key}{suffix}"
        if candidate.exists():
            with _area_images_lock:
                _area_images_known[key] = candidate
            return candidate
    return None


def _fetch_lock(key: str) -> threading.Lock:
    with _area_images_lock:
        return _area_image_fetching.setdefault(key, threading.Lock())


def ensure_area_image(key: str) -> Optional[Path]:
    """The cached picture, fetching it by its stem from the site when it is not there yet; None when it cannot be had.

    :param key: The chart, as ``(title, chart type, difficulty)``.
    :type key: str
    :rtype: Optional[Path]
    """
    path = area_image_path(key)
    if path is not None or not AREA_IMAGE_KEY.fullmatch(key or "") or len(key) == 40:
        return path
    now = time.monotonic()
    with _area_images_lock:
        for old in [k for k, at in _missed.items() if now - at >= _RETRY_AFTER]:
            del _missed[old]
        if key in _missed or len(_missed) >= _MAX_MISSES:
            return None
        _missed[key] = now      # held as a miss while it is fetched, so asks arriving together cannot all get past the cap
    folder, stem = ("EventMap/Banner", key[len("banner_"):]) if key.startswith("banner_") else ("Map/Body", key)
    for host in _AREA_IMAGE_HOSTS:
        if cache_area_image(f"{host}/maimai-mobile/img/{folder}/{stem}.png"):
            with _area_images_lock:
                _missed.pop(key, None)
            return area_image_path(key)
    return None


def cache_area_image(image_url: str, cookies: str = "") -> str:
    """Fetch an area's picture from maimai DX NET once and keep it under data/; returns its key, or "".

    The pictures are the same artwork the cabinet shows. They are served without
    a session, so the first try goes bare and the saved sign-in is only sent when that fails.

    :param image_url: The address the picture is served from.
    :type image_url: str
    :param cookies: The cookie header to send.
    :type cookies: str
    :rtype: str
    """
    if not image_url:
        return ""
    key = area_image_key(image_url)
    if area_image_path(key) is not None:
        return key
    try:
        with _fetch_lock(key):
            if area_image_path(key) is not None:      # fetched by whoever held the lock first
                return key
            return _fetch_area_image(image_url, key, cookies)
    finally:
        # the lock only matters while a fetch is under way; kept, there would be one for every key ever asked for
        with _area_images_lock:
            _area_image_fetching.pop(key, None)


def _fetch_area_image(image_url: str, key: str, cookies: str) -> str:
    for attempt in ("", cookies) if cookies else ("",):
        content = fetch_maimai_image(image_url, attempt)
        if content:
            try:
                AREA_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
                target = AREA_IMAGE_DIR / f"{key}{_image_suffix(content)}"
                write_whole(target, content)
            except OSError as error:
                logger.info(f"Area image could not be saved: {error}")
                return ""
            with _area_images_lock:
                _area_images_known[key] = target
            logger.info(f"Area picture {key} cached ({len(content):,} bytes), shared by every account")
            return key
    return ""
