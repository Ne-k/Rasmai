from datetime import datetime
from typing import List, Dict, Optional, Tuple, Any
import asyncio
import discord
import logging

from rasmai.bot.state.cache import CachedAnalysis, cache_put, forget_analysis
from rasmai.bot.state.forget import Relinked, stop_if_relinked, swept_if_deleted
from rasmai.bot.core import SCRAPE_SEMAPHORE, fetch_snapshot_limited
from rasmai.bot.tasks.chart_db import resolve_unknown
from rasmai.bot.ui import cards
from rasmai.bot.ui.formatting import stamp, NOT_CONNECTED_MESSAGE
from rasmai.bot.ui.progress import Progress
from rasmai.bot.state.snapshots import collect_judgements, persist_progress, recent_key
from rasmai.scraping.kamaitachi import KamaitachiError
from rasmai.scraping.scraper import SessionRejected, MaimaiRatingAnalyzer
from rasmai.config import DEBUG_EXPORT_JSON, MAIMAI_BASE_URLS
from rasmai.storage.db import (
    get_connected_account, judgement_pages, load_judgements, load_play_counts, load_recorded_plays, save_play_counts,
)
from rasmai.storage.models import Recommendation
from rasmai.util import export_debug_payload
from rasmai.bot.builders.results.stored import Deleted, _analysis_from_store, _behind, _snapshot_time, _stale_analysis, _stored_analysis, downtime_note

logger = logging.getLogger(__name__)


def latest_play_times(analyzer: "MaimaiRatingAnalyzer") -> Dict[Tuple[str, str, str], datetime]:
    """When each chart in the recent-plays list was last played, keyed like play counts.

    :param analyzer: The scraper and the analysis it holds.
    :type analyzer: 'MaimaiRatingAnalyzer'
    :rtype: Dict[Tuple[str, str, str], datetime]
    """
    latest: Dict[Tuple[str, str, str], datetime] = {}
    for record in analyzer.recent_songs or []:
        try:
            played = datetime.fromisoformat(str(record.get("playedAt", "")))
        except ValueError:
            continue
        if played.tzinfo is None:
            played = played.astimezone()
        key = recent_key(analyzer, record)
        if key not in latest or played > latest[key]:
            latest[key] = played
    return latest


async def run_full_analysis(
    analyzer: "MaimaiRatingAnalyzer",
    snapshot: Dict[str, Any],
    user_id: str,
    region: str,
    progress: Optional[Progress] = None,
    token: str = "",
) -> Tuple[List[Recommendation], Dict]:
    """Analyse, fetch play counts for the charts that matter, analyse again.

    :param analyzer: The scraper and the analysis it holds.
    :type analyzer: 'MaimaiRatingAnalyzer'
    :param snapshot: The stored copy of the player's scores.
    :type snapshot: Dict[str, Any]
    :param user_id: The Discord user id.
    :type user_id: str
    :param region: ``"intl"``, ``"jp"`` or ``"cn"``.
    :type region: str
    :param token: The sign-in the scores were read with; nothing is stored once another has replaced it.
    :type token: str
    :rtype: Tuple[List[Recommendation], Dict]
    """
    tell = progress.from_thread() if progress else (lambda *args, **kwargs: None)
    analyzer.player = snapshot["player"]
    analyzer.songs = snapshot["songs"]
    analyzer.recent_songs = snapshot.get("recentSongsData", [])
    analyzer.events_data = snapshot.get("eventsData") or {"areaEvents": [], "eventAreaEvents": []}
    analyzer.user_id = user_id
    analyzer.play_counts = load_play_counts(user_id, latest_play_times(analyzer))
    analyzer.recorded_plays = load_recorded_plays(user_id)
    analyzer.judgements = load_judgements(user_id)
    recommendations, value_charts = await asyncio.to_thread(analyzer.generate_recommendations)
    if await asyncio.to_thread(resolve_unknown, analyzer, tell):
        recommendations, value_charts = await asyncio.to_thread(analyzer.generate_recommendations)
    wanted = analyzer.play_count_targets()
    if wanted:
        try:
            fetched = await asyncio.to_thread(analyzer.fetch_official_play_counts, wanted, region, tell)
        except Exception:
            logger.exception("Play count pass failed; continuing without it")
            fetched = {}
        if fetched:
            await asyncio.to_thread(stop_if_relinked, user_id, token)
            save_play_counts(user_id, fetched)
            analyzer.play_counts.update(fetched)
            recommendations, value_charts = await asyncio.to_thread(analyzer.generate_recommendations)
            top_up = analyzer.play_count_targets(limit=20)
            if top_up:
                # the second pass continues the same counter instead of restarting it
                base = len(wanted)
                continued = (lambda key, done=0, total=0, detail="": tell(key, base + done, base + total, detail))
                try:
                    extra = await asyncio.to_thread(analyzer.fetch_official_play_counts, top_up, region, continued)
                except Exception:
                    logger.exception("Play count top-up failed; continuing")
                    extra = {}
                if extra:
                    await asyncio.to_thread(stop_if_relinked, user_id, token)
                    save_play_counts(user_id, extra)
                    analyzer.play_counts.update(extra)
                    recommendations, value_charts = await asyncio.to_thread(analyzer.generate_recommendations)
    elif progress:
        progress.skip("plays", "Play counts already known")
    if progress:
        progress.finish("plays")
        progress.report("analysis", 1, 1)
    return recommendations, value_charts


async def _kamaitachi_analysis(interaction: discord.Interaction, user_id: str, account: Dict[str, Any], force: bool) -> Optional[CachedAnalysis]:
    """The analysis of an account with no maimai DX NET sign-in, which follows a Kamaitachi profile: what is stored, or with ``force`` the profile read again.

    Nothing is ever read from maimai for it; a profile that cannot be read leaves the stored scores showing.
    """
    from rasmai.web.dashboard.imports import kamaitachi_account
    if not force:
        stored = await _analysis_from_store(user_id, account)
        if stored is not None:
            return stored
    try:
        cached, _counts = await asyncio.to_thread(kamaitachi_account, user_id)
        return cached
    except KamaitachiError as error:
        why = str(error) or "Kamaitachi has no user with that name any more."
        stored = await _analysis_from_store(user_id, account)
        if stored is None:
            await cards.edit(interaction, [], cards.notice("", why))
            return None
        try:
            await interaction.followup.send(f"{why}\n-# Showing your last read instead.", ephemeral=True)
        except discord.HTTPException:
            pass
        return stored


CHECK_QUIET = 4.0     # seconds the new-play check may take before the reply says what it is waiting for


async def _say_checking(progress: Progress) -> None:
    await asyncio.sleep(CHECK_QUIET)
    progress.waiting = "I'm checking maimai DX NET for new plays."
    await progress.flush(force=True)


async def _fresh_analysis(interaction: discord.Interaction, user_id: str, force: bool = False) -> Optional[CachedAnalysis]:
    try:
        return await _read_analysis(interaction, user_id, force)
    except Relinked:
        logger.info("%s linked again during a read; reading the account linked now", user_id)
        return await _read_analysis(interaction, user_id, True)


async def _read_analysis(interaction: discord.Interaction, user_id: str, force: bool) -> Optional[CachedAnalysis]:
    account = await asyncio.to_thread(get_connected_account, user_id)
    if account and not account.get("token") and account.get("kamaitachi"):
        return await _kamaitachi_analysis(interaction, user_id, account, force)
    token = str(account.get("token", "")) if account else ""
    region = str(account.get("region", "intl")).strip().lower() if account else "intl"
    if region not in MAIMAI_BASE_URLS:
        region = "intl"
    if not token:
        # a sign-in given up, or the last source removed, leaves the scores already read: they still show, and nothing new is read
        stored = await _analysis_from_store(user_id, account) if account else None
        if stored is None:
            await cards.edit(interaction, [], cards.notice("", NOT_CONNECTED_MESSAGE))
        elif force:
            try:
                await interaction.followup.send("maimai DX NET isn't linked, so there is nothing new to read. Run `/login` to link it again.\n"
                                                "-# Showing your last read instead.", ephemeral=True)
            except discord.HTTPException:
                pass
        return stored
    down = downtime_note(region)
    if down:
        stored = await _analysis_from_store(user_id, account)
        if stored is not None:
            recorded = _snapshot_time(account)
            try:
                await interaction.followup.send(
                    f"{down}\n-# Showing your last read from {stamp(recorded, 'R') if recorded else 'earlier'} instead.", ephemeral=True)
            except discord.HTTPException:
                pass
            return stored
        await cards.edit(interaction, [], cards.notice("", f"{down} Try again once it is back; `/ping` shows the schedule."))
        return None
    progress = Progress(interaction)
    try:
        if not force:
            # a check that answers within CHECK_QUIET stays under Discord's thinking; a bar on every command looked like a full read each time
            slow = asyncio.ensure_future(_say_checking(progress))
            try:
                stored = await _stored_analysis(interaction, user_id, account, token, region)
            except Deleted:
                await cards.edit(interaction, [], cards.notice("", NOT_CONNECTED_MESSAGE))
                return None
            finally:
                slow.cancel()
            if stored is not None:
                return stored
        progress.waiting = ""
        analyzer = await asyncio.to_thread(MaimaiRatingAnalyzer)
        analyzer.stored_details = await asyncio.to_thread(judgement_pages, user_id)
        if SCRAPE_SEMAPHORE.locked():
            # every read slot is taken: a bar standing still at 0% looked stuck, so say what it's waiting for
            progress.waiting = "I'm reading a lot of scores right now, so yours is waiting for a free slot. It starts on its own as soon as one opens up."
        await progress.flush(force=True)
        try:
            snapshot = await fetch_snapshot_limited(analyzer, token, region, progress.from_thread())
        except SessionRejected as error:
            await asyncio.to_thread(stop_if_relinked, user_id, token)
            stale = await _stale_analysis(interaction, user_id, account, error)
            if stale is not None:
                return stale
            raise
        recommendations, value_charts = await run_full_analysis(analyzer, snapshot, user_id, region, progress, token)
        progress.report("render", 0, 1)
        await progress.flush(force=True)
    finally:
        progress.close()
    if DEBUG_EXPORT_JSON:
        export_debug_payload({
            "exportedAt": datetime.now().isoformat(),
            "source": "analyze:official",
            "region": region,
            "userId": user_id,
            "connectedTokenUsed": True,
            "player": analyzer.player,
            "allSongsData": snapshot["allSongsData"],
            "recentSongsData": snapshot["recentSongsData"],
            "eventsData": snapshot["eventsData"],
            "songs": analyzer.songs,
            "recommendations": recommendations,
            "valueCharts": value_charts,
            "analysis": analyzer.analysis_summary,
        })
    cached = CachedAnalysis(user_id=user_id, region=region, analyzer=analyzer,
                            recommendations=recommendations, value_charts=value_charts)
    await asyncio.to_thread(stop_if_relinked, user_id, token)
    cache_put(cached)
    await asyncio.to_thread(persist_progress, user_id, analyzer)      # a first play rebuilds the old profile to store its guess
    # asked once every write is done, so a new link or a delete that landed during any of them is seen
    try:
        await asyncio.to_thread(stop_if_relinked, user_id, token)
    except Relinked:
        forget_analysis(user_id)
        raise
    if await asyncio.to_thread(swept_if_deleted, user_id):
        await cards.edit(interaction, [], cards.notice("", NOT_CONNECTED_MESSAGE))
        return None
    # the judgement pages of the plays just read, fetched behind the reply so the results are not held for them
    asyncio.get_running_loop().run_in_executor(None, _behind, collect_judgements, user_id, analyzer, analyzer.recent_songs, region)
    if account.get("kamaitachi"):
        # the profile followed beside the sign-in: its bests join the history behind the reply too
        from rasmai.web.dashboard.imports import merge_followed
        asyncio.get_running_loop().run_in_executor(None, _behind, merge_followed, user_id)
    return cached
