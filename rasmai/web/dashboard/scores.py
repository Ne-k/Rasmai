from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any

from rasmai.bot.state.cache import CachedAnalysis
from rasmai.engine.losses import note_losses
from rasmai.bot.state.snapshots import compact_snapshot, moved_by_recent
from rasmai.engine import analysis
from rasmai.engine.analysis import rank_for
from rasmai.storage.db import favorites_export, judged_marks, judgement_for, load_first_play_guesses, load_play_history, load_rating_history, scores_from
from rasmai.util import _json_safe
from rasmai.web.dashboard.analysis import _chart_key


def play_payload(cached: CachedAnalysis, idx: str) -> Optional[Dict[str, Any]]:
    """One play's judgement page with what each note type cost; None when nothing is stored and the site no longer lists it.

    A page read once is kept for good, so this answers from storage without touching maimai DX NET.

    :param cached: The player's analysis, held in memory.
    :type cached: CachedAnalysis
    :param idx: The site's own id for the play.
    :type idx: str
    :rtype: Optional[Dict[str, Any]]
    """
    from rasmai.bot.builders.history import play_detail
    detail = judgement_for(cached.user_id, idx)
    if detail is None:
        # never read before, so it has to come from the site, and only the fifty plays still listed there have a page
        if not any(str(record.get("idx", "")) == idx for record in cached.analyzer.recent_songs or []):
            return None
        detail = dict(play_detail(cached, idx))
    detail["lost"] = note_losses(detail.get("notes") or {}, float(detail.get("achievement") or 0))
    return _json_safe(detail)


def charts_payload(cached: CachedAnalysis) -> List[Dict[str, Any]]:
    a = cached.analyzer
    moved = {id(song) for song in moved_by_recent(a)}
    rows = []
    for song in a.songs:
        if (song.difficulty_type or "").lower() == "utage":
            continue
        key = _chart_key(song)
        ref = a.chart_index.of(song)
        rows.append({
            "title": ref.title if ref else song.name, "type": key[1], "difficulty": key[2], "level": song.level,
            "constant": round(float(song.difficulty or 0), 1), "accuracy": round(float(song.accuracy or 0), 4),
            "rank": rank_for(float(song.accuracy or 0)), "rating": int(song.rating or 0),
            "fc": song.fc_status or "", "fs": song.fs_status or "", "dx": int(song.dx_score or 0),
            "maxDx": (ref.notes * 3) if ref and ref.notes else 0, "new": bool(song.is_new),
            "plays": max(0, a.play_counts.get(key, 0)), "cover": ref.cover if ref else "",
            "genre": ref.genre if ref else "", "artist": ref.artist if ref else "",
            "inBest50": bool(a.best50 and a.best50.holds(song)),
            "estimated": bool(getattr(song, "constant_estimated", False)),
            "recent": id(song) in moved,      # its best is a score from the recent-plays list
        })
    return rows


SOURCE_CHARTS = 200


def source_payload(user_id: str, server: str) -> Dict[str, Any]:
    """What one Kamaitachi source holds, for its owner to work out where it is from: the latest charts, and how many there are.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param server: The source's name, as ``score_servers`` gives it.
    :type server: str
    :rtype: Dict[str, Any]
    """
    from rasmai.bot.builders.charts import third_party_index
    index = third_party_index()       # a song the official game dropped is the best clue there is
    held = scores_from(user_id, server)
    charts = []
    for score in held[:SOURCE_CHARTS]:
        title, kind, tier = (score["key"].rsplit("|", 2) + ["", ""])[:3]
        ref = index.get((title, kind, tier))
        charts.append({"title": ref.title if ref else title, "type": kind, "difficulty": tier, "level": ref.level if ref else "", "cover": ref.cover if ref else "",
                       "achievement": score["achievement"], "fc": score["fc"], "playedAt": score["played_at"], "official": score["official"]})
    return {"charts": charts, "total": len(held)}


def recent_payload(user_id: str, cached: Optional[CachedAnalysis], limit: int = 400, server: Optional[str] = None) -> List[Dict[str, Any]]:
    """The stored play history, newest first, with titles, constants and best-50 context filled in.

    The bot records every play it sees on the recent-plays page, so this is the long list:
    it keeps growing past the fifty plays maimai DX NET shows, for as long as the account is linked.

    :param user_id: The Discord user id.
    :type user_id: str
    :param cached: The player's analysis, held in memory.
    :type cached: Optional[CachedAnalysis]
    :param limit: Most entries to return.
    :type limit: int
    :param server: A private server, or None for the player's own list.
    :type server: Optional[str]
    :rtype: List[Dict[str, Any]]
    """
    plays = load_play_history(user_id, limit, server)
    if not plays:
        return []
    a = cached.analyzer if cached else None
    by_key: Dict[Tuple[str, str, str], Any] = {}
    # the site's id for a play: from the fifty it still lists, and from every page already kept, so a play
    # that scrolled off months ago still opens the judgements that were stored for it
    idx_of: Dict[Tuple[Tuple[str, str, str], str], str] = {}
    shown: Dict[Tuple[str, str, str], Tuple[str, str]] = {}      # title and level as played, for what the chart database lacks: Utage
    for (chart_key, when), idx in ({} if server else judged_marks(user_id)).items():       # judgement pages are maimai DX NET's
        parts = chart_key.split("|")
        if len(parts) == 3:
            idx_of[((parts[0], parts[1], parts[2]), when)] = idx
    if a is not None:
        for song in a.songs:
            by_key[_chart_key(song)] = song
        from rasmai.bot.builders.history import recent_key
        for record in a.recent_songs or []:
            when = record.get("playedAt", "")
            when = when.isoformat(timespec="seconds") if isinstance(when, datetime) else str(when)
            key = recent_key(a, record)
            shown[key] = (str(record.get("songName") or ""), str(record.get("level") or ""))
            if record.get("idx"):
                idx_of[(key, when)] = str(record["idx"])
    out: List[Dict[str, Any]] = []
    for position, play in enumerate(plays):
        parts = play["key"].split("|")
        key = (parts[0], parts[1] if len(parts) > 1 else "std", parts[2] if len(parts) > 2 else "")
        song = by_key.get(key)
        ref = a.chart_index.get(key) if a is not None else None
        achievement = float(play["achievement"])
        constant = float(song.difficulty or 0) if song else (ref.constant if ref else 0.0)
        in_b50 = bool(song and a.best50 and a.best50.holds(song))
        played_at = str(play["played_at"])
        out.append({
            "position": position + 1, "key": key, "idx": idx_of.get((key, played_at), ""),
            "title": song.shown if song else (ref.title if ref else shown.get(key, ("",))[0] or key[0]),
            "difficulty": key[2], "chart_type": key[1], "level": str(song.level if song else (ref.level if ref else shown.get(key, ("", ""))[1])),
            "constant": round(constant, 1),
            "achievement": achievement, "rank": rank_for(achievement),
            "dx": play["dx_score"], "max_dx": play["max_dx"], "track": play["track"],
            "fc": play["fc"], "fs": play["fs"],
            "time": played_at[11:16], "day": played_at[:10],
            # the chart's lamp stays once earned, so a later run without it is still worth the bonus
            "chart_rating": analysis.calculate_rating(constant, achievement, analysis.has_ap_bonus(
                song.fc_status if song else play["fc"])) if constant > 0 else 0,
            "pb": achievement > float(play["best_before"]) + 0.00005, "in_b50": in_b50,
            "cover": (song.cover_url if song else "") or (ref.cover if ref else ""),
        })
    return _json_safe(out)


def export_payload(cached: CachedAnalysis) -> Dict[str, Any]:
    a = cached.analyzer
    payload = compact_snapshot(a)
    payload["playCounts"] = {"|".join(k): v for k, v in a.play_counts.items() if v > 0}
    payload["recentPlays"] = list(a.recent_songs or [])
    payload["playHistory"] = load_play_history(cached.user_id)
    payload["ratingHistory"] = load_rating_history(cached.user_id)
    favorites = favorites_export(cached.user_id)
    if favorites:
        payload["favorites"] = favorites
    guesses = load_first_play_guesses(cached.user_id)
    if guesses:
        payload["firstPlayGuesses"] = guesses
    return _json_safe(payload)
