from datetime import datetime
from typing import Dict, Any
import logging
import threading
import time

from rasmai.bot.state import reads
from rasmai.bot.state.cache import CachedAnalysis, cache_get, forget_analysis
from rasmai.bot.state.forget import Relinked, stop_if_relinked, swept_if_deleted
from rasmai.bot.state.snapshots import collect_judgements, persist_progress
from rasmai.bot.tasks.chart_db import resolve_unknown
from rasmai.config import MAIMAI_BASE_URLS, MAX_CONCURRENT_SCRAPES
from rasmai.scraping.kamaitachi import KamaitachiError
from rasmai.web.dashboard.imports import kamaitachi_account, merge_followed
from rasmai.scraping.scraper import MaimaiRatingAnalyzer, SessionRejected
from rasmai.errors import expected
from rasmai.security import public_reason
from rasmai.storage.db import (
    get_connected_account, judgement_pages, load_judgements, load_play_counts, load_recorded_plays,
    mark_session_expired, save_play_counts,
)

logger = logging.getLogger(__name__)


class RefreshJobs:
    """One score read per user at a time, started from the dashboard and followed by polling."""

    def __init__(self) -> None:
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(max(2, MAX_CONCURRENT_SCRAPES // 4))

    def status(self, user_id: str) -> Dict[str, Any]:
        with self._lock:
            job = self._jobs.get(user_id)
            return dict(job) if job else {"running": False}

    def start(self, user_id: str, account: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            job = self._jobs.get(user_id)
            if job and job.get("running"):
                return dict(job)
            began = datetime.now()
            elsewhere = reads.claim(user_id, reads.WEBSITE)
            job = {"running": True, "stage": "queued", "done": 0, "total": 0, "detail": "", "error": "",
                   "startedAt": began.isoformat(timespec="seconds")}
            if elsewhere is not None:
                # a Discord command is already reading this account: a second read would only slow both,
                # so this one waits its turn and is usually answered by that read
                job["detail"] = f"waiting for the read started from {elsewhere}"
            self._jobs[user_id] = job
        if elsewhere is None:
            threading.Thread(target=self._run, args=(user_id, account, job), daemon=True, name=f"refresh-{user_id}").start()
        else:
            threading.Thread(target=self._queue, args=(user_id, account, job, elsewhere, began),
                             daemon=True, name=f"refresh-{user_id}").start()
        return dict(job)

    def _queue(self, user_id: str, account: Dict[str, Any], job: Dict[str, Any], elsewhere: str, began: datetime) -> None:
        """Wait for the read another command holds, then take its result or read once it is free.

        :param user_id: The Discord user id.
        :type user_id: str
        :param account: The linked account, with its token and region.
        :type account: Dict[str, Any]
        :param job: The job the site polls.
        :type job: Dict[str, Any]
        :param elsewhere: What holds the read, for the message if the wait runs out.
        :type elsewhere: str
        :param began: When the button was pressed; only an analysis made after it answers this job.
        :type began: datetime
        """
        deadline = time.monotonic() + reads.WAIT_LIMIT
        while time.monotonic() < deadline:
            time.sleep(reads.WAIT_POLL)
            if reads.running(user_id) is not None:
                continue
            cached = cache_get(user_id)
            if cached is not None and cached.created >= began:
                with self._lock:
                    job.update({"running": False, "stage": "done", "detail": f"read just now by {elsewhere}, so not read again",
                                "finishedAt": datetime.now().isoformat(timespec="seconds")})
                return
            # that read failed or kept nothing, so the site reads for itself
            if reads.claim(user_id, reads.WEBSITE) is None:
                with self._lock:
                    job["detail"] = ""
                self._run(user_id, account, job)
                return
        with self._lock:
            job.update({"running": False, "stage": "failed",
                        "error": f"your scores are being read right now, started from {elsewhere}. "
                                 "Give it a moment and try again."})

    def _tell(self, job: Dict[str, Any]):
        def callback(key: str, done: int = 0, total: int = 0, detail: str = "") -> None:
            with self._lock:
                job.update({"stage": key, "done": done, "total": total, "detail": detail})
        return callback

    def _run(self, user_id: str, account: Dict[str, Any], job: Dict[str, Any]) -> None:
        tell = self._tell(job)
        try:
            if not account.get("token") and account.get("kamaitachi"):
                self._read_kamaitachi(user_id, job, tell)
            elif not account.get("token"):
                # a sign-in given up, or the last source removed: the stored scores stay on the page, and there is nothing to read them from
                with self._lock:
                    job.update({"running": False, "stage": "failed", "error": "maimai DX NET isn't linked. Link it again to read new scores."})
            else:
                self._read(user_id, account, job, tell)
        finally:
            # the slot goes back however this ended, or nothing could read this account again
            reads.release(user_id)

    def _read_kamaitachi(self, user_id: str, job: Dict[str, Any], tell: Any) -> None:
        """A refresh of an account with no maimai DX NET sign-in: the Kamaitachi profile it follows is read again."""
        try:
            with self._slots:
                tell("analysis", 0, 1)
                kamaitachi_account(user_id)
            with self._lock:
                job.update({"running": False, "stage": "done", "finishedAt": datetime.now().isoformat(timespec="seconds")})
        except KamaitachiError as error:
            # the profile renamed or gone, or Kamaitachi not answering: theirs to fix, and the stored scores stay as they are
            logger.info("Dashboard refresh stopped, Kamaitachi could not be read: %s", error.kind)
            with self._lock:
                job.update({"running": False, "stage": "failed", "error": str(error) or "Kamaitachi has no user with that name any more."})
        except Exception as error:
            logger.exception("Dashboard refresh from Kamaitachi failed")
            with self._lock:
                job.update({"running": False, "stage": "failed", "error": public_reason(error)})

    def _read(self, user_id: str, account: Dict[str, Any], job: Dict[str, Any], tell: Any) -> None:
        token = str(account["token"])
        try:
            with self._slots:
                region = account.get("region", "intl")
                if region not in MAIMAI_BASE_URLS:
                    region = "intl"
                analyzer = MaimaiRatingAnalyzer()
                analyzer.stored_details = judgement_pages(user_id)
                try:
                    snapshot = analyzer.fetch_official_maimai_snapshot(token, region, tell)
                except SessionRejected:
                    stop_if_relinked(user_id, token)        # the refusal is the old sign-in's, and the one linked since is still to be read
                    raise
                analyzer.player = snapshot["player"]
                analyzer.songs = snapshot["songs"]
                analyzer.recent_songs = snapshot.get("recentSongsData", [])
                analyzer.user_id = user_id
                analyzer.play_counts = load_play_counts(user_id)
                analyzer.recorded_plays = load_recorded_plays(user_id)
                analyzer.judgements = load_judgements(user_id)
                tell("analysis", 0, 1)
                recommendations, value_charts = analyzer.generate_recommendations()
                if resolve_unknown(analyzer, tell):
                    recommendations, value_charts = analyzer.generate_recommendations()
                wanted = analyzer.play_count_targets()
                if wanted:
                    fetched = analyzer.fetch_official_play_counts(wanted, region, tell)
                    if fetched:
                        stop_if_relinked(user_id, token)
                        save_play_counts(user_id, fetched)
                        analyzer.play_counts.update(fetched)
                        recommendations, value_charts = analyzer.generate_recommendations()
                stop_if_relinked(user_id, token)
                persist_progress(user_id, analyzer)
                from rasmai.bot.state.cache import cache_put
                cache_put(CachedAnalysis(user_id=user_id, region=region, analyzer=analyzer,
                                         recommendations=recommendations, value_charts=value_charts))
                stop_if_relinked(user_id, token)        # asked again after the writes, for a link that landed during them
            if swept_if_deleted(user_id):
                return
            with self._lock:
                job.update({"running": False, "stage": "done", "finishedAt": datetime.now().isoformat(timespec="seconds")})
            if account.get("kamaitachi"):
                # the profile followed beside the sign-in: its bests join the history, after the page has been told the read is done
                merge_followed(user_id)
            # the judgement pages of the plays just read, after the page has been told the read is done
            collect_judgements(user_id, analyzer, analyzer.recent_songs, region)
            swept_if_deleted(user_id)
        except Relinked:
            # linked again during the read: what was read is dropped, and the account linked now is read for the same button press
            forget_analysis(user_id)
            self._read(user_id, get_connected_account(user_id) or account, job, tell)
        except Exception as error:
            if isinstance(error, SessionRejected):
                # the player's sign-in ended, not a bug: the relink band tells them, so it stays out of the error channel
                mark_session_expired(user_id, token=token)
                logger.info("Dashboard refresh stopped, the session was signed out: %s", public_reason(error))
            elif expected(error):
                # maimai DX NET answering with an error page, or not at all, is theirs to fix: the person is told, and it is no bug to report
                logger.info("Dashboard refresh stopped, maimai DX NET could not be read: %s", public_reason(error))
            else:
                logger.exception("Dashboard refresh failed")
            with self._lock:
                job.update({"running": False, "stage": "failed", "error": public_reason(error)})


refresh_jobs = RefreshJobs()
