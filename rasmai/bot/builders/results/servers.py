from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple
import asyncio

import discord

from rasmai.bot.state.cache import CachedAnalysis, cache_get, cache_put
from rasmai.bot.state.snapshots import analyzer_from_server, rate_from_best50
from rasmai.bot.ui import cards
from rasmai.scraping import private
from rasmai.scraping.kamaitachi import KamaitachiError
from rasmai.storage.db import LINKED, get_connected_account, get_linked

KEPT = timedelta(minutes=10)     # how old the copy of a linked profile may be before a command reads it again
SITE_WAIT = 90     # seconds the website waits for a read, under the two minutes it gives any answer
RETRY = timedelta(minutes=1)     # how long the stored scores answer alone after its server could not be read
_failed: Dict[Tuple[str, str], datetime] = {}       # when each player's last read of a server failed, until one works


def due(user_id: str, server: str, account: Optional[Dict[str, Any]]) -> bool:
    """Whether a linked server's copy is old enough to read again, and the last try did not just fail.

    :param user_id: The Discord or site user id.
    :type user_id: str
    :param server: The server's name.
    :type server: str
    :param account: What ``get_linked`` gave for it.
    :type account: Optional[Dict[str, Any]]
    :rtype: bool
    """
    return bool(account and account["linked"]) and datetime.now() - datetime.fromisoformat(account["updatedAt"]) > KEPT and not paused(user_id, server)


def paused(user_id: str, server: str) -> bool:
    return datetime.now() - _failed.get((user_id, server), datetime.min) < RETRY


def read_linked_server(user_id: str, server: str) -> Dict[str, int]:
    """Read a linked server on its own threads and wait for it, noting a failure so that nothing asks again straight away.

    :raises ServerError: When the server could not be read.
    :raises TimeoutError: When it takes longer than the site waits; the read itself goes on.
    """
    try:
        counted = private.READS[server].submit(private.refresh, user_id, server).result(timeout=SITE_WAIT)
    except private.ServerError:
        _failed[user_id, server] = datetime.now()
        raise
    _failed.pop((user_id, server), None)
    return counted


async def server_analysis(interaction: discord.Interaction, user_id: str, server: str, force: bool = False) -> Optional[CachedAnalysis]:
    """The analysis of the player's scores on one private server, built from what is stored; maimai DX NET is never asked.

    A server linked here is read again once its copy is ten minutes old. Every other server's scores come through
    Kamaitachi, which is read again only with ``force``. When either cannot be read, the stored scores show and a note says why.

    :param interaction: The Discord interaction the command arrived on.
    :type interaction: discord.Interaction
    :param user_id: The Discord user id.
    :type user_id: str
    :param server: The server's name.
    :type server: str
    :param force: Read the server's scores again first.
    :type force: bool
    :rtype: Optional[CachedAnalysis]
    """
    account = await asyncio.to_thread(get_linked, user_id, server) if server in LINKED else None
    linked = bool(account and account["linked"])
    old = due(user_id, server, account)
    cached = cache_get(user_id)
    if cached is not None and not force and not old:
        return cached
    why = ""
    try:
        if linked and (force or old):
            await asyncio.get_running_loop().run_in_executor(private.READS[server], private.refresh, user_id, server)
            _failed.pop((user_id, server), None)
        # beside a linked server's read too: how the player's own scores count can wait on this read
        if force and (await asyncio.to_thread(get_connected_account, user_id, False) or {}).get("kamaitachi"):
            from rasmai.web.dashboard.imports import kamaitachi_account
            # an executor rather than to_thread, which would carry this server along and file the player's own analysis under it
            await asyncio.get_running_loop().run_in_executor(None, kamaitachi_account, user_id)
    except (private.ServerError, KamaitachiError) as error:
        why = str(error) or "Kamaitachi has no user with that name any more."
        if isinstance(error, private.ServerError):
            _failed[user_id, server] = datetime.now()
    analyzer = await asyncio.to_thread(analyzer_from_server, user_id, server)
    name = discord.utils.escape_markdown(server)
    if analyzer is None:
        await cards.edit(interaction, [], cards.notice(f"No scores from {name} yet", why or (f"Couldn't read {name} just now. Run this again in a minute." if linked and paused(user_id, server) else
                                                                                          "Play a few songs there, then run this again.")))
        return None
    recommendations, value_charts = await asyncio.to_thread(rate_from_best50, analyzer)
    cached = CachedAnalysis(user_id=user_id, region=analyzer.region, analyzer=analyzer, recommendations=recommendations, value_charts=value_charts)
    cache_put(cached)
    if why:
        try:
            await interaction.followup.send(f"{why}\n-# Showing the {name} scores Rasmai already has.", ephemeral=True)
        except discord.HTTPException:
            pass
    return cached
