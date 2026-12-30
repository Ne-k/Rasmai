from typing import Any, Dict, Iterable, List, Optional, Tuple
import re

from rasmai.storage.db.connection import _load_json_column, get_database_connection
from rasmai.util import instant

# Where a score was made. A row with no server was read from maimai DX NET, or came in a file the player sent; every other
# row names the server Kamaitachi gave for it, or the linked one it was read from, and `third_party` says whether that server counts as official.
MYTHOS = "Mythos"
MISSLESS = "Missless"
LINKED = {MYTHOS: "mythos_accounts", MISSLESS: "missless_accounts"}       # the servers a player can link here, and the table of each
DX_NET = "DX NET importer"
UNKNOWN = "Unknown"         # Kamaitachi's own word for a score it held back until it knew the song, and gave out with no import to its name
UNNAMED = "Unnamed server"      # the same, for a score no maimai DX NET reader could have sent; an export keeps 15 characters of it
OFFICIAL = frozenset({DX_NET, "Rasmai"})          # what reads maimai DX NET and hands the scores to Kamaitachi: official whatever anyone picks
THIRD_PARTY = frozenset({MYTHOS, MISSLESS, "Rizu", "AquaDX", UNNAMED})
# the game version each was last seen on, as the chart database numbers it; a newer one is noticed once a player has scores from it
VERSIONS = {MYTHOS: 25, MISSLESS: 26}          # PRiSM PLUS, CiRCLE PLUS
NAME_CHARS = 40
# what a name somebody else wrote loses: control characters, and the brackets of a masked link, which escape_markdown lets past
UNSAFE = re.compile(r"[\[\]\x00-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2066-\u2069]")
_IMPORT_KIND = re.compile(r"\s*\((?:DIRECT|BATCH|FILE)-MANUAL\)$", re.I)


def server_name(service: Any, import_type: Any = "") -> str:
    """The server behind a Kamaitachi score, from the free text the importing tool wrote as its service.

    :param service: The score's ``service``. Anybody can write anything there, so it is cut short and stripped here.
    :type service: Any
    :param import_type: The score's ``importType``, which Kamaitachi sets itself.
    :type import_type: Any
    :rtype: str
    """
    text = _IMPORT_KIND.sub("", UNSAFE.sub("", service).strip())[:NAME_CHARS].strip() if isinstance(service, str) else ""
    if import_type == "api/myt-maimaidx" or text == "MYT":
        return MYTHOS
    for name in (MISSLESS, "AquaDX"):         # their exporters write more after the name
        if text.casefold().startswith(name.casefold()):
            return name
    return {"site-importer": DX_NET, "": UNKNOWN}.get(text, text)


def server_flags(user_id: str, servers: Iterable[str]) -> Dict[str, bool]:
    """Whether each server counts as a private server for this player: what they chose, else what the server is known to be. What reads maimai DX NET is always official.

    A server nobody knows counts as a private server for somebody with a maimai DX NET sign-in, now or before, since that already
    brings every official score; for a player with nothing but Kamaitachi it is official, or their scores would vanish.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param servers: The server names to sort.
    :type servers: Iterable[str]
    :rtype: Dict[str, bool]
    """
    connection = get_database_connection()
    try:
        return _flags(connection, user_id, servers)
    finally:
        connection.close()


def _choices(connection: Any, user_id: str) -> Dict[str, bool]:
    row = connection.execute("SELECT settings FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
    chosen = (_load_json_column(row["settings"]) or {}).get("sources") if row else None
    return {str(name): bool(official) for name, official in chosen.items()} if isinstance(chosen, dict) else {}


def _linked(connection: Any, user_id: str) -> List[str]:
    """The servers linked here, which count as private whatever was picked: nothing that shows official scores ever reads one."""
    return [server for server, table in LINKED.items() if connection.execute(f"SELECT 1 FROM {table} WHERE user_id = ?", (user_id,)).fetchone()]


def _flags(connection: Any, user_id: str, servers: Iterable[str]) -> Dict[str, bool]:
    chosen = _choices(connection, user_id)
    chosen.update(dict.fromkeys(_linked(connection, user_id), False))
    # an account made by a Kamaitachi link is kept under that name; one that ever signed in to maimai keeps its game region
    maimai = connection.execute("SELECT 1 FROM connected_accounts WHERE user_id = ? AND region != 'kamaitachi'", (user_id,)).fetchone() is not None
    return {name: False if name in OFFICIAL else not chosen[name] if name in chosen else True if name in THIRD_PARTY else maimai
            for name in servers}


def view(connection: Any, user_id: str, server: Optional[str]) -> Tuple[str, Tuple[str, ...]]:
    """The SQL that keeps ``chart_scores`` to one side, with its values: ``""`` official, a name for that server, None for the
    player's home, which is official unless they have no maimai sign-in and every score is from a private server."""
    if server is None:
        server = _home(connection, user_id)
    return ("third_party = 1 AND server = ?", (server,)) if server else ("third_party = 0", ())


def _home(connection: Any, user_id: str) -> str:
    # with a maimai sign-in the home is official from the start, before its first read has stored anything
    if connection.execute("SELECT 1 FROM connected_accounts WHERE user_id = ? AND token != ''", (user_id,)).fetchone():
        return ""
    # a score known only from a file never makes a best 50, so it does not make official the home either
    if connection.execute("SELECT 1 FROM chart_scores WHERE user_id = ? AND third_party = 0 AND (imported = 0 OR server != '') LIMIT 1",
                          (user_id,)).fetchone():
        return ""
    row = connection.execute("SELECT server FROM chart_scores WHERE user_id = ? AND third_party = 1 "
                             "GROUP BY server ORDER BY COUNT(DISTINCT chart_key) DESC, server LIMIT 1", (user_id,)).fetchone()
    return str(row["server"]) if row else ""


def home_server(user_id: str) -> str:
    """The server a reply shows when none is asked for: "" for official, or the largest one of a player with no official score."""
    connection = get_database_connection()
    try:
        return _home(connection, user_id)
    finally:
        connection.close()


def score_servers(user_id: str) -> List[Dict[str, Any]]:
    """Every server this player has a score from or has sorted by hand, most charts first.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :returns: ``server``, ``official``, ``charts`` and ``fixed``, true when it cannot be sorted by hand.
    :rtype: List[Dict[str, Any]]
    """
    connection = get_database_connection()
    try:
        rows = connection.execute(
            "SELECT server, MIN(third_party) AS third_party, COUNT(DISTINCT chart_key) AS charts "
            "FROM chart_scores WHERE user_id = ? AND server != '' GROUP BY server ORDER BY charts DESC, server", (user_id,)).fetchall()
        chosen = _choices(connection, user_id)
        fixed = OFFICIAL.union(_linked(connection, user_id))
    finally:
        connection.close()
    out = [{"server": str(row["server"]), "official": not row["third_party"], "charts": int(row["charts"]),
            "fixed": row["server"] in fixed} for row in rows]
    # a server whose every score is matched on maimai DX NET stores nothing, and still has to be there to be switched back
    held = {row["server"] for row in out}
    return out + [{"server": name, "official": official, "charts": 0, "fixed": False}
                  for name, official in chosen.items() if name not in held and name not in fixed]


def scores_from(user_id: str, server: str) -> List[Dict[str, Any]]:
    """The best score on each chart from one server, latest play first, so its owner can tell where the scores were made.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param server: The server's name.
    :type server: str
    :returns: ``key``, ``achievement``, ``fc``, ``played_at``, which is "" where only the day it was imported is known, and ``official``,
        the best official score on the same chart from anywhere else, or None.
    :rtype: List[Dict[str, Any]]
    """
    connection = get_database_connection()
    try:
        rows = connection.execute("SELECT chart_key, achievement, fc, played_at, source FROM chart_scores WHERE user_id = ? AND server = ? "
                                  "ORDER BY achievement, played_at", (user_id, server)).fetchall() if server else []
        official = dict(connection.execute("SELECT chart_key, MAX(achievement) FROM chart_scores WHERE user_id = ? AND server != ? AND third_party = 0 "
                                           "AND (imported = 0 OR server != '') GROUP BY chart_key", (user_id, server)).fetchall()) if rows else {}
    finally:
        connection.close()
    best = {str(row["chart_key"]): {"key": str(row["chart_key"]), "achievement": float(row["achievement"]), "fc": str(row["fc"] or ""),
                                    "played_at": str(row["played_at"]) if row["source"] == "play" else "", "official": official.get(row["chart_key"])}
            for row in rows}
    return sorted(best.values(), key=lambda row: instant(row["played_at"]) if row["played_at"] else 0.0, reverse=True)


def third_party_servers(user_id: str) -> List[str]:
    """The servers a command can be pointed at: each private one with a score, and a linked one with none yet.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :rtype: List[str]
    """
    names = [row["server"] for row in score_servers(user_id) if row["charts"] and not row["official"]]
    connection = get_database_connection()
    try:
        return names + [server for server in _linked(connection, user_id) if server not in names]
    finally:
        connection.close()


def has_server(user_id: str, server: str) -> bool:
    """Whether ``third_party_servers`` names this one, without counting every score: a page asks on each request."""
    connection = get_database_connection()
    try:
        return server in _linked(connection, user_id) or connection.execute(
            "SELECT 1 FROM chart_scores WHERE user_id = ? AND server = ? AND server != '' AND third_party = 1 LIMIT 1", (user_id, server)).fetchone() is not None
    finally:
        connection.close()


def home_view(user_id: str) -> Optional[str]:
    """What a command shows this person when it names no server: "" for official, a server, or None with nothing linked.

    Somebody signed in to maimai always gets official, whose first scores may still be on their way.
    """
    from rasmai.storage.db.accounts import get_connected_account
    account = get_connected_account(user_id, False)
    if account and account.get("token"):
        return ""
    return home_server(user_id) or ("" if account else next(iter(third_party_servers(user_id)), None))


def sort_servers(user_id: str, flags: Dict[str, bool]) -> int:
    """Bring the stored rows of each server to what it counts as now; how many rows changed sides."""
    connection = get_database_connection()
    try:
        with connection:
            return sum(connection.execute("UPDATE chart_scores SET third_party = ? WHERE user_id = ? AND server = ? AND third_party != ?",
                                          (int(third), user_id, name, int(third))).rowcount for name, third in flags.items())
    finally:
        connection.close()


def choose_official(user_id: str, official: Iterable[str]) -> int:
    """Save which of the player's servers they count as official, and move the stored scores to match.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param official: The servers picked; every other server the player has counts as a private server. Names they do not have are ignored.
    :type official: Iterable[str]
    :returns: How many stored scores changed sides.
    :rtype: int
    """
    from rasmai.storage.db.settings import change_user_settings
    picked = set(official)
    # only what they changed: a server left as Rasmai sorted it is sorted again when a maimai sign-in says more
    chosen = {row["server"]: row["server"] in picked for row in score_servers(user_id) if not row["fixed"] and (row["server"] in picked) != row["official"]}
    change_user_settings(user_id, lambda settings: settings.update(sources={**(settings.get("sources") or {}), **chosen}))
    return sort_servers(user_id, {name: not is_official for name, is_official in chosen.items()})


def split_same_title(user_id: str, moves: Iterable[Tuple[str, str, float, str]]) -> None:
    """Move imported scores of a song stored under another song's title to its own, from before the two were told apart.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param moves: The chart key it was stored under, the one it has now, the percent, and the server it was made on.
    :type moves: Iterable[Tuple[str, str, float, str]]
    """
    connection = get_database_connection()
    try:
        with connection:
            connection.executemany("UPDATE OR REPLACE chart_scores SET chart_key = ? WHERE user_id = ? AND chart_key = ? AND imported = 1 "
                                   "AND ABS(achievement - ?) < 0.00005 AND server IN ('', ?, ?, ?)",
                                   [(new, user_id, old, percent, UNKNOWN, UNNAMED, server) for old, new, percent, server in moves])
    finally:
        connection.close()


def scores_under(user_id: str, chart_keys: List[str]) -> List[Dict[str, Any]]:
    """Every score stored under these keys, whatever server it is from."""
    connection = get_database_connection()
    try:
        return [dict(row) for row in connection.execute("SELECT chart_key, played_at, achievement, max_dx, imported FROM chart_scores WHERE user_id = ? "
                                                        f"AND chart_key IN ({','.join('?' for _ in chart_keys)})", (user_id, *chart_keys))]
    finally:
        connection.close()


def move_scores(user_id: str, moves: List[Tuple[str, str, str]]) -> None:
    """File scores, and their judgement pages, under another key.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param moves: The key each has now to be under, the one it was stored under, and when it was played.
    :type moves: List[Tuple[str, str, str]]
    """
    if not moves:
        return
    connection = get_database_connection()
    try:
        with connection:
            for table in ("chart_scores", "play_judgements"):
                connection.executemany(f"UPDATE OR REPLACE {table} SET chart_key = ? WHERE user_id = ? AND chart_key = ? AND played_at = ?",
                                       [(new, user_id, old, when) for new, old, when in moves])
    finally:
        connection.close()


def name_imported_scores(user_id: str, scores: Dict[str, List[Tuple[Optional[float], float, str]]]) -> int:
    """Give a server to scores Kamaitachi brought in before Rasmai kept one, or before the scores around them told where they were made; how many were named.

    Only rows that came from an import and carry no known server are looked at, so a score read from maimai DX NET is never touched.
    A play has to match in its moment as well as its score, and a score both sides hold is taken as the official one.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param scores: Per chart key, every score the profile holds: when (a timestamp, or None), the percent and the server.
    :type scores: Dict[str, List[Tuple[Optional[float], float, str]]]
    :rtype: int
    """
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute("SELECT chart_key, played_at, achievement, source, server FROM chart_scores "
                                      "WHERE user_id = ? AND imported = 1 AND server IN ('', ?, ?)", (user_id, UNKNOWN, UNNAMED)).fetchall()
            if not rows:
                return 0
            flags = _flags(connection, user_id, {server for held in scores.values() for _, _, server in held})
            named = []
            for row in rows:
                moment = instant(row["played_at"])
                same = [server for when, percent, server in scores.get(str(row["chart_key"]), ())
                        if abs(percent - float(row["achievement"])) < 0.00005
                        and (row["source"] != "play" or (when is not None and abs(when - moment) < 1))]
                if same:
                    server = min(same, key=lambda name: (flags[name], name))
                    if server != row["server"]:
                        named.append((server, int(flags[server]), user_id, row["chart_key"], row["played_at"]))
            connection.executemany("UPDATE chart_scores SET server = ?, third_party = ? WHERE user_id = ? AND chart_key = ? AND played_at = ?", named)
            return len(named)
    finally:
        connection.close()
