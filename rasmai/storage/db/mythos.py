from datetime import datetime
from typing import Any, Dict, Optional, Set, Tuple
import json

from rasmai.security import decrypt_token, encrypt_token
from rasmai.storage.db.connection import _dump_json_column, _load_json_column, get_database_connection
from rasmai.storage.db.servers import MYTHOS
from rasmai.util import _json_safe


def get_mythos_account(user_id: str) -> Optional[Dict[str, Any]]:
    """The Mythos profile linked to this account, or None.

    The session itself never comes back here: only whether there is one, so a caller can say the link is live
    without ever holding the credential.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :rtype: Optional[Dict[str, Any]]
    """
    connection = get_database_connection()
    try:
        row = connection.execute(
            "SELECT user_id, player, session != '' AS linked, profile, created_at, updated_at FROM mythos_accounts WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        return None
    return {"userId": row["user_id"], "player": row["player"] or "", "linked": bool(row["linked"]),
            "profile": _load_json_column(row["profile"]) or {}, "createdAt": row["created_at"], "updatedAt": row["updated_at"]}


def mythos_session(user_id: str) -> str:
    """The stored solips session for this account, opened; "" when the link has been dropped."""
    connection = get_database_connection()
    try:
        row = connection.execute("SELECT session FROM mythos_accounts WHERE user_id = ?", (user_id,)).fetchone()
    finally:
        connection.close()
    return decrypt_token(str(row["session"] or ""), user_id) if row else ""


def holds_session(connection: Any, user_id: str, session: str) -> bool:
    """Whether the account still has this very sign-in, asked inside the transaction that writes what it read: an account unlinked,
    deleted or linked again in the meantime takes nothing from the old one."""
    row = connection.execute("SELECT session FROM mythos_accounts WHERE user_id = ?", (user_id,)).fetchone()
    return row is not None and decrypt_token(str(row["session"] or ""), user_id) == session


def link_mythos(user_id: str, player: str, session: str) -> None:
    """Remember a Mythos profile and the session that reads it, sealed against this account.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param player: The in-game name Mythos reports.
    :type player: str
    :param session: The cookie header :func:`rasmai.scraping.mythos.link` returned. The access code behind it is never stored.
    :type session: str
    """
    now = datetime.now().isoformat()
    connection = get_database_connection()
    try:
        with connection:
            connection.execute(
                """
                INSERT INTO mythos_accounts (user_id, player, session, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    player     = excluded.player,
                    session    = excluded.session,
                    profile    = NULL,      -- it says how far the playlog was read, and this may be another card
                    updated_at = excluded.updated_at
                """,
                (user_id, player[:32], encrypt_token(session, user_id) if session else "", now, now),
            )
            connection.execute("UPDATE chart_scores SET third_party = 1 WHERE user_id = ? AND server = ?", (user_id, MYTHOS))
    finally:
        connection.close()


def save_mythos_profile(user_id: str, profile: Dict[str, Any], session: str) -> None:
    """Keep what the last read of the profile said, so a page can show it without going back to Mythos; ``session`` is the one it was read with."""
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if not holds_session(connection, user_id, session):
                return
            connection.execute("UPDATE mythos_accounts SET player = ?, profile = ?, updated_at = ? WHERE user_id = ?",
                               (str(profile.get("player") or "")[:32], _dump_json_column(_json_safe(profile)),
                                datetime.now().isoformat(), user_id))
    finally:
        connection.close()


def drop_mythos_session(user_id: str, session: str) -> None:
    """Forget the session but keep the profile and its scores, for a link Mythos has stopped accepting; one linked since is left alone."""
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if not holds_session(connection, user_id, session):
                return
            connection.execute("UPDATE mythos_accounts SET session = '', updated_at = ? WHERE user_id = ?",
                               (datetime.now().isoformat(), user_id))
    finally:
        connection.close()


def mythos_wanted(connection: Any, user_id: str) -> bool:
    """Whether Mythos scores Kamaitachi has may be kept: not once the player removed Mythos, until they link it again."""
    row = connection.execute("SELECT settings FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
    return not (row and (_load_json_column(row["settings"]) or {}).get("mythosRemoved")) or \
        connection.execute("SELECT 1 FROM mythos_accounts WHERE user_id = ?", (user_id,)).fetchone() is not None


def drop_removed_mythos(user_id: str) -> Set[Tuple[str, float]]:
    """Delete the Mythos scores of a player who removed Mythos, which an old import given its server late or a joined account can bring back;
    what was deleted, as (chart key, percent)."""
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if mythos_wanted(connection, user_id):
                return set()
            gone = {(str(row["chart_key"]), round(float(row["achievement"]), 4)) for row in
                    connection.execute("SELECT chart_key, achievement FROM chart_scores WHERE user_id = ? AND server = ?", (user_id, MYTHOS))}
            connection.execute("DELETE FROM chart_scores WHERE user_id = ? AND server = ?", (user_id, MYTHOS))
            return gone
    finally:
        connection.close()


def unlink_mythos(user_id: str) -> bool:
    """Remove the Mythos profile and every Mythos score, Kamaitachi's copies of them included, and remember to leave those out
    of later reads; False when there was no profile."""
    from rasmai.storage.db.accounts import _empty_log
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT settings FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            settings = (_load_json_column(row["settings"]) or {}) if row else {}
            (settings.get("sources") or {}).pop(MYTHOS, None)
            connection.execute("INSERT INTO user_settings (user_id, settings, updated_at) VALUES (?, ?, ?) "
                               "ON CONFLICT(user_id) DO UPDATE SET settings = excluded.settings, updated_at = excluded.updated_at",
                               (user_id, json.dumps({**settings, "mythosRemoved": True}, ensure_ascii=False), datetime.now().isoformat()))
            connection.execute("DELETE FROM chart_scores WHERE user_id = ? AND server = ?", (user_id, MYTHOS))
            had = connection.execute("DELETE FROM mythos_accounts WHERE user_id = ?", (user_id,)).rowcount > 0
        _empty_log(connection)          # the sealed sign-in waits there too, as when an account is deleted
        return had
    finally:
        connection.close()
