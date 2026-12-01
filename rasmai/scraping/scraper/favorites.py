from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Iterable, List, Optional, Tuple
import logging
import re

from bs4 import BeautifulSoup

from rasmai.config import get_maimai_base_url
from rasmai.engine.analysis import loose_title
from rasmai.scraping.scraper.pages import ScorePages
from rasmai.scraping.scraper.profile import ProfilePages

logger = logging.getLogger(__name__)

FAVORITES_LIMIT = 30
GENRES = range(1, 7)
# a song on the page: its title as DX NET writes it, and the genre block it sits in. One title can sit in two blocks
Song = Tuple[str, int]


class FavoritesPageChanged(ValueError):
    """DX NET's favorite songs page is not laid out the way this reads it, so nothing is sent to it."""


class FavoritesUnconfirmed(ValueError):
    """A change was sent to DX NET and the page could not be read back afterwards, so what it did is not known.
    ``before`` holds the titles that were favorites before it, for the player to check against."""

    def __init__(self, message: str, before: List[str]):
        super().__init__(message)
        self.before = before


@dataclass
class Favorite:
    title: str
    genre: int
    value: str          # the checkbox's value: good for this session only, never stored
    checked: bool

    @property
    def song(self) -> Song:
        return self.title, self.genre


@dataclass
class FavoriteChange:
    page: List[Favorite]                                # the page as last read
    added: List[Song] = field(default_factory=list)     # asked for, and seen ticked afterwards
    removed: List[Song] = field(default_factory=list)   # asked for, and seen unticked afterwards
    free: Optional[int] = None                          # set when the change would pass the limit: the slots left, and nothing was sent
    lost: List[Song] = field(default_factory=list)      # the player's own favorites the save dropped
    restored: bool = False                              # whether sending the old list back brought them all back


def parse_favorites(html: str) -> List[Favorite]:
    """Every song on DX NET's favorite songs page, in the page's order.

    The page is read strictly, because the list sent back replaces the player's whole list: a genre block this does not
    know, a checkbox with no title after it or a title with no checkbox is a page that changed, and is refused.

    :param html: The page.
    :type html: str
    :rtype: List[Favorite]
    """
    soup = BeautifulSoup(html or "", "html.parser")
    songs: List[Favorite] = []
    genre: Optional[int] = None
    box = None
    for tag in soup.find_all(True):
        marker = re.fullmatch(r"genre(\d+)", str(tag.get("name") or "")) if tag.name == "div" else None
        if marker or (tag.name == "input" and tag.get("type") == "checkbox"):
            if box is not None:
                raise FavoritesPageChanged("DX NET's favorites page has a checkbox with no song title, so nothing was changed.")
        if marker:
            genre = int(marker.group(1))
            if genre not in GENRES:
                raise FavoritesPageChanged("DX NET's favorites page has a genre Rasmai doesn't know, so nothing was changed.")
        elif tag.name == "input" and tag.get("type") == "checkbox":
            if genre is None or tag.get("name") != "music[]" or not str(tag.get("value") or ""):
                raise FavoritesPageChanged("DX NET's favorites page has a checkbox Rasmai can't place, so nothing was changed.")
            box = tag
        elif "favorite_music_name" in (tag.get("class") or []):
            # only the plain spaces around it go: one song's whole title is an ideographic space
            title = tag.get_text().strip(" \t\r\n")
            if box is None or not title:
                raise FavoritesPageChanged("DX NET's favorites page has a song title with no checkbox, so nothing was changed.")
            songs.append(Favorite(title, genre, str(box.get("value")), box.has_attr("checked")))
            box = None
    if box is not None or not songs:
        raise FavoritesPageChanged("DX NET's favorites page didn't list its songs the way Rasmai reads them, so nothing was changed.")
    if len({song.value for song in songs}) != len(songs):
        raise FavoritesPageChanged("DX NET's favorites page gave two songs the same checkbox, so nothing was changed.")
    return songs


def find_favorite(page: Iterable[Favorite], title: str, genre: int) -> Optional[Favorite]:
    """The one song on the page with this title in this genre block, or None when there is none or more than one.

    The title is matched as written first, then loosely, since the chart database and DX NET differ on symbols and width.

    :param page: The page, from `parse_favorites`.
    :type page: Iterable[Favorite]
    :param title: The song title.
    :type title: str
    :param genre: The genre block's number, 1 to 6.
    :type genre: int
    :rtype: Optional[Favorite]
    """
    block = [song for song in page if song.genre == genre]
    found = [song for song in block if song.title == title] or [song for song in block if loose_title(song.title) == loose_title(title) != ""]
    return found[0] if len(found) == 1 else None


class FavoritePages(ScorePages, ProfilePages):
    """Reading and changing the favorite songs of the account signed in with `fetch_official_player_profile`."""

    def _favorites_url(self, region: str) -> str:
        return f"{get_maimai_base_url(region)}/maimai-mobile/home/userOption/favorite/updateMusic/"

    def read_favorites(self, region: str) -> List[Favorite]:
        """The favorite songs page as it is now.

        :param region: ``"intl"`` or ``"jp"``.
        :type region: str
        :rtype: List[Favorite]
        """
        return self._read_favorites(region)[0]

    def _read_favorites(self, region: str) -> Tuple[List[Favorite], str]:
        """The page, and the form token a save has to carry."""
        html = self._fetch_official_html(self._official_session, self._favorites_url(region), f"{get_maimai_base_url(region)}/maimai-mobile/")
        token = self._official_session.cookies.get("_t") or ""
        if not token:
            hidden = BeautifulSoup(html, "html.parser").select_one('input[name="token"]')
            token = str(hidden.get("value") or "") if hidden else ""
        return parse_favorites(html), token

    def _send_favorites(self, region: str, values: List[str], token: str) -> None:
        """Replace the whole favorites list with these checkbox values."""
        url = self._favorites_url(region)
        answer = self._official_session.post(
            f"{url}set", data=[("idx", "99"), *(("music[]", value) for value in values), ("token", token)],
            headers={"Referer": url}, allow_redirects=False, timeout=30,
        )
        if answer.status_code >= 400 or "/error" in answer.headers.get("Location", ""):
            raise ValueError(f"DX NET refused the favorites list: HTTP {answer.status_code} -> {answer.headers.get('Location', '')}")

    def change_favorites(self, region: str, choose: Callable[[List[Favorite]], Tuple[Iterable[Song], Iterable[Song]]]) -> FavoriteChange:
        """Tick and untick songs in one save, then read the page back to see that it did that and nothing else.

        The list sent is every song ticked now, less the ones to untick, plus the ones to tick: DX NET takes it as the whole
        list. If the page read back is missing a favorite that was meant to stay, the list from before is sent once more.
        A sign-out before anything is sent raises as any read does; once the list has gone, a failure is `FavoritesUnconfirmed`.

        :param region: ``"intl"`` or ``"jp"``.
        :type region: str
        :param choose: Given the page, the songs to tick and the songs to untick. A song already as asked is left out.
        :returns: What the page showed afterwards.
        :rtype: FavoriteChange
        """
        before, token = self._read_favorites(region)
        asked_add, asked_remove = choose(before)
        ticked = [song for song in before if song.checked]
        if len(ticked) > FAVORITES_LIMIT:
            raise FavoritesPageChanged(f"DX NET shows more than {FAVORITES_LIMIT} favorites, which Rasmai didn't expect, so nothing was changed.")
        seen = Counter(song.song for song in before)
        by_song = {song.song: song for song in before}
        add = list(dict.fromkeys(asked_add))
        remove = set(asked_remove)
        if any(seen[song] != 1 for song in [*add, *remove]):
            raise FavoritesPageChanged("Rasmai couldn't find that song on DX NET's favorites page, or found it twice, so nothing was changed.")
        add = [song for song in add if not by_song[song].checked]
        remove = {song for song in remove if by_song[song].checked}
        if not add and not remove:
            return FavoriteChange(before)
        if len(ticked) + len(add) - len(remove) > FAVORITES_LIMIT:
            return FavoriteChange(before, free=FAVORITES_LIMIT - len(ticked))
        if not token:
            raise FavoritesPageChanged("DX NET's favorites page came without its form token, so nothing was changed.")
        keep = [song for song in ticked if song.song not in remove]
        try:
            self._send_favorites(region, [song.value for song in keep] + [by_song[song].value for song in add], token)
            after, token = self._read_favorites(region)
        except Exception as error:
            raise FavoritesUnconfirmed("DX NET didn't show your favorites after the change, so Rasmai recorded nothing. "
                                   "Check your favorites on DX NET.", [song.title for song in ticked]) from error
        now = Counter(song.song for song in after if song.checked)
        lost = list((Counter(song.song for song in keep) - now).elements())
        if lost:
            change = FavoriteChange(after, lost=lost)
            try:
                # the values are this session's, so the list from before can go back exactly as it was read
                self._send_favorites(region, [song.value for song in ticked], token)
                change.page = self.read_favorites(region)
                change.restored = not Counter(song.song for song in ticked) - Counter(song.song for song in change.page if song.checked)
            except Exception as error:
                logger.info("favorites restore failed: %s", type(error).__name__)
            return change
        return FavoriteChange(after, added=[song for song in add if now[song]], removed=[song for song in remove if not now[song]])
