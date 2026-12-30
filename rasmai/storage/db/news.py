from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Set, Tuple
import logging

from rasmai.security import decrypt_token, encrypt_token
from rasmai.storage.db.connection import get_database_connection
from rasmai.storage.db.sources import source_state_get, source_state_set

logger = logging.getLogger(__name__)

SEEN_KEPT = 600      # posts remembered per source; the feeds show a few dozen, so this is plenty
SENT_KEPT = timedelta(days=2)      # how long a sent post can still follow an edit: X allows an hour, a Bluesky edit can come later
JETSTREAM_STATE = "news:jetstream"


def _owner(channel_id: str) -> str:
    """What a webhook URL is bound to when it is sealed: its channel, so a row moved to another cannot be opened."""
    return f"news:{channel_id}"


def add_news_subscription(guild_id: str, channel_id: str, source: str, webhook_url: str, maimai_only: bool = False) -> None:
    """Follow a source in a channel. The webhook URL is sealed here and never written any other way.

    :param guild_id: The Discord server id.
    :type guild_id: str
    :param channel_id: The channel the posts go to.
    :type channel_id: str
    :param source: The source key, such as ``"maimai"``.
    :type source: str
    :param webhook_url: The webhook that posts into the channel.
    :type webhook_url: str
    :param maimai_only: Whether a new subscription gets only the account's posts about maimai; an existing one keeps its choice.
    :type maimai_only: bool
    """
    connection = get_database_connection()
    try:
        with connection:
            connection.execute(
                "INSERT INTO news_subscriptions (channel_id, source, guild_id, webhook, created_at, maimai_only) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(channel_id, source) DO UPDATE SET webhook = excluded.webhook, guild_id = excluded.guild_id",
                (channel_id, source, guild_id, encrypt_token(webhook_url, _owner(channel_id)), datetime.now().isoformat(), int(maimai_only)),
            )
    finally:
        connection.close()


def replace_channel_webhook(channel_id: str, webhook_url: str) -> None:
    """Point every source followed in a channel at a new webhook, for when the old one is gone."""
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("UPDATE news_subscriptions SET webhook = ? WHERE channel_id = ?",
                               (encrypt_token(webhook_url, _owner(channel_id)), channel_id))
    finally:
        connection.close()


def news_webhook(channel_id: str) -> Optional[str]:
    """The webhook already made for a channel, so a second source reuses it; None when there is none or it cannot be opened."""
    connection = get_database_connection()
    try:
        row = connection.execute("SELECT webhook FROM news_subscriptions WHERE channel_id = ? LIMIT 1", (channel_id,)).fetchone()
    finally:
        connection.close()
    return (decrypt_token(str(row["webhook"]), _owner(channel_id)) or None) if row else None


def news_subscribers(source: str) -> List[Tuple[str, str]]:
    """``(channel id, webhook URL)`` for everyone following a source. A row that cannot be opened (the key changed) is skipped."""
    connection = get_database_connection()
    try:
        rows = connection.execute("SELECT channel_id, webhook FROM news_subscriptions WHERE source = ?", (source,)).fetchall()
    finally:
        connection.close()
    out: List[Tuple[str, str]] = []
    for row in rows:
        url = decrypt_token(str(row["webhook"]), _owner(str(row["channel_id"])))
        if url:
            out.append((str(row["channel_id"]), url))
        else:
            logger.warning("a news webhook could not be opened, so its channel gets no posts")
    return out


def followed_news_keys() -> Set[str]:
    """The sources some channel follows, found without opening any webhook."""
    connection = get_database_connection()
    try:
        return {str(row[0]) for row in connection.execute("SELECT DISTINCT source FROM news_subscriptions")}
    finally:
        connection.close()


def channel_sources(channel_id: str) -> List[str]:
    connection = get_database_connection()
    try:
        rows = connection.execute("SELECT source FROM news_subscriptions WHERE channel_id = ? ORDER BY source", (channel_id,)).fetchall()
    finally:
        connection.close()
    return [str(row["source"]) for row in rows]


def guild_news(guild_id: str) -> Dict[str, List[str]]:
    """Every channel in a server that follows something, with what it follows, in the order they were set up."""
    connection = get_database_connection()
    try:
        rows = connection.execute("SELECT channel_id, source FROM news_subscriptions WHERE guild_id = ? ORDER BY created_at, source", (guild_id,)).fetchall()
    finally:
        connection.close()
    out: Dict[str, List[str]] = {}
    for row in rows:
        out.setdefault(str(row["channel_id"]), []).append(str(row["source"]))
    return out


def news_channel_filters(source: str) -> Dict[str, bool]:
    """Every channel following a source, and whether it gets only the source's posts about maimai."""
    connection = get_database_connection()
    try:
        rows = connection.execute("SELECT channel_id, maimai_only FROM news_subscriptions WHERE source = ?", (source,)).fetchall()
    finally:
        connection.close()
    return {str(row["channel_id"]): bool(row["maimai_only"]) for row in rows}


def guild_maimai_only(guild_id: str) -> Dict[str, Set[str]]:
    """For each channel in a server, the sources it gets only the maimai posts of."""
    connection = get_database_connection()
    try:
        rows = connection.execute("SELECT channel_id, source FROM news_subscriptions WHERE guild_id = ? AND maimai_only = 1", (guild_id,)).fetchall()
    finally:
        connection.close()
    out: Dict[str, Set[str]] = {}
    for row in rows:
        out.setdefault(str(row["channel_id"]), set()).add(str(row["source"]))
    return out


def set_channel_maimai_only(channel_id: str, sources: Iterable[str]) -> None:
    """Have a channel get only the maimai posts of these sources, and every post of the others it follows."""
    keys = list(sources)
    connection = get_database_connection()
    try:
        with connection:
            connection.execute(f"UPDATE news_subscriptions SET maimai_only = source IN ({','.join('?' * len(keys))}) WHERE channel_id = ?", (*keys, channel_id))
    finally:
        connection.close()


def news_subscription_count(guild_id: str) -> int:
    connection = get_database_connection()
    try:
        return int(connection.execute("SELECT COUNT(*) FROM news_subscriptions WHERE guild_id = ?", (guild_id,)).fetchone()[0])
    finally:
        connection.close()


def remove_news_subscription(channel_id: str, source: Optional[str] = None) -> int:
    """Stop following one source in a channel, or everything there when ``source`` is None. Returns the rows removed."""
    connection = get_database_connection()
    try:
        with connection:
            if source is None:
                cursor = connection.execute("DELETE FROM news_subscriptions WHERE channel_id = ?", (channel_id,))
            else:
                cursor = connection.execute("DELETE FROM news_subscriptions WHERE channel_id = ? AND source = ?", (channel_id, source))
            return cursor.rowcount
    finally:
        connection.close()


def remove_channel_webhook(channel_id: str, webhook_url: str) -> int:
    """Stop following whatever a channel follows through this webhook, which is gone. Rows already moved to a newer webhook stay."""
    connection = get_database_connection()
    try:
        with connection:
            rows = connection.execute("SELECT source, webhook FROM news_subscriptions WHERE channel_id = ?", (channel_id,)).fetchall()
            gone = [str(row["source"]) for row in rows if decrypt_token(str(row["webhook"]), _owner(channel_id)) == webhook_url]
            connection.executemany("DELETE FROM news_subscriptions WHERE channel_id = ? AND source = ?", [(channel_id, source) for source in gone])
            return len(gone)
    finally:
        connection.close()


def remove_unknown_news_sources(known: Iterable[str]) -> int:
    """Forget subscriptions to sources the bot no longer has, so they stop counting against a server's limit, and accounts
    servers added that no channel follows any more, with the posts recorded as seen for them. Returns the subscriptions removed.

    The added accounts are kept by the subscriptions to them, ``known`` being the built-in ones.
    """
    keys = list(known)
    connection = get_database_connection()
    try:
        with connection:
            removed = connection.execute(
                f"DELETE FROM news_subscriptions WHERE source NOT IN ({','.join('?' * len(keys))}) AND source NOT IN (SELECT key FROM news_sources)",
                keys).rowcount
            connection.execute("DELETE FROM news_sources WHERE key NOT IN (SELECT DISTINCT source FROM news_subscriptions)")
            connection.execute(f"DELETE FROM news_seen WHERE source NOT IN ({','.join('?' * len(keys))}) AND source NOT IN (SELECT key FROM news_sources)", keys)
            return removed
    finally:
        connection.close()


def add_news_source(key: str, platform: str, handle: str, did: str, label: str) -> None:
    """Keep an account a server added, or bring its handle and name up to date when it is added again."""
    connection = get_database_connection()
    try:
        with connection:
            connection.execute(
                "INSERT INTO news_sources (key, platform, handle, did, label, created_at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET handle = excluded.handle, did = excluded.did, label = excluded.label",
                (key, platform, handle, did, label, datetime.now().isoformat()),
            )
    finally:
        connection.close()


def news_sources() -> List[Dict[str, str]]:
    """Every account servers added, as ``key``, ``platform``, ``handle``, ``did`` and ``label``."""
    connection = get_database_connection()
    try:
        rows = connection.execute("SELECT key, platform, handle, did, label FROM news_sources ORDER BY created_at").fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def followed_news_source_count() -> int:
    """How many accounts servers added that some channel follows: the number the bot has to keep reading."""
    connection = get_database_connection()
    try:
        return int(connection.execute(
            "SELECT COUNT(*) FROM news_sources WHERE key IN (SELECT DISTINCT source FROM news_subscriptions)").fetchone()[0])
    finally:
        connection.close()


def remove_guild_news(guild_id: str) -> int:
    """Forget a server's subscriptions, for when the bot is removed from it."""
    connection = get_database_connection()
    try:
        with connection:
            return connection.execute("DELETE FROM news_subscriptions WHERE guild_id = ?", (guild_id,)).rowcount
    finally:
        connection.close()


def news_seen_any(source: str) -> bool:
    """Whether anything from this source has ever been recorded, which tells a first look from a later one."""
    connection = get_database_connection()
    try:
        return connection.execute("SELECT 1 FROM news_seen WHERE source = ? LIMIT 1", (source,)).fetchone() is not None
    finally:
        connection.close()


def news_unseen(source: str, post_ids: Iterable[str]) -> Set[str]:
    """Those of these posts not recorded yet."""
    ids = [str(i) for i in post_ids if i]
    if not ids:
        return set()
    connection = get_database_connection()
    try:
        marks = ",".join("?" * len(ids))
        known = {row[0] for row in connection.execute(f"SELECT post_id FROM news_seen WHERE source = ? AND post_id IN ({marks})", (source, *ids))}
    finally:
        connection.close()
    return set(ids) - known


def news_copy_sent(source: str, mark: str) -> None:
    """Note that a post with this mark was just sent, from one of the two sites an account is read on."""
    connection = get_database_connection()
    try:
        with connection:
            # REPLACE, so a post said again later is dated by its latest sending
            connection.execute("INSERT OR REPLACE INTO news_seen (source, post_id, seen_at) VALUES (?, ?, ?)", (source, mark, datetime.now().isoformat()))
    finally:
        connection.close()


def news_copy_seen(source: str, mark: str, seconds: int) -> bool:
    """Whether a post with this mark was sent in the last ``seconds``."""
    connection = get_database_connection()
    try:
        since = (datetime.now() - timedelta(seconds=seconds)).isoformat()
        return connection.execute("SELECT 1 FROM news_seen WHERE source = ? AND post_id = ? AND seen_at >= ?", (source, mark, since)).fetchone() is not None
    finally:
        connection.close()


def news_mark_seen(source: str, post_ids: Iterable[str]) -> None:
    """Record posts as handled, and drop the oldest records past ``SEEN_KEPT``."""
    ids = [str(i) for i in post_ids if i]
    if not ids:
        return
    now = datetime.now().isoformat()
    connection = get_database_connection()
    try:
        with connection:
            connection.executemany("INSERT OR IGNORE INTO news_seen (source, post_id, seen_at) VALUES (?, ?, ?)", [(source, i, now) for i in ids])
            connection.execute(
                "DELETE FROM news_seen WHERE source = ? AND rowid NOT IN "
                "(SELECT rowid FROM news_seen WHERE source = ? ORDER BY rowid DESC LIMIT ?)", (source, source, SEEN_KEPT))
    finally:
        connection.close()


def news_sent_save(source: str, root: str, post_ids: Iterable[str], body: str, messages: Iterable[Tuple[str, str, bool]]) -> None:
    """Record a post just sent: every post it covers under ``root``, what it said, and ``(channel, message, unfurled)`` for each channel.

    Rows older than ``SENT_KEPT`` go at the same time, so the tables hold a couple of days of posts and no more.
    """
    now = datetime.now()
    connection = get_database_connection()
    try:
        with connection:
            connection.executemany("INSERT OR REPLACE INTO news_posted (source, post_id, root, body, sent_at, sent_as) VALUES (?, ?, ?, ?, ?, ?)",
                                   [(source, str(i), root, body, now.isoformat(), str(i)) for i in post_ids if i])
            connection.executemany("INSERT OR REPLACE INTO news_messages (source, root, channel_id, message_id, unfurl, sent_at) VALUES (?, ?, ?, ?, ?, ?)",
                                   [(source, root, channel_id, message_id, int(unfurl), now.isoformat()) for channel_id, message_id, unfurl in messages])
            since = (now - SENT_KEPT).isoformat()
            connection.execute("DELETE FROM news_posted WHERE sent_at < ?", (since,))
            connection.execute("DELETE FROM news_messages WHERE sent_at < ?", (since,))
    finally:
        connection.close()


def news_sent_root(source: str, post_id: str) -> Optional[str]:
    """The post a sent one was sent under: itself, or the start of the thread it went out in. None when it was not sent."""
    connection = get_database_connection()
    try:
        row = connection.execute("SELECT root FROM news_posted WHERE source = ? AND post_id = ?", (source, post_id)).fetchone()
    finally:
        connection.close()
    return row[0] if row else None


def news_sent_recent(source: str) -> List[Tuple[str, str, str]]:
    """Every post of a source still kept as sent, as ``(post, root, what it said)``."""
    connection = get_database_connection()
    try:
        return [tuple(row) for row in connection.execute("SELECT post_id, root, body FROM news_posted WHERE source = ?", (source,))]
    finally:
        connection.close()


def news_sent_english(source: str, root: str) -> None:
    """Note that a sent post and its thread have nothing left to translate, in any channel."""
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("UPDATE news_posted SET english = 1 WHERE source = ? AND root = ?", (source, root))
    finally:
        connection.close()


def news_sent_untranslated(source: str) -> List[Tuple[str, str]]:
    """The posts of a source not noted by ``news_sent_english`` yet, as ``(root, what it said)``, oldest first."""
    connection = get_database_connection()
    try:
        return [tuple(row) for row in connection.execute("SELECT root, body FROM news_posted WHERE source = ? AND english = 0 ORDER BY sent_at", (source,))]
    finally:
        connection.close()


def news_sent_thread(source: str, root: str) -> List[Tuple[str, str]]:
    """The posts sent under a root as ``(post, the id it was sent under)``, in the order they were sent: an edit's new id keeps its place."""
    connection = get_database_connection()
    try:
        rows = connection.execute("SELECT post_id, sent_as FROM news_posted WHERE source = ? AND root = ?", (source, root)).fetchall()
    finally:
        connection.close()
    # a row from before the column was added says nothing, and its id is the one it was sent under, as it was never edited since
    pairs = [(row[0], row[1] or row[0]) for row in rows]
    return sorted(pairs, key=lambda pair: int(pair[1]) if pair[1].isdigit() else 0)


def news_sent_moved(source: str, old_id: str, new_id: str, body: str) -> None:
    """An X edit is a new post: it takes the place of the one it replaces, under the same root, so a second edit finds it."""
    connection = get_database_connection()
    try:
        with connection:
            # the id it was sent under stays; a row saved before that was kept takes the id it had until now, which is the same thing
            connection.execute("UPDATE news_posted SET post_id = ?, body = ?, english = 0, sent_as = CASE WHEN sent_as = '' THEN post_id ELSE sent_as END "
                               "WHERE source = ? AND post_id = ?", (new_id, body, source, old_id))
    finally:
        connection.close()


def news_sent_messages(source: str, root: str) -> List[Tuple[str, str, bool]]:
    """The messages a sent post became, as ``(channel, message, unfurled)``."""
    connection = get_database_connection()
    try:
        return [(row[0], row[1], bool(row[2])) for row in connection.execute(
            "SELECT channel_id, message_id, unfurl FROM news_messages WHERE source = ? AND root = ?", (source, root))]
    finally:
        connection.close()


def news_message_gone(channel_id: str, message_id: str) -> None:
    """Forget a message that was deleted, or whose webhook was, so it is not tried again."""
    connection = get_database_connection()
    try:
        with connection:
            connection.execute("DELETE FROM news_messages WHERE channel_id = ? AND message_id = ?", (channel_id, message_id))
    finally:
        connection.close()


def jetstream_alive() -> Optional[int]:
    """When the Jetstream connection was last known to be up, in microseconds since 1970, so a reconnect can ask for what it missed."""
    try:
        return int((source_state_get(JETSTREAM_STATE) or {}).get("payload") or "")
    except ValueError:
        return None


def save_jetstream_alive(micros: int) -> None:
    source_state_set(JETSTREAM_STATE, payload=str(micros))
