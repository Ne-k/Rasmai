from datetime import datetime, timedelta
from typing import Dict, Optional
import asyncio

import discord

from rasmai.bot.state.cache import CachedAnalysis, cache_get, cache_put
from rasmai.bot.state.snapshots import analyzer_from_server, rate_from_best50
from rasmai.bot.ui import cards
from rasmai.scraping import mythos
from rasmai.scraping.kamaitachi import KamaitachiError
from rasmai.storage.db import MYTHOS, get_connected_account, get_mythos_account

MYTHOS_KEPT = timedelta(minutes=10)     # how old the copy of a linked Mythos profile may be before a command reads it again
MYTHOS_RETRY = timedelta(minutes=1)     # how long the stored scores answer alone after Mythos could not be read
_failed: Dict[str, datetime] = {}       # when each player's last read failed, until one works


async def server_analysis(interaction: discord.Interaction, user_id: str, server: str, force: bool = False) -> Optional[CachedAnalysis]:
    """The analysis of the player's scores on one private server, built from what is stored; maimai DX NET is never asked.

    A linked Mythos profile is read again once its copy is ten minutes old. Every other server's scores come through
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
    account = await asyncio.to_thread(get_mythos_account, user_id) if server == MYTHOS else None
    linked = bool(account and account["linked"])
    old = linked and datetime.now() - datetime.fromisoformat(account["updatedAt"]) > MYTHOS_KEPT
    cached = cache_get(user_id)
    paused = datetime.now() - _failed.get(user_id, datetime.min) < MYTHOS_RETRY
    old = old and not paused
    if cached is not None and not force and not old:
        return cached
    why = ""
    try:
        if linked and (force or old):
            await asyncio.get_running_loop().run_in_executor(mythos.READS, mythos.refresh, user_id)
            _failed.pop(user_id, None)
        # beside a Mythos read too: how the player's own scores count can wait on this read
        if force and (await asyncio.to_thread(get_connected_account, user_id, False) or {}).get("kamaitachi"):
            from rasmai.web.dashboard.imports import kamaitachi_account
            # an executor rather than to_thread, which would carry this server along and file the player's own analysis under it
            await asyncio.get_running_loop().run_in_executor(None, kamaitachi_account, user_id)
    except (mythos.MythosError, KamaitachiError) as error:
        why = str(error) or "Kamaitachi has no user with that name any more."
        if isinstance(error, mythos.MythosError):
            _failed[user_id] = datetime.now()
    analyzer = await asyncio.to_thread(analyzer_from_server, user_id, server)
    name = discord.utils.escape_markdown(server)
    if analyzer is None:
        await cards.edit(interaction, [], cards.notice(f"No scores from {name} yet", why or ("Couldn't read Mythos just now. Run this again in a minute." if linked and paused else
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
