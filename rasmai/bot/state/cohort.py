from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional, Tuple
import logging
import math
import threading
import time

from rasmai.engine import cohort as model
from rasmai.engine.cohort import Cohort, Difficulty, Key

logger = logging.getLogger(__name__)

# A chart lookup that finds no copy held waits for the build (about 3 s at 5,000 players); with a copy held it answers
# from that, and the first-run guesses never wait: they start the hourly rebuild on a thread of its own.
REBUILD_AFTER = 3600.0
RETRY_AFTER = 300.0      # a build that failed is not tried again for this long, and the last good copy keeps answering


@dataclass
class _Built:
    cohort: Cohort
    found: Difficulty
    at: float
    # made once per build and handed to every analysis as it is: nobody may change it
    offsets: Dict[Key, float] = field(default_factory=dict)


_lock = threading.Lock()
_built: Optional[_Built] = None
_failed_at: Optional[float] = None


def _resolver() -> Tuple[Callable[[Dict[str, float]], Dict[Key, float]], Dict[Key, float]]:
    """How an account's stored bests become scores under the chart database's keys, and the listed constant of each chart."""
    from rasmai.bot.builders.charts import shared_index
    from rasmai.engine.analysis import stored_title
    index = shared_index()
    refs = index.values()
    seen: Dict[Key, int] = {}
    stored_as = {ref.key: (stored_title(ref.title).casefold(), ref.chart_type, ref.difficulty) for ref in refs}
    for ref in refs:
        seen[stored_as[ref.key]] = seen.get(stored_as[ref.key], 0) + 1
    # two songs can share a title ("Link", or "Heart Beats" and "Heartbeats" once stored) and a stored key carries no level to tell them by, so such a title is left out
    constants = {ref.key: float(ref.constant) for ref in refs if seen[stored_as[ref.key]] == 1 and ref.constant > 0}
    memo: Dict[str, Optional[Key]] = {}

    def best(raw: Dict[str, float]) -> Dict[Key, float]:
        scores: Dict[Key, float] = {}
        for stored, value in raw.items():
            if stored not in memo:
                parts = stored.rsplit("|", 2)
                ref = index.get((parts[0], parts[1], parts[2])) if len(parts) == 3 else None
                memo[stored] = ref.key if ref is not None and ref.key in constants else None
            key = memo[stored]
            if key is not None and value > scores.get(key, 0.0):
                scores[key] = value
        return scores
    return best, constants


def _build() -> _Built:
    from rasmai.storage.db.cohort import cohort_accounts
    started = time.monotonic()
    best, constants = _resolver()
    # an account's tag is its id: it only leaves a viewer out of their own neighbours and takes an opted-out
    # row out, stays in this process's memory, and is never returned or logged
    cohort = model.build_cohort(((str(user_id).encode(), rating, best(raw)) for user_id, rating, raw in cohort_accounts()), constants)
    found = model.fit_difficulty(cohort)
    logger.info("cohort built: %d players, %d charts with enough players, %.1fs", cohort.players, len(found.charts), time.monotonic() - started)
    offsets = {key: row[3] for key, row in found.charts.items() if math.isfinite(row[3])} if cohort.players >= model.MIN_COHORT else {}
    return _Built(cohort, found, time.monotonic(), offsets)


def _due() -> bool:
    now = time.monotonic()
    return (_built is None or now - _built.at >= REBUILD_AFTER) and (_failed_at is None or now - _failed_at >= RETRY_AFTER)


def _build_if_due() -> None:
    # the caller holds the lock, and whoever holds it lets it go here
    global _built, _failed_at
    try:
        if _due():
            try:
                _built, _failed_at = _build(), None
            except Exception:
                logger.exception("cohort build failed; keeping the last one")
                _failed_at = time.monotonic()
    finally:
        _lock.release()


def _held() -> Optional[_Built]:
    # with a copy held, a request that finds a build running serves the copy; with none, it waits for the build
    if _due() and _lock.acquire(blocking=_built is None):
        _build_if_due()
    return _built


def _start_build() -> None:
    """Build on a thread of its own when the held copy is due, so the caller never waits for it."""
    if _due() and _lock.acquire(blocking=False):
        try:
            threading.Thread(target=_build_if_due, name="cohort-build", daemon=True).start()
        except Exception:
            _lock.release()      # a thread that never started can't let the lock go, and every lookup would wait on it
            raise


def _row(built: _Built, key: Key) -> Dict[str, Any]:
    rate, expected, players, offset, error = built.found.charts[key]
    return {"rate": round(rate, 3), "expected": round(expected, 3), "players": players, "lean": model.lean(rate, expected, offset, error)}


def players() -> int:
    built = _held()
    return built.cohort.players if built is not None else 0


def difficulty(key: Key) -> Optional[Dict[str, Any]]:
    """What the cohort says about one chart, ``{"rate", "expected", "players", "lean"}``, or ``None`` when too few play it."""
    built = _held()
    if built is None or built.cohort.players < model.MIN_COHORT or key not in built.found.charts:
        return None
    return _row(built, key)


def offsets() -> Dict[Key, float]:
    """Every chart enough players have, with how it plays against charts of its level as log-odds; empty while the cohort is too small.

    The first-run guesses read these. No player is named, and a chart fewer than ``MIN_PLAYERS_DIFFICULTY`` have played is left out.
    This never waits for a build: it answers from the copy held, which is empty until the first build has finished, and starts
    a build on the side when that copy is due.
    """
    _start_build()
    built = _built
    return built.offsets if built is not None else {}


def observed_line(key: Key) -> str:
    """The sentence a chart gets in the bot, or ``""`` when too few players have played it.

    The site draws the same numbers in its own words, with the same caution beside them.
    """
    row = difficulty(key)
    if row is None:
        return ""
    where = {"harder": "harder than its level", "easier": "easier than its level"}.get(row["lean"], "about its level")
    return (f"SS or better by {row['rate']:.0%} of {row['players']} players, {row['expected']:.0%} expected for its level · {where}"
            " · rough guide, not hard data")


def drop(user_id: str) -> None:
    """Take one account's row out of what is held, and the difficulty fitted with it; a new fit is started at once."""
    global _built, _failed_at
    tag = str(user_id).encode()
    with _lock:      # a build that is reading right now finishes first, so the row is taken out of its result
        if _built is not None and tag in _built.cohort.tags:
            _built, _failed_at = _Built(_built.cohort.without(tag), Difficulty({}), float("-inf")), None
    _start_build()      # an analysis never builds, so without this its guesses would go without offsets until a lookup did


def reset() -> None:
    global _built, _failed_at
    with _lock:
        _built, _failed_at = None, None
