from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from rasmai.storage.db.connection import get_database_connection

# the date the favorites agreement's wording last changed; an agreement to older wording is asked for again
FAVORITES_TERMS = "2026-11-29"


def favorites_agreement(user_id: str) -> Optional[Dict[str, str]]:
    """The favorites agreement this person gave, whatever its wording, or None.

    :param user_id: The Discord user id.
    :type user_id: str
    :returns: ``{"termsVersion", "agreedAt"}``.
    :rtype: Optional[Dict[str, str]]
    """
    connection = get_database_connection()
    try:
        row = connection.execute("SELECT terms_version, agreed_at FROM favorites_agreements WHERE user_id = ?", (user_id,)).fetchone()
    finally:
        connection.close()
    return {"termsVersion": row["terms_version"], "agreedAt": row["agreed_at"]} if row else None


def favorites_agreed(user_id: str) -> bool:
    """Whether this person turned the favorites feature on under the wording in force now.

    :param user_id: The Discord user id.
    :type user_id: str
    :rtype: bool
    """
    agreement = favorites_agreement(user_id)
    return agreement is not None and agreement["termsVersion"] >= FAVORITES_TERMS


def favorites_agree(user_id: str) -> None:
    """Record that this person agreed to the favorites wording in force now.

    :param user_id: The Discord user id.
    :type user_id: str
    """
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("INSERT OR REPLACE INTO favorites_agreements (user_id, terms_version, agreed_at) VALUES (?, ?, ?)",
                               (user_id, FAVORITES_TERMS, datetime.now().astimezone().isoformat(timespec="seconds")))
    finally:
        connection.close()


def favorites_turn_off(user_id: str) -> None:
    """Forget the agreement and every song recorded as added. Nothing on DX NET is touched.

    :param user_id: The Discord user id.
    :type user_id: str
    """
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("DELETE FROM favorites_agreements WHERE user_id = ?", (user_id,))
            connection.execute("DELETE FROM favorites_added WHERE user_id = ?", (user_id,))
    finally:
        connection.close()


def favorites_added(user_id: str) -> List[Tuple[str, int]]:
    """The songs Rasmai ticked for this person, as (title, genre number), oldest first.

    :param user_id: The Discord user id.
    :type user_id: str
    :rtype: List[Tuple[str, int]]
    """
    connection = get_database_connection()
    try:
        rows = connection.execute("SELECT title, genre FROM favorites_added WHERE user_id = ? ORDER BY added_at, rowid", (user_id,)).fetchall()
    finally:
        connection.close()
    return [(str(row["title"]), int(row["genre"])) for row in rows]


def favorites_keep(user_id: str, still: Iterable[Tuple[str, int]], added: Iterable[Tuple[str, int]] = ()) -> None:
    """Bring the record in line with one read of the page: drop what is no longer ticked there, and note what a checked save added.

    :param user_id: The Discord user id.
    :type user_id: str
    :param still: Every (title, genre number) ticked on the page just read.
    :type still: Iterable[Tuple[str, int]]
    :param added: The songs a save just ticked, each seen ticked on the page afterwards.
    :type added: Iterable[Tuple[str, int]]
    """
    ticked = set(still)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    connection = get_database_connection()
    try:
        with connection:
            for title, genre in connection.execute("SELECT title, genre FROM favorites_added WHERE user_id = ?", (user_id,)).fetchall():
                if (title, genre) not in ticked:
                    connection.execute("DELETE FROM favorites_added WHERE user_id = ? AND title = ? AND genre = ?", (user_id, title, genre))
            # a save that finished after the player turned favorites off records nothing
            connection.executemany("INSERT OR IGNORE INTO favorites_added (user_id, title, genre, added_at) SELECT ?, ?, ?, ? "
                                   "WHERE EXISTS (SELECT 1 FROM favorites_agreements WHERE user_id = ?)",
                                   [(user_id, title, genre, now, user_id) for title, genre in added if (title, genre) in ticked])
    finally:
        connection.close()


def favorites_export(user_id: str) -> Optional[Dict[str, Any]]:
    """What is stored for the favorites feature, for the person's own export; None when they never turned it on.

    :param user_id: The Discord user id.
    :type user_id: str
    :rtype: Optional[Dict[str, Any]]
    """
    agreement = favorites_agreement(user_id)
    if agreement is None:
        return None
    connection = get_database_connection()
    try:
        rows = connection.execute("SELECT title, genre, added_at FROM favorites_added WHERE user_id = ? ORDER BY added_at, rowid", (user_id,)).fetchall()
    finally:
        connection.close()
    return {**agreement, "added": [{"title": row["title"], "genre": int(row["genre"]), "addedAt": row["added_at"]} for row in rows]}
