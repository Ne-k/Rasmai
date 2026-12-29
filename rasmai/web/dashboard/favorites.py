from typing import Any, Dict, List, Tuple
import logging

from rasmai.bot.builders import favorites
from rasmai.bot.builders.charts.index import shared_index
from rasmai.scraping.scraper import SessionRejected, SignedOutMidRead
from rasmai.scraping.scraper.favorites import FAVORITES_LIMIT, Favorite, FavoritesPageChanged, FavoritesUnconfirmed
from rasmai.security import RateLimiter, public_reason
from rasmai.storage.db import favorites_added, favorites_agreed, get_connected_account
from rasmai.web.dashboard.analysis import StillBuilding, analysis_for_user

logger = logging.getLogger(__name__)

ACTIONS = ("read", "toggle", "add", "remove_added")
MOST_TITLES = 25
# presses per account that reach maimai DX NET: each is a live request there with the player's sign-in, and the site's own
# limit is per visitor and far wider. Twenty a minute is more than a person ticking songs one by one gets to
presses = RateLimiter(20, 60)


def _refused(status: int, code: str, message: str, **more: Any) -> Tuple[int, Dict[str, Any]]:
    return status, {"ok": False, "error": code, "message": message, **more}


def read_failed(error: Exception, what: str, user_id: str) -> Tuple[int, Dict[str, Any]]:
    """The answer for a press DX NET did not carry out: link again, try again, or what went wrong. Called while the error is handled.

    :param error: What the read or the save raised.
    :type error: Exception
    :param what: What was asked for, ``"favorites"`` or ``"friends"``.
    :type what: str
    :param user_id: The signed-in person's id.
    :type user_id: str
    :rtype: Tuple[int, Dict[str, Any]]
    """
    from rasmai.errors import expected, report
    if isinstance(error, SessionRejected):
        logger.info("%s failed: SessionRejected", what)
        return _refused(409, "relink", "maimai DX NET no longer takes your saved sign-in. Link your maimai account again, then try once more.")
    if isinstance(error, (SignedOutMidRead, favorites.SaveInFlight)):
        logger.info("%s failed: %s", what, type(error).__name__)
        return _refused(409, "try_again", public_reason(error))
    if expected(error):
        logger.info("%s failed: %s", what, type(error).__name__)
        return _refused(502, "failed", f"Couldn't reach your {what}: {public_reason(error)}")
    return _refused(502, "failed", f"Couldn't reach your {what}.", errorId=report(error, f"{what} failed", {"User": user_id}))


def favorites_change(user_id: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """One press of a favorites button on the dashboard: read the player's favorites on DX NET, or change them the way the
    Discord buttons do. Nothing calls this but a press, and nothing it reads is kept.

    :param user_id: The signed-in person's id.
    :type user_id: str
    :param body: ``{"action", "titles"}``: ``read``, ``toggle`` (one title), ``add`` (up to 25) or ``remove_added``.
    :type body: Dict[str, Any]
    :returns: The status, and the answer: the ticked songs as title and whether Rasmai added each, never a checkbox value.
    :rtype: Tuple[int, Dict[str, Any]]
    """
    action, titles = (body.get("action"), body.get("titles")) if isinstance(body, dict) else (None, None)
    if not isinstance(action, str) or action not in ACTIONS:
        return _refused(400, "bad_request", "That isn't something favorites can do.")
    if action in ("toggle", "add"):
        most = 1 if action == "toggle" else MOST_TITLES
        if not (isinstance(titles, list) and 1 <= len(titles) <= most and all(isinstance(title, str) and 1 <= len(title) <= 200 for title in titles)):
            return _refused(400, "bad_request", f"Choose {'one song' if most == 1 else f'1 to {most} songs'}.")
    if not favorites_agreed(user_id):
        return _refused(409, "not_agreed", "Favorites are off. Turn them on from the Account tab first.")
    own: List[Favorite] = []
    already: List[Favorite] = []
    if action in ("toggle", "add"):
        try:
            cached = analysis_for_user(user_id)
        except StillBuilding:
            return _refused(409, "try_again", "Rasmai is still reading your scores. Try again in a moment.")
        # the player's own chart database, since a Japan account has songs the shared one leaves out
        index = cached.analyzer.chart_index if cached else shared_index()
        # the genre block comes from the chart database, never from the browser
        songs = [favorites.place(title, index) for title in dict.fromkeys(titles)]
        if None in songs:
            return _refused(400, "bad_request", f"DX NET's favorites page doesn't list {'that song' if action == 'toggle' else 'one of those songs'}, so nothing was changed.")
        choose = favorites.choose_toggle(user_id, *songs[0], own) if action == "toggle" else favorites.choose_add(songs, already)
    else:
        choose = favorites.choose_added(user_id) if action == "remove_added" else lambda page: ((), ())
    if not (get_connected_account(user_id, False) or {}).get("token"):
        return _refused(409, "relink", "Favorites need a maimai DX NET sign-in. Link your maimai account, then try again.")
    if not presses.allow(user_id):
        return _refused(429, "rate_limited", "That's a lot of presses at once. Give it a minute, then try again.")
    try:
        # in this thread: `save` holds the player's lock, so this and a save from Discord cannot overlap
        done = favorites.save(user_id, choose)
    except FavoritesUnconfirmed as error:
        logger.info("favorites failed: unconfirmed after %s", type(error.__cause__).__name__)
        return _refused(409, "unconfirmed", str(error), before=error.before)
    except FavoritesPageChanged as error:
        logger.info("favorites failed: FavoritesPageChanged")
        return _refused(409, "page_changed", str(error))
    except Exception as error:
        return read_failed(error, "favorites", user_id)
    ticked = [song for song in done.page if song.checked]
    added = set(favorites_added(user_id))
    if action == "toggle":
        message = favorites.toggle_text(done, own, str)
    elif action == "add":
        message = favorites.add_text(done, len(songs), already, str)
    elif done.lost:
        message = favorites.lost_text(done, str)
    elif action == "read":
        message = favorites.read_note(len(ticked))
    else:
        message = (f"Removed {len(done.removed)} from your favorites on DX NET. That's {len(ticked)} of {FAVORITES_LIMIT}."
                   if done.removed else "Nothing was removed from your favorites on DX NET.")
    answer: Dict[str, Any] = {
        "ok": True, "message": message, "count": len(ticked), "limit": FAVORITES_LIMIT,
        "page": [{"title": song.title, "rasmai": song.song in added} for song in ticked],
        "added": [title for title, _genre in done.added], "removed": [title for title, _genre in done.removed],
    }
    if own:
        answer["own"] = own[0].title
    if done.free is not None:
        answer["free"] = done.free
    if done.lost:
        answer.update(lost=[title for title, _genre in done.lost], restored=done.restored)
    return 200, answer
