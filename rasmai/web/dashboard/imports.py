from datetime import datetime, timedelta
from typing import Any, Dict, Iterator, List, Optional, Tuple
import logging
import re

from rasmai.bot.state.snapshots import play_rows
from rasmai.scraping.kamaitachi import REGION, KamaitachiError, fetch_pbs, pb_rows
from rasmai.storage.db import (
    best_recorded_scores, drop_kamaitachi_key, follow_kamaitachi, get_connected_account, kamaitachi_key, import_rating_points, load_judgements, load_play_counts,
    load_recorded_plays, record_chart_scores, save_play_counts,
)

logger = logging.getLogger(__name__)

MAX_ROWS = 6000          # more charts than the game has
NAME_CHARS = 200
EARLIEST = datetime(2019, 7, 1)          # maimai DX opened; nothing in an export predates it
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _text(value: Any, limit: int = NAME_CHARS) -> str:
    """A string cut to `limit` with control characters removed; anything that is not a string is ''."""
    return _CONTROL.sub("", value)[:limit] if isinstance(value, str) else ""


def _int(value: Any, high: int, low: int = 0) -> int:
    """An integer inside [low, high]; anything unreadable or outside is 0."""
    try:
        number = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return 0
    return number if low <= number <= high else 0


def _accuracy(value: Any) -> float:
    try:
        number = round(float(value), 4)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return number if 0 < number <= 101 else 0.0      # NaN and infinity fail the comparison and are dropped


def _when(value: Any, now: datetime) -> Optional[str]:
    """An ISO 8601 moment between the game's launch and tomorrow, as given; None otherwise."""
    text = _text(value, 40)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    naive = moment.replace(tzinfo=None)
    return text if EARLIEST <= naive <= now + timedelta(days=1) else None


def _point_when(value: Any, now: datetime) -> Optional[str]:
    """A rating point's moment as that table keeps it, the server's own time with no offset; None as ``_when`` gives it.

    The points are compared with each other as plain times, so one kept with an offset stopped every later save for the account.
    """
    text = _when(value, now)
    if not text:
        return None
    moment = datetime.fromisoformat(text)
    return (moment.astimezone().replace(tzinfo=None) if moment.tzinfo else moment).isoformat(timespec="seconds")


def _chart_key(name: str, chart_type: Any, tier: str) -> str:
    return "|".join((name.casefold(), "dx" if str(chart_type).lower() == "dx" else "std", tier))


def import_payload(user_id: str, data: Dict[str, Any], analyzer: Any, index: Any) -> Dict[str, int]:
    """Merge an export the bot wrote back into the stored history; what is already there is left alone.

    Bests are dated to the export and only kept when they beat what is recorded, the plays on its
    recent list and its stored play history are added as plays, rating points keep their own dates,
    and a play count only ever goes up. Every value is bounded: the file is the user's to shape,
    so nothing in it is trusted further than a row that fits.

    :param user_id: The Discord user id.
    :type user_id: str
    :param data: The parsed export file.
    :type data: Dict[str, Any]
    :param analyzer: A scraper, for the title normalisation the recent list is keyed by.
    :type analyzer: Any
    :param index: The chart database; a row for a chart it does not know is dropped.
    :type index: Any
    :returns: How many bests, plays, rating points and play counts were new.
    :rtype: Dict[str, int]
    """
    if not isinstance(data, dict) or not isinstance(data.get("charts"), list) or not isinstance(data.get("fields"), list):
        raise ValueError("That is not a Rasmai export: it has no chart table.")
    now = datetime.now()
    recorded_at = _when(data.get("recordedAt"), now)
    if not recorded_at:
        raise ValueError("That export carries no readable date.")
    tiers = ("basic", "advanced", "expert", "master", "remaster")

    def real(key: str) -> bool:
        parts = key.rsplit("|", 2)
        return len(parts) == 3 and index.get((parts[0], parts[1], parts[2])) is not None

    known = best_recorded_scores(user_id)
    bests: List[Tuple[Any, ...]] = []
    fields = [_text(f, 40) for f in data["fields"][:40]]
    for row in data["charts"][:MAX_ROWS]:
        if not isinstance(row, list):
            continue
        chart = dict(zip(fields, row))
        name = _text(chart.get("name"))
        tier = _text(chart.get("difficulty_type"), 12).lower()
        accuracy = _accuracy(chart.get("accuracy"))
        if not name or tier not in tiers or not accuracy:
            continue
        key = _chart_key(name, chart.get("chart_type"), tier)
        if real(key) and (key not in known or accuracy > known[key] + 0.00005):
            bests.append((key, recorded_at, accuracy, _int(chart.get("dx_score"), 10000),
                          _text(chart.get("fc_status"), 8), _text(chart.get("fs_status"), 8), "best"))
            known[key] = accuracy

    recent = []
    for record in (data.get("recentPlays") or [])[:200]:
        if not isinstance(record, dict) or not _when(record.get("playedAt"), now):
            continue
        recent.append({
            "songName": _text(record.get("songName")), "musicType": _text(record.get("musicType"), 4),
            "difficulty": _text(record.get("difficulty"), 12), "achievement": _int(record.get("achievement"), 1010000),
            "dxScore": _int(record.get("dxScore"), 10000), "maxDxScore": _int(record.get("maxDxScore"), 10000),
            "fc": _text(record.get("fc"), 8), "fs": _text(record.get("fs"), 8), "track": _int(record.get("track"), 99),
            "playedAt": _text(record.get("playedAt"), 40),
        })
    plays = [row for row in play_rows(analyzer, recent) if real(row[0])]
    for play in (data.get("playHistory") or [])[:MAX_ROWS]:
        if not isinstance(play, dict):
            continue
        key = _text(play.get("key"), NAME_CHARS + 20)
        played_at = _when(play.get("played_at"), now)
        accuracy = _accuracy(play.get("achievement"))
        parts = key.rsplit("|", 2)
        if len(parts) != 3 or not parts[0] or parts[2] not in tiers or not played_at or not accuracy or not real(key):
            continue
        plays.append((_chart_key(parts[0], parts[1], parts[2]), played_at, accuracy, _int(play.get("dx_score"), 10000),
                      _text(play.get("fc"), 8), _text(play.get("fs"), 8), "play",
                      _int(play.get("max_dx"), 10000), _int(play.get("track"), 99)))

    points = [(_point_when(recorded_at, now), _int(data.get("rating"), 20000), _int(data.get("best50"), 20000), _int(data.get("newTotal"), 20000),
               _int(data.get("oldTotal"), 20000), min(len(data["charts"]), MAX_ROWS), _int(data.get("totalPlayCount"), 1000000))]
    for row in (data.get("ratingHistory") or [])[:MAX_ROWS]:
        when = _point_when(row.get("recorded_at"), now) if isinstance(row, dict) else None
        if when:
            points.append((when, _int(row.get("rating"), 20000), _int(row.get("best50"), 20000), _int(row.get("new_total"), 20000),
                           _int(row.get("old_total"), 20000), _int(row.get("charts"), 100000), _int(row.get("plays"), 1000000)))
    points = [p for p in points if p[1] > 0]

    held = load_play_counts(user_id)
    counts: Dict[Tuple[str, str, str], int] = {}
    raw_counts = data.get("playCounts") if isinstance(data.get("playCounts"), dict) else {}
    for key, value in list(raw_counts.items())[:MAX_ROWS]:
        parts = _text(key, NAME_CHARS + 20).rsplit("|", 2)
        plays_seen = _int(value, 100000)
        if len(parts) == 3 and parts[0] and parts[2] in tiers and real("|".join(parts)) and plays_seen > held.get((parts[0], parts[1], parts[2]), 0):
            counts[(parts[0], parts[1], parts[2])] = plays_seen
    if counts:
        save_play_counts(user_id, counts)

    return {
        "bests": record_chart_scores(user_id, bests, imported=True),
        "plays": record_chart_scores(user_id, plays, imported=True),
        "ratingPoints": import_rating_points(user_id, points),
        "playCounts": len(counts),
    }


def _matches(entries: List[Dict[str, Any]], index: Any) -> Iterator[Tuple[Dict[str, Any], Any, float]]:
    """Each best that names a chart the database knows, with that chart and the score as a checked percent."""
    for entry in entries:
        ref = next((found for title in entry["titles"]
                    if (found := index.get((_text(title).casefold(), entry["type"], entry["tier"]), entry["level"] or None))), None)
        accuracy = _accuracy(entry["percent"])
        if ref is not None and accuracy:
            yield entry, ref, accuracy


def _dx_score(counts: Dict[str, int]) -> int:
    """A note is worth three points when perfect, two when great and one when good."""
    return _int(3 * (counts.get("pcrit", 0) + counts.get("perfect", 0)) + 2 * counts.get("great", 0) + counts.get("good", 0), 10000)


def record_pbs(user_id: str, entries: List[Dict[str, Any]], seen: int, analyzer: Any, index: Any) -> Dict[str, int]:
    """Merge personal bests read from Kamaitachi into the stored history; what is already there is left alone.

    Each best is matched to the chart database by the song's title or one of its other names, and kept
    only when it beats what is recorded. A best with a time becomes a dated play and one without is
    dated now, as a best; either way the song is stored under the name maimai DX NET would have given it,
    so it lands beside the scores already held rather than under a second spelling.

    :param user_id: The Discord user id.
    :type user_id: str
    :param entries: The bests, as :func:`rasmai.scraping.kamaitachi.pb_rows` reads them.
    :type entries: List[Dict[str, Any]]
    :param seen: How many bests Kamaitachi sent, readable or not.
    :type seen: int
    :param analyzer: A scraper, for the title normalisation stored names use.
    :type analyzer: Any
    :param index: The chart database; a best on a chart it does not know is counted as unmatched.
    :type index: Any
    :returns: How many bests and plays were new, how many bests found no chart, and how many were seen.
    :rtype: Dict[str, int]
    """
    now = datetime.now()
    known = best_recorded_scores(user_id)
    bests: List[Tuple[Any, ...]] = []
    plays: List[Tuple[Any, ...]] = []
    matched = 0
    for entry, ref, accuracy in _matches(entries, index):
        matched += 1
        key = _chart_key(analyzer._normalize_official_song_name(ref.title), entry["type"], entry["tier"])
        if key in known and accuracy <= known[key] + 0.00005:
            continue
        known[key] = accuracy
        counts = entry["judgements"] or {}
        total = sum(counts.values())
        dx = _dx_score(counts)
        fc = _text(entry["fc"], 8)
        moment = None
        if entry["time"] is not None:
            try:
                moment = _when(datetime.fromtimestamp(entry["time"] / 1000).astimezone().isoformat(timespec="seconds"), now)
            except (OverflowError, OSError, ValueError):
                pass
        if moment:
            plays.append((key, moment, accuracy, dx, fc, "", "play", _int(3 * total, 10000), 0))
        else:
            bests.append((key, now.astimezone().isoformat(timespec="seconds"), accuracy, dx, fc, "", "best"))
    # a profile followed by its public name may be anybody's, so its scores are marked as a file's are
    return {"bests": record_chart_scores(user_id, bests, imported=True), "plays": record_chart_scores(user_id, plays, imported=True),
            "unmatched": seen - matched, "seen": seen}


def kamaitachi_account(user_id: str, username: str = "", key: str = "") -> Tuple[Any, Dict[str, int]]:
    """Follow a Kamaitachi profile, or read again the one already followed, whatever else the account has.

    An account with a working maimai sign-in goes on reading maimai DX NET: the profile's bests are merged into its history,
    which is all an import ever did, and the profile is remembered so every refresh merges it again.

    An account with no sign-in, new or given up once it expired, takes its scores from the profile: each chart keeps the
    better of what is stored and what the profile holds, so nothing read from maimai earlier is lost, and since no in-game
    rating can be read the rating is the best 50 of the result.

    Kamaitachi's own sign-in hands over a key for the profile; a profile followed by name before that sign-in existed
    is still read by name until the person connects it again.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param username: The Kamaitachi username; left out, the profile the account already follows.
    :type username: str
    :param key: The API key from a link just made; left out, the one stored for the account.
    :type key: str
    :returns: The analysis now in memory, or None for an account that still reads maimai; and what :func:`record_pbs` returns.
    :rtype: Tuple[Any, Dict[str, int]]
    :raises KamaitachiError: As :func:`rasmai.scraping.kamaitachi.fetch_pbs` raises; ``kamaitachi`` when the profile has no
        scores, or none Rasmai knows a chart for and nothing is stored either.
    """
    from rasmai.bot.builders.charts import shared_index
    from rasmai.bot.state.cache import CachedAnalysis, cache_get, cache_put, forget_analysis
    from rasmai.bot.state.snapshots import analyzer_from_snapshot, persist_progress
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    from rasmai.storage.models import PlayerInfo, SongInfo
    held = get_connected_account(user_id)
    followed = not username         # no name given: the profile already followed is read again
    username = username or str((held or {}).get("kamaitachi") or "")
    key = key or kamaitachi_key(user_id)
    try:
        body = fetch_pbs(username, key)
    except KamaitachiError as error:
        if error.kind == "relink":
            drop_kamaitachi_key(user_id)       # revoked on Kamaitachi: the account goes back to reading by name and is asked to connect again
        raise
    entries = pb_rows(body)
    # following makes the account when there is none, so a read that began before its account was deleted would bring it back
    if followed and not get_connected_account(user_id, False):
        raise KamaitachiError("kamaitachi", "That account has been deleted.")
    if not entries:
        raise KamaitachiError("kamaitachi", "That Kamaitachi profile has no maimai DX scores.")
    seen = len(body.get("pbs") or [])
    if held and held.get("token") and not held.get("sessionExpired"):
        cached = cache_get(user_id)
        counts = record_pbs(user_id, entries, seen, cached.analyzer if cached else MaimaiRatingAnalyzer(),
                            cached.analyzer.chart_index if cached else shared_index())
        follow_kamaitachi(user_id, username, REGION, key)
        if counts["bests"] or counts["plays"]:
            forget_analysis(user_id)        # rebuilt on the next ask, with the new scores in its history
        return None, counts
    analyzer = (analyzer_from_snapshot(user_id, held) if held else None) or MaimaiRatingAnalyzer()
    index = analyzer.chart_index
    best = {_chart_key(song.name, song.chart_type, song.difficulty_type): song for song in analyzer.songs}
    for entry, ref, accuracy in _matches(entries, index):
        name = analyzer._normalize_official_song_name(ref.title)
        chart = _chart_key(name, entry["type"], entry["tier"])
        if chart not in best or accuracy > best[chart].accuracy:
            best[chart] = SongInfo(name=name, chart_type=entry["type"], difficulty_type=entry["tier"], accuracy=accuracy, level=ref.level,
                                 difficulty=ref.constant, fc_status=_text(entry["fc"], 8), dx_score=_dx_score(entry["judgements"] or {}),
                                 is_new=False)
    if not best:
        raise KamaitachiError("kamaitachi", "That profile has no maimai DX scores Rasmai recognises.")
    # the row first: the plays, the rating point and the snapshot are all stored against it
    follow_kamaitachi(user_id, username, REGION, key)
    counts = record_pbs(user_id, entries, seen, analyzer, index)
    analyzer.user_id = user_id
    analyzer.songs = list(best.values())
    if not analyzer.player.name:
        analyzer.player = PlayerInfo(name=username)
    analyzer.play_counts = load_play_counts(user_id)
    analyzer.recorded_plays = load_recorded_plays(user_id)
    analyzer.judgements = load_judgements(user_id)
    analyzer.generate_recommendations()
    # read off the first pass and analysed again, since what is worth playing depends on the rating
    analyzer.player.rating = analyzer.best50.total
    recommendations, value_charts = analyzer.generate_recommendations()
    persist_progress(user_id, analyzer)
    cached = CachedAnalysis(user_id=user_id, region=analyzer.region, analyzer=analyzer, recommendations=recommendations, value_charts=value_charts)
    cache_put(cached)
    return cached, counts


def merge_followed(user_id: str) -> None:
    """After a read of maimai DX NET, the followed Kamaitachi profile's bests merged in as well; a profile that cannot be read never reaches the read."""
    try:
        kamaitachi_account(user_id)
    except KamaitachiError as error:
        logger.info("the Kamaitachi profile %s follows could not be read: %s", user_id, error.kind)
    except Exception:
        logger.exception("merging a followed Kamaitachi profile failed")
