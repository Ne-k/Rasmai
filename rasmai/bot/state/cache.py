from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple, Any

from rasmai.config import ANALYSIS_CACHE_MAX
from rasmai.engine import analysis
from rasmai.storage.db import holiday_now, home_view
from rasmai.storage.models import Recommendation
from rasmai.scraping.scraper import MaimaiRatingAnalyzer


# An hour: a rebuild is CPU under the interpreter lock, a few megabytes each is nothing on this machine, and every
# fresh read, refresh or quiet read replaces or drops the entry, so a longer life does not show old scores.
ANALYSIS_TTL = timedelta(minutes=60)


IMAGES_PER_USER = 12


class Bounded(dict):
    """What is built from one analysis and kept beside it: rendered images, and the routes and picks of each target, level
    and range asked for, which a typed option makes without end. The oldest go when there are too many."""

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        # routes and picks are built in worker threads: list() is one step, and pop() shrugs when another thread got there first
        for oldest in list(self)[:-IMAGES_PER_USER]:
            self.pop(oldest, None)


# shortcut: an image still rendering when the theme flips is stored after the clear, in the old theme; refuse it in __setitem__ if that matters
class Images(Bounded):
    """Rendered images, every one dropped once the holiday theme changes, since each was drawn in the theme of its day. Every builder
    asks ``key in images`` before it reads or draws, so that one question is where the theme is looked at."""

    def __init__(self):
        super().__init__()
        self.theme = holiday_now()

    def __contains__(self, key):
        theme = holiday_now()
        if theme != self.theme:
            self.clear()
            self.theme = theme
        return super().__contains__(key)


@dataclass
class CachedAnalysis:
    user_id: str
    region: str
    analyzer: "MaimaiRatingAnalyzer"
    recommendations: List[Recommendation]
    value_charts: Dict[str, Any]
    created: datetime = field(default_factory=datetime.now)
    checked: datetime = field(default_factory=datetime.now)     # when maimai DX NET last confirmed these scores are current
    plans: Dict[Tuple[Optional[int], bool, str], Any] = field(default_factory=Bounded)
    images: Dict[str, Optional[bytes]] = field(default_factory=Images)
    extras: Dict[str, Any] = field(default_factory=dict)
    analyses: Dict[Tuple[str, str], Tuple[List[Recommendation], Dict[str, Any]]] = field(default_factory=Bounded)   # (challenge, level filter)

    @property
    def start_rating(self) -> int:
        return int(self.analyzer.player.rating or 0) or self.analyzer.best50.total

    def analysis_for(self, challenge: str, level: Optional[str] = None) -> Tuple[List[Recommendation], Dict[str, Any]]:
        """(recommendations, summary) at a challenge level, computed on first use.

        :param challenge: How bold the targets are: ``"easy"``, ``"balanced"``, ``"hard"`` or ``"extreme"``.
        :type challenge: str
        :param level: A level (``13+``), a constant (``13.2``) or a range (``13.0-13.4``) to hold the picks to; None for everything.
        :type level: Optional[str]
        :rtype: Tuple[List[Recommendation], Dict[str, Any]]
        """
        challenge = challenge if challenge in analysis.CHALLENGES else "balanced"
        scope = str(level or "").strip() if level and analysis.constant_span(level) else ""
        key = (challenge, scope)
        # held in a local from here on: this runs in a worker thread, and the entry can be dropped from the dict under it
        found = self.analyses.get(key)
        if found is None:
            a = self.analyzer
            if challenge == getattr(a, "challenge", "balanced") and not scope:
                found = (self.recommendations, a.analysis_summary)
            else:
                candidates = analysis.generate_recommendations(
                    a.songs, a.play_profile, a.best50, a.chart_index, a.current_version, challenge=challenge, level=scope or None,
                )
                if not any(c.rating_gain > 0 for c in candidates) and challenge == "easy":
                    # safe steps exist but none moves this best-50: show the balanced picks and say so
                    recs, summary = self.analysis_for("balanced", scope or None)
                    summary = dict(summary or {})
                    summary["fallbackFrom"] = challenge
                    found = (recs, summary)
                else:
                    recs = [a._candidate_to_recommendation(c) for c in candidates]
                    summary = analysis.summarise(candidates, a.play_profile, a.best50)
                    if scope:
                        summary = dict(summary or {})
                        summary["scope"] = analysis.describe_span(scope)
                    found = (recs, summary)
            self.analyses[key] = found
        return found

    def bolder_level(self, target: Optional[int], stretch: bool, challenge: str,
                     difficulty: Optional[str] = None, min_level: Optional[str] = None) -> Optional[str]:
        """The first bolder target level whose route covers the goal, when this one does not.

        Every level's route is cached, so asking costs one build the first time and
        nothing afterwards.

        :param target: The rating to reach.
        :type target: Optional[int]
        :param stretch: Whether to allow targets beyond the challenge level's usual reach.
        :type stretch: bool
        :param challenge: How bold the targets are: ``"easy"``, ``"balanced"``, ``"hard"`` or ``"extreme"``.
        :type challenge: str
        :param difficulty: The difficulty tier, such as ``"master"``.
        :type difficulty: Optional[str]
        :param min_level: Hold the route to charts at this displayed level and above.
        :type min_level: Optional[str]
        :rtype: Optional[str]
        """
        order = list(analysis.CHALLENGES)
        if stretch or challenge not in order:
            return None
        for key in order[order.index(challenge) + 1:]:
            if self.plan_for(target, stretch, key, difficulty, min_level).reached:
                return key
        return None

    def forget(self, challenge: str) -> None:
        """Drop everything built for one challenge level: its picks, its routes and its posters.

        Play counts feed the ranking, so the moment more are read the level's results are stale. A
        poster's key carries the level between colons, never at the end, so it is matched by part.
        Each dict is copied with list() first, since a worker thread may be adding a route or picks to it.

        :param challenge: The level whose results are stale.
        :type challenge: str
        """
        for key in [k for k in list(self.analyses) if k[0] == challenge]:
            self.analyses.pop(key, None)
        for key in [k for k in list(self.plans) if k[2] == challenge]:
            self.plans.pop(key, None)
        for key in [k for k in list(self.images) if challenge in str(k).split(":")]:
            self.images.pop(key, None)

    def plan_for(self, target: Optional[int], stretch: bool, challenge: str = "balanced",
                 difficulty: Optional[str] = None, min_level: Optional[str] = None):
        challenge = challenge if challenge in analysis.CHALLENGES else "balanced"
        key = (target, stretch, challenge, difficulty or "", min_level or "")
        plan = self.plans.get(key)
        if plan is None:
            a = self.analyzer
            if target is None and not stretch and not difficulty and not min_level and challenge == getattr(a, "challenge", "balanced"):
                plan = a.plan
            else:
                plan = analysis.build_plan(
                    a.songs, a.play_profile, a.best50, a.chart_index, a.current_version,
                    start_rating=self.start_rating, goal_rating=target, stretch=stretch, challenge=challenge,
                    difficulty=difficulty, min_level=min_level,
                )
                if not plan.steps and challenge == "easy":
                    # a copy: the balanced plan is cached under its own key and must not say it stood in for anything
                    plan = replace(self.plan_for(target, stretch, "balanced", difficulty, min_level), fallback_from=challenge)
            self.plans[key] = plan
        return plan


# The third-party server a reply is about, "" for the player's own scores. A command's `server` option sets it, and a view's
# check sets it again when one of its buttons is pressed; work done behind a reply has none and so is about the player's own.
VIEWING: ContextVar[str] = ContextVar("rasmai_server", default="")

_analysis_cache: Dict[str, CachedAnalysis] = {}     # by user id, with the server after it for one of a third-party server


def _slot(user_id: str) -> str:
    return f"{user_id}|{VIEWING.get()}" if VIEWING.get() else user_id


def cache_get(user_id: str) -> Optional[CachedAnalysis]:
    cached = _analysis_cache.get(_slot(user_id))
    if cached and datetime.now() - cached.created < ANALYSIS_TTL:
        return cached
    _analysis_cache.pop(_slot(user_id), None)
    return None


def cache_put(cached: CachedAnalysis) -> None:
    # the expired go first: nobody is handed one again, and until the cap pushed them out they held
    # their memory, a few megabytes each, for as long as other people kept arriving
    now = datetime.now()
    for user_id in [k for k, v in list(_analysis_cache.items()) if now - v.created >= ANALYSIS_TTL]:   # list(): one step, so another thread's put cannot change it mid-walk
        _analysis_cache.pop(user_id, None)
    _analysis_cache[_slot(cached.user_id)] = cached
    while len(_analysis_cache) > ANALYSIS_CACHE_MAX:
        oldest = min(list(_analysis_cache.items()), key=lambda item: item[1].created)[0]
        _analysis_cache.pop(oldest, None)


def _slots(user_id: str) -> List[str]:
    return [key for key in list(_analysis_cache) if key == user_id or key.startswith(f"{user_id}|")]


def answer_held(user_id: str, server: str) -> bool:
    """Whether a command about to run can answer without a read of maimai DX NET, asked before its options are read.

    :param user_id: The Discord user id.
    :type user_id: str
    :param server: The third-party server the command names, or "" for none.
    :type server: str
    :rtype: bool
    """
    fresh = {key for key in _slots(user_id) if (held := _analysis_cache.get(key)) and datetime.now() - held.created < ANALYSIS_TTL}
    if server or user_id in fresh or not fresh:
        return bool(fresh)
    # only a third-party server's is held: enough for somebody whose own scores those are, while a player with a maimai sign-in still has to be read
    home = home_view(user_id)
    return bool(home) and f"{user_id}|{home}" in fresh


def forget_analysis(user_id: str) -> None:
    for key in _slots(user_id):
        _analysis_cache.pop(key, None)

