from datetime import datetime
from typing import Dict, Optional
import asyncio
import discord
import logging

from rasmai.engine import analysis
from rasmai.bot.state import reads
from rasmai.bot.state.cache import VIEWING, CachedAnalysis, cache_get
from rasmai.bot.ui import cards
from rasmai.bot.ui.progress import Progress
from rasmai.config import RECHECK_AFTER
from rasmai.storage.db import touch_account, save_play_counts

from rasmai.bot.builders.results.stored import _still_current
from rasmai.bot.builders.results.fresh import _fresh_analysis
from rasmai.bot.builders.results.servers import server_analysis

logger = logging.getLogger(__name__)


async def ensure_target_play_counts(interaction: discord.Interaction, cached: CachedAnalysis, challenge: str) -> None:
    """Read play counts for the charts this challenge level targets.

    The analysis pass only fetched counts for the level it ran with; another level
    picks different charts, so its first showing fills in the gaps and then the
    views for that level are rebuilt with the counts in place.

    :param interaction: The Discord interaction the command arrived on.
    :type interaction: discord.Interaction
    :param cached: The player's analysis, held in memory.
    :type cached: CachedAnalysis
    :param challenge: How bold the targets are: ``"easy"``, ``"balanced"``, ``"hard"`` or ``"extreme"``.
    :type challenge: str
    """
    a = cached.analyzer
    if getattr(a, "_official_session", None) is None:
        return
    challenge = challenge if challenge in analysis.CHALLENGES else "balanced"
    recs, _summary = await asyncio.to_thread(cached.analysis_for, challenge)
    plan = await asyncio.to_thread(cached.plan_for, None, False, challenge)
    wanted = a.play_count_targets(recommendations=recs, plan=plan)
    if not wanted:
        return
    label = analysis.challenge_for(challenge).label.lower()
    progress = Progress(interaction, title=f"Reading play counts for {label} targets").only("plays")
    await progress.flush(force=True)
    try:
        fetched = await asyncio.to_thread(a.fetch_official_play_counts, wanted, cached.region, progress.from_thread())
    except Exception:
        logger.exception("Play count top-up for a challenge level failed; continuing without it")
        fetched = {}
    finally:
        progress.close()
    if not fetched:
        return
    save_play_counts(cached.user_id, fetched)
    a.play_counts.update(fetched)
    profile = getattr(a, "play_profile", None)
    if profile is not None:
        profile.play_counts.update(fetched)   # the profile carries its own copy, and the posters read that one
    # counts feed the ranking, so everything built for this level is stale
    if challenge == getattr(a, "challenge", "balanced"):
        cached.recommendations, cached.value_charts = await asyncio.to_thread(a.generate_recommendations)
    cached.forget(challenge)


_inflight: Dict[str, "asyncio.Future[Optional[CachedAnalysis]]"] = {}


async def _say(interaction: discord.Interaction, text: str) -> None:
    """Put words on the reply while the command waits: plain over a plain reply, so the progress bar can still follow them,
    and a card over a reply that is one, which takes no content."""
    if cards.on_card(interaction):
        await cards.edit(interaction, [], cards.notice("", text))
    else:
        await interaction.edit_original_response(content=text, embed=None, attachments=[], view=None)


async def load_analysis(interaction: discord.Interaction, force: bool = False) -> Optional[CachedAnalysis]:
    """The user's analysis, from memory, from the stored read, or from maimai DX NET, in that order.

    Memory holds finished analyses for up to an hour so switching views never re-reads.
    After that the stored read is reused for as long as a light check of maimai DX NET
    (profile and recent plays, a few seconds) says nothing has changed; the reply mentions
    the check only when it runs long. A full read of every score page happens only when
    something has changed, when the stored read is a month old, or when `force` asks for it.
    A second command from the same person while their scores
    are being read waits for that read instead of starting another, and so does one that
    finds a read from the website under way, for up to `reads.WAIT_LIMIT`. Replies on its own
    when no account is linked and returns None.

    :param interaction: The Discord interaction the command arrived on.
    :type interaction: discord.Interaction
    :param force: Whether to act even when the stored copy is current.
    :type force: bool
    :rtype: Optional[CachedAnalysis]
    """
    user_id = str(interaction.user.id)
    # every command counts as using the app, not just a read: the developer page reports on it
    asyncio.get_running_loop().run_in_executor(None, touch_account, user_id)
    if VIEWING.get():
        return await server_analysis(interaction, user_id, VIEWING.get(), force)
    if not force:
        cached = cache_get(user_id)
        if cached is not None:
            if datetime.now() - cached.checked < RECHECK_AFTER or await _still_current(user_id, cached):
                return cached
    running = _inflight.get(user_id)
    if running is not None:
        # another command of theirs is already reading: wait on that one rather than start a second
        await _say(interaction, "Your scores are already being read for another command; this one follows it.")
        return await asyncio.shield(running)
    began = datetime.now()      # before the claim, so a read that lands between the two still counts as new
    elsewhere = reads.claim(user_id, reads.DISCORD)
    if elsewhere is not None:
        # a read started somewhere this command does not own, usually the site's button: wait for it
        # and use what it read, rather than make the person run the command again
        await _say(interaction, f"Your scores are being read right now, started from **{elsewhere}**. "
                                "This command will continue when that finishes.")
        deadline = asyncio.get_running_loop().time() + reads.WAIT_LIMIT
        while elsewhere is not None and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(reads.WAIT_POLL)
            if reads.running(user_id) is not None:
                continue
            cached = cache_get(user_id)
            if cached is not None and cached.created >= began:
                return cached
            # that read failed or kept nothing, so this command reads for itself
            elsewhere = reads.claim(user_id, reads.DISCORD)
        if elsewhere is not None:
            await _say(interaction, f"Your scores are being read right now, started from **{elsewhere}**. "
                                    "Give it a moment and run this again; reading twice at once would only slow both down.")
            return None
    task = asyncio.ensure_future(_fresh_analysis(interaction, user_id, force))
    _inflight[user_id] = task
    try:
        return await task
    finally:
        _inflight.pop(user_id, None)
        reads.release(user_id)
