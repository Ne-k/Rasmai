from typing import Any, Dict, Sequence

from rasmai.images.posters import CoverFn, _esc, fit_across, kind_mark, panel, rank_mark, stats, tier, tier_mark
from rasmai.images.pages.common import _image
from rasmai.scraping.scraper.favorites import FAVORITES_LIMIT


def _tile(position: int, song: Dict[str, Any], cover_html: CoverFn) -> str:
    best = song.get("best")
    tag = '<div class="rs-tags"><span class="rs-tag">added by Rasmai</span></div>' if song.get("added") else ""
    if not best:
        return (f'<div class="track" style="--tier:var(--rule)"><div class="track-stub"><b>{position}</b></div>'
                f'<div class="track-body"><div class="track-name"><b>{_esc(song["title"])}</b></div>{cover_html(song.get("cover", ""), "track-jacket")}'
                f'<div class="track-score"><b>no score yet</b></div>{tag}</div></div>')
    name, ink = tier(best["difficulty"])
    return (f'<div class="track" style="--tier:{ink}"><div class="track-stub"><b>{position}</b>{tier_mark(best["difficulty"])}</div>'
            f'<div class="track-body"><div class="track-name"><b>{_esc(song["title"])}</b>{kind_mark(best["type"])}</div>'
            f'{cover_html(song.get("cover", ""), "track-jacket")}'
            f'<div class="track-score"><b>{float(best["accuracy"]):.4f}%</b><small>{_esc(name)} {_esc(best["level"])}</small></div>'
            f'<div class="track-foot"><span>{rank_mark(best["rank"])}</span></div>{tag}</div></div>')


def favorites_image_html(songs: Sequence[Dict[str, Any]], player_name: str, avatar_b64: str, cover_html: CoverFn, date_text: str = "") -> str:
    """The player's favorites on DX NET as one board: a banner counting the ones they ticked and the ones Rasmai added, then a jacket
    tile per song with the player's best on it when there is one, and Rasmai's tag on the songs it added.

    :param songs: The favorites in the page's order, each ``{"title", "added", "cover", "best"}``; ``best`` is None or
        ``{"difficulty", "type", "level", "accuracy", "rank"}``.
    :type songs: Sequence[Dict[str, Any]]
    :param player_name: The player's name on maimai DX NET.
    :type player_name: str
    :param avatar_b64: The player's avatar, base64 encoded.
    :type avatar_b64: str
    :param cover_html: Draws a chart's jacket, or the empty jacket for a song with no cover.
    :type cover_html: CoverFn
    :param date_text: The date to print on the image.
    :type date_text: str
    :rtype: str
    """
    added = sum(1 for song in songs if song.get("added"))
    scored = sum(1 for song in songs if song.get("best"))
    banner = (f'<div class="banner"><div class="sum"><span>{len(songs) - added}<small>you ticked</small></span><i>+</i>'
              f'<span>{added}<small>added by Rasmai</small></span><i>=</i><span><b>{len(songs)}</b><small>of {FAVORITES_LIMIT} favorites</small></span></div>'
              f'{stats((("With a score", str(scored)), ("Free", str(max(0, FAVORITES_LIMIT - len(songs))))))}</div>')
    if songs:
        tiles = "".join(_tile(position, song, cover_html) for position, song in enumerate(songs, 1))
        shelf = f'<div class="tracks" style="--across:{fit_across(len(songs))}">{tiles}</div>'
    else:
        shelf = '<div class="rs-empty">No favorite songs on DX NET yet.</div>'
    body = banner + panel("pink run", "Favorites on DX NET", shelf, "read from DX NET just now and not kept")
    return _image("Favorites", player_name, avatar_b64, str(len(songs)), f"of {FAVORITES_LIMIT} favorites", body, date_text)
