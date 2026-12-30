from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
import json

from rasmai.config import PLAY_COUNT_TTL
from rasmai.storage.db.connection import get_database_connection
from rasmai.storage.db.servers import view
from rasmai.util import _json_safe, instant


# worst to best, as maimai DX NET and Rasmai write them; a mark that is on neither ladder ranks under both
COMBO_MARKS = ("", "FC", "FC+", "AP", "AP+")
SYNC_MARKS = ("", "SYNC", "FS", "FS+", "FDX", "FDX+")


def load_play_counts(
    user_id: str, latest_plays: Optional[Dict[Tuple[str, str, str], datetime]] = None, ttl: timedelta = PLAY_COUNT_TTL
) -> Dict[Tuple[str, str, str], int]:
    """Per-chart play counts scraped earlier for this user, if still fresh.

    A count is stale once the chart has been played again (`latest_plays` maps
    chart key -> time of the newest play), and a chart whose count could not be
    read is retried after an hour rather than waiting out the full TTL.

    :param user_id: The Discord user id.
    :type user_id: str
    :param ttl: How long a count stays fresh.
    :type ttl: timedelta
    :rtype: Dict[Tuple[str, str, str], int]
    """
    connection = get_database_connection()
    try:
        rows = connection.execute(
            "SELECT chart_key, plays, fetched_at FROM chart_play_counts WHERE user_id = ?", (user_id,)
        ).fetchall()
    finally:
        connection.close()
    now = datetime.now()
    cutoff = now - ttl
    unknown_cutoff = now - timedelta(hours=1)
    counts: Dict[Tuple[str, str, str], int] = {}
    for row in rows:
        try:
            fetched_at = datetime.fromisoformat(row["fetched_at"])
        except ValueError:
            continue
        plays = int(row["plays"])
        if fetched_at < (unknown_cutoff if plays < 0 else cutoff):
            continue
        parts = str(row["chart_key"]).split("|")
        if len(parts) != 3:
            continue
        key = (parts[0], parts[1], parts[2])
        played = latest_plays.get(key) if latest_plays else None
        if played is not None and played > fetched_at.astimezone():
            continue
        counts[key] = plays
    return counts


def save_play_counts(user_id: str, counts: Dict[Tuple[str, str, str], int]) -> None:
    if not counts:
        return
    now = datetime.now().isoformat()
    connection = get_database_connection()
    try:
        with connection:
            connection.executemany(
                """
                INSERT INTO chart_play_counts (user_id, chart_key, plays, fetched_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, chart_key) DO UPDATE SET
                    plays = excluded.plays, fetched_at = excluded.fetched_at
                """,
                [(user_id, "|".join(key), int(plays), now) for key, plays in counts.items()],
            )
    finally:
        connection.close()


def record_chart_scores(user_id: str, rows: List[Tuple[Any, ...]], imported: bool = False, server: str = "", third_party: bool = False,
                        only_if: Optional[Callable[[Any], bool]] = None) -> int:
    """Append score rows, retaining imported judgement data when available.

    Rows are kept for as long as the account is linked: they are the player's own score
    history, and everything that draws a graph or checks the model reads from here.

    :param user_id: The Discord user id.
    :type user_id: str
    :param rows: The score rows to store.
    :type rows: List[Tuple[Any, ...]]
    :param imported: Whether the rows come from a file the player sent, which says whatever its owner wrote: they
        are the player's own history all the same, but are never counted among other players' (see ``cohort_accounts``).
    :type imported: bool
    :param server: Where the scores were made, for rows Kamaitachi or a private server gave; "" for maimai DX NET and a file.
    :type server: str
    :param third_party: Whether that server is not an official one, which keeps its rows out of the player's bests.
    :type third_party: bool
    :param only_if: Asked inside the transaction with its connection; nothing is stored when it says no.
    :type only_if: Optional[Callable[[Any], bool]]
    :returns: How many rows were new; a row already held only gets its judgement filled in.
    :rtype: int
    """
    if not rows:
        return 0
    connection = get_database_connection()
    try:
        with connection:
            # rowcount counts the upsert of a play already held as a change, which made every check see new plays
            connection.execute("BEGIN IMMEDIATE")
            if only_if is not None and not only_if(connection):
                return 0
            held = connection.execute("SELECT COUNT(*) FROM chart_scores WHERE user_id = ?", (user_id,)).fetchone()[0]
            better = ("ABS(excluded.achievement - chart_scores.achievement) < 0.00005 AND (excluded.imported < chart_scores.imported "
                      "OR (excluded.imported = chart_scores.imported AND excluded.server NOT IN ('', 'Unknown', 'Unnamed server')))")
            connection.executemany(
                                "INSERT INTO chart_scores (user_id, chart_key, played_at, achievement, dx_score, fc, fs, source, max_dx, track, judgement, imported, server, third_party) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                                "ON CONFLICT(user_id, chart_key, played_at) DO UPDATE SET judgement = "
                                "CASE WHEN excluded.judgement <> '' THEN excluded.judgement ELSE chart_scores.judgement END, "
                                # a row a file brought in and maimai DX NET then showed as well is no longer only the file's word
                                # and the better word on where it was made is the same one's: maimai DX NET's, then whoever names a server;
                                # another score that only shares the moment says nothing about where this one was made
                                f"server = CASE WHEN {better} THEN excluded.server ELSE chart_scores.server END, "
                                f"third_party = CASE WHEN {better} THEN excluded.third_party ELSE chart_scores.third_party END, "
                                "imported = MIN(chart_scores.imported, excluded.imported)",
                [(user_id, row[0], row[1], float(row[2]), int(row[3]), row[4] or "", row[5] or "", row[6],
                                    int(row[7]) if len(row) > 7 else 0, int(row[8]) if len(row) > 8 else 0,
                                    json.dumps(_json_safe(row[9]), ensure_ascii=False) if len(row) > 9 and row[9] else "", int(imported), server, int(third_party))
                 for row in rows],
            )
            return connection.execute("SELECT COUNT(*) FROM chart_scores WHERE user_id = ?", (user_id,)).fetchone()[0] - held
    finally:
        connection.close()


def save_first_play_guesses(user_id: str, rows: List[Dict[str, Any]]) -> int:
    """Keep what the model expected of charts the player has just scored for the first time; a chart already held is left as it is.

    :param user_id: The Discord user id.
    :type user_id: str
    :param rows: One dict per chart: ``chart_key``, ``played_at``, ``achievement``, ``source``, ``expected``, ``upper``,
        ``lower``, ``community``, ``guessed_from`` and ``model``.
    :type rows: List[Dict[str, Any]]
    :returns: How many rows were new.
    :rtype: int
    """
    if not rows:
        return 0
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    connection = get_database_connection()
    try:
        with connection:
            before = connection.total_changes
            connection.executemany(
                "INSERT OR IGNORE INTO first_play_guesses (user_id, chart_key, played_at, achievement, source, expected, upper, lower, "
                "community, guessed_from, recorded_at, model) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(user_id, row["chart_key"], row["played_at"], float(row["achievement"]), row["source"], float(row["expected"]),
                  float(row["upper"]), float(row["lower"]), row.get("community"), row["guessed_from"], now, row["model"]) for row in rows],
            )
            return connection.total_changes - before
    finally:
        connection.close()


def load_first_play_guesses(user_id: str) -> List[Dict[str, Any]]:
    """Every first-play guess stored for this user, oldest first: theirs alone, for their own export and for grading the model.

    :param user_id: The Discord user id.
    :type user_id: str
    :rtype: List[Dict[str, Any]]
    """
    connection = get_database_connection()
    try:
        rows = connection.execute(
            "SELECT chart_key, played_at, achievement, source, expected, upper, lower, community, guessed_from, recorded_at, model "
            "FROM first_play_guesses WHERE user_id = ? ORDER BY recorded_at, chart_key", (user_id,)).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def best_recorded_scores(user_id: str) -> Dict[str, float]:
    """The highest official achievement stored for each of this user's charts.

    :param user_id: The Discord user id.
    :type user_id: str
    :rtype: Dict[str, float]
    """
    connection = get_database_connection()
    try:
        rows = connection.execute(
            "SELECT chart_key, MAX(achievement) AS best FROM chart_scores WHERE user_id = ? AND third_party = 0 GROUP BY chart_key", (user_id,)
        ).fetchall()
    finally:
        connection.close()
    return {str(row["chart_key"]): float(row["best"]) for row in rows}


def server_bests(user_id: str, server: str = "") -> Dict[str, Dict[str, Any]]:
    """What the game would show for each chart on one side: the best score, and the best lamps and DX score of any run.

    For official this leaves out scores known only from a file the player sent, which says whatever its owner wrote and
    so never makes a best 50.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param server: A private server, or "" for official.
    :type server: str
    :returns: Per chart key: ``achievement``, ``dx_score``, ``fc`` and ``fs``.
    :rtype: Dict[str, Dict[str, Any]]
    """
    connection = get_database_connection()
    try:
        side, values = view(connection, user_id, server)
        rows = connection.execute(f"SELECT chart_key, achievement, dx_score, fc, fs FROM chart_scores WHERE user_id = ? AND {side} "
                                  "AND (imported = 0 OR server != '')", (user_id, *values)).fetchall()
    finally:
        connection.close()
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        best = out.setdefault(str(row["chart_key"]), {"achievement": 0.0, "dx_score": 0, "fc": "", "fs": ""})
        best["achievement"] = max(best["achievement"], float(row["achievement"]))
        best["dx_score"] = max(best["dx_score"], int(row["dx_score"] or 0))
        for mark, ladder in (("fc", COMBO_MARKS), ("fs", SYNC_MARKS)):
            best[mark] = max(best[mark], str(row[mark] or "").upper(), key=lambda held: ladder.index(held) if held in ladder else -1)
    return out


def scores_elsewhere(user_id: str, server: str = "", chart_keys: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """The player's best on each chart on every server but the one being looked at.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param server: The side being looked at: a private server, or "" for official.
    :type server: str
    :param chart_keys: Only these charts; every chart when left out.
    :type chart_keys: Optional[List[str]]
    :returns: ``chart_key``, ``server`` ("" for official) and ``best``, best first.
    :rtype: List[Dict[str, Any]]
    """
    connection = get_database_connection()
    try:
        side, values = view(connection, user_id, server)
        marks = f" AND chart_key IN ({','.join('?' for _ in chart_keys)})" if chart_keys is not None else ""
        rows = connection.execute(
            "SELECT chart_key, CASE WHEN third_party = 1 THEN server ELSE '' END AS made_on, MAX(achievement) AS best FROM chart_scores "
            f"WHERE user_id = ? AND NOT ({side}){marks} GROUP BY chart_key, made_on ORDER BY best DESC",
            (user_id, *values, *(chart_keys or ()))).fetchall()
    finally:
        connection.close()
    return [{"chart_key": str(row["chart_key"]), "server": str(row["made_on"]), "best": float(row["best"])} for row in rows]


def third_party_scores(user_id: str) -> Set[Tuple[str, float]]:
    """Every score held from a private server, the ones a better run has since passed too, as (chart key, percent)."""
    connection = get_database_connection()
    try:
        return {(str(row["chart_key"]), round(float(row["achievement"]), 4)) for row in
                connection.execute("SELECT chart_key, achievement FROM chart_scores WHERE user_id = ? AND third_party = 1", (user_id,))}
    finally:
        connection.close()


def recorded_play_times(user_id: str) -> List[str]:
    """When each stored official play happened, as stored: the offsets differ, so compare them with ``instant``.

    :param user_id: The Discord user id.
    :type user_id: str
    :rtype: List[str]
    """
    connection = get_database_connection()
    try:
        rows = connection.execute("SELECT played_at FROM chart_scores WHERE user_id = ? AND source = 'play' AND third_party = 0", (user_id,)).fetchall()
    finally:
        connection.close()
    return [str(row["played_at"]) for row in rows]


def load_chart_scores(user_id: str, chart_keys: List[str], server: Optional[str] = None) -> List[Dict[str, Any]]:
    """Every stored score for these chart keys on one side, oldest first.

    :param user_id: The Discord user id.
    :type user_id: str
    :param server: A private server, "" for official, or None for the player's home (see ``servers.view``).
    :type server: Optional[str]
    :rtype: List[Dict[str, Any]]
    """
    if not chart_keys:
        return []
    connection = get_database_connection()
    try:
        marks = ",".join("?" for _ in chart_keys)
        side, values = view(connection, user_id, server)
        rows = connection.execute(
            f"SELECT played_at, achievement, dx_score, fc, fs, source, judgement FROM chart_scores "
            f"WHERE user_id = ? AND {side} AND chart_key IN ({marks}) ORDER BY played_at",
            (user_id, *values, *chart_keys),
        ).fetchall()
    finally:
        connection.close()
    # in the order things happened, not the order their clock faces read; a play a bit before a read that
    # already holds its score stays first. Plays go ahead of a best stamped at the same moment.
    rows = sorted(rows, key=lambda row: (instant(row["played_at"]), row["source"] != "play"))
    out = []
    for row in rows:
        item = dict(row)
        try:
            item["judgement"] = json.loads(item["judgement"]) if item.get("judgement") else None
        except (TypeError, ValueError):
            item["judgement"] = None
        out.append(item)
    return out


def load_recorded_plays(user_id: str, official: bool = False) -> List[Dict[str, Any]]:
    """Every stored play with the best the player held on that chart before it, for the model's self-check.

    Private server scores are in it: how somebody plays a chart is the same wherever the cabinet stands.

    :param user_id: The Discord user id.
    :type user_id: str
    :param official: Leave the private server scores out, for what other people are shown.
    :type official: bool
    :rtype: List[Dict[str, Any]]
    """
    connection = get_database_connection()
    try:
        rows = connection.execute(
            "SELECT chart_key, played_at, achievement, source, track FROM chart_scores WHERE user_id = ? AND third_party <= ? ORDER BY chart_key, played_at",
            (user_id, 0 if official else 1),
        ).fetchall()
    finally:
        connection.close()
    rows = sorted(rows, key=lambda row: (str(row["chart_key"]), instant(row["played_at"]), row["source"] != "play"))
    out: List[Dict[str, Any]] = []
    best_so_far: Dict[str, float] = {}
    for row in rows:
        key = str(row["chart_key"])
        achievement = float(row["achievement"])
        if row["source"] == "play":
            out.append({"key": key, "played_at": row["played_at"], "achievement": achievement, "track": int(row["track"] or 0),
                        "best_before": best_so_far.get(key, 0.0)})
        best_so_far[key] = max(best_so_far.get(key, 0.0), achievement)
    return out
