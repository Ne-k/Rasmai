from typing import Any, Dict, List, Optional, Sequence, Tuple

from rasmai.engine.analysis import ChartIndex, ChartRef, PlayProfile
from rasmai.engine.insights.tags import NOT_A_SKILL, _is_technique, _read_traits, chart_traits, trait_share


TRAIT_MIN_CHARTS = 8         # a group needs this many distinct charts before it is measured at all


TRAIT_CONFIRM_CHARTS = 12    # and this many before a split of the player's own data can confirm it


TRAIT_SPLITS = 3             # random halvings the sign has to survive, both halves each time


_TAG_PENALTY = 10.0          # ridge weight on a tag: shrinks a group of n charts by about n / (n + 10)


_CONTROL_PENALTY = 1e-3


# A best far under the curve on a chart they have barely touched is an old run, not something the
# chart's patterns did. Both halves have to hold. The gap on its own cannot tell last year's score
# from a real weakness - a weakness *is* a run of scores under the curve - so cutting on the gap
# alone would delete the very thing this sets out to measure. Applying the recommender's own
# dropped_best here takes a fifth of every score with it, because its gap is two points and is
# fitted for whether to offer a chart again, not for whether a score is evidence.
#
# The play count has to be one maimai actually gave us. Not knowing how often a chart was played
# is not the same as knowing it was played once, and treating it as such is what made the first
# attempt at this throw away 20% of every account's scores.
STALE_PLAYS = 2            # official plays at or under this, and only when the count is known
STALE_GAP = 6.0            # points under the curve before a barely-played best stops counting
STALE_SPREADS = 3.0        # or this many of the player's own spreads, whichever is further


def stale_best(profile: PlayProfile, key: Tuple[str, str, str], constant: float,
               difficulty: str, accuracy: float) -> bool:
    """Whether a held best is an old run rather than what this player does on this chart now.

    maimai never says when a best was set, so this is the nearest thing that can be known: a score
    well under the curve on a chart the game says they have played once or twice.

    :param profile: How the player plays, as measured from their scores.
    :type profile: PlayProfile
    :param key: The chart, as ``(title, chart type, difficulty)``.
    :type key: Tuple[str, str, str]
    :param constant: The chart's internal difficulty constant.
    :type constant: float
    :param difficulty: The difficulty tier, such as ``"master"``.
    :type difficulty: str
    :param accuracy: The best the player holds on it.
    :type accuracy: float
    :rtype: bool
    """
    official = profile.play_counts.get(key)
    if official is None or official < 0 or official > STALE_PLAYS:
        return False
    gap = max(STALE_GAP, STALE_SPREADS * profile.sigma_at(constant))
    return accuracy < profile.expected_for(constant, difficulty) - gap


def _trait_observations(scored: Sequence[Any], chart_index: ChartIndex, profile: PlayProfile,
                        recorded_plays: Optional[Sequence[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Every score the player made, as a residual against their own curve with the chart it was on.

    The best on each chart is one observation; every recorded play is another, with the plays
    of one chart sharing one unit of weight so a grinded chart does not outvote the rest."""
    charts: Dict[Tuple[str, str, str], ChartRef] = {}
    out: List[Dict[str, Any]] = []
    for song in scored:
        key = (str(song.name).casefold(), (str(getattr(song, "chart_type", "")).lower() or "std"),
               str(getattr(song, "difficulty_type", "")).lower())
        chart = chart_index.get(key)
        if chart is None:
            continue
        charts[key] = chart
        residual = float(song.accuracy) - profile.expected_for(float(song.difficulty), chart.difficulty)
        if residual < -12:
            continue                  # a dropped run says nothing about the chart's traits
        if stale_best(profile, key, float(song.difficulty), chart.difficulty, float(song.accuracy)):
            continue                  # and neither does last year's, on a chart played twice
        out.append({"key": key, "chart": chart, "residual": residual, "play": 0, "weight": 1.0})
    plays_by_chart: Dict[Tuple[str, str, str], List[float]] = {}
    for play in recorded_plays or []:
        parts = str(play.get("key", "")).split("|")
        if len(parts) != 3:
            continue
        key = (parts[0], parts[1] or "std", parts[2])
        chart = charts.get(key) or chart_index.get(key)
        if chart is None:
            continue
        charts.setdefault(key, chart)
        residual = float(play.get("achievement") or 0) - profile.expected_for(chart.constant, chart.difficulty)
        if residual < -12:
            continue
        plays_by_chart.setdefault(key, []).append(residual)
    for key, residuals in plays_by_chart.items():
        weight = 1.0 / len(residuals)
        for residual in residuals:
            out.append({"key": key, "chart": charts[key], "residual": residual, "play": 1, "weight": weight})
    return out


class _TraitDesign:
    """The regression laid out once: controls per observation, one tag row per distinct chart.

    A fit is then a matrix solve, and a permutation of the tags is a permutation of the chart
    rows, so the null distribution costs a few dozen solves rather than a few dozen rebuilds."""

    CONTROLS = 5      # intercept, is a play, log plays, constant, carries a pattern tag an editor wrote

    def __init__(self, observations: Sequence[Dict[str, Any]], tags: Sequence[Tuple[str, str]], profile: PlayProfile,
                 ):
        import math
        import numpy as np
        self.np = np
        self.tags = list(tags)
        index = {tag: i for i, tag in enumerate(self.tags)}
        keys = sorted({o["key"] for o in observations}, key=str)
        key_row = {key: i for i, key in enumerate(keys)}
        self.n_keys = len(keys)
        self.tagvec = np.zeros((len(keys), len(self.tags)))
        self.has_pattern = np.zeros(len(keys))
        seen = set()
        for o in observations:
            row = key_row[o["key"]]
            if row in seen:
                continue
            seen.add(row)
            # the control stands for a human having looked at this chart and thought it worth
            # tagging, which is a reason it might play hard on its own. A measure taken off the
            # notation is not that, and counting it here let an unpenalised control swallow the
            # whole of a trait the notes had found.
            written = {label for _dimension, label in _read_traits(o["chart"])}
            for tag in chart_traits(o["chart"]):
                if tag[0] == "pattern" and tag[1] not in written:
                    self.has_pattern[row] = 1.0
                col = index.get(tag)
                if col is not None:
                    self.tagvec[row, col] = 1.0
        self.key_idx = np.array([key_row[o["key"]] for o in observations])
        mean_constant = sum(o["chart"].constant for o in observations) / len(observations)
        self.controls = np.zeros((len(observations), self.CONTROLS))
        self.controls[:, 0] = 1.0
        self.controls[:, 1] = [float(o["play"]) for o in observations]
        self.controls[:, 2] = [math.log1p(max(0, profile.plays_for(o["key"]))) for o in observations]
        self.controls[:, 3] = [o["chart"].constant - mean_constant for o in observations]
        self.y = np.array([o["residual"] for o in observations])
        self.w = np.array([o["weight"] for o in observations])
        self.penalty = np.full(self.CONTROLS + len(self.tags), _TAG_PENALTY)
        self.penalty[: self.CONTROLS] = _CONTROL_PENALTY
        # what a permuted fit needs, summed per chart once: the tags belong to a chart and not to an
        # observation, so shuffling them only reorders these rows and never touches the observations
        fixed = self.controls[:, : self.CONTROLS - 1]
        self.chart_w = np.bincount(self.key_idx, self.w, self.n_keys)
        self.chart_wy = np.bincount(self.key_idx, self.w * self.y, self.n_keys)
        self.chart_wc = np.stack([np.bincount(self.key_idx, self.w * fixed[:, j], self.n_keys)
                                  for j in range(fixed.shape[1])], axis=1)
        self.gram_fixed = (fixed.T * self.w) @ fixed
        # every (tag, tag) pair a chart carries, as its cell in the tag-by-tag matrix, with the chart it belongs to
        cells, owners = [], []
        for row in range(self.n_keys):
            on = np.nonzero(self.tagvec[row])[0]
            cells.append(np.repeat(on, len(on)) * len(self.tags) + np.tile(on, len(on)))
            owners.append(np.full(len(on) * len(on), row))
        self.pair_cell = np.concatenate(cells) if cells else np.zeros(0, dtype=int)
        self.pair_chart = np.concatenate(owners) if owners else np.zeros(0, dtype=int)
        self.rhs_fixed = (fixed.T * self.w) @ self.y

    def fit_permuted(self, permutation):
        """The tag coefficients when chart `k` wears the tags of chart `permutation[k]`; the same numbers as `fit` on the shuffled rows.

        Written from the tag-carrying chart's side: the weight a chart's tags carry is that of the
        chart wearing them, so nothing bigger than a per-chart vector is reordered, and the tag
        pairs' sums come from one bincount over the pairs that exist rather than a dense product."""
        np = self.np
        c, n = self.CONTROLS, self.CONTROLS + len(self.tags)
        worn_by = np.empty_like(permutation)
        worn_by[permutation] = np.arange(len(permutation))
        w, wy, wc = self.chart_w[worn_by], self.chart_wy[worn_by], self.chart_wc[worn_by]
        pattern = self.has_pattern
        gram = np.empty((n, n))
        gram[: c - 1, : c - 1] = self.gram_fixed
        gram[: c - 1, c - 1] = wc.T @ pattern
        gram[: c - 1, c:] = wc.T @ self.tagvec
        gram[c - 1, c - 1] = w @ pattern
        gram[c - 1, c:] = (w * pattern) @ self.tagvec
        gram[c:, c:] = np.bincount(self.pair_cell, w[self.pair_chart], (n - c) ** 2).reshape(n - c, n - c)
        gram[c - 1 :, : c - 1] = gram[: c - 1, c - 1 :].T
        gram[c:, c - 1] = gram[c - 1, c:]
        rhs = np.concatenate([self.rhs_fixed, [wy @ pattern], self.tagvec.T @ wy])
        return np.linalg.solve(gram + np.diag(self.penalty), rhs)[c:]

    def fit(self, rows=None):
        """Tag coefficients; `rows` restricts the observations."""
        np = self.np
        key_idx = self.key_idx if rows is None else self.key_idx[rows]
        chart_rows = key_idx
        controls = self.controls if rows is None else self.controls[rows]
        controls = controls.copy()
        controls[:, 4] = self.has_pattern[chart_rows]
        x = np.hstack([controls, self.tagvec[chart_rows]])
        y = self.y if rows is None else self.y[rows]
        w = self.w if rows is None else self.w[rows]
        xtw = x.T * w
        beta = np.linalg.solve(xtw @ x + np.diag(self.penalty), xtw @ y)
        return beta[self.CONTROLS:]


# shuffles of the tags across charts that give each trait its chance level. A p-value can only
# land on k/(n+1), so too few shuffles puts the whole gate on one shuffle's luck: at 80 the only
# value under 0.02 was 1/81, meaning zero of 80 allowed, and real traits on hundreds of charts
# were being refused because a single shuffle beat them. This many resolves the threshold properly
# and settles on the same answer as twice as many, for about half a second per analysis.
TRAIT_PERMUTATIONS = 400


# Each trait is held against the furthest any family trait lands under shuffled tags: testing ~27 traits
# at once let one trait confirm by chance for about a third of players.
TRAIT_FAMILY_P = 0.1


def _family_p(full, shuffled, family):
    """How often shuffled tags put some trait of the family as far out as each trait really is, in spreads of its own shuffles.

    :param full: The fitted offset per trait.
    :param shuffled: The same fit under each shuffle, one row a shuffle.
    :param family: Which traits have enough charts and name a skill, and so are tested together.
    """
    import numpy as np
    spread = shuffled.std(axis=0)
    spread[spread == 0] = 1.0
    if not family.any() or not np.isfinite(shuffled).all():
        return np.ones(len(full))
    furthest = (np.abs(shuffled[:, family]) / spread[family]).max(axis=1)
    return ((furthest[:, None] >= np.abs(full) / spread).sum(axis=0) + 1.0) / (len(shuffled) + 1.0)


def trait_residuals(scored: Sequence[Any], chart_index: ChartIndex, profile: PlayProfile,
                    recorded_plays: Optional[Sequence[Dict[str, Any]]] = None,
                    ) -> List[Dict[str, Any]]:
    """How far the player's scores sit from their own curve, per chart attribute, from every score they made.

    All tags are fitted together, so tags that ride on the same charts stop counting several
    times, and play count, difficulty and "this chart has pattern tags at all" are held fixed.
    Each trait is then tested against the player's own data two ways: its offset has to be
    further out than shuffled tags put the furthest of all the player's traits, nine times in
    ten, and it has to keep its sign in both halves of the player's charts, three random splits
    over. Traits that fail stay in the list and are shown as guesses.

    :param chart_index: The chart database to look constants and metadata up in.
    :type chart_index: ChartIndex
    :param profile: How the player plays, as measured from their scores.
    :type profile: PlayProfile
    :param scored: The player's charts that carry a score.
    :type scored: Sequence[Any]
    :param recorded_plays: Every stored play, as the history table returns them.
    :type recorded_plays: Optional[Sequence[Dict[str, Any]]]
    :rtype: List[Dict[str, Any]]
    """
    import numpy as np
    observations = _trait_observations(scored, chart_index, profile, recorded_plays)
    if not observations:
        return []
    charts_by_tag: Dict[Tuple[str, str], set] = {}
    plays_by_tag: Dict[Tuple[str, str], int] = {}
    for o in observations:
        for tag in chart_traits(o["chart"]):
            if not _is_technique(*tag):
                continue
            charts_by_tag.setdefault(tag, set()).add(o["key"])
            if o["play"]:
                plays_by_tag[tag] = plays_by_tag.get(tag, 0) + 1
    tags = sorted((tag for tag, keys in charts_by_tag.items() if len(keys) >= TRAIT_MIN_CHARTS), key=str)
    if not tags:
        return []
    design = _TraitDesign(observations, tags, profile)
    full = design.fit()
    # chance level: the same fit with every chart wearing another chart's tags
    shuffled = np.stack([design.fit_permuted(np.random.default_rng(1000 + seed).permutation(design.n_keys))
                         for seed in range(TRAIT_PERMUTATIONS)])
    p_values = ((np.abs(shuffled) >= np.abs(full)).sum(axis=0) + 1.0) / (TRAIT_PERMUTATIONS + 1.0)
    family = np.array([len(charts_by_tag[tag]) >= TRAIT_CONFIRM_CHARTS and tag[0] not in NOT_A_SKILL for tag in tags])
    family_p = _family_p(full, shuffled, family)
    # stability: the same sign out of both halves of the player's charts, every split
    agree = np.ones(len(tags), dtype=bool)
    for seed in range(TRAIT_SPLITS):
        rng = np.random.default_rng(seed)
        half = np.zeros(design.n_keys, dtype=bool)
        half[rng.permutation(design.n_keys)[: design.n_keys // 2]] = True
        for side in (True, False):
            rows = np.nonzero(half[design.key_idx] == side)[0]
            if len(rows) < 8:
                agree[:] = False
                break
            part = design.fit(rows=rows)
            agree &= (np.sign(part) == np.sign(full)) & (np.abs(part) >= 0.1)
    out: List[Dict[str, Any]] = []
    for i, tag in enumerate(tags):
        n = len(charts_by_tag[tag])
        offset = round(float(full[i]), 2)
        verified = bool(agree[i] and family_p[i] <= TRAIT_FAMILY_P and n >= TRAIT_CONFIRM_CHARTS and abs(offset) >= TRAIT_THRESHOLD)
        out.append({
            "dimension": tag[0], "label": tag[1], "offset": offset, "count": n, "plays": plays_by_tag.get(tag, 0),
            "p": round(float(p_values[i]), 3),
            "verified": verified,
            # points one way on the player's data without passing the gate: shown as a hint, never used by the model
            "leaning": bool(not verified and abs(offset) >= TRAIT_LEAN_OFFSET and p_values[i] <= TRAIT_LEAN_P),
        })
    out.sort(key=lambda trait: trait["offset"])
    return out


# A group has to sit this far from the player's own middle before it is worth naming. Measured over
# six halvings of eight accounts, a trait this far out keeps its sign across both halves 80% of the
# time against 85% for the old bar of 0.5, so the band this admits is nearly as solid as what was
# already shown and there is a lot more of it.
TRAIT_THRESHOLD = 0.4


# This far out, and rarer than one in twenty under shuffled tags, is worth showing as a lean. The
# 0.25 to 0.3 band this admits keeps its sign across both halves of a player's charts 73% of the
# time, well clear of a coin flip, and a lean is already labelled as a hint rather than a finding.
TRAIT_LEAN_OFFSET = 0.25


# A guess must point the same way as shuffled tags would at most 15% of the time; the offset bar stands with it.
TRAIT_LEAN_P = 0.15

# how every surface words a trait that is not confirmed
GUESS_HEADING = "Not sure yet"
GUESS_NOTE = "a guess from too little data"


RADAR_MIN = 3              # axes a wheel needs before it is drawn


RADAR_FILL = 6             # axes a wheel is filled up to with even traits when confirmed and leaning ones fall short


def notable(axes: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The traits worth telling the player about: far enough from their middle, and confirmed on their own data.

    :param axes: The traits the wheel is drawn on.
    :type axes: Sequence[Dict[str, Any]]
    :rtype: List[Dict[str, Any]]
    """
    return [axis for axis in axes if axis.get("verified") and abs(float(axis["offset"])) >= TRAIT_THRESHOLD
            and axis["dimension"] not in NOT_A_SKILL]


def leaning(axes: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Traits that lean one way on the player's data without passing the confirmation gate, weakest side first.

    A lean on fewer charts than a confirmation needs is left out. Eight charts is enough to measure a
    trait, twelve to confirm one, and showing the ones in between told a player about a weakness that
    could never graduate however much they played: one of them sat at -0.84 on nine charts and two
    plays. They are still measured, and they appear as soon as a twelfth chart is played.

    :param axes: Every trait group measured.
    :type axes: Sequence[Dict[str, Any]]
    :rtype: List[Dict[str, Any]]
    """
    return sorted([axis for axis in axes if axis.get("leaning") and not axis.get("verified")
                   and int(axis.get("count") or 0) >= TRAIT_CONFIRM_CHARTS
                   and axis["dimension"] not in NOT_A_SKILL], key=lambda axis: float(axis["offset"]))


def _is_lean(axis: Dict[str, Any]) -> bool:
    return bool(axis.get("leaning")) and not axis.get("verified") and int(axis.get("count") or 0) >= TRAIT_CONFIRM_CHARTS


def watching(axes: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Traits far enough from the player's usual score to read and on enough charts to mean something, but not rare enough to claim.

    :param axes: Every trait group measured.
    :type axes: Sequence[Dict[str, Any]]
    :rtype: List[Dict[str, Any]]
    """
    return [axis for axis in axes if not axis.get("verified") and not _is_lean(axis) and int(axis.get("count") or 0) >= TRAIT_CONFIRM_CHARTS
            and abs(float(axis["offset"])) >= TRAIT_LEAN_OFFSET and axis["dimension"] not in NOT_A_SKILL]


TWO_SIDES_MIN = 3         # how many to show a side, so the page answers "what should I work on" with something either way


def two_sides(confirmed: Sequence[Dict[str, Any]], everything: Sequence[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The two lists the traits page shows, (weak, strong), as the dashboard shows them: this is the same rule as ``twoSides`` in
    ``web/components/dash/traits/rules.ts``, and the two must change together or the picture and the page name different traits.

    Both sides are filled from one order, confirmed then leaning then worth watching. A confirmed trait is never dropped to make the
    sides match: they are levelled up, never down. Each lists its confirmed traits first, which are findings, then the rest, which
    are guesses and are drawn as guesses; both by size.

    :param confirmed: The confirmed traits, as ``notable`` returns them.
    :type confirmed: Sequence[Dict[str, Any]]
    :param everything: Every trait group measured.
    :type everything: Sequence[Dict[str, Any]]
    :rtype: Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]
    """
    allowed = [axis for axis in everything if axis["dimension"] not in NOT_A_SKILL]
    seen: set = set()
    ranked: List[Dict[str, Any]] = []
    for axis in [*[c for c in confirmed if c["dimension"] not in NOT_A_SKILL], *[a for a in allowed if _is_lean(a)], *watching(allowed)]:
        key = (axis["dimension"], axis["label"])
        if key not in seen:
            seen.add(key)
            ranked.append(axis)

    def rank(axis: Dict[str, Any]) -> int:
        return 0 if axis.get("verified") else 1 if _is_lean(axis) else 2

    def side(below: bool) -> List[Dict[str, Any]]:
        return sorted([a for a in ranked if (float(a["offset"]) < 0 if below else float(a["offset"]) > 0)],
                      key=lambda a: (rank(a), -abs(float(a["offset"]))))
    low, high = side(True), side(False)
    room = max(TWO_SIDES_MIN, sum(1 for a in low if a.get("verified")), sum(1 for a in high if a.get("verified")))
    found_first = lambda a: (not a.get("verified"), -abs(float(a["offset"])))  # noqa: E731
    return sorted(low[:room], key=found_first), sorted(high[:room], key=found_first)


def even(axes: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Traits the player plays no differently from the rest: enough charts to tell, and inside the lean threshold.

    :param axes: Every trait group measured.
    :type axes: Sequence[Dict[str, Any]]
    :rtype: List[Dict[str, Any]]
    """
    return sorted([axis for axis in axes if not axis.get("verified") and not axis.get("leaning")
                   and int(axis.get("count") or 0) >= TRAIT_CONFIRM_CHARTS and abs(float(axis["offset"])) < TRAIT_LEAN_OFFSET
                   and axis["dimension"] not in NOT_A_SKILL],
                  key=lambda axis: -int(axis["count"]))


def practice_for(axis: Dict[str, Any], chart_index: ChartIndex, profile: PlayProfile, scored: Sequence[Any],
                 limit: int = 3) -> List[Dict[str, Any]]:
    """Charts to practice a pattern trait on, inside the player's own working band.

    Charts the player already holds a score on come first, so a rerun shows the change. Among
    those, the chart with the most of the pattern in it leads, so the example is one a player
    would recognise it by; a trait not measured from the notes falls back on the nearest constant.

    :param axis: The trait, as `trait_residuals` returns it; only a pattern trait has charts to name.
    :type axis: Dict[str, Any]
    :param chart_index: The chart database to look constants and metadata up in.
    :type chart_index: ChartIndex
    :param profile: How the player plays, as measured from their scores.
    :type profile: PlayProfile
    :param scored: The player's charts that carry a score.
    :type scored: Sequence[Any]
    :param limit: Most charts to name.
    :type limit: int
    :rtype: List[Dict[str, Any]]
    """
    if axis.get("dimension") not in ("pattern", "slide", "touch", "density", "tempo", "hold"):
        return []
    from rasmai.engine import patterns
    label = str(axis["label"])
    tag = label if label[:1].isascii() else label.split(" (")[0]      # keyed as tags_for keys it: an editor tag by its Japanese name
    low = profile.comfort_constant - 0.5
    high = max(profile.reach_constant, profile.comfort_constant + 0.3) + 0.2
    mine: Dict[Any, Any] = {}
    for song in scored:
        ref = chart_index.get((song.name, song.chart_type, song.difficulty_type), getattr(song, "level", None))
        if ref is not None:
            mine[ref.key] = song
    rows = []
    for chart in patterns.charts_with(chart_index, tag):
        if not (low - 1e-9 <= chart.constant <= high + 1e-9):
            continue
        song = mine.get(chart.key)
        rows.append((0 if song is not None else 1, -trait_share(chart, str(axis["label"])),
                     abs(chart.constant - profile.comfort_constant), chart.title.casefold(), chart, song))
    rows.sort(key=lambda row: row[:4])
    out = []
    for _played, _share, _constant, _title, chart, song in rows[:limit]:
        accuracy = float(song.accuracy or 0) if song is not None else None
        # a chart worth practicing is often one they last played badly a long time ago. Saying so
        # beats printing an old number beside today's, which reads as if the model believes it.
        old = bool(song is not None and accuracy
                   and stale_best(profile, chart.key, chart.constant, chart.difficulty, accuracy))
        out.append({"title": chart.title, "chart_type": chart.chart_type, "difficulty": chart.difficulty,
                    "level": chart.level, "constant": chart.constant, "cover": chart.cover,
                    "accuracy": accuracy, "stale": old})
    return out


def radar_axes(axes: Sequence[Dict[str, Any]], limit: int = 8, tentative: bool = True) -> List[Dict[str, Any]]:
    """The axes a radar is drawn on: traits about play (patterns, note mix, tempo, density), both halves of the wheel.

    :param axes: The traits the wheel is drawn on.
    :type axes: Sequence[Dict[str, Any]]
    :param limit: Most entries to return.
    :type limit: int
    :param tentative: Whether leaning traits join the confirmed ones on the wheel, and even ones fill a wheel with too few axes.
    :type tentative: bool
    :rtype: List[Dict[str, Any]]
    """
    # a note type is measured against the player's own rate, so the five sum to zero: beside chart traits they say nothing
    axes = [axis for axis in axes if axis["dimension"] != "judgement"]
    pool = [axis for axis in axes if (axis.get("verified") or (tentative and _is_lean(axis))) and axis["dimension"] not in NOT_A_SKILL]
    if tentative and len(pool) < RADAR_FILL:
        # a wheel with two or three points is barely a shape: the groups the player plays evenly sit on the middle ring and round it out
        fillers = [axis for axis in even(axes) if axis["dimension"] not in NOT_A_SKILL]
        fillers.sort(key=lambda axis: -abs(float(axis["offset"])))
        pool += [{**axis, "filler": True} for axis in fillers[:max(0, RADAR_FILL - len(pool))]]
    if len(pool) < RADAR_MIN:
        return []

    def pick(want: int, best_first: bool) -> List[Dict[str, Any]]:
        ordered = sorted(pool, key=lambda axis: -float(axis["offset"]) if best_first else float(axis["offset"]))
        return [axis for axis in ordered if (float(axis["offset"]) > 0) == best_first][:want]

    half = limit // 2
    chosen = pick(half, True) + pick(limit - half, False)
    if len(chosen) < limit:
        rest = [axis for axis in sorted(pool, key=lambda a: -abs(float(a["offset"]))) if axis not in chosen]
        chosen += rest[:limit - len(chosen)]
    return sorted(chosen, key=lambda axis: -float(axis["offset"]))


def chart_trait_offset(traits: Sequence[Dict[str, Any]], chart: ChartRef) -> float:
    """The traits' combined verdict on one chart: negative where the player tends to lose points.

    :param traits: The traits measured from the player's scores.
    :type traits: Sequence[Dict[str, Any]]
    :param chart: The chart being judged.
    :type chart: ChartRef
    :rtype: float
    """
    if not traits:
        return 0.0
    lookup = {(t["dimension"], t["label"]): float(t["offset"]) for t in traits}
    return sum(lookup.get(trait, 0.0) for trait in chart_traits(chart))
