from datetime import datetime, timedelta
from functools import partial
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple
import logging
import re

from rasmai.bot.state.cache import CachedAnalysis, cache_put, forget_analysis
from rasmai.bot.state.snapshots import (
    analyzer_from_server, analyzer_from_snapshot, chart_key, persist_progress, play_rows, rate_from_best50, songs_from_bests, split_shared_titles,
)
from rasmai.scraping import private
from rasmai.scraping.kamaitachi import REGION, KamaitachiError, fetch_scores, score_rows
from rasmai.security import kamaitachi_limiter
from rasmai.storage.db import (
    COMBO_MARKS, LINKED, best_recorded_scores, choose_official, delete_connected_account, drop_kamaitachi_key, drop_removed, follow_kamaitachi, get_connected_account, home_server, import_rating_points,
    kamaitachi_key, load_judgements, load_play_counts, load_recorded_plays, name_imported_scores, record_chart_scores, remove_kamaitachi, score_servers, scores_wanted, save_play_counts,
    server_bests, server_flags, sort_servers, split_same_title, third_party_scores, unlink_server, update_account_snapshot,
)
from rasmai.storage.models import PlayerInfo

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
    if data.get("server"):
        raise ValueError("That file holds scores from a private server, so it can't be added to your official ones.")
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
        key = _stored_key(index, name, chart.get("chart_type"), tier, chart.get("level"), _int(chart.get("max_dx"), 10000))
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
            "level": _text(record.get("level"), 4), "dxScore": _int(record.get("dxScore"), 10000), "maxDxScore": _int(record.get("maxDxScore"), 10000),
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


def _stored_key(index: Any, name: str, chart_type: Any, tier: str, level: Any, max_dx: int) -> str:
    """The key a score is stored under: its title, or the song's own name when an earlier song took that title."""
    ref = index.get((name, str(chart_type).lower() or "std", str(tier).lower()), str(level or ""), max_dx=max_dx)
    return _chart_key((ref is not None and index.own_name(ref)) or name, chart_type, tier)


def _matches(entries: List[Dict[str, Any]], index: Any) -> Iterator[Tuple[Dict[str, Any], Any, float]]:
    """Each best that names a chart the database knows, with that chart and the score as a checked percent."""
    for entry in entries:
        ref = next((found for title in entry["titles"]
                    if (found := index.get((_text(title).casefold(), entry["type"], entry["tier"]), entry["level"] or None, entry["artist"]))), None)
        accuracy = _accuracy(entry["percent"])
        if ref is not None and accuracy:
            yield entry, ref, accuracy


def _dx_score(counts: Dict[str, int]) -> int:
    """A note is worth three points when critical, two when perfect and one when great."""
    return _int(3 * counts.get("pcrit", 0) + 2 * counts.get("perfect", 0) + counts.get("great", 0), 10000)


def _moment(millis: Any, now: datetime) -> Optional[str]:
    """A Kamaitachi time as the stored history writes one; None when there is none or it cannot be right."""
    try:
        return _when(datetime.fromtimestamp(millis / 1000).astimezone().isoformat(timespec="seconds"), now)
    except (TypeError, OverflowError, OSError, ValueError):
        return None


def record_pbs(user_id: str, entries: List[Dict[str, Any]], seen: int, analyzer: Any, index: Any, wider: Any = None) -> Dict[str, int]:
    """Merge the personal bests of a Kamaitachi profile into the stored history, one per chart and server; what is already there is left alone.

    Each score is matched to the chart database by the song's title or one of its other names. The best of each chart on
    each server is kept when it beats what is recorded on its side: the official scores together, and every private
    server for itself. A best with a time becomes a dated play and one without is dated when Kamaitachi got it, as a best;
    either way the song is stored under the name maimai DX NET would have given it, so it lands beside the scores already
    held rather than under a second spelling. Scores brought in before servers were told apart are given theirs first.

    :param user_id: The Discord user id.
    :type user_id: str
    :param entries: The scores, as :func:`rasmai.scraping.kamaitachi.score_rows` reads them.
    :type entries: List[Dict[str, Any]]
    :param seen: How many scores Kamaitachi sent, readable or not.
    :type seen: int
    :param analyzer: A scraper, for the title normalisation stored names use.
    :type analyzer: Any
    :param index: The chart database; a score on a chart it does not know is counted as unmatched.
    :type index: Any
    :param wider: The same with the songs the official game dropped, which only a private server score may be on.
    :type wider: Any
    :returns: How many bests and plays were new, how many scores found no chart, and how many were seen.
    :rtype: Dict[str, int]
    """
    now = datetime.now()
    every: Dict[str, List[Tuple[Optional[float], float, str]]] = {}
    bests: Dict[Tuple[str, str], Dict[str, Any]] = {}
    matched = 0
    lost: Dict[Tuple[str, str], int] = {}       # the scores on a dropped song, by chart and server
    moves = []
    for entry, ref, accuracy in _matches(entries, wider or index):
        matched += 1
        title, own = analyzer._normalize_official_song_name(ref.title), (wider or index).own_name(ref)
        key = _chart_key(own or title, entry["type"], entry["tier"])
        if wider is not None and index.get(ref.key) is None:
            lost[key, entry["server"]] = lost.get((key, entry["server"]), 0) + 1
        if own:
            moves.append((_chart_key(title, entry["type"], entry["tier"]), key, accuracy, entry["server"]))
        every.setdefault(key, []).append((entry["time"] / 1000 if entry["time"] is not None else None, accuracy, entry["server"]))
        fc = _text(entry["fc"], 8)
        best = bests.get((key, entry["server"]))
        if best is not None and COMBO_MARKS.index(best["fc"]) > COMBO_MARKS.index(fc):
            fc = best["fc"]         # the lamp stays from the run that earned it
        if best is None or (accuracy, entry["time"] is not None) > (best["accuracy"], best["entry"]["time"] is not None):
            best = bests[(key, entry["server"])] = {"accuracy": accuracy, "entry": entry}
        best["fc"] = fc
    if moves:
        firsts = {(key, accuracy) for key, scores in every.items() for _, accuracy, _ in scores}
        split_same_title(user_id, [move for move in moves if (move[0], move[2]) not in firsts])
    name_imported_scores(user_id, every)
    flags = server_flags(user_id, {server for _, server in bests})
    sort_servers(user_id, flags)
    known: Dict[str, Dict[str, float]] = {}
    rows: Dict[str, List[Tuple[Any, ...]]] = {}
    for (key, server), best in sorted(bests.items(), key=lambda item: -item[1]["accuracy"]):
        if (key, server) in lost and not flags[server]:
            matched -= lost[key, server]
            continue
        side = server if flags[server] else ""
        if side not in known:
            known[side] = {chart: held["achievement"] for chart, held in server_bests(user_id, side).items()}
        if best["accuracy"] <= known[side].get(key, 0.0) + 0.00005:
            continue
        known[side][key] = best["accuracy"]
        counts = best["entry"]["judgements"] or {}
        played = _moment(best["entry"]["time"], now)
        when = played or _moment(best["entry"]["added"], now) or now.astimezone().isoformat(timespec="seconds")
        rows.setdefault(server, []).append((key, when, best["accuracy"], _dx_score(counts), best["fc"], "", "play" if played else "best",
                                            _int(3 * sum(counts.values()), 10000), 0))
    # a profile followed by its public name may be anybody's, so its scores are marked as a file's are
    new = {kind: sum(record_chart_scores(user_id, [row for row in held if row[6] == kind], imported=True, server=server, third_party=flags[server],
                                         only_if=partial(scores_wanted, user_id=user_id, server=server) if server in LINKED else None)
                     for server, held in rows.items()) for kind in ("best", "play")}
    return {"bests": new["best"], "plays": new["play"], "unmatched": seen - matched, "seen": seen}


def settle(user_id: str, gone: Iterable[Tuple[str, float]] = ()) -> Optional[CachedAnalysis]:
    """Work out again what an account shows from its stored scores, after some of them were added, removed or changed sides.

    An account with a maimai sign-in, a lapsed one too, shows what maimai DX NET last said, so there its held analysis is only dropped. One with
    none shows its official scores, the stored copy of an earlier maimai read among them, less every score in that copy
    that is known only from a private server; and when it has no official score at all, its largest server.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param gone: Private server scores just deleted, by chart key and percent, which the stored copy may still hold.
    :type gone: Iterable[Tuple[str, float]]
    :returns: The analysis now in memory; None for an account with a sign-in or with no score left.
    :rtype: Optional[CachedAnalysis]
    """
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    forget_analysis(user_id)
    held = get_connected_account(user_id)
    if held is None or held.get("token"):
        return None
    home = home_server(user_id)
    if home:
        analyzer = analyzer_from_server(user_id, home)
    else:
        analyzer = (None if (held.get("latestSnapshot") or {}).get("server") else analyzer_from_snapshot(user_id, held)) or MaimaiRatingAnalyzer()
        analyzer.user_id = user_id
        index = analyzer.chart_index
        for song in analyzer.songs:
            song.stored = index.own_name(found) if (found := index.of(song)) else ""
        split_shared_titles(user_id, analyzer)
        official = server_bests(user_id)
        elsewhere = third_party_scores(user_id) | set(gone)
        songs = {}
        for song in analyzer.songs:
            # an older copy keeps a title and a level alone; where two songs share both, only the stored scores know whose this is
            if index.with_max(chart_key(song), song.max_dx) is None and any(_chart_key(index.own_name(ref) or song.name, song.chart_type, song.difficulty_type) in official
                   for ref in index.namesakes(chart_key(song), song.level)):
                continue
            key = "|".join(chart_key(song))
            if song.accuracy <= official.get(key, {}).get("achievement", 0.0) + 0.00005 or (key, round(song.accuracy, 4)) not in elsewhere:
                songs[key] = song
        for key, song in songs_from_bests(analyzer, official).items():
            if song.accuracy > (songs[key].accuracy if key in songs else 0.0) + 0.00005:
                songs[key] = song
        analyzer.songs = list(songs.values())
        if not analyzer.player.name:
            analyzer.player = PlayerInfo(name=str(held.get("kamaitachi") or ""))
        analyzer.play_counts = load_play_counts(user_id)
        analyzer.recorded_plays = load_recorded_plays(user_id)
        analyzer.judgements = load_judgements(user_id)
    if analyzer is None or not analyzer.songs:
        profile = held.get("officialProfile") or {}
        name = str(held.get("kamaitachi") or "") if profile.get("server") else profile.get("name")     # not the one with the server written after it
        update_account_snapshot(user_id, {**profile, "name": name, "rating": 0, "server": ""}, {})
        return None
    recommendations, value_charts = rate_from_best50(analyzer)
    persist_progress(user_id, analyzer, read=False)
    cached = CachedAnalysis(user_id=user_id, region=analyzer.region, analyzer=analyzer, recommendations=recommendations, value_charts=value_charts)
    cache_put(cached)
    return cached


def choose_sources(user_id: str, official: List[str]) -> None:
    """Take the player's word on which servers are official, and bring everything stored into line with it.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param official: The servers picked as official; every other one the player has counts as a private server.
    :type official: List[str]
    """
    choose_official(user_id, official)
    _read_again(user_id)


def _read_again(user_id: str) -> None:
    """Settle an account whose official side just changed: a score that side already beat was never stored, so a followed
    Kamaitachi profile is read again for the ones it now lacks. A profile that cannot be read leaves the stored scores to settle from."""
    read = None
    if (get_connected_account(user_id, False) or {}).get("kamaitachi") and kamaitachi_limiter.allow(user_id):
        try:
            read, _counts = kamaitachi_account(user_id)
        except KamaitachiError as error:
            logger.info("the Kamaitachi profile could not be read after its sources changed: %s", error.kind)
        except Exception:
            logger.exception("reading the Kamaitachi profile after its sources changed failed")
    if read is None:
        settle(user_id)


def accounts_joined(user_id: str) -> None:
    """Sort every server again once a site account has moved onto this one, since what each side knew decides it for both, and work the best 50 out again."""
    sort_servers(user_id, server_flags(user_id, [row["server"] for row in score_servers(user_id)]))
    settle(user_id, drop_removed(user_id))


def server_linked(user_id: str) -> None:
    """Bring the official scores up to date before a private server just linked is first read: its scores counted as official until now
    leave the best 50, and a followed Kamaitachi profile is read again. Its scores stored before servers were told apart look like
    a file's until then, and the first play from the server would take their place as what this player's commands show."""
    if (get_connected_account(user_id, False) or {}).get("kamaitachi"):
        merge_followed(user_id)
    settle(user_id)


def read_linked(user_id: str, server: str) -> None:
    """The first read of a private server linked from the site, where nobody is waiting for the count."""
    try:
        server_linked(user_id)
        private.READS[server].submit(private.refresh, user_id, server).result()
    except Exception:
        logger.exception("Could not read %s scores after linking", server)


def remove_server(user_id: str, server: str) -> None:
    """Unlink a private server and take its scores out of everything they had reached, the best 50 of a player who counted them official included."""
    sort_servers(user_id, {server: True})
    gone = third_party_scores(user_id)
    unlink_server(user_id, server)
    settle(user_id, gone)


SOURCES = ("maimai", "Kamaitachi", *LINKED)         # what an account's scores can come from, as the site and the cards name each


def remove_source(user_id: str, source: str) -> bool:
    """Remove one source of an account: its sign-in, key or profile, and the scores that came from it. Everything else stays.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param source: One of ``SOURCES``.
    :type source: str
    :returns: False for a name that is no source, which removes nothing.
    :rtype: bool
    """
    from rasmai.bot.state.forget import forget_user
    if source not in SOURCES:
        return False
    if source in LINKED:
        remove_server(user_id, source)
    elif source == "Kamaitachi":
        gone = remove_kamaitachi(user_id)
        forget_user(user_id)
        settle(user_id, gone)
    else:
        delete_connected_account(user_id, maimai_only=True)
        forget_user(user_id)
        # with the sign-in gone an unknown server is official again, as it is for an account that only ever followed a profile
        sort_servers(user_id, server_flags(user_id, [row["server"] for row in score_servers(user_id)]))
        _read_again(user_id)
    return True


def kamaitachi_account(user_id: str, username: str = "", key: str = "") -> Tuple[Any, Dict[str, int]]:
    """Follow a Kamaitachi profile, or read again the one already followed, whatever else the account has.

    An account with a working maimai sign-in goes on reading maimai DX NET: the profile's scores are merged into its history,
    and the profile is remembered so every refresh merges it again.

    An account with no sign-in, new or given up once it expired, takes its scores from the profile: each chart keeps the
    better of what is stored and the best official score the profile holds, so nothing read from maimai earlier is lost, and
    since no in-game rating can be read the rating is the best 50 of the result.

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
    :raises KamaitachiError: As :func:`rasmai.scraping.kamaitachi.fetch_scores` raises; ``kamaitachi`` when the profile has no
        scores, or none Rasmai knows a chart for and nothing is stored either.
    """
    from rasmai.bot.builders.charts import shared_index, third_party_index
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    held = get_connected_account(user_id)
    followed = not username         # no name given: the profile already followed is read again
    username = username or str((held or {}).get("kamaitachi") or "")
    key = key or kamaitachi_key(user_id)
    try:
        body = fetch_scores(username, key)
    except KamaitachiError as error:
        if error.kind == "relink":
            drop_kamaitachi_key(user_id)       # revoked on Kamaitachi: the account goes back to reading by name and is asked to connect again
        raise
    entries = score_rows(body)
    # following makes the account when there is none, so a read that began before its account was deleted would bring it back
    if followed and not get_connected_account(user_id, False):
        raise KamaitachiError("kamaitachi", "That account has been deleted.")
    if not entries:
        raise KamaitachiError("kamaitachi", "That Kamaitachi profile has no maimai DX scores.")
    index = shared_index()
    signed_in = bool(held and held.get("token") and not held.get("sessionExpired"))
    if not signed_in and not ((held or {}).get("latestSnapshot") or {}).get("charts") and next(_matches(entries, index), None) is None:
        raise KamaitachiError("kamaitachi", "That profile has no maimai DX scores Rasmai recognises.")
    # the row first: the plays, the rating point and the snapshot are all stored against it. Only a new link gives a lapsed
    # maimai sign-in up: reading a followed profile again must not, since a sign-in is marked lapsed on a passing fault too
    if not followed:
        follow_kamaitachi(user_id, username, REGION, key)
    counts = record_pbs(user_id, entries, len(body.get("scores") or []), MaimaiRatingAnalyzer(), index, third_party_index())
    gone = drop_removed(user_id)
    if signed_in:
        if counts["bests"] or counts["plays"]:
            forget_analysis(user_id)        # rebuilt on the next ask, with the new scores in its history
        return None, counts
    return settle(user_id, gone), counts


def merge_followed(user_id: str) -> None:
    """After a read of maimai DX NET, the followed Kamaitachi profile's bests merged in as well; a profile that cannot be read never reaches the read."""
    try:
        kamaitachi_account(user_id)
    except KamaitachiError as error:
        logger.info("the Kamaitachi profile %s follows could not be read: %s", user_id, error.kind)
    except Exception:
        logger.exception("merging a followed Kamaitachi profile failed")
