from typing import Any, Dict, Tuple

from rasmai.bot.builders import friends
from rasmai.bot.state.cache import cache_get
from rasmai.scraping.scraper.friends import DIFFICULTIES, valid_friend
from rasmai.storage.db import get_connected_account
from rasmai.web.dashboard.favorites import _refused, read_failed
from rasmai.web.dashboard.lookup import chart_ref


def friends_answer(user_id: str, body: Any) -> Tuple[int, Dict[str, Any]]:
    """One press on the dashboard's Friends tab or a chart's page: the player's friends on DX NET, one friend's scores, or every friend's score on one chart.
    Nothing it reads is kept.

    :param user_id: The signed-in person's id.
    :type user_id: str
    :param body: ``{}`` for the list, ``{"friend", "level", "difficulty"}`` for that friend's scores, or ``{"chart": {"title", "type", "difficulty"}, "skip"}``
        for a chart, ``skip`` being how many friends the page has already.
    :type body: Any
    :returns: The status, and the friends, the scores or what `read_chart` gives.
    :rtype: Tuple[int, Dict[str, Any]]
    """
    asked = body if isinstance(body, dict) else {}
    friend, level, difficulty = (asked.get(name, "") for name in ("friend", "level", "difficulty"))
    if friend != "" and not (valid_friend(friend) and isinstance(level, str) and friends.split_level(level)
                             and isinstance(difficulty, str) and difficulty in ("", *DIFFICULTIES)):
        return _refused(400, "bad_request", "That isn't a friend, a level or a difficulty.")
    ref = None
    if "chart" in asked:
        chart, skip = asked["chart"] if isinstance(asked["chart"], dict) else {}, asked.get("skip", 0)
        named = [chart.get(name) for name in ("title", "type", "difficulty")]
        # DX NET lists a hundred friends at most
        if all(isinstance(name, str) and 0 < len(name) <= 200 for name in named) and type(skip) is int and 0 <= skip <= 100:
            ref = chart_ref(*named, cached=cache_get(user_id))
        if ref is None or ref.difficulty not in DIFFICULTIES:
            return _refused(400, "bad_request", "DX NET doesn't list that chart.")
    if not (get_connected_account(user_id, False) or {}).get("token"):
        return _refused(409, "relink", "Friends need a maimai DX NET sign-in. Link your maimai account, then try again.")
    if not (friends.chart_reads if ref else friends.reads).allow(user_id):
        return _refused(429, "rate_limited", friends.BUSY)
    try:
        if ref:
            return 200, {"ok": True, **friends.read_chart(user_id, ref, skip)}
        if friend:
            return 200, {"ok": True, "scores": friends.read_scores(user_id, friend, level, difficulty)}
        return 200, {"ok": True, "friends": [vars(found) for found in friends.read_friends(user_id)]}
    except Exception as error:
        return read_failed(error, "friends", user_id)
