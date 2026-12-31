from collections import Counter
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from rasmai.engine.analysis.rating import calculate_rating, has_ap_bonus, rank_for

Key = Tuple[str, str, str]

MIN_PLAYS = 10        # under this a year says too little to sum up
# the style rules, first match wins
CLIMBER = 0.3         # share of plays that beat an earlier best
COLLECTOR = 0.3       # share of the charts played holding a full combo or all perfect
EXPLORER = 0.5        # share of the charts played that had no earlier score


def split_key(key: str) -> Key:
    """A stored "title|type|difficulty" as its parts; the title may hold a "|" of its own, the other two never do."""
    parts = str(key).rsplit("|", 2)
    return (parts[0], parts[1], parts[2]) if len(parts) == 3 else (str(key), "std", "")


def _year(stamp: Any) -> int:
    head = str(stamp)[:4]
    return int(head) if head.isascii() and head.isdigit() else 0


def years_of(plays: Sequence[Dict[str, Any]]) -> List[int]:
    """The years that have stored plays, newest first."""
    return sorted({_year(play["played_at"]) for play in plays} - {0}, reverse=True)


def default_year(today: date) -> int:
    """The year a look-back is about when none is asked for: in January the one just ended, else the current one."""
    return today.year - 1 if today.month == 1 else today.year


def open_year(today: date) -> int:
    """The year Wrapped shows while it is open, December and January; 0 the rest of the time, when it is nowhere to be found."""
    return default_year(today) if today.month in (12, 1) else 0


def wrapped(plays: Sequence[Dict[str, Any]], points: Sequence[Dict[str, Any]], chart_of: Callable[[Key], Dict[str, Any]],
            year: int, today: date, player: str = "") -> Dict[str, Any]:
    """One year of a player's stored plays, summed up.

    :param plays: Every stored play, as ``load_play_history`` gives them.
    :param points: The rating history, oldest first; empty where none is kept (a private server).
    :param chart_of: A chart's title, type, difficulty, level, constant and cover for its key; a chart the database lacks answers with constant 0 and no level.
    :param year: The year to sum up.
    :param today: Today, which decides whether the year is over.
    :param player: The player's name.
    :rtype: Dict[str, Any]
    """
    mine = sorted((play for play in plays if _year(play["played_at"]) == year), key=lambda play: str(play["played_at"]))
    charts: Dict[Key, Dict[str, Any]] = {}

    def chart(key: Key) -> Dict[str, Any]:
        if key not in charts:
            charts[key] = chart_of(key)
        return charts[key]

    months = [0] * 12
    days: Counter = Counter()
    counts: Counter = Counter()
    levels: Counter = Counter()
    last: Dict[Key, str] = {}
    lamps: Dict[Key, str] = {}
    best: Dict[Key, Tuple[int, float, Dict[str, Any]]] = {}
    first: set = set()
    new_bests = 0
    jump: Optional[Tuple[float, Key, Dict[str, Any]]] = None
    for play in mine:
        key = split_key(play["key"])
        stamp = str(play["played_at"])
        month = stamp[5:7]
        if month.isdigit() and 1 <= int(month) <= 12:
            months[int(month) - 1] += 1
        days[stamp[:10]] += 1
        counts[key] += 1
        last[key] = stamp
        level = str(chart(key).get("level") or "")
        if level:
            levels[level] += 1
        achievement, before = float(play["achievement"]), float(play["best_before"])
        if before <= 0:
            first.add(key)
        elif achievement > before + 0.00005:
            new_bests += 1
            if jump is None or achievement - before > jump[0]:
                jump = (achievement - before, key, play)
        lamp = str(play["fc"] or "").upper()
        if has_ap_bonus(lamp) or (lamp in ("FC", "FC+") and not has_ap_bonus(lamps.get(key))):
            lamps[key] = lamp
        run = (calculate_rating(float(chart(key).get("constant") or 0), achievement, has_ap_bonus(lamp)), achievement, play)
        if key not in best or run[:2] > best[key][:2]:
            best[key] = run

    perfects = sum(1 for lamp in lamps.values() if has_ap_bonus(lamp))
    enough = len(mine) >= MIN_PLAYS
    style = None
    if enough:
        style = ("climber" if new_bests >= CLIMBER * len(mine) else "collector" if len(lamps) >= COLLECTOR * len(counts)
                 # every chart new means Rasmai knew nothing before these plays, not that the player explored
                 else None if len(first) == len(counts) else "explorer" if len(first) > EXPLORER * len(counts) else "regular")
    readings = [{"at": str(point["recorded_at"]), "rating": int(point["rating"])} for point in points
                if _year(point["recorded_at"]) == year and int(point["rating"] or 0) > 0]
    busiest = max(days.items(), key=lambda day: (day[1], day[0])) if days else None
    top = sorted(counts, key=lambda key: (counts[key], last[key]), reverse=True)[:5]
    return {
        "year": year, "years": years_of(plays), "soFar": year >= today.year, "enough": enough, "player": player,
        "plays": len(mine), "days": len(days), "months": months,
        "busiestMonth": months.index(max(months)) + 1 if mine and max(months) else None,
        "busiestDay": {"date": busiest[0], "plays": busiest[1]} if busiest else None,
        "charts": len(counts), "firstTime": len(first), "newBests": new_bests,
        "fullCombos": len(lamps) - perfects, "allPerfects": perfects,
        "rating": {"from": readings[0]["rating"], "to": readings[-1]["rating"], "change": readings[-1]["rating"] - readings[0]["rating"],
                   "points": readings} if len(readings) >= 2 else None,
        "top": [{"chart": chart(key), "plays": counts[key]} for key in top],
        "best": [{"chart": chart(key), "achievement": achievement, "rank": rank_for(achievement), "rating": rating,
                  "fc": str(play["fc"] or ""), "fs": str(play["fs"] or ""), "at": str(play["played_at"])}
                 for key, (rating, achievement, play) in sorted(best.items(), key=lambda run: run[1][:2], reverse=True)[:1]],
        "jump": {"chart": chart(jump[1]), "from": float(jump[2]["best_before"]), "to": float(jump[2]["achievement"]),
                 "at": str(jump[2]["played_at"])} if jump else None,
        "level": {"name": levels.most_common(1)[0][0], "plays": levels.most_common(1)[0][1]} if levels else None,
        "style": style,
    }
