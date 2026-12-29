from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
import re

from rasmai.config import get_maimai_base_url
from rasmai.engine.analysis import stored_title
from rasmai.scraping.scraper.markup import attr, parse, select, select_one, text
from rasmai.scraping.scraper.pages import ScorePages
from rasmai.scraping.scraper.profile import ProfilePages

# the list holds a hundred friends, ten to a page
FRIEND_PAGES = 10
# DX NET's number for each difficulty
DIFFICULTIES = {"basic": 0, "advanced": 1, "expert": 2, "master": 3, "remaster": 4}
# DX NET numbers the levels from 1 in this order
LEVELS = ("1", "2", "3", "4", "5", "6", "7", "7+", "8", "8+", "9", "9+", "10", "10+", "11", "11+", "12", "12+", "13", "13+", "14", "14+", "15")
_FC = {"fc": "FC", "fcp": "FC+", "ap": "AP", "app": "AP+"}
_FS = {"sync": "SYNC", "fs": "FS", "fsp": "FS+", "fsd": "FDX", "fsdp": "FDX+", "fdx": "FDX", "fdxp": "FDX+"}


class FriendsPageChanged(ValueError):
    """DX NET's friend pages are not laid out the way this reads them, or the player is not a friend of this account."""


@dataclass
class Friend:
    idx: str            # DX NET's number for the friend, which every friend page is asked by
    name: str
    rating: int
    favorite: bool      # ticked as a favorite friend on DX NET


def parse_friends(html: str) -> Tuple[List[Friend], int]:
    """The friends on one page of DX NET's friend list, and how many pages the list has.

    :param html: The page.
    :type html: str
    :rtype: Tuple[List[Friend], int]
    """
    tree = parse(html)
    friends: Dict[str, Friend] = {}
    for row in tree.css(".see_through_block"):
        number, name = select_one(row, 'input[name="idx"]'), select_one(row, ".name_block")
        idx, shown = attr(number, "value").strip() if number else "", text(name, "") if name else ""
        if not valid_friend(idx) or not shown:
            continue
        rating = select_one(row, ".rating_block")
        digits = re.sub(r"\D", "", text(rating, "")) if rating else ""
        friends[idx] = Friend(idx, shown, int(digits or 0), select_one(row, "img.friend_favorite_icon") is not None)
    pager = tree.css_first('form[action*="/friend/pages/"]')
    total = re.search(r"/\s*(\d+)", text(pager)) if pager else None
    return list(friends.values()), int(total.group(1)) if total else 1


def valid_friend(idx: Any) -> bool:
    """Whether this is a friend's number and nothing else: it comes back from the browser and goes into an address."""
    return isinstance(idx, str) and re.fullmatch(r"[0-9]{1,30}", idx) is not None


def _percent(cell: Any) -> Optional[float]:
    found = re.search(r"(\d+\.\d+)\s*%", text(cell))
    return float(found.group(1)) if found else None


def parse_friend_scores(html: str) -> List[Dict[str, Any]]:
    """Every chart the friend has played on one of DX NET's friend VS pages, with the player's own score beside theirs.

    :param html: The page, asked for by achievement.
    :type html: str
    :returns: ``title``, ``chart_type``, ``difficulty``, ``level``, ``theirs``, ``mine`` (None for a chart the player has not played),
        and the friend's ``fc`` and ``fs``.
    :rtype: List[Dict[str, Any]]
    """
    tree = parse(html)
    if tree.css_first(".friend_vs_block") is None:
        raise FriendsPageChanged("DX NET didn't show that friend's scores. They may no longer be on your friend list.")
    rows: List[Dict[str, Any]] = []
    for difficulty in DIFFICULTIES:
        for block in tree.css(f".music_{difficulty}_score_back"):
            name, level = select_one(block, ".music_name_block"), select_one(block, ".music_lv_block")
            # the player's score is the first cell and the friend's the last; the row under them holds the lamps the same way
            scores, lamps = select(block, f"td.{difficulty}_score_label"), select(block, "td.t_r")
            if name is None or level is None or len(scores) != 2 or not lamps:
                raise FriendsPageChanged("DX NET's friend scores page isn't laid out the way Rasmai reads it.")
            theirs = _percent(scores[1])
            if theirs is None:
                continue
            marks = [found.group(1) for found in (re.search(r"music_icon_(\w+)\.png", attr(icon, "src")) for icon in select(lamps[-1], "img")) if found]
            kind = select_one(block, "img.music_kind_icon")
            rows.append({
                "title": stored_title(text(name)) or "　", "chart_type": "dx" if kind and "music_dx" in attr(kind, "src") else "std",
                "difficulty": difficulty, "level": text(level), "theirs": theirs, "mine": _percent(scores[0]),
                "fc": next((_FC[mark] for mark in marks if mark in _FC), ""), "fs": next((_FS[mark] for mark in marks if mark in _FS), ""),
            })
    return rows


class FriendPages(ScorePages, ProfilePages):
    """Reading the friends of the account signed in with `fetch_official_player_profile`, and their scores."""

    def read_friends(self, region: str) -> List[Friend]:
        """Every friend on the account, the favorites first.

        :param region: ``"intl"`` or ``"jp"``.
        :type region: str
        :rtype: List[Friend]
        """
        home = f"{get_maimai_base_url(region)}/maimai-mobile/friend/"
        found, pages = parse_friends(self._fetch_official_html(self._official_session, home, f"{get_maimai_base_url(region)}/maimai-mobile/"))
        friends = {friend.idx: friend for friend in found}
        for page in range(1, min(pages, FRIEND_PAGES)):
            more, _pages = parse_friends(self._fetch_official_html(self._official_session, f"{home}pages/?type=next&idx={page}", home))
            friends.update((friend.idx, friend) for friend in more)
        return sorted(friends.values(), key=lambda friend: not friend.favorite)

    def read_friend_scores(self, region: str, idx: str, level: str = "", difficulty: str = "") -> List[Dict[str, Any]]:
        """A friend's scores on one level, or on one difficulty when no level is given. Either way it is one page of DX NET.

        :param region: ``"intl"`` or ``"jp"``.
        :type region: str
        :param idx: The friend's number.
        :type idx: str
        :param level: A displayed level such as ``"13+"``.
        :type level: str
        :param difficulty: The difficulty tier, such as ``"master"``; with a level, it narrows the level.
        :type difficulty: str
        :rtype: List[Dict[str, Any]]
        """
        if not valid_friend(idx):
            raise ValueError("That isn't a friend on DX NET.")
        home = f"{get_maimai_base_url(region)}/maimai-mobile/friend/"
        page = (f"friendLevelVs/battleStart/?scoreType=2&level={LEVELS.index(level) + 1}" if level
                else f"friendGenreVs/battleStart/?scoreType=2&genre=99&diff={DIFFICULTIES[difficulty]}")
        rows = parse_friend_scores(self._fetch_official_html(self._official_session, f"{home}{page}&idx={idx}", home))
        if level and any(row["level"] != level for row in rows):
            raise FriendsPageChanged("DX NET showed another level than the one asked for.")
        return [row for row in rows if row["difficulty"] == difficulty] if difficulty else rows
