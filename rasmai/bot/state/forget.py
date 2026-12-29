from typing import Callable, List
import logging

logger = logging.getLogger(__name__)


def forget_user(user_id: str) -> None:
    """Drop everything this process holds in memory about one person, once their stored data is deleted.

    The database delete takes what is on disk; these are the copies held while the bot runs: the
    analysis and its pictures, a dashboard build waiting or just finished, a score read in progress,
    the map data of the last light check, when Mythos last failed them, the minute they were last seen, their Discord name
    and avatar on the developer page, and their row in the anonymous statistics. Each is dropped on its own, so one that is missing (a module
    never loaded in this process) does not keep the rest.

    :param user_id: The Discord user id.
    :type user_id: str
    """
    uid = str(user_id)

    def analysis() -> None:
        from rasmai.bot.state.cache import forget_analysis
        forget_analysis(uid)

    def dashboard_builds() -> None:
        from rasmai.web.dashboard import analysis as builds
        with builds._pending_guard:
            builds._pending.pop(uid, None)
            builds._finished.pop(uid, None)

    def score_read() -> None:
        from rasmai.web.dashboard.refresh import refresh_jobs
        with refresh_jobs._lock:
            refresh_jobs._jobs.pop(uid, None)

    def read_slot() -> None:
        from rasmai.bot.state import reads
        reads.release(uid)

    def light_check() -> None:
        from rasmai.bot.builders.results import stored
        stored._fresh_areas.pop(uid, None)

    def mythos_pause() -> None:
        from rasmai.bot.builders.results import servers
        servers._failed.pop(uid, None)

    def last_seen() -> None:
        from rasmai.storage.db import accounts
        accounts._SEEN.pop(uid, None)

    def developer_page() -> None:
        from rasmai.web.dashboard import admin
        admin._PEOPLE.pop(uid, None)

    def statistics() -> None:
        from rasmai.bot.state import cohort
        cohort.drop(uid)

    steps: List[Callable[[], None]] = [analysis, dashboard_builds, score_read, read_slot, light_check,
                                       mythos_pause, last_seen, developer_page, statistics]
    for step in steps:
        try:
            step()
        except Exception as error:
            # a step that fails leaves a deleted account's data in memory: worth knowing about, not a shrug
            logger.exception("forgetting %s: %s failed (%s)", uid, step.__name__, error)


class Relinked(Exception):
    """The player linked again while maimai was being read, so what was read may be another maimai account's."""


def stop_if_relinked(user_id: str, token: str) -> None:
    """Raise `Relinked` when the stored sign-in is no longer the one a read began with. Asked before the read stores anything.

    :param user_id: The Discord user id.
    :type user_id: str
    :param token: The sign-in the read used.
    :type token: str
    """
    from rasmai.storage.db import get_connected_account
    now = str((get_connected_account(user_id, False) or {}).get("token") or "")
    if now and now != token:
        raise Relinked()


def swept_if_deleted(user_id: str) -> bool:
    """Whether the account was deleted while maimai was being read for it; what the read stored on the way is then deleted too.

    The delete took what was stored at that moment. A read still running writes after it, for an id with no account
    left, which the sweep of expired accounts never meets.

    :param user_id: The Discord user id.
    :type user_id: str
    :rtype: bool
    """
    from rasmai.storage.db import delete_connected_account, get_connected_account
    if get_connected_account(user_id, False):
        return False
    # the maimai side only: a developer who unlinked maimai mid-read keeps their apps and site identity
    delete_connected_account(user_id, maimai_only=True)
    forget_user(user_id)
    return True
