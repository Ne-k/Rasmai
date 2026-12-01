from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any
import logging
import traceback

from rasmai.storage.db import (
    best_recorded_scores, load_judgements, record_area_progress, record_chart_scores, record_rating_point,
    recorded_play_times, save_first_play_guesses, update_account_snapshot,
)
from rasmai.config import MAIMAI_BASE_URLS, SNAPSHOT_MAX_AGE
from rasmai.util import _json_safe

logger = logging.getLogger(__name__)


RECENT_LIST = 50      # maimai DX NET lists this many recent plays and no more


CHART_FIELDS = ("name", "chart_type", "difficulty_type", "accuracy", "rating", "level",
                "constant", "fc_status", "fs_status", "is_new", "dx_score")


def chart_key(song: Any) -> Tuple[str, str, str]:
    return (
        str(getattr(song, "name", "")).casefold(),
        (str(getattr(song, "chart_type", "")).lower() or "std"),
        str(getattr(song, "difficulty_type", "")).lower(),
    )


def compact_snapshot(analyzer: Any) -> Dict[str, Any]:
    """Everything /compare and /export need, small enough to keep per account.

    :param analyzer: The scraper and the analysis it holds.
    :type analyzer: Any
    :rtype: Dict[str, Any]
    """
    player = analyzer.player
    best50 = analyzer.best50
    charts: List[List[Any]] = []
    for song in analyzer.songs:
        if str(getattr(song, "difficulty_type", "")).lower() == "utage":
            continue
        charts.append([
            song.name, (song.chart_type or "std").lower(), (song.difficulty_type or "").lower(),
            round(float(song.accuracy or 0), 4), int(song.rating or 0), song.level,
            round(float(song.difficulty or 0), 1), song.fc_status or "", song.fs_status or "",
            bool(song.is_new), int(song.dx_score or 0),
        ])
    return {
        "name": player.name,
        "rating": int(player.rating or 0),
        "best50": best50.total if best50 else 0,
        "newTotal": best50.new_pool.total if best50 else 0,
        "oldTotal": best50.old_pool.total if best50 else 0,
        "totalPlayCount": int(player.total_play_count or 0),
        "recordedAt": datetime.now().isoformat(timespec="seconds"),
        "fields": list(CHART_FIELDS),
        "charts": charts,
        "areas": _json_safe(getattr(analyzer, "events_data", None) or {"areaEvents": [], "eventAreaEvents": []}),
        "areasReadAt": (analyzer.events_read_at.isoformat(timespec="seconds")
                        if isinstance(getattr(analyzer, "events_read_at", None), datetime) else None),
        # the recent-plays list as last read: the site's play ids on it are what a judgement page is fetched by,
        # so an analysis rebuilt from the stored copy after a restart can still open one
        "recentPlays": _json_safe(getattr(analyzer, "recent_songs", None) or []),
        # the charts the player's own song list left out, still locked for them, so a rebuilt analysis does not offer them either
        "unlisted": analyzer.chart_index.unlisted_keys(),
        "alsoHere": analyzer.chart_index.also_here_keys(),
    }


def snapshot_charts(snapshot: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rows of a stored snapshot as dicts.

    :param snapshot: The stored copy of the player's scores.
    :type snapshot: Optional[Dict[str, Any]]
    :rtype: List[Dict[str, Any]]
    """
    if not snapshot:
        return []
    fields = snapshot.get("fields") or list(CHART_FIELDS)
    return [dict(zip(fields, row)) for row in snapshot.get("charts") or []]


def play_rows(analyzer: Any, recent: List[Dict[str, Any]]) -> List[Tuple[Any, ...]]:
    """Recent plays as chart_scores rows.

    :param analyzer: The scraper and the analysis it holds.
    :type analyzer: Any
    :param recent: The recent-plays list from maimai DX NET.
    :type recent: List[Dict[str, Any]]
    :rtype: List[Tuple[Any, ...]]
    """
    rows: List[Tuple[Any, ...]] = []
    for record in recent or []:
        name = analyzer._normalize_official_song_name(str(record.get("songName", ""))).casefold()
        key = "|".join((name, str(record.get("musicType") or "std").lower(), str(record.get("difficulty") or "").lower()))
        achievement = float(record.get("achievement") or 0) / 10000.0
        if not (0 < achievement <= 101.0):
            continue
        played_at = record.get("playedAt", "")
        played_at = played_at.isoformat(timespec="seconds") if isinstance(played_at, datetime) else str(played_at)
        if not played_at:
            continue
        rows.append((key, played_at, round(achievement, 4), int(record.get("dxScore") or 0),
                     str(record.get("fc") or ""), str(record.get("fs") or ""), "play",
                     int(record.get("maxDxScore") or 0), int(record.get("track") or 0), record.get("judgement")))
    return rows


def first_play_guesses(user_id: str, rows: List[Tuple[Any, ...]]) -> List[Dict[str, Any]]:
    """What the model would have guessed, before these rows, for each chart they give the player a first score on.

    The guess comes from the scores stored before this read, so it is one the bot could really have made. An account with
    nothing stored yet has no such guess, and neither has a chart that already holds a score under any spelling of its title.

    :param user_id: The Discord user id.
    :type user_id: str
    :param rows: Score rows about to be stored, as ``record_chart_scores`` takes them.
    :type rows: List[Tuple[Any, ...]]
    :rtype: List[Dict[str, Any]]
    """
    from rasmai.engine.analysis.profile.model import SCORE_MODEL
    from rasmai.storage.db import get_connected_account
    from rasmai.util import instant
    known = best_recorded_scores(user_id)
    if not known:
        return []
    seen = [instant(row[1]) for row in rows if row[6] == "play"]
    stored = [instant(when) for when in recorded_play_times(user_id)]
    # shortcut: a full recent list that starts after the newest stored play may have dropped runs before it, so none of it
    # proves a first run; a list cut under 50 by unreadable rows is taken as complete
    gap = len(seen) >= RECENT_LIST and (not stored or min(seen) > max(stored))
    first: Dict[str, Tuple[Any, ...]] = {}
    for row in rows:
        if row[0] in known or not (0 < float(row[2]) <= 101.0):
            continue
        if gap and row[6] == "play":
            row = (*row[:6], "best", *row[7:])
        held = first.get(row[0])
        # the first run itself when it was seen, and otherwise the best, which is all a read after unseen runs can show
        if held is None or (row[6] == "play", -instant(row[1]) if row[6] == "play" else float(row[2])) > \
                (held[6] == "play", -instant(held[1]) if held[6] == "play" else float(held[2])):
            first[row[0]] = row
    if not first:
        return []
    account = get_connected_account(user_id)
    previous = analyzer_from_snapshot(user_id, account) if account else None
    if previous is None:
        return []
    profile = previous.build_profile()
    index = previous.chart_index
    scored = set()
    for stored in known:
        parts = stored.rsplit("|", 2)
        ref = index.get((parts[0], parts[1], parts[2])) if len(parts) == 3 else None
        if ref is not None:
            scored.add(ref.key)
    # the snapshot can hold a score the history lacks, after a store that failed, and a guess built on it would have seen it
    for song in previous.songs:
        ref = index.get(chart_key(song)) if float(getattr(song, "accuracy", 0) or 0) > 0 else None
        if ref is not None:
            scored.add(ref.key)
    out: List[Dict[str, Any]] = []
    for stored, row in first.items():
        parts = stored.rsplit("|", 2)
        ref = index.get((parts[0], parts[1], parts[2])) if len(parts) == 3 and parts[2] != "utage" else None
        if ref is None or ref.constant <= 0 or ref.key in scored:
            continue
        guess = profile.first_pass(ref.constant, ref.difficulty, ref.key)
        if guess is None:
            continue
        scored.add(ref.key)
        out.append({"chart_key": stored, "played_at": row[1], "achievement": float(row[2]), "source": row[6],
                    "expected": guess[0], "upper": guess[1].upper, "lower": guess[1].lower,
                    "community": profile.community.get(ref.key), "guessed_from": str((account.get("officialProfile") or {}).get("updatedAt") or ""),
                    "model": SCORE_MODEL})
    return out


def store_scores(user_id: str, rows: List[Tuple[Any, ...]]) -> int:
    """Store score rows a read of maimai DX NET revealed, keeping first what the model expected of any chart they are the first score on.

    :param user_id: The Discord user id.
    :type user_id: str
    :param rows: The score rows to store.
    :type rows: List[Tuple[Any, ...]]
    :returns: How many score rows were new.
    :rtype: int
    """
    try:
        save_first_play_guesses(user_id, first_play_guesses(user_id, rows))
    except Exception as error:
        # the scores matter more than the model's homework, and a traceback here could carry a chart's title
        where = traceback.extract_tb(error.__traceback__)[-1]
        logger.warning("first-play guesses were not recorded: %s at %s:%s", type(error).__name__, where.filename, where.lineno)
    return record_chart_scores(user_id, rows)


def moved_by_recent(analyzer: Any) -> List[Any]:
    """The scored charts whose best is a score from the recent-plays list: the dots those plays put where they are.

    :param analyzer: The scraper and the analysis it holds.
    :type analyzer: Any
    :rtype: List[Any]
    """
    reached: Dict[str, float] = {}
    for row in play_rows(analyzer, analyzer.recent_songs or []):
        reached[row[0]] = max(reached.get(row[0], 0.0), row[2])
    return [song for song in analyzer.songs
            if abs(reached.get("|".join(chart_key(song)), -1.0) - round(float(song.accuracy or 0), 4)) < 0.00005]


def record_plays(user_id: str, analyzer: Any, recent: List[Dict[str, Any]]) -> int:
    """Store the plays of one recent-plays read; repeats are ignored.

    :param user_id: The Discord user id.
    :type user_id: str
    :param analyzer: The scraper and the analysis it holds.
    :type analyzer: Any
    :param recent: The recent-plays list from maimai DX NET.
    :type recent: List[Dict[str, Any]]
    :rtype: int
    """
    added = store_scores(user_id, play_rows(analyzer, recent))
    store_recent(user_id, recent)
    return added


def judgement_key(analyzer: Any, record: Dict[str, Any]) -> Tuple[str, str]:
    """The chart key and time a recent-plays record is stored under, the way play_rows keys it.

    :param analyzer: The scraper and the analysis it holds.
    :type analyzer: Any
    :param record: One entry of the recent-plays list.
    :type record: Dict[str, Any]
    :rtype: Tuple[str, str]
    """
    name = analyzer._normalize_official_song_name(str(record.get("songName", ""))).casefold()
    key = "|".join((name, str(record.get("musicType") or "std").lower(), str(record.get("difficulty") or "").lower()))
    played_at = record.get("playedAt", "")
    return key, played_at.isoformat(timespec="seconds") if isinstance(played_at, datetime) else str(played_at)


def collect_judgements(user_id: str, analyzer: Any, recent: List[Dict[str, Any]], region: str = "intl", limit: int = 50) -> int:
    """Read and store the judgement page of every recent play not stored yet, newest first, up to `limit`; never raises.

    The recent list holds fifty plays, so the first read after linking fetches every page once and later reads only the new ones.

    :param user_id: The Discord user id.
    :type user_id: str
    :param analyzer: The scraper and the analysis it holds, signed in.
    :type analyzer: Any
    :param recent: The recent-plays list from maimai DX NET.
    :type recent: List[Dict[str, Any]]
    :param region: ``"intl"``, ``"jp"`` or ``"cn"``.
    :type region: str
    :param limit: Most pages to read this time.
    :type limit: int
    :returns: How many pages were stored.
    :rtype: int
    """
    from rasmai.storage.db import judged_ids, save_judgement
    try:
        done = judged_ids(user_id)
    except Exception:
        logger.exception("Could not read stored judgements")
        return 0
    stored = 0
    for record in recent or []:
        idx = str(record.get("idx") or "")
        if not idx or idx in done:
            continue
        if stored >= limit:
            break
        try:
            # the read that produced this list has usually fetched this page already
            detail = analyzer.stored_details.get(idx) or analyzer.fetch_playlog_detail(idx, region)
            key, played_at = judgement_key(analyzer, record)
            save_judgement(user_id, idx, key, played_at, detail)
            stored += 1
        except Exception as error:       # the site or the session gave out; what is stored so far stands
            logger.info("judgement pages stopped after %d: %s", stored, error)
            break
    return stored


def store_recent(user_id: str, recent: List[Dict[str, Any]]) -> None:
    """Keep the recent-plays list just read with the stored snapshot, so an analysis rebuilt after a restart still holds the play ids.

    :param user_id: The Discord user id.
    :type user_id: str
    :param recent: The recent-plays list from maimai DX NET.
    :type recent: List[Dict[str, Any]]
    """
    from rasmai.storage.db import get_connected_account, update_account_snapshot
    snapshot = (get_connected_account(user_id) or {}).get("latestSnapshot")
    if not snapshot or not recent:      # an empty read is a failed one, not a player with no plays
        return
    # One list, where a rebuild reads it. This used to go to a second key beside the one a rebuild
    # reads first, so the stored copy carried the list twice, 35 KB a player, and a restart came
    # back with the plays from the last full read rather than the last quiet one.
    snapshot["recentPlays"] = _json_safe(recent)
    snapshot.pop("recent", None)
    update_account_snapshot(user_id, None, snapshot)


def record_scores(user_id: str, analyzer: Any) -> int:
    """Remember every score this read revealed: each recent play, and each best that moved.

    The first read seeds a point per chart; later reads add only what changed, so the
    per-chart history stays small and every point is a real score the player made.

    :param user_id: The Discord user id.
    :type user_id: str
    :param analyzer: The scraper and the analysis it holds.
    :type analyzer: Any
    :rtype: int
    """
    rows = play_rows(analyzer, analyzer.recent_songs or [])
    known = best_recorded_scores(user_id)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    for song in analyzer.songs:
        if str(getattr(song, "difficulty_type", "")).lower() == "utage":
            continue
        accuracy = round(float(song.accuracy or 0), 4)
        if accuracy <= 0:
            continue
        key = "|".join(chart_key(song))
        if key not in known or accuracy > known[key] + 0.00005:
            rows.append((key, now, accuracy, int(song.dx_score or 0), song.fc_status or "", song.fs_status or "", "best"))
    return store_scores(user_id, rows)


def analyzer_from_snapshot(user_id: str, account: Dict[str, Any]) -> Optional[Any]:
    """An analyzer over the stored snapshot, for when maimai cannot be read right now.

    :param user_id: The Discord user id.
    :type user_id: str
    :param account: The linked account, as stored.
    :type account: Dict[str, Any]
    :rtype: Optional[Any]
    """
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    from rasmai.storage.db import load_play_counts, load_recorded_plays
    from rasmai.storage.models import PlayerInfo, SongInfo
    snapshot = account.get("latestSnapshot") or {}
    rows = snapshot_charts(snapshot)
    if not rows:
        return None
    profile = account.get("officialProfile") or {}
    analyzer = MaimaiRatingAnalyzer()
    # an account linked to a Kamaitachi profile has no game region of its own: it is analysed as the international game
    analyzer.region = account.get("region", "intl") if account.get("region") in MAIMAI_BASE_URLS else "intl"
    analyzer.player = PlayerInfo(
        name=str(profile.get("name") or snapshot.get("name") or ""), rating=int(profile.get("rating") or snapshot.get("rating") or 0),
        dan=str(profile.get("dan") or ""), title=str(profile.get("title") or ""),
        total_play_count=int(profile.get("totalPlayCount") or snapshot.get("totalPlayCount") or 0),
        # the avatar was read when the account was linked; without it every poster built from the stored copy has a blank corner
        avatar_base64=str(profile.get("avatar_base64") or ""), icon_url=str(profile.get("icon_url") or ""),
        nameplate_url=str(profile.get("nameplate_url") or ""),
    )
    analyzer.songs = [
        SongInfo(
            name=r["name"], chart_type=r["chart_type"], difficulty_type=r["difficulty_type"],
            accuracy=float(r["accuracy"] or 0), rating=int(r["rating"] or 0), level=str(r["level"]),
            difficulty=float(r["constant"] or 0), fc_status=r["fc_status"], fs_status=r["fs_status"],
            is_new=bool(r["is_new"]), dx_score=int(r["dx_score"] or 0),
        )
        for r in rows
    ]
    analyzer.user_id = user_id
    # a count only moves with a play, and a stored read is only used while nothing was played since it
    analyzer.play_counts = load_play_counts(user_id, ttl=SNAPSHOT_MAX_AGE)
    analyzer.recorded_plays = load_recorded_plays(user_id)
    analyzer.judgements = load_judgements(user_id)
    analyzer.recent_songs = list(snapshot.get("recentPlays") or snapshot.get("recent") or [])     # "recent": rows stored before the two were one
    analyzer.events_data = snapshot.get("areas") or {"areaEvents": [], "eventAreaEvents": []}
    analyzer.stored_unlisted = frozenset(tuple(key.split("|")) for key in snapshot.get("unlisted") or [] if key.count("|") == 2)
    analyzer.stored_also_here = frozenset(tuple(key.split("|")) for key in snapshot.get("alsoHere") or [] if key.count("|") == 2)
    try:
        analyzer.events_read_at = datetime.fromisoformat(str(snapshot.get("areasReadAt") or "")) if snapshot.get("areasReadAt") else None
    except ValueError:
        analyzer.events_read_at = None
    return analyzer


def persist_progress(user_id: str, analyzer: Any) -> None:
    """Store the rating point, the compact snapshot and the scores seen; never lets a storage error reach the command.

    :param user_id: The Discord user id.
    :type user_id: str
    :param analyzer: The scraper and the analysis it holds.
    :type analyzer: Any
    """
    try:
        record_scores(user_id, analyzer)
    except Exception:
        logger.exception("Could not record chart scores")
    try:
        record_area_progress(user_id, getattr(analyzer, "events_data", None), int(analyzer.player.total_play_count or 0))
    except Exception:
        logger.exception("Could not record area progress")
    try:
        player = analyzer.player
        best50 = analyzer.best50
        record_rating_point(
            user_id, int(player.rating or 0), best50.total if best50 else 0,
            best50.new_pool.total if best50 else 0, best50.old_pool.total if best50 else 0,
            len(analyzer.songs), int(player.total_play_count or 0),
        )
        profile = {
            "name": player.name, "rating": int(player.rating or 0), "dan": player.dan,
            "title": player.title, "totalPlayCount": int(player.total_play_count or 0),
            # a fresh read brings the avatar with it; an analysis built from the stored copy carries the stored one back
            "avatar_base64": player.avatar_base64 or "", "icon_url": player.icon_url or "",
            "nameplate_url": getattr(player, "nameplate_url", "") or "",
            "updatedAt": datetime.now().isoformat(timespec="seconds"),
        }
        snapshot = compact_snapshot(analyzer)
        update_account_snapshot(user_id, profile, snapshot)
        if getattr(analyzer, "listed_charts", None) is not None:
            # the whole song list has done its work: the two short differences answer `playable` the same from here on, as a
            # rebuilt analysis is answered, and weigh a few hundred keys against the list's several thousand for the cached hour
            analyzer.stored_unlisted = frozenset(tuple(key.split("|")) for key in snapshot["unlisted"])
            analyzer.stored_also_here = frozenset(tuple(key.split("|")) for key in snapshot["alsoHere"])
            analyzer.listed_charts = None
    except Exception:
        logger.exception("Could not persist progress")
