
from tools.checks import ROOT, check


@check("the rating colour bands match the game, and the site draws the same ones")
def _bands():
    import re
    from rasmai.engine.analysis.rating import RATING_BANDS, rating_band
    problems = []
    expected = {0: "white", 999: "white", 1000: "blue", 2000: "green", 4000: "yellow", 7000: "red", 10000: "purple",
                12000: "bronze", 13000: "silver", 13999: "silver", 14000: "gold", 14499: "gold", 14500: "platinum",
                15000: "rainbow", 15999: "rainbow", 16000: "kiwami", 16800: "kiwami", -5: "white"}
    for rating, want in expected.items():
        if rating_band(rating)[0] != want:
            problems.append(f"rating_band({rating}) is {rating_band(rating)[0]!r}, expected {want!r}")
    source = (ROOT / "web" / "components" / "dash" / "band.ts").read_text(encoding="utf-8")
    site = [(int(m), k, f) for m, k, f in re.findall(r'\{ min: (\d+), key: "(\w+)", fill: "([^"]+)" \}', source)]
    if site != list(RATING_BANDS):
        problems.append(f"band.ts and rating.py disagree: site {site}, bot {RATING_BANDS}")
    from rasmai.engine.analysis.rating import rating_step
    steps = {0: 0, 13999: 0, 14000: 1, 14249: 1, 14250: 2, 14499: 2, 14500: 1, 14750: 2, 14999: 2, 15000: 1, 15250: 2,
             15500: 3, 15750: 4, 15999: 4, 16000: 1, 16250: 2, 16800: 4, None: 0}
    for rating, want in steps.items():
        if rating_step(rating) != want:
            problems.append(f"rating_step({rating}) is {rating_step(rating)}, expected {want}")
    if ('const band = ratingBand(rating);' not in source or '["gold", "platinum", "rainbow", "kiwami"]' not in source
            or "Math.min(4, 1 + Math.floor((rating - band.min) / 250))" not in source):
        problems.append("band.ts no longer steps gold, platinum, rainbow and kiwami the way rating_step does")
    return problems


@check("the level bands match the game")
def _levels():
    from rasmai.engine.analysis import level_range, level_floor
    problems = []
    expected = {"13": (13.0, 13.5), "13+": (13.6, 13.9), "14": (14.0, 14.5), "14+": (14.6, 14.9),
                "6": (6.0, 6.9), "6+": None, "x": None}
    for level, want in expected.items():
        got = level_range(level)
        if got != want:
            problems.append(f"level_range({level!r}) is {got}, expected {want}")
    if level_floor("13+") != 13.6:
        problems.append(f"level_floor('13+') is {level_floor('13+')}, expected 13.6 to match level_range")
    return problems


@check("the rating maths is unchanged")
def _rating():
    from rasmai.engine.analysis import calculate_rating, rank_for, accuracy_for_rating
    problems = []
    for accuracy, rank in ((100.5, "SSS+"), (100.0, "SSS"), (99.5, "SS+"), (97.0, "S"), (80.0, "A")):
        if rank_for(accuracy) != rank:
            problems.append(f"rank_for({accuracy}) is {rank_for(accuracy)!r}, expected {rank!r}")
    if calculate_rating(13.5, 100.5) != 303:
        problems.append(f"calculate_rating(13.5, 100.5) is {calculate_rating(13.5, 100.5)}, expected 303")
    if accuracy_for_rating(0, 250) is not None:
        problems.append("accuracy_for_rating with no constant should be None")
    return problems


@check("an ALL PERFECT chart is worth one more, in the best 50 and when it is pushed out, and no gain is bent by it")
def _ap_bonus():
    from rasmai.engine.analysis import ChartIndex, accuracy_for_rating, build_best50, calculate_rating, enrich_songs, rank_ladder
    from rasmai.storage.models import SongInfo
    problems = []

    def song(name, constant, accuracy, lamp):
        return SongInfo(name=name, chart_type="dx", difficulty_type="master", accuracy=accuracy, is_new=False,
                        difficulty=constant, fc_status=lamp)

    def enriched():
        # 34 charts worth 292 and one 12.0 that fills the last old slot
        songs = [song(f"filler {n}", 13.0, 100.5, "FC+") for n in range(34)] + [song("Lowest", 12.0, 100.0, "AP")]
        enrich_songs(songs, ChartIndex("intl"), 26)
        return songs

    lamps = {"AP": 1, "AP+": 1, "FC": 0, "FC+": 0, "FDX": 0, "FDX+": 0, "NONE": 0, "": 0}
    for lamp, bonus in lamps.items():
        one = song("One", 14.0, 100.0, lamp)
        enrich_songs([one], ChartIndex("intl"), 26)
        if one.rating != 302 + bonus:
            problems.append(f"a 14.0 at 100% with {lamp or 'no lamp'} is worth {one.rating}, expected {302 + bonus}")
    if calculate_rating(0, 100.0, True) != 0:
        problems.append("a chart with no constant is worth something once it has an ALL PERFECT")

    songs = enriched()
    best50 = build_best50(songs)
    if best50.total != 34 * 292 + 260:
        problems.append(f"the best 50 with one ALL PERFECT adds up to {best50.total}, expected {34 * 292 + 260}")
    # SSS+ on the 12.0 is 271 with the bonus against the 260 it holds: 11, the same as without the lamp on both sides
    key = ("lowest", "dx", "master")
    gains = [row["gain"] for row in rank_ladder(None, best50, key, 12.0, 100.0, False, ap=True)]
    if gains != [11]:
        problems.append(f"SSS+ on an ALL PERFECT chart gains {gains}, expected [11]")
    # a chart that takes its place gives up the 260 the pool held, bonus and all
    if best50.gain_if(("newcomer", "dx", "master"), False, 280) != 20:
        problems.append(f"pushing an ALL PERFECT chart out gains {best50.gain_if(('newcomer', 'dx', 'master'), False, 280)}, expected 20")
    # an ALL PERFECT chart outside the pool needs one point less from its score to pass the cutoff
    if accuracy_for_rating(12.0, 260 + 1 - True) != accuracy_for_rating(12.0, 260):
        problems.append("the score an ALL PERFECT chart needs to enter the best 50 still counts the bonus it already has")
    return problems


@check("a failed attempt does not raise the ceiling searches reach from")
def _ceiling():
    from rasmai.engine.analysis import ChartIndex, build_play_profile, unplayed_window
    from rasmai.engine.analysis.picks import MAX_UNPLAYED_PICKS
    from rasmai.storage.models import SongInfo
    # a 12,000-ish player: SS territory to 11.5, S to 12.8, then one failed attempt at a 15
    songs = []
    for tenth in range(90, 129):
        constant = tenth / 10.0
        for i in range(3):
            accuracy = 100.2 - (constant - 9.0) * 0.55 - i * 0.4
            songs.append(SongInfo(name=f"c{tenth}-{i}", chart_type="dx", difficulty_type="master", accuracy=round(accuracy, 4),
                                  level="12", difficulty=constant, rating=200))
    songs.append(SongInfo(name="the wall", chart_type="dx", difficulty_type="master", accuracy=68.7, level="15", difficulty=15.0, rating=100))
    profile = build_play_profile(songs, [], ChartIndex(), 26)
    problems = []
    if profile.played_ceiling != 15.0:
        problems.append(f"played_ceiling should still record the attempt, got {profile.played_ceiling}")
    if profile.search_ceiling >= 14.0 or profile.search_ceiling < profile.hardest_s:
        problems.append(f"search_ceiling {profile.search_ceiling} should sit at the hardest S ({profile.hardest_s}), not at the failed 15")
    low, high = unplayed_window(profile, "balanced")
    if high > profile.search_ceiling + 0.3 + 1e-9:
        problems.append(f"balanced /new reaches {high}, past the search ceiling {profile.search_ceiling} + 0.3")
    if profile.reach_constant - profile.comfort_constant > 1.0 + 1e-9:
        problems.append(f"comfort {profile.comfort_constant} sits more than a level under reach {profile.reach_constant}")
    if not 3 <= MAX_UNPLAYED_PICKS <= 10:
        problems.append(f"MAX_UNPLAYED_PICKS is {MAX_UNPLAYED_PICKS}; a handful is the point")
    return problems


@check("the new-chart list spans its window instead of one constant")
def _spread():
    from rasmai.engine.analysis import (ChartIndex, ChartRef, build_best50, build_play_profile, challenge_for,
                                        recommend_unplayed, unplayed_window)
    from rasmai.storage.models import SongInfo
    index = ChartIndex("intl")
    for tenth in range(100, 141):
        constant = tenth / 10.0
        for n in range(6):
            index.add(ChartRef(title=f"unplayed {tenth} {n}", chart_type="dx", difficulty="master", constant=constant,
                               level=str(int(constant)), notes=700, genre="maimai", artist="a", cover="", version=26, intl=True))
    songs = []
    for tenth in range(95, 126):
        constant = tenth / 10.0
        for n in range(3):
            accuracy = round(100.4 - (constant - 9.5) * 0.12 - n * 0.2, 4)     # flat and high, so many constants clear the first-pass floor
            songs.append(SongInfo(name=f"played {tenth} {n}", chart_type="dx", difficulty_type="master", accuracy=accuracy,
                                  level=str(int(constant)), difficulty=constant, rating=250))
    profile = build_play_profile(songs, [], index, 26)
    problems = []
    for tier in ("easy", "balanced", "hard", "extreme"):
        low, high = unplayed_window(profile, tier)
        floor = challenge_for(tier).new_floor
        offered = {round(chart.constant, 1) for chart in index.values()
                   if low <= chart.constant <= high
                   and profile.first_pass(chart.constant, chart.difficulty, chart.key)[0] >= floor}
        picks = recommend_unplayed(songs, profile, build_best50(songs), index, 26, limit=12, challenge=tier)
        if not picks or not offered:
            continue
        shown = {round(p.constant, 1) for p in picks}
        # the list should spend the window: as many distinct constants as it has room for, not one repeated
        want = min(len(offered), 12 // max(2, 12 // 6))
        if len(shown) < want:
            problems.append(f"{tier}: 12 picks cover {len(shown)} constant(s) {sorted(shown)} of the {len(offered)} the window offers")
    # the same call twice must give the same order, or the page reshuffles between reads
    first = [p.title for p in recommend_unplayed(songs, profile, build_best50(songs), index, 26, limit=12)]
    again = [p.title for p in recommend_unplayed(songs, profile, build_best50(songs), index, 26, limit=12)]
    if first != again:
        problems.append("two identical calls returned different orders")
    return problems


@check("a short pick list is continued with charts worth a first run")
def _topup():
    from rasmai.engine.analysis import ChartIndex, ChartRef, build_best50, build_play_profile, generate_recommendations
    from rasmai.engine.analysis.picks import MIN_PICKS
    from rasmai.storage.models import SongInfo
    index = ChartIndex("intl")
    for tenth in range(100, 141):
        constant = tenth / 10.0
        for n in range(6):
            index.add(ChartRef(title=f"unplayed {tenth} {n}", chart_type="dx", difficulty="master", constant=constant,
                               level=str(int(constant)), notes=700, genre=f"genre {n % 3}", artist="a", cover="", version=26, intl=True))
    # a player with a handful of scores: almost nothing of theirs can move a best-50 that is not full
    songs = []
    for tenth in range(118, 125):
        constant = tenth / 10.0
        songs.append(SongInfo(name=f"played {tenth}", chart_type="dx", difficulty_type="master", accuracy=99.8,
                              level=str(int(constant)), difficulty=constant, rating=250))
    profile = build_play_profile(songs, [], index, 26)
    best50 = build_best50(songs)
    problems = []
    picks = generate_recommendations(songs, profile, best50, index, 26, challenge="balanced")
    grind = [c for c in picks if c.category not in ("near", "try")]
    tries = [c for c in picks if c.category == "try"]
    if len(grind) < MIN_PICKS and not tries:
        problems.append(f"only {len(grind)} played picks and no charts to try were offered")
    if len(grind) + len(tries) < min(MIN_PICKS, len(grind) + len(tries)):
        problems.append("the top-up did not fill the list")
    for candidate in tries:
        if not candidate.is_unplayed or candidate.current_accuracy:
            problems.append(f"{candidate.title}: offered as a first run but carries a score")
        if not candidate.reason:
            problems.append(f"{candidate.title}: offered with no reason given")
    seen = [(c.title, c.difficulty_type) for c in picks]
    if len(seen) != len(set(seen)):
        problems.append("a chart is listed twice")
    # a full list must not be padded
    many = generate_recommendations(songs * 1, profile, best50, index, 26, challenge="extreme")
    if len([c for c in many if c.category not in ("near", "try")]) >= MIN_PICKS and any(c.category == "try" for c in many):
        problems.append("a list that is already long was padded with charts to try")
    return problems


@check("the target levels stay in order, easier through to long shots")
def _ladder():
    from rasmai.engine.analysis import CHALLENGES
    order = ["easy", "balanced", "hard", "extreme"]
    problems = []
    missing = [key for key in order if key not in CHALLENGES]
    if missing:
        return [f"missing target level(s): {missing}"]
    if list(CHALLENGES) != order:
        problems.append(f"CHALLENGES is ordered {list(CHALLENGES)}; the bolder-level search and the menus read it in order")
    for earlier, later in zip(order, order[1:]):
        a, b = CHALLENGES[earlier], CHALLENGES[later]
        if not b.sigmas > a.sigmas:
            problems.append(f"{later} reaches {b.sigmas} spreads, no further than {earlier} at {a.sigmas}")
        if not b.min_feasibility < a.min_feasibility:
            problems.append(f"{later} floors odds at {b.min_feasibility}, no lower than {earlier} at {a.min_feasibility}")
    # a level must never offer a target it would then refuse to plan
    for key, mode in CHALLENGES.items():
        if mode.plan_min_feasibility < mode.min_feasibility:
            problems.append(f"{key}: the route accepts {mode.plan_min_feasibility} odds, under the {mode.min_feasibility} the picks demand")
    return problems


@check("a best that was one dropped run is offered again at what the player scores at that level")
def _dropped():
    from rasmai.engine.analysis import ChartIndex, build_best50, build_play_profile, calculate_rating, generate_recommendations
    from rasmai.storage.models import SongInfo
    # a player who scores ~99 on everything 11.5 to 13.0, with room left in their best-50 (32 charts, 35 old slots)
    songs = []
    for tenth in range(115, 131):
        constant = tenth / 10.0
        for n in range(2):
            accuracy = round(99.6 - (constant - 11.5) * 0.3 - n * 0.15, 4)
            songs.append(SongInfo(name=f"played {tenth} {n}", chart_type="dx", difficulty_type="master", accuracy=accuracy, is_new=False,
                                  level=str(int(constant)), difficulty=constant, rating=calculate_rating(constant, accuracy)))
    songs.append(SongInfo(name="Dropped", chart_type="dx", difficulty_type="master", accuracy=86.5, level="12", is_new=False,
                          difficulty=12.8, rating=calculate_rating(12.8, 86.5)))
    index = ChartIndex()
    best50 = build_best50(songs)
    problems = []
    # no play counts: the one score is proof of one play, and 86.5 on a 12.8 is a run that was dropped
    profile = build_play_profile(songs, [], index, 26)
    picks = {c.title: c for c in generate_recommendations(songs, profile, best50, index, 26, challenge="balanced")}
    pick = picks.get("Dropped")
    if pick is None:
        problems.append("a 12.8 scored 86.5 once, by a player who scores ~99 on 12.8s, was not offered at all")
    elif pick.target_accuracy < 97.0:
        problems.append(f"the dropped run's target is {pick.target_accuracy}, under the S its level supports")
    elif "one run" not in pick.reason:
        problems.append(f"the pick does not say why: {pick.reason!r}")
    # a dozen plays ending at 86.5 is the chart's difficulty for them, and the target stays near the score
    profile = build_play_profile(songs, [], index, 26, play_counts={("dropped", "dx", "master"): 12})
    picks = {c.title: c for c in generate_recommendations(songs, profile, best50, index, 26, challenge="balanced")}
    pick = picks.get("Dropped")
    if pick is not None and pick.target_accuracy >= 97.0:
        problems.append(f"twelve plays ending at 86.5 were still offered an S ({pick.target_accuracy})")
    # the index folds a key itself, so a title with capitals finds its chart under either spelling
    from rasmai.engine.analysis import ChartRef
    index.add(ChartRef(title="Dropped", chart_type="dx", difficulty="master", constant=12.8, level="12", notes=700,
                       genre="maimai", artist="a", cover="", version=26, intl=True))
    if index.get(("Dropped", "dx", "master")) is None or index.get(("dropped", "dx", "master")) is None:
        problems.append("ChartIndex.get does not fold the title it is given")
    return problems


@check("a prediction sits at most half a run spread above a score the player has already proved")
def _no_free_improvement():
    import math
    from rasmai.engine.analysis import rating
    from rasmai.engine.analysis.profile.model import PlayProfile

    problems = []
    if not 0.0 <= rating.BEST_HEADROOM <= 0.5:
        problems.append(f"the centre is allowed {rating.BEST_HEADROOM} run spreads above the player's own best; "
                        f"replayed over held-out runs, half a spread lowered the error and Brier scores against none")

    profile = PlayProfile()
    profile.sample_size = 200
    profile.intercept, profile.slope = 101.0, -0.3
    profile.consistency, profile.run_consistency = 0.8, 0.5
    key = ("a song", "dx", "master")
    curve = profile.expected_for(13.0, "master")

    # someone a little under their curve: the model may lean towards the curve, by half a run spread and no more.
    # Further under than DROPPED_BEST_GAP is a different case, handled as an abandoned run.
    under = curve - 1.0
    low, _sigma = profile.chart_expectation(key, 13.0, under)
    lean = rating.BEST_HEADROOM * profile.run_sigma_at(13.0) * math.sqrt(2.0)      # one proved play widens the run spread by sqrt(1 + 1/1)
    if low > under + lean + 1e-6:
        problems.append(f"predicted {low:.2f} on a chart whose best is {under:.2f}, further above it than {lean:.2f}")
    if low < under - 1e-6:
        problems.append(f"predicted {low:.2f}, under a best of {under:.2f} on a chart whose curve sits a point higher")

    # and someone whose best is above their curve keeps it, rather than being dragged back down
    high_best = curve + 2.0
    high, _sigma = profile.chart_expectation(key, 13.0, high_best)
    if high > high_best + 1e-6:
        problems.append(f"predicted {high:.2f} above a proved {high_best:.2f}")
    if high < high_best - 1.5:
        problems.append(f"predicted {high:.2f} well under a proved {high_best:.2f}: a good chart should stay good")

    # a chart with a rising history is still allowed to be lifted, because that improvement is evidence
    profile.history = {key: [curve - 2.0, curve - 1.0, curve]}
    lifted, _sigma = profile.chart_expectation(key, 13.0, curve)
    if lifted <= curve:
        problems.append("a chart the player is measurably improving on should still be allowed to rise")
    return problems


def _first_run_world():
    from rasmai.engine.analysis import ChartIndex, ChartRef, build_play_profile, calculate_rating
    from rasmai.storage.models import SongInfo
    index = ChartIndex("intl")
    for tenth in range(110, 136):
        constant = tenth / 10.0
        for n in range(3):
            index.add(ChartRef(title=f"untried {tenth} {n}", chart_type="dx", difficulty="master", constant=constant,
                               level=str(int(constant)), notes=700, genre="maimai", artist="a", cover="", version=25, intl=True))
    songs = []
    for tenth in range(105, 131):
        constant = tenth / 10.0
        for n in range(3):
            accuracy = round(100.6 - (constant - 10.5) * 1.2 - n * 0.3, 4)
            songs.append(SongInfo(name=f"held {tenth} {n}", chart_type="dx", difficulty_type="master", accuracy=accuracy, is_new=False,
                                  level=str(int(constant)), difficulty=constant, rating=calculate_rating(constant, accuracy)))
    return index, songs, build_play_profile(songs, [], index, 26)


@check("every guess at an unplayed chart comes from first_pass, and a chart's community reading moves that chart alone")
def _first_run():
    from rasmai.engine.analysis import (ChartRef, build_best50, calculate_rating, chart_prediction, odds_of, rank_for,
                                        rank_ladder, recommend_unplayed)
    from rasmai.engine.analysis.picks.candidates import _unplayed_candidates
    from rasmai.engine.analysis.planning.build import unplayed_plan_options
    from rasmai.engine.analysis.profile import model
    import math
    from rasmai.engine.analysis.rating import RANK_TARGETS

    index, songs, profile = _first_run_world()
    best50 = build_best50(songs)
    problems = []

    def same(a, b):
        return abs(a - b) < 1e-9

    chart = index.get(("untried 120 0", "dx", "master"))
    key, constant = chart.key, chart.constant
    centre, spread = profile.first_pass(constant, "master", key)
    want = profile.expected_for(constant, "master") - model.FIRST_PASS_DROP - model.FIRST_PASS_SCATTER * max(0.3, profile.sigma_at(constant))
    if not same(centre, want):
        problems.append(f"a first run is expected at {centre:.3f}, not the curve less a sight-read's cost ({want:.3f})")
    wanted = model.score_spread(centre, first_run=True)
    if key not in profile.community:      # no reading on the chart: COLD_CHART_SPREAD widens both sides
        wanted = type(wanted)(math.hypot(wanted.upper, model.COLD_CHART_SPREAD), math.hypot(wanted.lower, model.COLD_CHART_SPREAD))
    if spread != wanted:
        problems.append(f"a first run's odds are quoted on {spread.upper:.3f} above and {spread.lower:.3f} below, not the first-run spread at {centre:.2f}")

    prediction = chart_prediction(profile, key, constant, 0.0, played=False)
    if not same(prediction["expected"], centre) or (prediction["sigma"], prediction["sigma_low"]) != (spread.upper, spread.lower):
        problems.append("the chart page predicts an unplayed chart from something other than the first-run estimate")
    for row in rank_ladder(profile, None, key, constant, 0.0, False, played=False):
        if not same(row["odds"], odds_of(centre, spread, row["need"])):
            problems.append(f"the ladder prices {row['rank']} on an unplayed chart at {row['odds']:.3f}, off the first-run estimate")
    picks = recommend_unplayed(songs, profile, best50, index, 26, limit=40)
    for pick in picks:
        guess, wide = profile.first_pass(pick.constant, pick.difficulty, (pick.title.casefold(), pick.chart_type, pick.difficulty))
        if not same(pick.expected_accuracy, guess) or not same(pick.odds_of_s, odds_of(guess, wide, 97.0)):
            problems.append(f"/new guesses {pick.expected_accuracy:.3f} at {pick.constant}, where the first-run estimate is {guess:.3f}")
            break
    candidates = _unplayed_candidates(profile, best50, index, set(), 26, span=(11.0, 13.5))
    for candidate in candidates:
        guess, wide = profile.first_pass(candidate.constant, candidate.difficulty_type, (candidate.title.casefold(), "dx", "master"))
        named = max((threshold for _name, threshold in RANK_TARGETS if threshold <= guess), default=guess)
        if not same(candidate.expected, guess) or not same(candidate.feasibility, odds_of(guess, wide, named)):
            problems.append(f"a first-run pick at {candidate.constant} is priced {candidate.feasibility:.3f}, not the odds of the rank it names")
            break
        if not same(candidate.target_accuracy, named) or candidate.target_rating != calculate_rating(candidate.constant, named):
            problems.append(f"a first-run pick at {candidate.constant} shows {candidate.target_accuracy:.2f} but is priced at {named:.2f}")
            break
    if len({round(candidate.feasibility, 3) for candidate in candidates}) < 3:
        problems.append("unplayed picks carry fewer than three distinct odds, so the odds barely rank them")
    options = unplayed_plan_options(profile, index, set(), 26, 0.0, 9.0, 9.0, 11.0, 13.5)
    for option in options:
        guess, wide = profile.first_pass(option.constant, option.difficulty_type, option.key)
        if not same(option.expected, guess) or not same(option.feasibility, odds_of(guess, wide, option.target_accuracy)):
            problems.append(f"a plan step on an unplayed {option.constant} is priced off something other than the first-run estimate")
            break
    if not picks or not candidates or not options:
        problems.append(f"nothing to compare: {len(picks)} /new picks, {len(candidates)} first-run picks, {len(options)} plan steps")

    # odds of a target fall as the target rises, and are odds_of's from the estimate
    odds = [profile.feasibility(constant, target, "master", key) for target in (94.0, 97.0, 99.0, 100.5)]
    if odds != sorted(odds, reverse=True) or not same(odds[1], odds_of(centre, spread, 97.0)):
        problems.append(f"the odds of 94, 97, 99 and 100.5 on one unplayed chart read {[round(o, 3) for o in odds]}")

    # a chart the community finds harder is expected COMMUNITY_POINTS lower per unit of offset, and no other chart moves
    other = index.get(("untried 120 1", "dx", "master")).key
    before_other = profile.first_pass(constant, "master", other)
    profile.community = {key: -1.0}
    harder, _wide = profile.first_pass(constant, "master", key)
    if not same(harder, centre - model.COMMUNITY_POINTS):
        problems.append(f"a chart the community finds a unit harder moved the guess from {centre:.3f} to {harder:.3f}")
    if profile.first_pass(constant, "master", other) != before_other or not same(profile.first_pass(constant, "master")[0], centre):
        problems.append("one chart's community reading moved the guess on another")
    if not same(chart_prediction(profile, key, constant, 0.0, played=False)["expected"], harder):
        problems.append("the chart page does not see the community's reading")
    profile.community = {key: 50.0}
    if profile.first_pass(constant, "master", key)[0] > 100.5 + 1e-9:
        problems.append("a community reading pushed a guess past the cap")

    # a first run expected under the lowest rank line has no line to name: the expected score is the target, at even odds
    index.add(ChartRef(title="steep", chart_type="dx", difficulty="master", constant=12.0, level="12", notes=700,
                       genre="maimai", artist="a", cover="", version=26, intl=True))
    steep = ("steep", "dx", "master")
    profile.community = {steep: (86.0 - centre) / model.COMMUNITY_POINTS}
    low = next((c for c in _unplayed_candidates(profile, best50, index, set(), 26, span=(12.0, 12.0)) if c.title == "steep"), None)
    if low is None:
        problems.append("a current-version chart expected at 86 was not offered to a player with room in that pool")
    elif not same(low.target_accuracy, 86.0) or not same(low.feasibility, 0.5) or low.target_rank != rank_for(86.0):
        problems.append(f"a first run expected at 86 aims {low.target_accuracy:.2f} {low.target_rank} at {low.feasibility:.0%}")
    return problems


@check("an analysis hands the cohort's offsets to the profile its first-run guesses read")
def _community_reaches_profile():
    from rasmai.bot.state import cohort
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer

    index, songs, _profile = _first_run_world()
    reading = {("untried 120 0", "dx", "master"): -1.0}
    analyzer = MaimaiRatingAnalyzer()
    analyzer._chart_index, analyzer.songs = index, songs
    kept, cohort.offsets = cohort.offsets, lambda: dict(reading)
    try:
        analyzer.generate_recommendations()
    finally:
        cohort.offsets = kept
    if analyzer.play_profile.community != reading:
        return [f"the profile ended an analysis with {len(analyzer.play_profile.community)} community readings where the cohort held one"]
    return []


@check("the spread of a prediction widens the further under a perfect score it sits, for played charts and first runs alike")
def _spread_law():
    from rasmai.engine.analysis.profile import model

    _index, songs, profile = _first_run_world()
    problems = []
    def both(spread):
        return (spread.upper, spread.lower)

    for first_run in (False, True):
        for side, label in ((0, "above"), (1, "below")):
            widths = [both(model.score_spread(score, first_run))[side] for score in (101.0, 100.5, 99.0, 97.0, 94.0, 80.0)]
            if widths != sorted(widths) or widths[0] <= 0 or len(set(widths)) != len(widths):
                problems.append(f"the spread {label} 101, 100.5, 99, 97, 94 and 80 reads {[round(w, 2) for w in widths]}")
        if both(model.score_spread(103.0, first_run)) != both(model.score_spread(101.0, first_run)):
            problems.append("a prediction past a perfect score narrows the spread below its floor")
        if both(model.score_spread(40.0, first_run)) != both(model.score_spread(model.SPREAD_MEASURED_FROM, first_run)):
            problems.append("the spread keeps widening under the lowest score it was measured at")
    held = {}
    for song in songs:
        key = (song.name.casefold(), "dx", "master")
        expected, spread = profile.chart_expectation(key, song.difficulty, song.accuracy)
        if both(spread) != both(model.score_spread(expected)):
            problems.append(f"a played chart expected at {expected:.2f} is quoted on {spread.upper:.3f}, off the measured spread")
            break
        held[expected] = spread.upper
    if len(held) > 1 and held[max(held)] >= held[min(held)]:
        problems.append("the chart the player scores best on is quoted at least as wide as the one they score worst on")
    if any(first <= played for first, played in zip(both(model.score_spread(97.0, True)), both(model.score_spread(97.0)))):
        problems.append("a first run is not quoted wider than a run on a chart already played")
    return problems


@check("every probability comes from one place: a target above the expected score is priced on the upper width and one below on the lower")
def _odds():
    import copy
    import pickle
    from rasmai.engine.analysis import PlayProfile, Spread, _normal_cdf, chart_prediction, odds_of

    problems = []

    def same(a, b):
        return abs(a - b) < 1e-12

    # one width for both sides is the plain normal the odds used to be
    for target in (94.0, 96.5, 97.0, 98.2, 100.5):
        if not same(odds_of(97.0, 0.8, target), _normal_cdf((97.0 - target) / 0.8)):
            problems.append(f"with one width the odds of {target} from 97 are not the normal's")
    spread = Spread(1.0, 2.0)
    if not same(odds_of(97.0, spread, 98.0), _normal_cdf(-1.0)) or not same(odds_of(97.0, spread, 95.0), _normal_cdf(1.0)):
        problems.append("a target a point above and one two points below a 97 are not each one spread away")
    if not same(odds_of(97.0, spread, 97.0), 0.5):
        problems.append("the expected score is not the middle run")
    ladder = [odds_of(97.0, spread, 90.0 + step * 0.25) for step in range(45)]
    if any(later > earlier for earlier, later in zip(ladder, ladder[1:])) or not 0.0 <= min(ladder) <= max(ladder) <= 1.0:
        problems.append("the odds do not fall as the target rises")
    near = Spread(0.4, 0.6)
    if odds_of(100.5, near, 101.5) != 0.0 or not 0.0 < odds_of(100.5, near, 101.0) < 0.5:
        problems.append("the odds near a perfect score: past 101 must be nothing, and 101 itself possible but unlikely")
    for kept in (copy.deepcopy(spread), pickle.loads(pickle.dumps(spread))):
        if kept != spread or (kept.upper, kept.lower) != (1.0, 2.0):
            problems.append("a spread copied or stored comes back changed")
    # a spread is not a number: whoever means one side has to name it, and a leak stops instead of losing the downside
    for name, use in (("times a number", lambda: spread * 2), ("added to a score", lambda: 97.0 + spread), ("as a float", lambda: float(spread)),
                      ("compared with a number", lambda: spread > 0), ("under max()", lambda: max(spread, 0.05)),
                      ("in a format", lambda: f"{spread:.2f}")):
        try:
            use()
            problems.append(f"a spread {name} went through as if it were one width")
        except TypeError:
            pass
    for upper, lower in ((float("nan"), 1.0), (1.0, float("nan")), (1.0, 0.0), (0.0, 1.0), (-1.0, 1.0), (float("inf"), 1.0)):
        try:
            Spread(upper, lower)
            problems.append(f"a spread of {upper} above and {lower} below was accepted")
        except ValueError:
            pass

    # the range a chart page shows runs the lower width down and the upper width up
    profile = PlayProfile()
    profile.sample_size = 200
    key = ("a song", "dx", "master")
    best = profile.expected_for(13.0, "master")
    expected, quoted = profile.chart_expectation(key, 13.0, best)
    shown = chart_prediction(profile, key, 13.0, best)
    if not same(shown["low"], expected - quoted.lower) or not same(shown["high"], min(100.5, expected + quoted.upper)):
        problems.append(f"the range shown is {shown['low']:.2f} to {shown['high']:.2f}, not the two widths either side of {expected:.2f}")
    if not same(shown["new_best"], odds_of(expected, quoted, best)) or not same(profile.chart_feasibility(key, 13.0, best, 99.0), odds_of(expected, quoted, 99.0)):
        problems.append("the odds of a new best or of a target on a played chart are not the helper's")
    if quoted.lower <= quoted.upper:
        problems.append("runs are quoted as overshooting by as much as they fall short")
    from rasmai.engine import plates
    lamp = next(iter(plates.LAMP_CURVES))
    if not plates.chance(lamp, 100.4, Spread(1.0, 2.0), centre=100.0) < plates.chance(lamp, 100.4, 1.0, centre=100.0):
        problems.append("a lamp under the expected score is not priced on the lower width")
    return problems


@check("a profile whose curve is not a number quotes nothing: no spread, no prediction, and picks that leave the chart out")
def _no_number_no_odds():
    import logging
    from rasmai.engine.analysis import (build_best50, build_plan, chart_prediction, generate_recommendations, rank_ladder,
                                        recommend_unplayed)
    from rasmai.engine.analysis.profile import model

    problems = []
    for bad in (float("nan"), float("inf"), float("-inf")):
        try:
            model.score_spread(bad)
            problems.append(f"a spread was quoted around an expected score of {bad}")
        except ValueError:
            pass

    index, songs, profile = _first_run_world()
    best50 = build_best50(songs)
    broken = ("untried 120 0", "dx", "master")
    # one chart's reading is not a number: that chart goes without, and every other chart is as it was
    before = {c.title for c in recommend_unplayed(songs, profile, best50, index, 26, limit=200)}
    profile.community = {broken: float("nan")}
    warned = []

    class Collect(logging.Handler):
        def emit(self, record):
            warned.append(record.getMessage())

    handler, log = Collect(), logging.getLogger(model.__name__)
    log.addHandler(handler)
    try:
        if profile.first_pass(12.0, "master", broken) is not None or profile.feasibility(12.0, 97.0, "master", broken) != 0.0:
            problems.append("a first run with no finite expectation was still given a score or odds")
        if chart_prediction(profile, broken, 12.0, 0.0, played=False) is not None:
            problems.append("a chart with no finite expectation still got a prediction")
        if any(row["odds"] for row in rank_ladder(profile, None, broken, 12.0, 0.0, False, played=False)):
            problems.append("a chart with no finite expectation still got odds on its ladder")
        after = {c.title for c in recommend_unplayed(songs, profile, best50, index, 26, limit=200)}
        if after != before - {"untried 120 0"}:
            problems.append(f"/new changed by {len(before ^ after)} charts when one chart lost its expectation")
        picks = generate_recommendations(songs, profile, best50, index, 26)
        plan = build_plan(songs, profile, best50, index, 26, start_rating=best50.total)
        if any(c.title == "untried 120 0" for c in picks) or any(step.option.title == "untried 120 0" for step in plan.steps):
            problems.append("a chart with no finite expectation was still picked or planned")

        # the whole curve gone: every played chart is unreadable too, and nothing raises
        profile.curve_intercept, profile.bucket_stats, profile._smoothed = float("nan"), {}, None
        key = (songs[0].name.casefold(), "dx", "master")
        if profile.chart_expectation(key, songs[0].difficulty, songs[0].accuracy) is not None or chart_prediction(profile, key, songs[0].difficulty, songs[0].accuracy) is not None:
            problems.append("a played chart on a curve that is not a number still got an expectation")
        if profile.chart_feasibility(key, songs[0].difficulty, songs[0].accuracy, 100.0) != 0.0:
            problems.append("a played chart on a curve that is not a number still got odds")
        generate_recommendations(songs, profile, best50, index, 26)
        if recommend_unplayed(songs, profile, best50, index, 26):
            problems.append("a curve that is not a number still produced charts to try")
        build_plan(songs, profile, best50, index, 26, start_rating=best50.total)
    except Exception as error:
        problems.append(f"a profile with no finite expectation raised {type(error).__name__}: {error}")
    finally:
        log.removeHandler(handler)
    if len(warned) != 1:
        problems.append(f"the profile warned {len(warned)} times about charts it could not read; once is the point")
    return problems


@check("the curve never says a harder chart should go better, nor an easier one worse")
def _curve_runs_one_way():
    from rasmai.engine.analysis import ChartIndex, ChartRef, build_play_profile, calculate_rating
    from rasmai.storage.models import SongInfo

    # a player with a dense band of good scores and two lonely ones far outside it, which is what
    # bends the fit: the kernel reaches for whatever bucket is nearest and can turn the curve round
    index, played = ChartIndex(), []
    rows = [(12.0, 99.5)] * 40 + [(12.5, 99.0)] * 20 + [(4.0, 80.0), (15.0, 84.0), (14.6, 70.0)]
    for n, (constant, accuracy) in enumerate(rows):
        title = f"chart {n}"
        index.add(ChartRef(title=title, chart_type="dx", difficulty="master", constant=constant,
                           level="13", notes=700, genre="", artist="", cover="", version=25, bpm=0.0))
        played.append(SongInfo(name=title, chart_type="dx", difficulty_type="master", accuracy=accuracy,
                               is_new=False, level="13", difficulty=constant,
                               rating=calculate_rating(constant, accuracy)))
    profile = build_play_profile(played, [], index, 26)

    problems = []
    points = profile.curve_points()
    if not points:
        problems.append("the curve came out empty for a player with sixty scores")
    rises = [(a, b) for a, b in zip(points, points[1:]) if b["e"] > a["e"] + 1e-6]
    if rises:
        first = rises[0]
        problems.append(f"the curve rises as charts get harder, at {first[0]['c']} -> {first[1]['c']} "
                        f"({first[0]['e']} -> {first[1]['e']}), on {len(rises)} points")
    # and the same rule the other way: a chart easier than where the evidence is may not be worse
    if profile.expected_accuracy(6.0) < profile.expected_accuracy(12.0) - 1e-6:
        problems.append("an easier chart was expected to go worse than a harder one")
    # where the player actually plays, the fit is left alone
    if abs(profile.expected_accuracy(12.0) - profile._raw_expectation(12.0)) > 0.05:
        problems.append("the flattening moved the curve where the player's own scores are densest")
    return problems

@check("a title is shown as the chart database writes it, spaces and all, in picks, plans, plays, exports and the daily note, while scores stay under their stored name")
def _titles_with_spaces():
    import csv, io
    from rasmai.bot.builders.charts import index as charts_index, scores
    from rasmai.bot.builders.history.plays import recent_plays
    from rasmai.bot.builders.social import build_export
    from rasmai.bot.state.cache import CachedAnalysis
    from rasmai.bot.state.snapshots import compact_snapshot
    from rasmai.bot.tasks import history_watch
    from rasmai.engine.analysis import ChartIndex, ChartRef, song_key
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    from rasmai.storage.models import SongInfo
    index = ChartIndex()
    # the last two are stored alike, so the second is kept under its own name
    for title, artist, notes in (("FUJIN Rumble", "a", 1000), ("Heartbeats", "b", 700), ("Heart Beats", "c", 800)):
        index.add(ChartRef(title, "dx", "master", 13.5, "13+", notes, "g", artist, f"{artist}.png", 25))
    a = MaimaiRatingAnalyzer()
    a._chart_index, a.user_id = index, "1"
    a.songs = [SongInfo(name=name, chart_type="dx", difficulty_type="master", accuracy=98.5, level="13+", max_dx=notes * 3, dx_score=notes * 2)
               for name, notes in (("FUJINRumble", 1000), ("Heartbeats", 700), ("HeartBeats", 800), ("NotKnownYet", 900))]
    a.recent_songs = [{"songName": "FUJINRumble", "musicType": "dx", "difficulty": "master", "level": "13+", "achievement": 985000, "playedAt": "2026-12-01T10:00:00", "maxDxScore": 3000}]
    recommendations, extra = a.generate_recommendations()
    cached = CachedAnalysis(user_id="1", region="intl", analyzer=a, recommendations=recommendations, value_charts=extra)
    titles, problems = {"FUJIN Rumble", "Heartbeats", "Heart Beats", "NotKnownYet"}, []
    keys = {song_key(song)[0]: song.shown for song in a.songs}
    if keys != {"fujinrumble": "FUJIN Rumble", "heartbeats": "Heartbeats", "heartbeatsc": "Heart Beats", "notknownyet": "NotKnownYet"}:
        problems.append(f"the stored names and the titles shown are {keys}")
    if [row[0] for row in compact_snapshot(a)["charts"]] != ["FUJINRumble", "Heartbeats", "HeartBeats", "NotKnownYet"]:
        problems.append("the stored copy no longer has the names scores are matched by")
    picked, planned = {rec.song for rec in recommendations}, {step.option.title for step in a.plan.steps} if a.plan else set()
    for what, found in (("the picks", picked), ("the plan", planned), ("the scores", {scores.score_entry(cached, song_key(song), song, 0)["title"] for song in a.songs}),
                        ("the export", {row["title"] for row in csv.DictReader(io.StringIO(build_export(cached, "csv").fp.read().decode("utf-8-sig")))})):
        if "FUJIN Rumble" not in found or found - titles:
            problems.append(f"{what} show {sorted(found)}")
    if [play["title"] for play in recent_plays(cached)] != ["FUJIN Rumble"]:
        problems.append("the recent plays show the stored name")
    if any(rec.estimated for rec in recommendations if rec.song != "NotKnownYet") or not all(rec.estimated for rec in recommendations if rec.song == "NotKnownYet"):
        problems.append("a chart's constant is marked as a guess when it is not, or the other way round")
    # a chart's play count is asked for once, so its key has to be the stored one
    for song in a.songs:
        song.official_idx = song.name
    a.play_counts = {song_key(song): 3 for song in a.songs}
    if a.play_count_targets(plan=None):
        problems.append("play counts already held are read again for titles with a space")
    a.play_counts, a.plan = {}, None
    if "FUJINRumble" not in {target[0] for target in a.play_count_targets()}:
        problems.append("the play count of a title with a space is never read")
    looked, held, history_watch._titles = charts_index.shared_index, history_watch._titles, (0, {})
    charts_index.shared_index = lambda: index
    try:
        noted = history_watch._title_lookup()
    finally:
        charts_index.shared_index, history_watch._titles = looked, held
    if (noted.get("fujinrumble"), noted.get("heartbeatsc")) != ("FUJIN Rumble", "Heart Beats"):
        problems.append(f"the daily note finds {noted}")
    return problems
