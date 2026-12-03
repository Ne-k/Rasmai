import logging
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from rasmai.engine.analysis.rating import ACHIEVEMENT_CAP, BEST_HEADROOM, TOP_SCORE, Spread, odds_of
from rasmai.engine.cohort import RIDGE_TAU

logger = logging.getLogger(__name__)


# a best this far under what the player scores at that level, from a play or two, is a run that was
# dropped, not the chart's difficulty for them: measured in between-chart spreads, and never less than the gap
DROPPED_BEST_SPREADS = 2.0


DROPPED_BEST_GAP = 2.0


DROPPED_BEST_PLAYS = 2


# a first run on an unfamiliar chart lands under the curve: a flat cost, and more for a player whose scores scatter
FIRST_PASS_DROP = 0.35


FIRST_PASS_SCATTER = 0.4


# Each pair is (width at a perfect score, added per point under 101), above the expected score and then below it. Near
# the top runs fall short by more than they overshoot; played charts cross over under about 97.4. Fitted on runs before
# 2026-10-26, then moved halfway toward one symmetric width (0.29 plus 0.30 per point under 101, first runs 25% wider);
# on the runs after that date each tail held 14-16%, and first runs landed inside the range 70.7% of the time against 68%.
RUN_SPREAD = ((0.21, 0.32), (0.46, 0.25))


FIRST_RUN_SPREAD = ((0.44, 0.32), (0.36, 0.43))


# the replay holds almost no predictions under 80, so the spread stops widening there
SPREAD_MEASURED_FROM = 80.0


# stored beside every first-play guess kept for grading; change it whenever a first run would be guessed differently
SCORE_MODEL = "best-as-peak-2026-12"


# where the typical run on a chart sits against the best held, by plays on it: best + LIFT - FADE * ln(plays). Read off
# half the players' recorded plays (export of 2026-12-02): about +0.3 after one play, level with the best near four,
# -0.3 by fifteen and -0.4 past thirty, where the old pull to the best quoted 37% odds of a new best and 18% came
REPLAY_LIFT = 0.32
REPLAY_FADE = 0.20


# achievement points per unit of a chart's community offset (log-odds of an SS against charts of its level),
# fitted on the first plays of half the players and confirmed on the other half
COMMUNITY_POINTS = 0.8


# a chart the cohort has no reading on could be anywhere its prior allows: the ridge's spread of one chart's offset, in
# achievement points, added to the first-run spread. Measured on held-out players (walk-forward, 2026-12-02 export),
# it brought those first plays from 59% inside the quoted range to about the 68% wanted, and lowered their log loss
COLD_CHART_SPREAD = COMMUNITY_POINTS * RIDGE_TAU


# the more a chart has been played, the less a run overshoots the typical one: the upper width shrinks by 1 + this * ln(plays).
# On held-out players it cut the new-best and rank log loss and left the score distribution's CRPS where it was; 0.2 hurt it
UPPER_NARROWING = 0.1


def score_spread(expected: float, first_run: bool = False) -> Spread:
    """How far one run lands from ``expected``, above it and below it, as one standard spread each way.

    :param expected: The achievement the run is predicted to land.
    :type expected: float
    :param first_run: Whether to quote a first run's spread, which is wider: an unplayed chart, or one whose best was dropped.
    :type first_run: bool
    :returns: The spread to quote odds on.
    :rtype: Spread
    """
    if not math.isfinite(expected):
        raise ValueError(f"no spread can be quoted around an expected score of {expected!r}")
    under = TOP_SCORE - min(TOP_SCORE, max(SPREAD_MEASURED_FROM, expected))
    (above, above_per_point), (below, below_per_point) = FIRST_RUN_SPREAD if first_run else RUN_SPREAD
    return Spread(above + above_per_point * under, below + below_per_point * under)


def _families(axes):
    """The traits rolled up, for the wheel; empty when they cannot be read for any reason."""
    try:
        from rasmai.engine.insights.families import family_axes
        return family_axes(axes)
    except Exception:
        logger.exception("the trait families could not be built")      # the wheel goes without them, but say why
        return []


@dataclass
class PlayProfile:
    """What the player's own history says about how they play."""

    # skill curve: expected achievement at a given chart constant
    curve_intercept: float = 101.0
    curve_slope: float = -0.15
    consistency: float = 0.6          # how far the player's scores scatter between *different* charts
    run_consistency: float = 0.5      # how far one run on a chart falls from the next on that same chart
    sample_size: int = 0

    comfort_constant: float = 0.0     # highest constant where SS (99%) is expected
    reach_constant: float = 0.0       # highest constant where S (97%) is expected
    played_ceiling: float = 0.0       # hardest constant with any score, a failed attempt included; shown, never searched from
    chart_ceiling: float = 15.0       # hardest constant in the database, so a search never reaches past the game
    hardest_s: float = 0.0            # hardest constant with an S (97%) or better: the real ceiling

    chart_type_bias: Dict[str, float] = field(default_factory=dict)   # std/dx
    genre_bias: Dict[str, float] = field(default_factory=dict)
    difficulty_bias: Dict[str, float] = field(default_factory=dict)
    # a per-chart reading of the same thing the three biases above guess at, filled only when
    # something has actually measured it for this player; empty means fall back to the categories
    taste: Dict[Tuple[str, str, str], float] = field(default_factory=dict)
    # how the players who have played a chart did on it against charts of its level, as log-odds; empty until
    # the cohort has been read; a chart too few have played is missing from it
    community: Dict[Tuple[str, str, str], float] = field(default_factory=dict)
    # how far this player's scores on each tier sit from the shared curve at the same
    # constant: a Master 13 and an Expert 13 are not the same chart to the same hands
    difficulty_offset: Dict[str, float] = field(default_factory=dict)

    fc_rate: float = 0.0
    ap_rate: float = 0.0
    dx_score_rate: float = 0.0        # mean dxScore/maxDxScore over recent plays
    accuracy_focus: float = 0.5       # 0 = tech/clear player, 1 = score grinder

    recent_keys: Dict[Tuple[str, str, str], int] = field(default_factory=dict)
    recent_grind: Dict[Tuple[str, str, str], int] = field(default_factory=dict)
    history: Dict[Tuple[str, str, str], List[float]] = field(default_factory=dict)  # oldest -> newest
    play_counts: Dict[Tuple[str, str, str], int] = field(default_factory=dict)      # official per-chart
    active_days: int = 0
    new_version_share: float = 0.0    # fraction of recent plays on current-version charts

    # what the chart database says about the charts they choose, rather than how they score:
    # how old those charts are, what re-rating has done to their best 50, notes actually hit
    habits: Dict[str, Any] = field(default_factory=dict)

    # per half-level bucket: (typical good score, number of charts, best score)
    bucket_stats: Dict[float, Tuple[float, int, float]] = field(default_factory=dict)
    _smoothed: Optional[List[Tuple[float, float]]] = field(default=None, repr=False, compare=False)
    _unreadable_noted: bool = field(default=False, repr=False, compare=False)
    dense_ceiling: float = 0.0        # hardest level with enough charts to trust the curve

    # corrections learned from the player's recorded plays against earlier predictions
    calibration_shift: float = 0.0    # where the upper third of their runs actually sits against the curve
    tier_shift: Dict[str, float] = field(default_factory=dict)
    calibration: Dict[str, Any] = field(default_factory=dict)
    # chart attributes the player scores above or below their own curve on
    traits: List[Dict[str, Any]] = field(default_factory=list)
    trait_axes: List[Dict[str, Any]] = field(default_factory=list)   # every group with enough charts, threshold or not

    def _local_expectation(self, constant: float) -> Tuple[Optional[float], float]:
        """Kernel-smoothed typical score from the buckets around `constant`, and how much data backs it.

        :param constant: The chart's internal difficulty constant.
        :type constant: float
        :returns: ``(typical score, how much data backs it)``, or ``(None, 0.0)``.
        :rtype: Tuple[Optional[float], float]
        """
        if not self.bucket_stats:
            return None, 0.0
        numerator = denominator = 0.0
        for bucket, (representative, count, _best) in self.bucket_stats.items():
            weight = min(count, 10) * math.exp(-((bucket - constant) / 0.6) ** 2)
            numerator += weight * representative
            denominator += weight
        if denominator < 1e-9:
            return None, 0.0
        return numerator / denominator, denominator

    def _own_ceiling(self, constant: float) -> Optional[float]:
        """The most the player's own scores support at this level, between the populated buckets either side.

        Only buckets with four or more charts count, so one lucky score cannot pin the curve down,
        and nothing is returned above the hardest such bucket: that is extrapolation, which the
        dense-ceiling drop-off handles instead.

        :param constant: The chart's internal difficulty constant.
        :type constant: float
        :returns: The ceiling, or ``None`` above the player's populated range.
        :rtype: Optional[float]
        """
        populated = [c for c, (_r, n, _b) in self.bucket_stats.items() if n >= 4]
        if not populated:
            return None
        below = [c for c in populated if c <= constant]
        above = [c for c in populated if c >= constant]
        if not below or not above:
            return None
        low, high = max(below), min(above)
        if low == high:
            return self.bucket_stats[low][0]
        start, end = self.bucket_stats[low][0], self.bucket_stats[high][0]
        return start + (end - start) * (constant - low) / (high - low)

    def _raw_expectation(self, constant: float) -> float:
        """The fit before the kinks are taken out of it; see `expected_accuracy`."""
        line = self.curve_intercept + self.curve_slope * constant
        local, weight = self._local_expectation(constant)
        if local is not None:
            blend = weight / (weight + 3.0)
            line = blend * local + (1.0 - blend) * line
        if self.dense_ceiling and constant > self.dense_ceiling:
            line -= 0.8 * (constant - self.dense_ceiling)
        ceiling = self._own_ceiling(constant)
        if ceiling is not None:
            line = min(line, ceiling + 0.3)
        return line if math.isnan(line) else min(ACHIEVEMENT_CAP, line)      # min() would turn a NaN into the cap

    def _smooth_curve(self) -> List[Tuple[float, float]]:
        """The fit with the kinks taken out: a harder chart is never expected to go better.

        The local correction is a kernel over the buckets the player has scores in, so where they
        have played little the nearest bucket decides the shape and the curve can bend either way.
        On one player it turned back up above 14.5, promising more at 15 than at 14.6, and at the
        easy end it fell away to 67 at constant 4 because a single stray score anchored it there.

        So the curve is flattened outward from the bucket with the most charts in it, which is where
        the player's own evidence is strongest: harder than that it may not rise, easier it may not
        fall. Where the fit is already sensible this changes nothing.

        :rtype: List[Tuple[float, float]]
        """
        if self._smoothed is not None:
            return self._smoothed
        low = min((c for c, (_r, n, _b) in self.bucket_stats.items() if n), default=0.0)
        high = max(self.chart_ceiling, self.played_ceiling or 0.0, low)
        if high <= low:
            self._smoothed = []
            return self._smoothed
        anchor = max(self.bucket_stats.items(), key=lambda row: row[1][1])[0] if self.bucket_stats else low
        grid = [(tick / 10.0, self._raw_expectation(tick / 10.0))
                for tick in range(int(round(low * 10)), int(round(high * 10)) + 1)]
        at = min(range(len(grid)), key=lambda i: abs(grid[i][0] - anchor))
        for i in range(at + 1, len(grid)):                      # harder: never above the point before it
            grid[i] = (grid[i][0], min(grid[i][1], grid[i - 1][1]))
        for i in range(at - 1, -1, -1):                         # easier: never below the point after it
            grid[i] = (grid[i][0], max(grid[i][1], grid[i + 1][1]))
        self._smoothed = grid
        return grid

    def expected_accuracy(self, constant: float) -> float:
        """What the player scores at this level when a run goes well.

        The straight-line fit is corrected by the player's own results near this
        level where they exist, and drops off above the hardest level they have
        real data on, so a thin top end never promises S ranks. Where the player has
        played a level properly, the curve may not promise much beyond what they have
        actually scored there: the smoothing reaches over a level or more, and without
        this a handful of charts at the very top borrow the scores of easier ones.

        :param constant: The chart's internal difficulty constant.
        :type constant: float
        :returns: The achievement a good run should land.
        :rtype: float
        """
        grid = self._smooth_curve()
        if not grid:
            return self._raw_expectation(constant)
        if constant <= grid[0][0]:
            return grid[0][1]
        if constant >= grid[-1][0]:
            return min(grid[-1][1], self._raw_expectation(constant))
        step = int((constant - grid[0][0]) * 10)
        low_c, low_e = grid[max(0, min(step, len(grid) - 1))]
        high_c, high_e = grid[max(0, min(step + 1, len(grid) - 1))]
        if high_c <= low_c:
            return low_e
        share = (constant - low_c) / (high_c - low_c)
        return low_e + share * (high_e - low_e)

    def expected_for(self, constant: float, difficulty: str) -> float:
        """The curve at this constant, shifted by how the player does on this difficulty tier and by what their plays taught the model.

        :param constant: The chart's internal difficulty constant.
        :type constant: float
        :param difficulty: The difficulty tier, such as ``"master"``.
        :type difficulty: str
        :returns: The achievement a good run should land on this tier.
        :rtype: float
        """
        tier = str(difficulty or "").lower()
        expected = (self.expected_accuracy(constant) + self.difficulty_offset.get(tier, 0.0)
                    + self.calibration_shift + self.tier_shift.get(tier, 0.0))
        return expected if math.isnan(expected) else min(ACHIEVEMENT_CAP, expected)      # min() would turn a NaN into the cap

    def sigma_at(self, constant: float) -> float:
        """Spread to use when the chart itself is unknown to the player: charts differ, and so do runs.

        This is the right width for a chart they have never played, where how hard *this* chart is
        for them is part of the uncertainty. For a chart they already hold a score on, that part is
        already known and `run_sigma_at` is the one to use.

        :param constant: The chart's internal difficulty constant.
        :type constant: float
        :returns: The spread to use at this constant.
        :rtype: float
        """
        sigma = max(0.3, self.consistency)
        if self.dense_ceiling and constant > self.dense_ceiling:
            sigma *= 1.0 + 0.5 * (constant - self.dense_ceiling)
        if self.sample_size < 40:
            sigma = max(sigma, 0.8)
        return min(3.0, sigma)

    def run_sigma_at(self, constant: float) -> float:
        """Spread of one run on a chart the player has already scored, where only the run varies.

        :param constant: The chart's internal difficulty constant.
        :type constant: float
        :returns: The spread to use at this constant.
        :rtype: float
        """
        sigma = max(0.25, self.run_consistency)
        if self.dense_ceiling and constant > self.dense_ceiling:
            # past the level they have real data on, this chart's own difficulty is a guess again
            sigma = max(sigma, self.sigma_at(constant))
        return min(3.0, sigma)

    @property
    def search_ceiling(self) -> float:
        """The hardest constant the player has shown they can play: an S, or where the curve still expects one.

        Searches for unplayed charts reach up from here. `played_ceiling` is the wrong anchor for
        that: one failed attempt at a 15 would have a 12,000 player offered 15s as charts to try.

        :rtype: float
        """
        anchor = max(self.hardest_s, self.reach_constant)
        return anchor if anchor > 0 else self.played_ceiling

    def best_near(self, constant: float, window: float = 0.7) -> float:
        """Best score on any chart at least (constant - window) hard.

        :param constant: The chart's internal difficulty constant.
        :type constant: float
        :param window: How far below ``constant`` still counts as nearby, in constants.
        :type window: float
        :returns: The best achievement scored at or above that difficulty.
        :rtype: float
        """
        best = 0.0
        for bucket, (_rep, _count, bucket_best) in self.bucket_stats.items():
            if bucket >= constant - window:
                best = max(best, bucket_best)
        return best

    def rank_ceiling(self, constant: float, slack: float = 1.0) -> float:
        """Highest achievement worth targeting here: S and above need a score like it nearby.

        :param constant: The chart's internal difficulty constant.
        :type constant: float
        :param slack: How far past the player's best nearby score a target may reach.
        :type slack: float
        :returns: The highest achievement worth targeting.
        :rtype: float
        """
        return self.best_near(constant) + slack

    def feasibility(self, constant: float, target_accuracy: float, difficulty: str = "",
                    key: Optional[Tuple[str, str, str]] = None) -> float:
        """The odds a first run on this chart reaches target_accuracy.

        :param constant: The chart's internal difficulty constant.
        :type constant: float
        :param target_accuracy: The achievement being aimed at.
        :type target_accuracy: float
        :param difficulty: The difficulty tier, such as ``"master"``.
        :type difficulty: str
        :param key: The chart, so what the community found on it can move the estimate.
        :type key: Optional[Tuple[str, str, str]]
        :returns: The probability of reaching the target.
        :rtype: float
        """
        guess = self.first_pass(constant, difficulty, key)
        return odds_of(guess[0], guess[1], target_accuracy) if guess else 0.0

    def plays_for(self, key: Tuple[str, str, str]) -> int:
        """Official play count when known, else how often it shows in recent plays.

        :param key: The chart, as ``(title, chart type, difficulty)``.
        :type key: Tuple[str, str, str]
        :returns: How many times the chart has been played.
        :rtype: int
        """
        official = self.play_counts.get(key)
        if official is not None and official >= 0:
            return max(official, self.recent_grind.get(key, 0))
        return self.recent_grind.get(key, 0)

    def first_pass(self, constant: float, difficulty: str,
                   key: Optional[Tuple[str, str, str]] = None) -> Optional[Tuple[float, Spread]]:
        """What a first run on a chart at this level lands, and the spread to quote odds on.

        The curve less a sight-read's cost, shifted by ``COMMUNITY_POINTS`` per unit of the chart's community offset
        when the cohort has one. Every guess at an unplayed chart goes through here.

        :param constant: The chart's internal difficulty constant.
        :type constant: float
        :param difficulty: The difficulty tier, such as ``"master"``.
        :type difficulty: str
        :param key: The chart, so what the community found on it can move the estimate.
        :type key: Optional[Tuple[str, str, str]]
        :returns: ``(expected achievement, spread)``, or ``None`` when the model has no finite score to expect.
        :rtype: Optional[Tuple[float, Spread]]
        """
        scatter = max(0.3, self.sigma_at(constant))
        expected = self.expected_for(constant, difficulty) - FIRST_PASS_DROP - FIRST_PASS_SCATTER * scatter
        if key is not None:
            expected += COMMUNITY_POINTS * self.community.get(key, 0.0)
        if not math.isfinite(expected):
            return self._unreadable()      # checked before the cap, which would turn a NaN into a confident 100.5
        expected = min(ACHIEVEMENT_CAP, expected)
        spread = score_spread(expected, first_run=True)
        if key is None or key not in self.community:
            spread = Spread(math.hypot(spread.upper, COLD_CHART_SPREAD), math.hypot(spread.lower, COLD_CHART_SPREAD))
        return expected, spread

    def _unreadable(self) -> None:
        """Say once that this profile could not put a score on a chart; callers leave such a chart out."""
        if not self._unreadable_noted:
            self._unreadable_noted = True
            logger.warning("the score model has no finite expectation for at least one chart; such charts are left out")
        return None

    def dropped_best(self, key: Tuple[str, str, str], constant: float, best_accuracy: float) -> bool:
        """Whether the best held on this chart is one dropped run rather than the chart's difficulty for the player.

        NEK held 76% on a 13.0 they score ~97 on at that level; a week later it was 95%. One or two plays
        that ended that far under the curve say nothing about the chart, so the model reads the chart as
        untried instead of pinning its expectation to the bad run. A chart ground a dozen times to the
        same low score is genuinely that hard for them, and play counts are what tell the two apart.

        :param key: The chart, as ``(title, chart type, difficulty)``.
        :type key: Tuple[str, str, str]
        :param constant: The chart's internal difficulty constant.
        :type constant: float
        :param best_accuracy: The best achievement the player already holds on the chart.
        :type best_accuracy: float
        :rtype: bool
        """
        if best_accuracy <= 0 or self.plays_for(key) > DROPPED_BEST_PLAYS:
            return False
        if len(self.history.get(key) or ()) > DROPPED_BEST_PLAYS:
            return False
        gap = max(DROPPED_BEST_GAP, DROPPED_BEST_SPREADS * self.sigma_at(constant))
        return best_accuracy < self.expected_for(constant, key[2]) - gap

    def chart_expectation(
        self, key: Tuple[str, str, str], constant: float, best_accuracy: float,
        plays: Optional[int] = None,
    ) -> Optional[Tuple[float, Spread]]:
        """What this player scores on *this* chart when they try, and how sure we are.

        :param key: The chart, as ``(title, chart type, difficulty)``.
        :type key: Tuple[str, str, str]
        :param constant: The chart's internal difficulty constant.
        :type constant: float
        :param best_accuracy: The best achievement the player already holds on the chart.
        :type best_accuracy: float
        :param plays: The play count to use instead of today's, for predicting a past play as it stood then.
        :type plays: Optional[int]
        :returns: ``(expected achievement, spread)`` for this chart, or ``None`` when the model has no finite score to expect.
        :rtype: Optional[Tuple[float, Spread]]
        """
        if self.dropped_best(key, constant, best_accuracy):
            return self.first_pass(constant, key[2], key)
        curve = self.expected_for(constant, key[2])      # the key's third part is the difficulty tier
        if not math.isfinite(curve):
            return self._unreadable()      # the max and min below would swallow a NaN and hand back the best or the cap
        sigma = self.run_sigma_at(constant)
        # a score on the chart is proof of at least one play, whether or not the count was ever read;
        # without this the model treats a chart they have scored as one they have never touched
        plays = max(self.plays_for(key) if plays is None else plays, 1 if best_accuracy > 0 else 0)
        expected = curve
        typical = best_accuracy
        if best_accuracy > 0 and plays > 0:
            # a best is the top of the runs behind it: on a chart still being learnt the next run tends to beat it,
            # on one played to death it is a peak the typical run sits under
            typical = best_accuracy + REPLAY_LIFT - REPLAY_FADE * math.log(plays)
            weight = plays / (plays + 3.0)
            expected = curve + weight * (typical - curve)
            # where the player stands on this chart is estimated from the plays behind their best, so a chart
            # played once gets a wider bound on how far the centre may move, and one played often almost none
            sigma = sigma * math.sqrt(1.0 + 1.0 / plays)
        if best_accuracy > 0:
            # Someone whose best is well above the curve is good at this chart, though no better than their typical run there.
            expected = max(expected, min(best_accuracy - 0.5 * sigma, typical))
            # ...and nobody beats their own best by much in one run: the centre may sit BEST_HEADROOM
            # run spreads over the best and no further.
            expected = min(expected, best_accuracy + BEST_HEADROOM * sigma)
        # no lift for a rising run of recent scores: on held-out players it was noise, and dropping it improved every score
        # capped at the game's 101, not SSS+: a player who holds 100.8 lands SSS+ most runs, and a centre held at
        # 100.5 could never quote better than even odds of it. Callers that show the score cap it themselves
        expected = min(TOP_SCORE, expected)
        # the run spread above only bounds the centre against the best; the odds are quoted on score_spread
        spread = score_spread(expected)
        if plays > 1:
            spread = Spread(spread.upper / (1.0 + UPPER_NARROWING * math.log(plays)), spread.lower)
        return expected, spread

    def chart_feasibility(
        self, key: Tuple[str, str, str], constant: float, best_accuracy: float, target_accuracy: float
    ) -> float:
        guess = self.chart_expectation(key, constant, best_accuracy)
        return odds_of(guess[0], guess[1], target_accuracy) if guess else 0.0

    def affinity(self, chart_type: str, genre: str, difficulty: str,
                 key: Optional[Tuple[str, str, str]] = None) -> float:
        """How much this chart looks like the ones the player chooses.

        A chart the player would actually put on is worth more than one that only scores well on
        paper. The three categories are all this can see on its own; where something has measured
        this player's taste for one chart in particular, that multiplies what the categories say
        rather than replacing it, so a chart that was read and a chart that was not are still
        being compared on the same scale.

        :param key: The chart, so a per-chart reading can be used where there is one.
        :type key: Optional[Tuple[str, str, str]]
        :rtype: float
        """
        value = 1.0
        value *= self.chart_type_bias.get(chart_type, 1.0)
        value *= self.genre_bias.get(genre, 1.0)
        value *= self.difficulty_bias.get(difficulty, 1.0)
        return value * self.pick_weight(key) if key is not None else value

    def pick_weight(self, key: Tuple[str, str, str]) -> float:
        """How much a per-chart reading of this player's taste should move this one, or 1.0 for none.

        Separate from :meth:`affinity` because it has to be exactly 1.0 when nothing was measured:
        it is multiplied into an ordering that everyone gets, and nobody who never switched a
        reading on may see their list move because of one.

        :param key: The chart, as ``(title, chart type, difficulty)``.
        :type key: Tuple[str, str, str]
        :rtype: float
        """
        return self.taste.get(key, 1.0)

    def curve_points(self, step: float = 0.1) -> List[Dict[str, float]]:
        """The fitted curve as points, from the easiest chart scored to the hardest that exists.

        The dashboard draws this against the player's own scores, so what the model believes and
        what they actually did can be read off one picture.

        :param step: Constant between points.
        :type step: float
        :rtype: List[Dict[str, float]]
        """
        low = min((c for c, (_r, n, _b) in self.bucket_stats.items() if n), default=1.0)
        high = max(self.chart_ceiling, self.played_ceiling or 0.0)
        if high <= low:
            return []
        points = []
        for tick in range(int(round(low * 10)), int(round(high * 10)) + 1, max(1, int(round(step * 10)))):
            constant = tick / 10.0
            points.append({"c": round(constant, 1),
                           "e": round(self.expected_accuracy(constant), 3),
                           "s": round(self.sigma_at(constant), 3)})
        return points

    def summary(self) -> Dict[str, Any]:
        style = "balanced"
        if self.accuracy_focus >= 0.65:
            style = "score grinder"
        elif self.accuracy_focus <= 0.35:
            style = "clear hunter"
        favorite_type = max(self.chart_type_bias, key=self.chart_type_bias.get) if self.chart_type_bias else ""
        favorite_genre = max(self.genre_bias, key=self.genre_bias.get) if self.genre_bias else ""
        return {
            "style": style,
            "comfortConstant": round(self.comfort_constant, 1),
            "reachConstant": round(self.reach_constant, 1),
            "playedCeiling": round(self.played_ceiling, 1),
            "hardestS": round(self.hardest_s, 1),
            "consistency": round(self.consistency, 2),
            "expectedAt13": round(self.expected_accuracy(13.0), 2),
            "curve": self.curve_points(),
            "expectedAt14": round(self.expected_accuracy(14.0), 2),
            "difficultyOffsets": {tier: round(value, 2) for tier, value in sorted(self.difficulty_offset.items())},
            "traits": list(self.traits),
            "traitAxes": list(self.trait_axes),
            "traitFamilies": _families(self.trait_axes),
            "calibration": dict(self.calibration),
            "denseCeiling": round(self.dense_ceiling, 1),
            "fcRate": round(self.fc_rate, 3),
            "apRate": round(self.ap_rate, 3),
            "dxScoreRate": round(self.dx_score_rate, 3),
            "favoriteChartType": favorite_type,
            "favoriteGenre": favorite_genre,
            "newVersionShare": round(self.new_version_share, 2),
            "habits": dict(self.habits),
            "activeDays": self.active_days,
            "sampleSize": self.sample_size,
            "playCountsKnown": sum(1 for v in self.play_counts.values() if v >= 0),
        }
