from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
import base64
import json
import re
import secrets
import sqlite3

from rasmai.config import EXPIRED_ACCOUNT_DAYS, EXPIRED_ACCOUNT_WARN_DAYS
from rasmai.security import LOGIN_CODE_TTL, _hash_code, decrypt_token, encrypt_token
from rasmai.storage.db.connection import _dump_json_column, _load_json_column, get_database_connection
from rasmai.storage.db.servers import LINKED, score_servers, server_flags, sort_servers
from rasmai.util import _json_safe


def tally(connection: Any, what: str, n: int = 1) -> None:
    """Add to today's count of ``lapsed``, ``returned``, ``expired`` (deleted for inactivity) or ``left`` (deleted by the owner), for the developer page."""
    connection.execute("INSERT INTO account_events (day, what, n) VALUES (?, ?, ?) ON CONFLICT(day, what) DO UPDATE SET n = n + excluded.n",
                       (datetime.now().strftime("%Y-%m-%d"), what, n))


def source_linked(connection: Any, user_id: str) -> None:
    """Take an account off the idle count as a source is linked, before that is written; if this source lapses too, the count starts over."""
    if _clock(connection, user_id):
        tally(connection, "returned")
    connection.execute("DELETE FROM idle_accounts WHERE user_id = ?", (user_id,))


def source_stopped(connection: Any, user_id: str) -> None:
    """Start the count towards deletion now, if the source that just stopped was the last that worked and maimai DX NET had refused the
    sign-in long before; without such a sign-in the sweep starts it."""
    if _clock(connection, user_id):
        connection.execute("UPDATE connected_accounts SET session_expired = ?, deletion_warned = '' WHERE user_id = ? AND session_expired <> ''",
                           (datetime.now().isoformat(timespec="seconds"), user_id))
        tally(connection, "lapsed")


def issue_login_code(user_id: str, region: str, name: str = "") -> str:
    """Random, single-use, short-lived code bound to one Discord user.

    :param user_id: The Discord user id.
    :type user_id: str
    :param region: intl, jp or cn.
    :type region: str
    :param name: Whose account it is, in words, such as "nek on Discord": what someone asked to approve a link is shown.
    :type name: str
    :rtype: str
    """
    code = secrets.token_urlsafe(24)
    now = datetime.now()
    connection = get_database_connection()
    try:
        with connection:
            connection.execute(
                "DELETE FROM login_codes WHERE created_at < ?", ((now - timedelta(days=1)).isoformat(),)
            )
            connection.execute(
                "INSERT INTO login_codes (code_hash, user_id, region, created_at, name) VALUES (?, ?, ?, ?, ?)",
                (_hash_code(code), user_id, region, now.isoformat(), " ".join(name.split())[:48]),
            )
    finally:
        connection.close()
    return code


def login_code_name(code: str) -> str:
    """Whose account a login code is for, as it was named when the code was made; "" when it was not, or the code is unknown."""
    connection = get_database_connection()
    try:
        row = connection.execute("SELECT name FROM login_codes WHERE code_hash = ?", (_hash_code(code),)).fetchone()
        return row["name"] if row else ""
    finally:
        connection.close()


def _lookup_login_code(code: str, consume: bool) -> Optional[Tuple[str, str]]:
    if not code or not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", code):
        return None
    connection = get_database_connection()
    try:
        row = connection.execute(
            "SELECT user_id, region, created_at, used_at FROM login_codes WHERE code_hash = ?", (_hash_code(code),)
        ).fetchone()
        if row is None or row["used_at"]:
            return None
        try:
            if datetime.now() - datetime.fromisoformat(row["created_at"]) > LOGIN_CODE_TTL:
                return None
        except ValueError:
            return None
        if consume:
            with connection:
                updated = connection.execute(
                    "UPDATE login_codes SET used_at = ? WHERE code_hash = ? AND used_at IS NULL",
                    (datetime.now().isoformat(), _hash_code(code)),
                ).rowcount
            if not updated:
                return None
        return str(row["user_id"]), str(row["region"]), str(row["created_at"])
    finally:
        connection.close()


def login_code_used(code: str, user_id: str) -> bool:
    """Whether this person's login code has been spent, which only a sign-in that worked does.

    :param code: The login code.
    :type code: str
    :param user_id: Whose code it must be.
    :type user_id: str
    :rtype: bool
    """
    if not code or not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", code):
        return False
    connection = get_database_connection()
    try:
        row = connection.execute("SELECT used_at FROM login_codes WHERE code_hash = ? AND user_id = ?", (_hash_code(code), user_id)).fetchone()
    finally:
        connection.close()
    return bool(row and row["used_at"])


def peek_login_code(code: str) -> Optional[Tuple[str, str, str]]:
    return _lookup_login_code(code, consume=False)


def consume_login_code(code: str) -> Optional[Tuple[str, str, str]]:
    return _lookup_login_code(code, consume=True)


def login_code_expiry(created: Optional[datetime] = None) -> datetime:
    return (created or datetime.now()) + LOGIN_CODE_TTL


# the minute each account was last noted as active, so a run of commands writes once
_SEEN: Dict[str, str] = {}


def _split_avatar(profile: Any) -> Tuple[Any, Optional[bytes]]:
    """Take the avatar out of a profile, as the PNG's own bytes, for the ``avatar`` column.

    As base64 inside the profile's JSON it was about 8 KB an account, a third more than the
    picture itself. The profile stays plain JSON text, because the dashboard reads its name and
    rating with SQL. An avatar that would not come back as the same text is left where it is.

    :param profile: The profile as the caller passed it, or ``None``.
    :type profile: Any
    :returns: The profile without the avatar, and the avatar, or ``None`` when it had none.
    :rtype: Tuple[Any, Optional[bytes]]
    """
    if profile is None:
        return None, None
    profile = _json_safe(profile)     # a copy, so the caller's own dict keeps its avatar
    if not isinstance(profile, dict):
        return profile, None
    encoded = profile.pop("avatar_base64", None)
    if encoded:
        try:
            avatar = base64.b64decode(encoded, validate=True)
            if base64.b64encode(avatar).decode("ascii") == encoded:
                return profile, avatar
        except (TypeError, ValueError):
            pass
        profile["avatar_base64"] = encoded
    return profile, None


def upsert_connected_account(user_id: str, region: str, token: str, official_profile: Optional[Dict[str, Any]] = None, snapshot: Optional[Dict[str, Any]] = None) -> None:
    now = datetime.now().isoformat()
    official_profile, avatar = _split_avatar(official_profile)
    connection = get_database_connection()
    try:
        with connection:
            source_linked(connection, user_id)
            connection.execute(
                """
                INSERT INTO connected_accounts
                    (user_id, region, token, official_profile, avatar, latest_snapshot, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    region           = excluded.region,
                    token            = excluded.token,
                    official_profile = COALESCE(excluded.official_profile, connected_accounts.official_profile),
                    avatar           = COALESCE(excluded.avatar, connected_accounts.avatar),
                    -- a stored copy made of a private server's scores, or of nothing but Kamaitachi's, would pass for this sign-in's own
                    latest_snapshot  = COALESCE(excluded.latest_snapshot, CASE WHEN connected_accounts.region != 'kamaitachi'
                                                                                AND COALESCE(json_extract(connected_accounts.official_profile, '$.server'), '') = ''
                                                                               THEN connected_accounts.latest_snapshot END),
                    updated_at       = excluded.updated_at,
                    session_expired  = '',
                    deletion_warned  = ''
                """,
                (
                    user_id,
                    region,
                    encrypt_token(token, user_id),
                    _dump_json_column(official_profile),
                    avatar,
                    _dump_json_column(snapshot, packed=True),
                    now,
                    now,
                ),
            )
    finally:
        connection.close()
    # a source nobody knows is official only for an account with nothing but Kamaitachi, which this may have been until now: sorted
    # before the first read, or that read would find its lower scores already beaten
    sort_servers(user_id, server_flags(user_id, [row["server"] for row in score_servers(user_id)]))


def get_connected_account(user_id: str, with_snapshot: bool = True) -> Optional[Dict[str, Any]]:
    """The linked account, with its profile and, unless asked not to, its stored scores.

    :param user_id: The Discord user id.
    :type user_id: str
    :param with_snapshot: False skips reading the stored scores, which are most of an account's
        size and take unpacking; the result then has no ``latestSnapshot`` key at all, so
        ``account.get("latestSnapshot")`` is ``None``. Only for callers that never look at it.
    :type with_snapshot: bool
    :rtype: Optional[Dict[str, Any]]
    """
    columns = ("user_id, region, token, official_profile, avatar, created_at, updated_at, session_expired, "
               "share_slug, seen_at, kamaitachi, kamaitachi_key != '' AS kamaitachi_keyed" + (", latest_snapshot" if with_snapshot else ""))
    connection = get_database_connection()
    try:
        row = connection.execute(
            f"SELECT {columns} FROM connected_accounts WHERE user_id = ?", (user_id,)
        ).fetchone()
    finally:
        connection.close()

    if row is None:
        return None
    profile = _load_json_column(row["official_profile"])
    # a profile stored before the avatar had its own column still carries it, and so does one whose
    # avatar would not have read back the same; either is at least as new as the column
    if profile is not None and row["avatar"] and not profile.get("avatar_base64"):
        profile["avatar_base64"] = base64.b64encode(row["avatar"]).decode("ascii")
    account = {
        "userId": row["user_id"],
        "region": row["region"],
        "token": decrypt_token(str(row["token"] or ""), str(row["user_id"])),
        "officialProfile": profile,
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "sessionExpired": row["session_expired"] or "",
        "shareSlug": row["share_slug"] or "",
        "seenAt": row["seen_at"] or "",
        "kamaitachi": row["kamaitachi"] or "",
        # whether the profile was linked through Kamaitachi's own sign-in; the key itself never leaves the row
        "kamaitachiKeyed": bool(row["kamaitachi_keyed"]),
    }
    if with_snapshot:
        account["latestSnapshot"] = _load_json_column(row["latest_snapshot"])
    return account


def follow_kamaitachi(user_id: str, username: str, region: str, key: str = "") -> None:
    """Attach a Kamaitachi profile to an account, making the account under ``region`` when there is none.

    An account with a working maimai sign-in keeps it and gains the profile. One whose sign-in has expired gives the dead
    sign-in up, and the count towards deletion with it, since the profile is where its scores come from now; its region and
    everything stored stay. A new account has no sign-in at all. No sign-in is an empty token written as it is, not sealed,
    so a query can tell such an account apart.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param username: The Kamaitachi username.
    :type username: str
    :param region: The region a new account is kept under.
    :type region: str
    :param key: The API key Kamaitachi gave for the profile; empty for one followed by name alone.
    :type key: str
    """
    now = datetime.now().isoformat()
    connection = get_database_connection()
    try:
        with connection:
            source_linked(connection, user_id)
            connection.execute(
                """
                INSERT INTO connected_accounts (user_id, region, token, official_profile, created_at, updated_at, kamaitachi, kamaitachi_key)
                VALUES (?, ?, '', ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    kamaitachi      = excluded.kamaitachi,
                    kamaitachi_key  = excluded.kamaitachi_key,
                    token           = CASE WHEN connected_accounts.session_expired != '' THEN '' ELSE connected_accounts.token END,
                    session_expired = '',
                    deletion_warned = ''
                """,
                (user_id, region, _dump_json_column({"name": username}), now, now, username, encrypt_token(key, user_id) if key else ""),
            )
    finally:
        connection.close()


def kamaitachi_key(user_id: str) -> str:
    """The API key Kamaitachi gave for the profile this account follows; "" for a profile followed by its name alone.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :rtype: str
    """
    connection = get_database_connection()
    try:
        row = connection.execute("SELECT kamaitachi_key FROM connected_accounts WHERE user_id = ?", (user_id,)).fetchone()
    finally:
        connection.close()
    return decrypt_token(str(row["kamaitachi_key"] or ""), user_id) if row else ""


def drop_kamaitachi_key(user_id: str) -> None:
    """Forget the key Kamaitachi stopped accepting; the profile stays followed, by name.

    :param user_id: The Discord or site user id.
    :type user_id: str
    """
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("UPDATE connected_accounts SET kamaitachi_key = '' WHERE user_id = ?", (user_id,))
    finally:
        connection.close()


def issue_kamaitachi_state(user_id: str) -> str:
    """A single-use state for one Kamaitachi link; Kamaitachi hands it back with the code, and it names the account the link is for.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :rtype: str
    """
    state = secrets.token_urlsafe(24)
    now = datetime.now()
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("DELETE FROM kamaitachi_states WHERE created_at < ?", ((now - LOGIN_CODE_TTL).isoformat(),))
            connection.execute("INSERT INTO kamaitachi_states (state_hash, user_id, created_at) VALUES (?, ?, ?)",
                               (_hash_code(state), user_id, now.isoformat()))
    finally:
        connection.close()
    return state


def consume_kamaitachi_state(state: str, signed_in: Optional[str] = None) -> Optional[str]:
    """Whose link this is, spending the state; None when it is unknown, already used, or older than a login code's lifetime.

    It is also None in any browser but one signed in on the site as the person who started it, wherever they started
    it: a link sent to someone else would otherwise attach their Kamaitachi profile to the sender's account. That
    refusal leaves the state unspent, so the owner can sign in and open the same link again while it lasts.

    :param state: What Kamaitachi handed back as ``context``.
    :type state: str
    :param signed_in: The user id signed in on the site where the link came back, when anyone is.
    :type signed_in: Optional[str]
    :rtype: Optional[str]
    """
    if not isinstance(state, str) or not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", state):
        return None
    connection = get_database_connection()
    try:
        with connection:
            row = connection.execute("SELECT user_id, created_at FROM kamaitachi_states WHERE state_hash = ?", (_hash_code(state),)).fetchone()
            if row is None or str(row["user_id"]) != signed_in:
                return None
            if not connection.execute("DELETE FROM kamaitachi_states WHERE state_hash = ?", (_hash_code(state),)).rowcount:
                return None
    finally:
        connection.close()
    try:
        fresh = datetime.now() - datetime.fromisoformat(row["created_at"]) <= LOGIN_CODE_TTL
    except ValueError:
        fresh = False
    return str(row["user_id"]) if fresh else None


def unfollow_kamaitachi(user_id: str) -> bool:
    """Stop following the account's Kamaitachi profile; False for an account with no maimai sign-in, which would be left with nothing to read."""
    connection = get_database_connection()
    try:
        with connection:
            worked = _works(connection, user_id)
            unfollowed = connection.execute("UPDATE connected_accounts SET kamaitachi = '', kamaitachi_key = '' WHERE user_id = ? AND token != ''", (user_id,)).rowcount > 0
            if worked:
                source_stopped(connection, user_id)
            return unfollowed
    finally:
        connection.close()


def touch_account(user_id: str) -> None:
    """Note that the person used the bot or the site just now, to the minute.

    Written at most once a minute per account so a burst of commands is one write, not dozens.

    :param user_id: The Discord user id.
    :type user_id: str
    """
    stamp = datetime.now().replace(second=0, microsecond=0).isoformat()
    if _SEEN.get(user_id) == stamp:
        return
    _SEEN[user_id] = stamp
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("UPDATE connected_accounts SET seen_at = ? WHERE user_id = ?", (stamp, user_id))
    finally:
        connection.close()


def set_share_slug(user_id: str, slug: Optional[str]) -> Optional[str]:
    """Give the account a public profile address, or take it away with ``None``.

    A new slug replaces the old one, so a link that has been passed around stops working the
    moment the person asks for a fresh one.

    :param user_id: The Discord user id.
    :type user_id: str
    :param slug: The new slug, or ``None`` to remove the public profile.
    :type slug: Optional[str]
    :returns: The slug now in force, or ``None``.
    :rtype: Optional[str]
    """
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("UPDATE connected_accounts SET share_slug = ? WHERE user_id = ?", (slug, user_id))
    finally:
        connection.close()
    return slug


def account_by_share_slug(slug: str) -> Optional[Dict[str, Any]]:
    """The account a public profile link points at, or ``None`` when nothing matches.

    :param slug: The slug from the address.
    :type slug: str
    :rtype: Optional[Dict[str, Any]]
    """
    if not slug or not re.fullmatch(r"[A-Za-z0-9_-]{10,64}", slug):
        return None
    connection = get_database_connection()
    try:
        row = connection.execute("SELECT user_id FROM connected_accounts WHERE share_slug = ?", (slug,)).fetchone()
    finally:
        connection.close()
    return get_connected_account(str(row["user_id"])) if row else None


def mark_session_expired(user_id: str, when: str = "", token: str = "") -> None:
    """Record that maimai DX NET refused the saved sign-in, so the site can say so before the next read.

    The next successful ``/login`` clears it, because the upsert writes the column back to empty.

    :param user_id: The Discord user id.
    :type user_id: str
    :param when: When it was refused, ISO 8601; now by default.
    :type when: str
    :param token: The sign-in that was refused; a newer one stored since is left alone. "" marks whichever is stored.
    :type token: str
    """
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if token:
                row = connection.execute("SELECT token FROM connected_accounts WHERE user_id = ?", (user_id,)).fetchone()
                if row is None or decrypt_token(str(row["token"] or ""), user_id) != token:
                    return
            lapsed = connection.execute(
                # a warning noted just after the account was linked again is not about this count
                "UPDATE connected_accounts SET session_expired = ?, deletion_warned = '' WHERE user_id = ? AND session_expired = ''",
                (when or datetime.now().isoformat(timespec="seconds"), user_id),
            ).rowcount
            if lapsed and _clock(connection, user_id):
                tally(connection, "lapsed")
    finally:
        connection.close()


def mark_session_working(user_id: str) -> None:
    """Clear a refusal once maimai DX NET accepts the saved sign-in again, which also stops the deletion clock.

    maimai serves the refusal page for passing faults too, so any read that signs in proves the session works.

    :param user_id: The Discord user id.
    :type user_id: str
    """
    connection = get_database_connection()
    try:
        with connection:
            source_linked(connection, user_id)
            connection.execute("UPDATE connected_accounts SET session_expired = '', deletion_warned = '' "
                               "WHERE user_id = ? AND session_expired <> ''", (user_id,))
    finally:
        connection.close()


def _account_tables(connection: Any) -> List[str]:
    """Every table with a ``user_id`` column: all of it is one person's, and all of it goes with them.

    Read from the schema rather than listed by hand, so a table added later is never left behind.
    """
    tables = [row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    return [name for name in tables
            if any(column[1] == "user_id" for column in connection.execute(f'PRAGMA table_info("{name}")'))]


def _delete_account_rows(connection: Any, user_id: str, keep: Tuple[str, ...] = ()) -> bool:
    """Delete the account and every row stored against it, inside the caller's transaction; `keep` names tables left alone.

    With ``connected_accounts`` kept, the row stays for the Kamaitachi profile it follows and loses its maimai side: it is left
    as following alone would have made it."""
    tables = _account_tables(connection)
    followed = "connected_accounts" in keep
    # an account with nothing but a private server has no row here, and is deleted all the same
    deleted = connection.execute(
        "UPDATE connected_accounts SET token = '', session_expired = '', deletion_warned = '', region = 'kamaitachi', "
        "official_profile = json_object('name', kamaitachi), avatar = NULL, latest_snapshot = NULL WHERE user_id = ?"
        if followed else "DELETE FROM connected_accounts WHERE user_id = ?", (user_id,)).rowcount > 0
    for table in tables:
        if table != "connected_accounts" and table not in keep:
            # of the scores, a kept profile keeps every server's, and a kept server its own
            theirs = (" AND server = ''" if followed else "".join(f" AND server != '{server}'" for server, link in LINKED.items() if link in keep)) if table == "chart_scores" else ""
            deleted |= connection.execute(f'DELETE FROM "{table}" WHERE user_id = ?{theirs}', (user_id,)).rowcount > 0
    return deleted


def _erase(connection: Any, user_id: str, count: str, keep_if: Optional[Any] = None, keep: Any = ()) -> bool:
    """Delete one account so its data cannot be read back out of the file.

    SQLite marks deleted rows free and leaves their bytes on disk until something else happens to
    overwrite them, and a copy of each changed page waits in the write-ahead log beside the file.
    ``secure_delete`` zeroes the freed space as the rows go, and the checkpoint afterwards writes the
    log back and empties it. A reader holding the log open past the connection's wait can stop that
    emptying; ``_empty_log`` notes it, and the hourly sweep tries again until the log is empty.

    `keep_if` is asked inside the delete's own transaction, so a check it makes cannot go stale first; so is `keep`, when it is
    a function rather than the tables themselves. `count` is what to call it on the developer page, when no source is left after it.
    """
    connection.execute("PRAGMA secure_delete = ON")
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        if keep_if is not None and keep_if(connection):
            return False
        deleted = _delete_account_rows(connection, user_id, keep(connection) if callable(keep) else keep)
        if deleted and not _held(connection, user_id):
            tally(connection, count)
    _empty_log(connection)
    _erase_from_backup(user_id)
    _erase_debug_exports(user_id)
    return deleted


# whether a reader stopped the last checkpoint from emptying the log, which leaves a deleted account's pages in it
_log_owed = False


def _empty_log(connection: Any) -> None:
    """Write the write-ahead log back into the database and empty it. Never raises; a log left full is tried again by the sweep."""
    global _log_owed
    try:
        # the first column is 1 when a reader was still on the log after the connection's own wait
        _log_owed = bool(connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0])
    except Exception:
        _log_owed = True


def _erase_debug_exports(user_id: str) -> None:
    """Debug exports that name this account, when the operator has them switched on: they hold its whole read."""
    from rasmai.config import DEBUG_EXPORT_DIR
    try:
        exports = list(Path(DEBUG_EXPORT_DIR).glob("maimai-export-*.json"))
    except OSError:
        return
    mark = f'"userId": "{user_id}"'
    for path in exports:
        try:
            if mark in path.read_text(encoding="utf-8", errors="replace"):
                path.unlink(missing_ok=True)
        except OSError:
            pass


def _erase_from_backup(user_id: str) -> None:
    """The same delete in the copy the one-off pack keeps beside the database, when there is one."""
    from rasmai.storage.db import connection as store     # the path is read at call time, as the checks swap it
    backup = Path(str(store.DATABASE_PATH) + ".before-pack")
    if not backup.exists():
        return
    copy = sqlite3.connect(str(backup))
    try:
        copy.execute("PRAGMA secure_delete = ON")
        with copy:
            _delete_account_rows(copy, user_id)
        copy.execute("VACUUM")      # a file nothing else writes to: rebuilt without the freed pages at all
    except sqlite3.Error:
        pass
    finally:
        copy.close()


def _not_maimai(connection: Any, user_id: str, swept: bool = False) -> Tuple[str, ...]:
    """What removing the maimai DX NET sign-in leaves: the site sign-in, a developer's applications, which are other people's
    way in, every private server's profile with its scores, and a followed Kamaitachi profile with the scores it brought, on
    the account's own row. The settings stay beside a server or a profile, since they say which servers count as official and
    which were removed.

    `swept` is the hourly sweep, which comes only once no source can be read: it leaves a developer their applications and the
    site sign-in that owns them, and anybody else nothing."""
    if swept:
        owns = connection.execute("SELECT 1 FROM oauth_apps WHERE user_id = ? LIMIT 1", (user_id,)).fetchone()
        return ("oauth_apps", "identities", "people") if owns else ()
    linked = [table for table in LINKED.values() if connection.execute(f"SELECT 1 FROM {table} WHERE user_id = ?", (user_id,)).fetchone()]
    followed = connection.execute("SELECT 1 FROM connected_accounts WHERE user_id = ? AND kamaitachi != ''", (user_id,)).fetchone()
    return ("oauth_apps", "identities", "people", *linked, *(("connected_accounts",) if followed else ()),
            *(("user_settings",) if linked or followed else ()))


def delete_connected_account(user_id: str, maimai_only: bool = False) -> bool:
    """Delete one account and everything stored against it; with ``maimai_only``, only its maimai side (see ``_not_maimai``)."""
    connection = get_database_connection()
    try:
        return _erase(connection, user_id, "left", keep=(lambda inside: _not_maimai(inside, user_id)) if maimai_only else ())
    finally:
        connection.close()


def remove_kamaitachi(user_id: str) -> Set[Tuple[str, float]]:
    """Stop following the account's Kamaitachi profile and delete its key and the scores it brought: those of every server not linked here.

    An account left with no maimai sign-in and no score read from maimai DX NET has nothing to show any more, so its row goes
    as well, with what removing the sign-in would take.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :returns: The scores deleted, as (chart key, percent), which the stored copy may still hold.
    :rtype: Set[Tuple[str, float]]
    """
    connection = get_database_connection()
    try:
        connection.execute("PRAGMA secure_delete = ON")
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            worked = _works(connection, user_id)
            linked = [server for server, table in LINKED.items() if connection.execute(f"SELECT 1 FROM {table} WHERE user_id = ?", (user_id,)).fetchone()]
            theirs = f"user_id = ? AND server NOT IN ('', {', '.join('?' for _ in linked)})" if linked else "user_id = ? AND server != ''"
            gone = {(str(row["chart_key"]), round(float(row["achievement"]), 4)) for row in
                    connection.execute(f"SELECT chart_key, achievement FROM chart_scores WHERE {theirs}", (user_id, *linked))}
            connection.execute(f"DELETE FROM chart_scores WHERE {theirs}", (user_id, *linked))
            connection.execute("UPDATE connected_accounts SET kamaitachi = '', kamaitachi_key = '' WHERE user_id = ?", (user_id,))
            # which of its servers counted as official: there is none of them left to sort
            row = connection.execute("SELECT settings FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            settings = (_load_json_column(row["settings"]) or {}) if row else {}
            if settings.pop("sources", None) is not None:
                connection.execute("UPDATE user_settings SET settings = ?, updated_at = ? WHERE user_id = ?",
                                   (json.dumps(settings, ensure_ascii=False), datetime.now().isoformat(), user_id))
            if connection.execute("SELECT 1 FROM connected_accounts WHERE user_id = ? AND token = ''", (user_id,)).fetchone() and not connection.execute(
                    "SELECT 1 FROM chart_scores WHERE user_id = ? AND server = '' LIMIT 1", (user_id,)).fetchone():
                _delete_account_rows(connection, user_id, _not_maimai(connection, user_id))
            if worked:
                source_stopped(connection, user_id)
        _empty_log(connection)          # the sealed key waits there too, as when an account is deleted
        return gone
    finally:
        connection.close()


def _expired_moment(text: Any) -> Optional[datetime]:
    """The moment written in ``session_expired``, as local time; ``None`` when it is empty or unreadable."""
    try:
        when = datetime.fromisoformat(str(text or "").strip())
    except ValueError:
        return None
    if when.tzinfo is not None:
        when = when.astimezone().replace(tzinfo=None)      # the column is written in the server's local time
    return when


def session_deletes_at(expired_since: str) -> str:
    """When an account whose count towards deletion began at `expired_since` is deleted unless it is linked again.

    :param expired_since: The account's ``sessionExpired``, or when it was first seen with no source left.
    :type expired_since: str
    :returns: ISO 8601, or empty when it is not expired or expired accounts are kept.
    :rtype: str
    """
    when = _expired_moment(expired_since)
    if when is None or EXPIRED_ACCOUNT_DAYS <= 0:
        return ""
    return (when + timedelta(days=EXPIRED_ACCOUNT_DAYS)).isoformat(timespec="seconds")


def _held(connection: Any, user_id: str) -> bool:
    """Whether the account has a row a source is kept on: its own, or a private server's."""
    return any(connection.execute(f"SELECT 1 FROM {table} WHERE user_id = ?", (user_id,)).fetchone() for table in ("connected_accounts", *LINKED.values()))


def _works(connection: Any, user_id: str) -> bool:
    """Whether any source of the account can still be read: a maimai sign-in that is not refused, a followed Kamaitachi profile,
    or a private server's session."""
    return connection.execute("SELECT 1 FROM connected_accounts WHERE user_id = ? AND ((token != '' AND session_expired = '') OR kamaitachi != '')",
                              (user_id,)).fetchone() is not None or any(
        connection.execute(f"SELECT 1 FROM {table} WHERE user_id = ? AND session != ''", (user_id,)).fetchone() for table in LINKED.values())


def _clock(connection: Any, user_id: str) -> Optional[Dict[str, Any]]:
    """The count towards deletion an account is on; None while a source of it works, or when it has none stored.

    It runs from the moment maimai DX NET refused the sign-in, or the last other source stopped after that (see ``source_stopped``), and with no
    such sign-in from when the sweep first saw the account idle.

    :returns: ``since`` as stored and ``when`` as a moment, ``lead``, how many days ahead the last warning sent was for (0 for none), ``region``, and ``idle``, true for the second kind.
    """
    if _works(connection, user_id) or not _held(connection, user_id):
        return None
    row = connection.execute("SELECT region, session_expired AS since, deletion_warned AS warned, deletion_warned_lead AS lead FROM connected_accounts WHERE user_id = ?", (user_id,)).fetchone()
    lapsed = bool(row and row["since"])
    found = row if lapsed else connection.execute("SELECT since, warned, warned_lead AS lead FROM idle_accounts WHERE user_id = ?", (user_id,)).fetchone()
    when = _expired_moment(found["since"]) if found else None
    if when is None:
        return None
    return {"since": str(found["since"]), "when": when, "lead": int(found["lead"]) if found["warned"] else 0, "region": str(row["region"] or "intl") if row else "", "idle": not lapsed}


def _counting(connection: Any) -> List[Dict[str, Any]]:
    """Every account on a count towards deletion, as ``_clock`` gives it, with its ``userId``."""
    ids = [str(row[0]) for row in connection.execute("SELECT user_id FROM connected_accounts WHERE session_expired <> '' UNION SELECT user_id FROM idle_accounts")]
    return [{**clock, "userId": user_id} for user_id in ids if (clock := _clock(connection, user_id))]


def account_deletes_at(user_id: str) -> str:
    """When this account is deleted unless a source of it is linked again.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :returns: ISO 8601; empty while any source works, and when accounts are kept.
    :rtype: str
    """
    connection = get_database_connection()
    try:
        clock = _clock(connection, user_id)
    finally:
        connection.close()
    return session_deletes_at(clock["since"]) if clock else ""


def note_idle_accounts(now: Optional[datetime] = None, days: Optional[int] = None, warn_days: Optional[Sequence[int]] = None) -> List[str]:
    """What the hourly sweep settles before it warns or deletes anybody.

    An account no source of which can be read, with no refused maimai sign-in to date that from, is noted with this moment: its
    count towards deletion starts here, and the note goes again once a source works. A refused maimai sign-in beside a source
    that works is never counted. Once it reaches the moment its last warning would have gone out, the dead sign-in alone is given up,
    as following a Kamaitachi profile gives one up, and every score stays.

    An owner not sent the last warning by the moment that was due, because the bot was off or Discord out of reach, gets the full
    notice from now: the count is moved, so the warning, the deletion and the date the site shows all agree.

    :param now: The moment to measure from.
    :type now: Optional[datetime]
    :param days: How long an account may stay expired; the configured allowance by default.
    :type days: Optional[int]
    :param warn_days: How far ahead of the deletion each warning goes; the configured leads by default.
    :type warn_days: Optional[Sequence[int]]
    :returns: The ids whose dead sign-in was given up.
    :rtype: List[str]
    """
    days = EXPIRED_ACCOUNT_DAYS if days is None else days
    warn_days = EXPIRED_ACCOUNT_WARN_DAYS if warn_days is None else warn_days
    if days <= 0:
        return []
    notice = min(warn_days, default=0)
    now = now or datetime.now()
    given_up: List[str] = []
    connection = get_database_connection()
    try:
        connection.execute("PRAGMA secure_delete = ON")
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            for row in connection.execute("SELECT user_id, session_expired FROM connected_accounts WHERE session_expired <> ''").fetchall():
                when = _expired_moment(row["session_expired"])
                if when is not None and when + timedelta(days=max(0, days - notice)) <= now and _works(connection, row["user_id"]):
                    connection.execute("UPDATE connected_accounts SET token = '', session_expired = '', deletion_warned = '' WHERE user_id = ?", (row["user_id"],))
                    given_up.append(str(row["user_id"]))
            everyone = "SELECT user_id FROM connected_accounts UNION SELECT user_id FROM idle_accounts" + "".join(f" UNION SELECT user_id FROM {table}" for table in LINKED.values())
            for (user_id,) in connection.execute(everyone).fetchall():
                lapsed = connection.execute("SELECT 1 FROM connected_accounts WHERE user_id = ? AND session_expired <> ''", (user_id,)).fetchone()
                if lapsed or _works(connection, user_id) or not _held(connection, user_id):
                    connection.execute("DELETE FROM idle_accounts WHERE user_id = ?", (user_id,))
                else:
                    if connection.execute("INSERT OR IGNORE INTO idle_accounts (user_id, since) VALUES (?, ?)", (user_id, now.isoformat(timespec="seconds"))).rowcount:
                        tally(connection, "lapsed")
            if notice:
                latest = now - timedelta(days=days - notice)
                for entry in _counting(connection):
                    if not 0 < entry["lead"] <= notice and entry["when"] < latest:
                        table, column = ("idle_accounts", "since") if entry["idle"] else ("connected_accounts", "session_expired")
                        connection.execute(f"UPDATE {table} SET {column} = ? WHERE user_id = ?", (latest.isoformat(timespec="seconds"), entry["userId"]))
        if given_up:
            _empty_log(connection)          # the sealed sign-in waits there too, as when an account is deleted
    finally:
        connection.close()
    return given_up


def expired_accounts_due(now: Optional[datetime] = None, days: Optional[int] = None) -> List[Dict[str, str]]:
    """Accounts no source of which has worked for `days` or longer, oldest first. Reads only.

    :param now: The moment to measure from.
    :type now: Optional[datetime]
    :param days: How long an account may stay expired; the configured allowance by default.
    :type days: Optional[int]
    :returns: ``{"userId", "since"}`` for each account due.
    :rtype: List[Dict[str, str]]
    """
    days = EXPIRED_ACCOUNT_DAYS if days is None else days
    if days <= 0:
        return []
    cutoff = (now or datetime.now()) - timedelta(days=days)
    connection = get_database_connection()
    try:
        counting = _counting(connection)
    finally:
        connection.close()
    return [{"userId": entry["userId"], "since": entry["since"]}
            for entry in sorted(counting, key=lambda entry: entry["when"]) if entry["when"] <= cutoff]


def purge_expired_accounts(now: Optional[datetime] = None, days: Optional[int] = None) -> List[str]:
    """Delete every account no source of which has worked for `days` or longer, as ``/delete-account`` would.

    Each account is looked at again inside its own delete, so one linked again between the listing
    and the delete is kept: a source that works takes it off the count.

    :param now: The moment to measure from.
    :type now: Optional[datetime]
    :param days: How long an account may stay expired; the configured allowance by default.
    :type days: Optional[int]
    :returns: The ids of the accounts deleted.
    :rtype: List[str]
    """
    if _log_owed:
        connection = get_database_connection()
        try:
            _empty_log(connection)
        finally:
            connection.close()
    days = EXPIRED_ACCOUNT_DAYS if days is None else days
    if days <= 0:
        return []
    cutoff = (now or datetime.now()) - timedelta(days=days)
    deleted: List[str] = []
    for entry in expired_accounts_due(now, days):
        def relinked(connection: Any, user_id: str = entry["userId"]) -> bool:
            clock = _clock(connection, user_id)
            return clock is None or clock["when"] > cutoff      # a source works again, or the count began again, since the listing: kept

        connection = get_database_connection()
        try:
            # an account left to lapse loses the scores and the saved sign-ins, and nothing that is not its own data
            if _erase(connection, entry["userId"], "expired", keep_if=relinked, keep=lambda inside, user_id=entry["userId"]: _not_maimai(inside, user_id, swept=True)):
                deleted.append(entry["userId"])
        finally:
            connection.close()
    return deleted


def accounts_to_warn(now: Optional[datetime] = None, days: Optional[int] = None,
                     warn_days: Optional[Sequence[int]] = None) -> List[Dict[str, Any]]:
    """Accounts whose owner is due a warning not sent yet. One that missed several gets the nearest alone. Reads only.

    :param now: The moment to measure from.
    :type now: Optional[datetime]
    :param days: How long an account may stay expired; the configured allowance by default.
    :type days: Optional[int]
    :param warn_days: How far ahead of the deletion to warn; the configured leads by default.
    :type warn_days: Optional[Sequence[int]]
    :returns: ``{"userId", "region", "since", "deletesAt", "idle", "lead"}`` for each account, soonest first; ``idle`` is true for one
        with no refused maimai sign-in, whose ``region`` may name no game region, and ``lead`` is which warning it is.
    :rtype: List[Dict[str, Any]]
    """
    days = EXPIRED_ACCOUNT_DAYS if days is None else days
    warn_days = EXPIRED_ACCOUNT_WARN_DAYS if warn_days is None else warn_days
    if days <= 0:
        return []
    now = now or datetime.now()
    connection = get_database_connection()
    try:
        counting = _counting(connection)
    finally:
        connection.close()
    due = []
    for entry in counting:
        deletes = entry["when"] + timedelta(days=days)
        lead = min((lead for lead in warn_days if deletes - timedelta(days=lead) <= now < deletes), default=0)
        if lead and not 0 < entry["lead"] <= lead:
            due.append((deletes, {"userId": entry["userId"], "region": entry["region"], "since": entry["since"],
                                  "deletesAt": deletes.isoformat(timespec="seconds"), "idle": entry["idle"], "lead": lead}))
    return [entry for _when, entry in sorted(due, key=lambda pair: pair[0])]


def mark_deletion_warned(user_id: str, when: str = "", lead: int = 1) -> None:
    """Record that the owner was sent a deletion warning, or that one was tried, so each goes once.

    :param user_id: The Discord user id.
    :type user_id: str
    :param when: When, ISO 8601; now by default.
    :type when: str
    :param lead: Which warning it was, as ``accounts_to_warn`` gives it; the last there is by default.
    :type lead: int
    """
    when = when or datetime.now().isoformat(timespec="seconds")
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("UPDATE connected_accounts SET deletion_warned = ?, deletion_warned_lead = ? WHERE user_id = ?", (when, lead, user_id))
            connection.execute("UPDATE idle_accounts SET warned = ?, warned_lead = ? WHERE user_id = ?", (when, lead, user_id))
    finally:
        connection.close()


def postpone_account_deletions(regions: List[str], by: timedelta) -> int:
    """Move the deletion of every expired account in `regions` back by `by`, while their maimai DX NET is down.

    Nobody can link again while the site is down, so that time does not count against them: the moment
    the sign-in was refused moves forward, and with it the warning, the deletion and the date the site shows.
    An idle account has no region to its count, so it moves whenever any region is down.

    :param regions: The regions whose site is down.
    :type regions: List[str]
    :param by: How long it was down for.
    :type by: timedelta
    :returns: How many accounts were moved.
    :rtype: int
    """
    connection = get_database_connection()
    try:
        rows = connection.execute(
            "SELECT user_id, region, session_expired FROM connected_accounts WHERE session_expired <> ''").fetchall()
        idle = connection.execute("SELECT user_id, since FROM idle_accounts").fetchall() if regions else []
        moved = 0
        with connection:
            for row in rows:
                when = _expired_moment(row["session_expired"])
                if when is None or str(row["region"] or "intl") not in regions:
                    continue
                connection.execute("UPDATE connected_accounts SET session_expired = ? WHERE user_id = ? AND session_expired = ?",
                                   ((when + by).isoformat(timespec="seconds"), row["user_id"], row["session_expired"]))
                moved += 1
            for row in idle:
                when = _expired_moment(row["since"])
                if when is not None:
                    moved += connection.execute("UPDATE idle_accounts SET since = ? WHERE user_id = ? AND since = ?",
                                                ((when + by).isoformat(timespec="seconds"), row["user_id"], row["since"])).rowcount
    finally:
        connection.close()
    return moved


def update_account_snapshot(user_id: str, official_profile: Optional[Dict[str, Any]], snapshot: Optional[Dict[str, Any]]) -> None:
    """Refresh the stored profile and compact score snapshot after an analysis.

    :param user_id: The Discord user id.
    :type user_id: str
    :param snapshot: The stored copy of the player's scores.
    :type snapshot: Optional[Dict[str, Any]]
    """
    official_profile, avatar = _split_avatar(official_profile)
    connection = get_database_connection()
    try:
        with connection:
            source_linked(connection, user_id)
            connection.execute(
                """
                UPDATE connected_accounts
                SET official_profile = COALESCE(?, official_profile),
                    -- a profile read without its picture keeps the one already held
                    avatar           = COALESCE(?, avatar),
                    latest_snapshot  = COALESCE(?, latest_snapshot),
                    updated_at       = ?,
                    -- a read that landed proves the session works, whatever an earlier one thought
                    session_expired  = '',
                    deletion_warned  = ''
                WHERE user_id = ?
                """,
                (_dump_json_column(official_profile), avatar, _dump_json_column(snapshot, packed=True),
                 datetime.now().isoformat(), user_id),
            )
    finally:
        connection.close()
