from datetime import datetime, timedelta
from typing import Dict, List, Mapping, Optional, Tuple
import html
import json
import logging
import re
import threading
import time
import unicodedata
import urllib.parse

import requests

from rasmai.config import USER_AGENT
from rasmai.engine.analysis import loose_title
from rasmai.romaji import has_kana, romanize, skeleton
from rasmai.storage.db import source_state_get, source_state_set

logger = logging.getLogger(__name__)


# SilentBlue is the RemyWiki sister site for SEGA's rhythm games. Pages are named in English
# or romaji, but each song page displays the song's real title, which the API lists for the
# whole category, and ends with a Videos section of YouTube embeds, one per chart.
WIKI = "https://silentblue.remywiki.com"


CATEGORY = "Category:maimai_Songs"


TIMEOUT = 12


TITLES_SOURCE = "silentblue_display_titles"    # payload is page -> displayed title


TITLES_TTL = timedelta(days=7)        # the song list changes with each version


FOUND_TTL = timedelta(days=30)        # a page may gain videos later


MISSING_TTL = timedelta(days=7)       # a song may get a page later


_lock = threading.Lock()              # one crawl of the category at a time


_next_request = 0.0                   # one request a second, across threads


_pace = threading.Lock()


_TITLES_API = (f"{WIKI}/api.php?action=query&generator=categorymembers&gcmtitle={CATEGORY}&gcmlimit=500"
               "&prop=pageprops&ppprop=displaytitle&format=json&formatversion=2")


_CATEGORY_LINK = re.compile(r'<li><a href="/[^"]*" title="([^"]*)"')


_PAGEFROM = re.compile(r'pagefrom=([^"&#]*)')


DIFFICULTIES = {"basic": "basic", "advanced": "advanced", "expert": "expert", "master": "master", "remaster": "remaster"}


def _get(url: str) -> Optional[str]:
    """One polite GET: identified, paced, and never raising.

    :param url: The address to fetch.
    :type url: str
    :rtype: Optional[str]
    """
    global _next_request
    with _pace:
        now = time.monotonic()
        start = max(now, _next_request)
        _next_request = start + 1.0
    if start > now:
        time.sleep(start - now)
    try:
        response = requests.get(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "en"}, timeout=TIMEOUT)
    except requests.RequestException as error:
        logger.info("wiki fetch failed for %s: %s", url, error)
        return None
    if response.status_code != 200 or "Just a moment" in response.text[:2000]:
        logger.info("wiki refused %s (%s)", url, response.status_code)
        return None
    return response.text


def page_url(title: str) -> str:
    return f"{WIKI}/{urllib.parse.quote(title.replace(' ', '_'), safe='!()~*:,')}"


def crawl_display_titles() -> Dict[str, str]:
    """Every page in the maimai songs category with the song title it displays, from the API.

    :returns: Page title to song title; empty unless the API answered in full.
    :rtype: Dict[str, str]
    """
    found: Dict[str, str] = {}
    more = ""
    for _page in range(40):      # at most 40 pages, 500 each
        try:
            data = json.loads(_get(_TITLES_API + more) or "")
            for page in data["query"]["pages"]:
                if page.get("ns") != 0:
                    continue
                shown = html.unescape(re.sub(r"<[^>]+>", "", page.get("pageprops", {}).get("displaytitle", ""))).strip()
                # a page with no display title is named with the song's real title already
                found[page["title"]] = shown or found.get(page["title"]) or page["title"]
            if "continue" not in data:
                return found
            more = "&" + urllib.parse.urlencode(data["continue"])
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            logger.info("wiki title API gave no usable answer: %r", error)
            return {}
    return {}


def crawl_titles() -> List[str]:
    """Every page in the maimai songs category, walking the listing 200 at a time; the fallback when the API fails.

    :rtype: List[str]
    """
    titles: List[str] = []
    seen_from = set()
    url = f"{WIKI}/{CATEGORY}"
    for _page in range(40):
        text = _get(url)
        if text is None:
            break
        titles.extend(html.unescape(t) for t in _CATEGORY_LINK.findall(text) if not t.startswith("Category:"))
        nexts = [n for n in _PAGEFROM.findall(text) if n not in seen_from]
        if not nexts:
            break
        seen_from.add(nexts[0])
        url = f"{WIKI}/{CATEGORY}?pagefrom={nexts[0]}"
    return sorted(set(titles))


_loaded: Tuple[str, Dict[str, str]] = ("", {})


def _load(payload: str) -> Dict[str, str]:
    """The same dict for the same payload, so callers can memoize on it."""
    global _loaded
    if _loaded[0] != payload:
        _loaded = (payload, json.loads(payload))
    return _loaded[1]


def wiki_titles(refresh: bool = False) -> Dict[str, str]:
    """The map of wiki page to the song title it displays, crawled when missing or older than a week."""
    state = source_state_get(TITLES_SOURCE)
    if state and state.get("payload") and not refresh:
        try:
            checked = datetime.fromisoformat(state["checked_at"])
            if datetime.now() - checked < TITLES_TTL:
                return _load(state["payload"])
        except (ValueError, KeyError, json.JSONDecodeError):
            pass
    with _lock:
        state = source_state_get(TITLES_SOURCE)
        if state and state.get("payload") and not refresh:
            try:
                if datetime.now() - datetime.fromisoformat(state["checked_at"]) < TITLES_TTL:
                    return _load(state["payload"])
            except (ValueError, KeyError, json.JSONDecodeError):
                pass
        if not (state and state.get("payload")) and _fresh_fallback():
            return _fresh_fallback()
        titles = crawl_display_titles()
        if not titles and state and state.get("payload"):
            source_state_set(TITLES_SOURCE, payload=state["payload"])   # keep the stale map and wait out a TTL before crawling again
            return _load(state["payload"])
        if not titles:
            global _fallback
            # with no API and nothing stored, the listing's page names still match the songs titled in English
            _fallback = (time.monotonic(), {title: title for title in crawl_titles()})      # in memory only, so one failed API call does not stand for a week
            return _fallback[1]
        source_state_set(TITLES_SOURCE, payload=json.dumps(titles, ensure_ascii=False))
        logger.info("wiki title list: %d maimai songs", len(titles))
        return titles


_fallback: Tuple[float, Dict[str, str]] = (0.0, {})
_FALLBACK_TTL = 3600


def _fresh_fallback() -> Dict[str, str]:
    checked, titles = _fallback
    return titles if titles and time.monotonic() - checked < _FALLBACK_TTL else {}


_titles_memo: Tuple[float, Dict[str, str]] = (0.0, {})


def cached_titles() -> Dict[str, str]:
    """The stored page-to-song-title map, never crawling; re-read every hour, or every five minutes while there is none."""
    global _titles_memo
    checked, titles = _titles_memo
    if time.monotonic() - checked < (3600 if titles else 300):
        return titles or _fresh_fallback()
    state = source_state_get(TITLES_SOURCE)
    found: Dict[str, str] = {}
    if state and state.get("payload"):
        try:
            found = _load(state["payload"])
        except (ValueError, TypeError, json.JSONDecodeError):
            found = {}
    _titles_memo = (time.monotonic(), found)
    return found or _fresh_fallback()


def _key(title: str) -> str:
    """`loose_title`, or the title itself when it is nothing but symbols (+♂, ∀)."""
    return loose_title(title) or unicodedata.normalize("NFKC", title).strip()


# the wiki has one page for this song and its edit, so no title matches exactly
PAGE_OVERRIDES = {"Scream out! -maimai SONIC WASHER Edit-": "Scream out!"}


class AliasIndex:
    """The wiki's pages keyed by the song title each one displays, so a song meets its page by its own title."""

    def __init__(self, titles: Mapping[str, str]):
        self.titles = titles
        self.by_title: Dict[str, List[str]] = {}
        for page, shown in titles.items():
            self.by_title.setdefault(_key(shown), []).append(page)
        self.by_skeleton: Dict[str, List[str]] = {}
        for page in titles:
            self.by_skeleton.setdefault(skeleton(page), []).append(page)

    def find(self, title: str) -> Optional[str]:
        """The page that displays this song's title; a utage chart ([宴]...) is on its song's page.

        :param title: The song title.
        :type title: str
        :rtype: Optional[str]
        """
        if PAGE_OVERRIDES.get(title) in self.titles:
            return PAGE_OVERRIDES[title]
        for wanted in dict.fromkeys((title, re.sub(r"^\[.\]", "", title))):
            pages = self.by_title.get(_key(wanted), [])
            pages = [page for page in pages if self.titles[page] == wanted] or pages    # ECHO and ECHO, differ only by a comma
            if len(pages) == 1:
                return pages[0]
            if wanted in pages:          # two songs are titled Link: take the page named just that
                return wanted
        return None

    def guess(self, title: str, reading: str) -> Optional[str]:
        """A page named by the romanised title or reading, for a page that displays no title; the caller must verify it.

        :param title: The song title.
        :type title: str
        :param reading: The song's title as it is read.
        :type reading: str
        :rtype: Optional[str]
        """
        keys = {skeleton(romanize(reading))} if reading else set()
        if has_kana(title) and not re.search(r"[一-鿿]", title):   # romanize cannot read kanji
            keys.add(skeleton(romanize(title)))
        keys.discard("")
        pages = [page for key in keys for page in self.by_skeleton.get(key, [])]
        return pages[0] if len(pages) == 1 else None
