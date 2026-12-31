from discord import app_commands
from discord.app_commands.installs import AppCommandContext, AppInstallationType
from discord.ext import commands, tasks
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Dict, Optional, Any, Tuple
import asyncio
import discord
import hashlib
import json
import logging
import math
import time

from rasmai.bot.ui.emoji import sync_application_emojis
from rasmai.bot.tasks.history_watch import HistoryWatch
from rasmai.bot.tasks.news import NewsWatch
from rasmai.bot.tasks.lag import LagWatch
from rasmai.engine.wrapped import open_year
from rasmai.bot.tasks.presence import ServerWatch, _probe_once, maintenance_at
from rasmai.storage.db.status import SAMPLE_MINUTES
from rasmai.config import (
    CONTROL_GUILD_ID, DATABASE_PATH, EXPIRED_ACCOUNT_DAYS, GUILD_ID, MAX_CONCURRENT_RENDERS, MAX_CONCURRENT_SCRAPES, SCRAPE_WORKERS, SHARD_COUNT, SUPPORTED_REGIONS, WIKI_VIDEOS,
    support_line,
)
from rasmai.images.render import render_html_to_image
from rasmai.security import RateLimiter
from rasmai.scraping import wiki
from rasmai.scraping.scraper import MaimaiRatingAnalyzer

logger = logging.getLogger(__name__)


intents = discord.Intents.default()


intents.message_content = False


# Sharded from the start so the same process serves any number of servers; Discord
# requires it past 2,500. Nothing here needs member lists or message history, so
# neither is cached.
bot = commands.AutoShardedBot(
    # every command is a slash command; nothing answers to a text prefix, so the bot points at
    # mentions instead. A string prefix here would ask for the message content intent it does not have.
    command_prefix=commands.when_mentioned, intents=intents, shard_count=SHARD_COUNT or None,
    chunk_guilds_at_startup=False, member_cache_flags=discord.MemberCacheFlags.none(), max_messages=None,
    # replies quote titles and typed text; none of it may ever page a server
    allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=False),
)


# every command works in servers, in DMs with the bot, and in group DMs, whether the
# app was added to a server or installed to a Discord account
bot.tree.allowed_contexts = AppCommandContext(guild=True, dm_channel=True, private_channel=True)
bot.tree.allowed_installs = AppInstallationType(guild=True, user=True)


SCRAPE_SEMAPHORE = asyncio.Semaphore(MAX_CONCURRENT_SCRAPES)


RENDER_SEMAPHORE = asyncio.Semaphore(MAX_CONCURRENT_RENDERS)
STARTED = time.monotonic()                  # for the status page's uptime
RENDER_HEALTH = {"failing": 0}              # renders that failed in a row; the status page calls images broken past a few


# Every blocking call (requests, sqlite, otoge-db updates) runs here through asyncio.to_thread.
# The default pool is sized for the machine's cores; this one is sized for waiting on the network.
EXECUTOR = ThreadPoolExecutor(max_workers=SCRAPE_WORKERS, thread_name_prefix="rasmai")


HEAVY_COOLDOWN_SECONDS = 45.0


def _heavy_bucket(interaction: discord.Interaction) -> Optional[app_commands.Cooldown]:
    """No cooldown while the person's analysis is in memory: a second command then costs nothing to answer."""
    from rasmai.bot.state.cache import answer_held
    if answer_held(str(interaction.user.id), str(getattr(interaction.namespace, "server", None) or "").strip()):
        return None
    return app_commands.Cooldown(1, HEAVY_COOLDOWN_SECONDS)


def heavy_cooldown(command):
    """One cooldown per command, so `/analyze` does not lock `/b50` out for the next 45 seconds.

    discord.py builds the bucket map when the decorator is made, so a shared decorator
    object would share one bucket across every command it was put on."""
    return app_commands.checks.dynamic_cooldown(_heavy_bucket, key=lambda i: i.user.id)(command)


# one forced full read a person in 45 seconds; `/refresh` and the Refresh button share it
refreshes = RateLimiter(1, HEAVY_COOLDOWN_SECONDS)


def refresh_wait(user_id: int) -> float:
    """Seconds this person still has to wait before forcing another full read; 0 lets this one through and starts the wait.

    A forced read fetches every score page whatever is held in memory, so unlike the heavy cooldown this one never switches off.
    """
    key = str(user_id)
    if refreshes.allow(key):
        return 0.0
    return max(refreshes.retry_after(key), 0.001)


def refresh_cooldown(command):
    def waited(interaction: discord.Interaction) -> bool:
        left = refresh_wait(interaction.user.id)
        if left:
            raise app_commands.CommandOnCooldown(app_commands.Cooldown(1, HEAVY_COOLDOWN_SECONDS), left)
        return True
    return app_commands.check(waited)(command)


def light_cooldown(command):
    return app_commands.checks.cooldown(1, 4.0, key=lambda i: i.user.id)(command)


def private_only(interaction: discord.Interaction) -> bool:
    """Whether Discord will only accept an ephemeral reply here.

    An app installed to someone's account answers in public in a server it was never added to, as long as
    the server lets its members use external apps. Only where that permission is off is the reply theirs alone.

    :param interaction: The Discord interaction the command arrived on.
    :type interaction: discord.Interaction
    :rtype: bool
    """
    return (interaction.guild is not None and not interaction.is_guild_integration()
            and not interaction.permissions.use_external_apps)


async def fetch_snapshot_limited(analyzer: "MaimaiRatingAnalyzer", token: str, region: str, on_progress=None) -> Dict[str, Any]:
    async with SCRAPE_SEMAPHORE:
        return await asyncio.to_thread(analyzer.fetch_official_maimai_snapshot, token, region, on_progress)


async def render_limited(html: str) -> bytes:
    async with RENDER_SEMAPHORE:
        return await render_html_to_image(html)


async def try_render(html: str) -> Optional[bytes]:
    """Render, or log and return None so the command still answers without the image.

    :param html: The page source to read.
    :type html: str
    :rtype: Optional[bytes]
    """
    try:
        shot = await render_limited(html)
    except Exception as error:
        RENDER_HEALTH["failing"] += 1
        logger.error(f"Image render failed; sending text only: {type(error).__name__}: {str(error)[:200]}")
        return None
    RENDER_HEALTH["failing"] = 0
    return shot


async def command_context(interaction: discord.Interaction) -> Dict[str, Any]:
    """What an error report needs about the command or button it happened in: what was run, with what, by whom, where."""
    from rasmai.storage.db import get_connected_account
    # read with care throughout: this runs while something has already gone wrong, and must never be a second failure
    command = getattr(interaction, "command", None)
    user = getattr(interaction, "user", None)
    try:
        options = ", ".join(f"{name}={value}" for name, value in interaction.namespace) if interaction.namespace else ""
    except Exception:
        options = ""
    guild, channel = getattr(interaction, "guild_id", None), getattr(interaction, "channel_id", None)
    context: Dict[str, Any] = {
        "Command": f"/{command.qualified_name}" if command else (getattr(interaction, "data", None) or {}).get("custom_id", "a button"),
        "Options": options,
        "User": f"{user} ({getattr(user, 'id', '?')})",
        "Where": f"server {guild} · channel {channel}" if guild else "DMs or a user install",
    }
    try:
        account = await asyncio.to_thread(get_connected_account, str(getattr(user, "id", "")), False)
    except Exception:
        account = None
    if account:
        context["Account"] = (f"{account.get('region', '?')} · last read {account.get('updatedAt') or '?'}"
                              + (f" · login refused since {account['sessionExpired']}" if account.get("sessionExpired") else ""))
    else:
        context["Account"] = "not linked"
    return context


# what the bot asks a server for when it is added: embeds and rendered images in replies, and a webhook for /news
BOT_PERMISSIONS = discord.Permissions(
    view_channel=True, send_messages=True, embed_links=True, attach_files=True, read_message_history=True,
    use_external_emojis=True, manage_webhooks=True,
)


def server_invite_url(guild_id: Optional[int] = None, have: Optional[discord.Permissions] = None) -> str:
    """A link that adds the bot to a server, asking for what it needs and anything it already has there.

    With a ``guild_id`` it is that one server; without, the person picks the server on Discord's page."""
    wanted = discord.Permissions(BOT_PERMISSIONS.value | (have.value if have is not None else 0))
    options: Dict[str, Any] = {"guild": discord.Object(id=guild_id), "disable_guild_select": True} if guild_id else {}
    return discord.utils.oauth_url(bot.application_id, permissions=wanted, scopes=("bot", "applications.commands"), **options)


def cannot_see_channel(interaction: discord.Interaction, mention: str) -> Tuple[str, Optional[discord.ui.View]]:
    """What to say about a channel someone picked that the bot cannot see, with a button that adds it with what it needs."""
    member = interaction.guild_id is not None and bot.get_guild(interaction.guild_id) is not None
    view: Optional[discord.ui.View] = None
    if interaction.guild_id is not None:
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="Add Rasmai with the permissions it needs", url=server_invite_url(interaction.guild_id)))
    if member:
        return (f"I can't see {mention}, so I can't use it. Either give me **View Channel** in its permissions (it may be a private channel), "
                "or add me to the server again with the button below, which asks for everything I need. It also has to be a text or announcement channel."), view
    # an app installed to someone's account runs commands in servers it is not in, and sees none of their channels
    return (f"I'm not in this server. I'm only installed to your account, which lets you use my commands here but gives me no view of its channels, "
            f"so I can't use {mention}. Someone with **Manage Server** can add me with the button below, with the permissions I need."), view


# What Discord answers to anything said on a command that was opened more than fifteen minutes ago, or that it never knew:
# invalid webhook token, unknown webhook, unknown interaction. A score read that waited behind a crowd can outlast the token.
INTERACTION_GONE = (50027, 10015, 10062)


def interaction_gone(error: BaseException) -> bool:
    """Whether Discord no longer lets anything be said on a command's interaction. Not a bug: nothing in the bot did it."""
    return isinstance(error, discord.HTTPException) and error.code in INTERACTION_GONE


async def tell_it_is_ready(interaction: discord.Interaction) -> None:
    """Say, by direct message, that a command's reply ran out of time.

    The message the person was waiting at can no longer be changed. What the command was reading is done and kept for an hour,
    so asking again answers at once, and that is what they are told.
    """
    extras = getattr(interaction, "extras", None)
    if extras is not None:
        if extras.get("told_it_is_ready"):
            return          # the reply and the handler above it can both land here for one command; once is enough
        extras["told_it_is_ready"] = True
    age = (discord.utils.utcnow() - interaction.created_at).total_seconds() if getattr(interaction, "created_at", None) else 0
    command = getattr(getattr(interaction, "command", None), "qualified_name", "")
    logger.warning("a reply to %s was ready %.0f minutes after the command arrived, past the 15 Discord allows", f"/{command}" if command else "a button", age / 60)
    try:
        await interaction.user.send(f"That took longer than Discord lets me answer in. Your scores are read now - run {f'`/{command}`' if command else 'it'} again and I'll answer right away.")
    except discord.HTTPException:
        logger.info("could not tell %s that a late reply was ready: they take no direct messages from here", getattr(interaction.user, "id", "?"))


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
    message = ""
    view: Optional[discord.ui.View] = None
    if isinstance(error, app_commands.CommandOnCooldown):
        message = f"Give it a moment - try again in {math.ceil(error.retry_after)}s."
    elif isinstance(error, app_commands.MissingPermissions):
        # named the way Discord's own settings name them; manage_guild is "Manage Server" there
        needed = " and ".join("**" + {"manage_guild": "Manage Server"}.get(p, p.replace("_", " ").title()) + "**" for p in error.missing_permissions)
        command = getattr(getattr(interaction, "command", None), "qualified_name", "")
        message = (f"You need the {needed} permission in this channel to use {f'`/{command}`' if command else 'that'}. "
                   "Ask a server admin to give it to you (Server Settings > Roles), or to do it for you.")
    elif isinstance(error, app_commands.NoPrivateMessage):
        message = "That one only works inside a server."
    elif isinstance(error, app_commands.CommandNotFound):
        # a Discord app that has not caught up with /wrapped leaving for the year
        message = "That command isn't available right now."
    elif isinstance(error, app_commands.TransformerError) and error.type == discord.AppCommandOptionType.channel:
        # a channel option is looked up in the bot's own cache, which holds only the channels it can see
        message, view = cannot_see_channel(interaction, getattr(error.value, "mention", "that channel"))
    if message:
        options: Dict[str, Any] = {"ephemeral": True}
        if view is not None:
            options["view"] = view
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, **options)
            else:
                await interaction.response.send_message(message, **options)
        except discord.HTTPException:
            pass
        return
    original = getattr(error, "original", error)
    if isinstance(original, discord.NotFound) and original.code == 10062:
        age = (discord.utils.utcnow() - interaction.created_at).total_seconds()
        # not acknowledged in time (the person got nothing), as against a reply that finished after the fifteen minutes were up
        if age < 15 * 60:
            logger.error("Discord no longer knew the %s interaction %.1fs after it arrived: %s", interaction.command.name if interaction.command else "?",
                         age, "answered too late" if age >= 3 else "another process holding this bot token acknowledged it first")
            return
    if interaction_gone(original):
        await tell_it_is_ready(interaction)
        return
    from rasmai.errors import report
    original = getattr(error, "original", error)        # discord.py wraps what the command raised
    error_id = report(original, "Command failed", await command_context(interaction))
    # the person is left looking at a command that did nothing, so say so, and give them the id to quote
    text = f"Something went wrong running that command.\n{support_line(error_id)}"
    try:
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)
    except discord.HTTPException:
        pass


def command_tree_fingerprint() -> str:
    """Hash of every command's definition, so a sync only happens when something changed.

    :rtype: str
    """
    payload = []
    # the control guild's own commands too, so editing one of those is a change worth syncing
    scopes = [None] + ([discord.Object(id=CONTROL_GUILD_ID)] if CONTROL_GUILD_ID else [])
    for scope in scopes:
        for command in bot.tree.get_commands(guild=scope):
            try:
                payload.append(command.to_dict(bot.tree))
            except TypeError:
                payload.append(command.to_dict())
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _where(installs: Any, contexts: Any) -> tuple:
    """Where a command may be used, as plain flags: installed to a server or an account, and in a server, a DM or a group DM."""
    return (bool(installs and installs.guild), bool(installs and installs.user),
            bool(contexts and contexts.guild), bool(contexts and contexts.dm_channel), bool(contexts and contexts.private_channel))


async def discord_holds_the_tree() -> bool:
    """Whether Discord's global commands are the ones the tree defines: the same names, each usable in the same places.

    The saved fingerprint says what this bot last sent, not what Discord holds now, so anything else that
    rewrote the list (a second copy of the bot on the same token, a sync cut short) would go unnoticed
    and the commands, an account install's most of all, would stay missing across restarts. One read at
    startup settles it. When Discord cannot be asked, the fingerprint is trusted as before.

    :rtype: bool
    """
    def defined(command: Any) -> tuple:
        installs = command.allowed_installs if command.allowed_installs is not None else bot.tree.allowed_installs
        contexts = command.allowed_contexts if command.allowed_contexts is not None else bot.tree.allowed_contexts
        return (command.name, *_where(installs, contexts))

    try:
        held = await bot.tree.fetch_commands()
    except discord.HTTPException as error:
        logger.warning(f"Could not read the registered commands to compare them ({error}); trusting the saved fingerprint")
        return True
    return {(c.name, *_where(c.allowed_installs, c.allowed_contexts)) for c in held} == {defined(c) for c in bot.tree.get_commands()}


async def sync_commands_if_changed() -> None:
    """Register slash commands with Discord, but only when their definitions differ from the last sync."""
    commands_found = bot.tree.get_commands()
    if not commands_found:
        logger.error("The command tree is empty, so nothing will be synced: syncing now would delete every "
                     "registered command. rasmai.bot.commands has not been imported.")
        return
    # /wrapped is there while Wrapped is open and gone the rest of the year
    from rasmai.bot.commands.charts import wrapped
    if open_year(datetime.now().date()):
        bot.tree.add_command(wrapped, override=True)
    else:
        bot.tree.remove_command(wrapped.name)
    marker = DATABASE_PATH.parent / "commands.sha256"
    fingerprint = command_tree_fingerprint()
    previous = ""
    try:
        previous = marker.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    if previous == fingerprint:
        # the fingerprint matches what was last sent; a guild-only development run never touches the global set, so has nothing to compare
        if GUILD_ID or await discord_holds_the_tree():
            logger.info(f"Slash commands unchanged ({len(bot.tree.get_commands())}), skipping sync")
            return
        logger.warning("Discord's commands differ from the ones defined here although the definitions have not changed; syncing to put them back")

    try:
        if GUILD_ID:
            # one server only: it appears at once and never touches the global set, which is what
            # you want while developing. Showing them everywhere means leaving MAIMAI_GUILD_ID unset.
            guild = discord.Object(id=GUILD_ID)
            bot.tree.copy_global_to(guild=guild)
            synced = await bot.tree.sync(guild=guild)
            logger.info(f"Synced {len(synced)} command(s) to guild {GUILD_ID} (instant, this server only)")
        else:
            synced = await bot.tree.sync()
            logger.info(f"Synced {len(synced)} global command(s); Discord can take up to an hour to show new ones everywhere")
            if CONTROL_GUILD_ID:
                # the control server's own commands are a separate set, and land there at once
                control = await bot.tree.sync(guild=discord.Object(id=CONTROL_GUILD_ID))
                logger.info(f"Synced {len(control)} command(s) to the control guild {CONTROL_GUILD_ID}")
    except discord.HTTPException as error:
        retry = getattr(error, "retry_after", None)
        logger.error(f"Command sync failed: {error}" + (f" (retry after {retry:.0f}s)" if retry else ""))
        return
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(fingerprint, encoding="utf-8")


def _warm_area_pictures() -> None:
    """Fetch, once, every area picture the stored snapshots name, so no page or embed has to wait for one."""
    from rasmai.scraping.scraper import cache_area_image
    from rasmai.storage.db import stored_area_images
    try:
        fetched = sum(1 for item in stored_area_images() if cache_area_image(item["url"]))
        if fetched:
            logger.info("area pictures: %d in the shared cache", fetched)
    except Exception:
        logger.exception("area picture warm-up failed")


def _warm_game_icons() -> None:
    """Fetch, once, every game picture not cached yet; images only use cached ones and never fetch, so without this they keep Rasmai's marks."""
    try:
        from rasmai.scraping.scraper.game_icons import GAME_ICONS, warm_game_icons
        logger.info("game icons: %d of %d cached", warm_game_icons(), len(GAME_ICONS))
    except Exception:
        logger.exception("game icon warm-up failed")


def _read_mai_notes() -> None:
    """mai-notes' chart table (note split and pattern tags), refreshed daily behind an ETag."""
    try:
        from rasmai.scraping import mai_notes
        mai_notes.refresh_charts()
    except Exception:
        logger.exception("mai-notes read failed")


def _read_mai_notes_then_simai() -> None:
    """The manifest first, then the charts it says can be read: the second needs the first."""
    _read_mai_notes()
    _read_simai()


def _read_simai() -> None:
    """The charts themselves, note by note, a batch at a time.

    A chart never changes once published, so this works down the list and then has nothing left to
    do but pick up whatever a new version adds. It runs after mai-notes because it needs the
    manifest to know which charts have a file at all. The notation is kept as it arrives, so when
    what is measured changes, the charts are measured again from here rather than fetched again.
    """
    try:
        from rasmai.scraping import simai
        from rasmai.storage.db import squash_sheets
        packed = squash_sheets()
        if packed:
            logger.info("simai: packed %d charts that were held as plain text", packed)
        simai.remeasure()    # a change to what is measured is answered from the copies already held
        while simai.due():
            if not simai.refresh():
                break        # nothing came back: the site is down, so leave the rest for tomorrow
    except Exception:
        logger.exception("simai read failed")


def _crawl_wiki_areas() -> None:
    """The wiki's area list (English names, reward ladders), refreshed weekly, for /area and the dashboard."""
    try:
        wiki.wiki_areas()
    except Exception:
        logger.exception("wiki area crawl failed")


def _chart_db_upkeep() -> None:
    """Fetch the chart database when it is due and build the shared index from it.

    Runs at start and once a day. The fetch used to happen inside whichever analysis came first
    after the refresh interval, which put a full clone of otoge-db in front of someone's /login.
    """
    try:
        from rasmai.bot.builders.charts.index import refresh_shared_index, shared_index
        from rasmai.scraping.otoge import CachedOtogeDB
        from rasmai.scraping import aliases as party_aliases
        from rasmai.scraping import dxdata
        fetched = CachedOtogeDB().update_if_needed()
        try:
            party_aliases.refresh()          # the names people type instead of a title; search only
        except Exception:
            logger.exception("alias table refresh failed")
        _read_mai_notes()                    # the editors' pattern tags: one conditional request when nothing changed
        if dxdata.refresh() or fetched:
            refresh_shared_index()
        else:
            shared_index()
        dxdata.fetch_jackets()
    except Exception:
        logger.exception("chart database upkeep failed")


@tasks.loop(hours=24)
async def _chart_db_daily() -> None:
    loop = asyncio.get_running_loop()
    if WIKI_VIDEOS:
        # the wiki's song list gives every Japanese song its English name for search. Asked daily and crawled weekly, off the loop
        loop.run_in_executor(None, _crawl_wiki_titles)
        loop.run_in_executor(None, _crawl_wiki_areas)
    await loop.run_in_executor(None, _chart_db_upkeep)


def _status_sample() -> None:
    from rasmai.storage.db.status import record_status_sample
    from rasmai.web.statuspage import status_payload
    try:
        record_status_sample(status_payload())
    except Exception:
        logger.exception("recording a status sample failed")


@tasks.loop(minutes=SAMPLE_MINUTES)
async def _status_heartbeat() -> None:
    await asyncio.get_running_loop().run_in_executor(None, _status_sample)


def _purge_expired_accounts() -> None:
    from rasmai.bot.state.forget import forget_user
    from rasmai.storage.db import purge_expired_accounts
    try:
        gone = purge_expired_accounts()
    except Exception:
        logger.exception("deleting accounts whose session expired failed")
        return
    for user_id in gone:
        forget_user(user_id)          # what the running bot holds in memory is their data too
    if gone:
        logger.info("Deleted %d account(s) with no source that had worked for %d days or more",
                    len(gone), EXPIRED_ACCOUNT_DAYS)


def _note_idle_accounts() -> bool:
    """Settle the counts towards deletion; False when that failed, and then nobody may be deleted: some may not have been warned."""
    from rasmai.storage.db import note_idle_accounts
    try:
        given_up = note_idle_accounts()
    except Exception:
        logger.exception("noting the accounts with no source left failed")
        return False
    if given_up:
        logger.info("Gave up %d expired maimai sign-in(s) of accounts another source still reads", len(given_up))
    return True


async def _warn_expiring_accounts() -> None:
    """DM each owner ahead of their account's deletion, once for each of ``EXPIRED_ACCOUNT_WARN_DAYS``, with a card to link again.

    Discord refuses a DM from someone who shares no server with the bot or has DMs closed; the
    attempt is recorded either way, so a closed inbox is not tried again every hour. With Discord out of reach
    nothing is recorded: the next sweep tries again, and moves the deletion so the owner still gets the full notice.
    """
    from rasmai.bot.ui import cards
    from rasmai.bot.ui.formatting import stamp
    from rasmai.bot.ui.login import OUT_OF_REACH, dm_login_card
    from rasmai.storage.db import accounts_to_warn, is_discord_id, mark_deletion_warned
    try:
        due = await asyncio.to_thread(accounts_to_warn)
    except Exception:
        logger.exception("listing the accounts to warn about deletion failed")
        return
    sent = 0
    for account in due:
        deletes = datetime.fromisoformat(account["deletesAt"])
        intro = (f"**Your Rasmai data will be deleted {stamp(deletes, 'R')}** ({stamp(deletes, 'f')}). maimai DX NET "
                 f"no longer accepts your saved sign-in, and accounts left unlinked for "
                 f"{EXPIRED_ACCOUNT_DAYS} days are deleted: your scores, play history, judgement pages, rating readings "
                 "and settings. Link again below to keep everything. To have it gone now instead, run `/delete-account`.")
        reached: Optional[bool] = False
        if not account["idle"]:
            reached = await dm_login_card(bot, account["userId"], account["region"], intro)
        elif is_discord_id(account["userId"]):
            # no maimai sign-in ran out here, so there is no login card to send: the sources are linked from /accounts
            try:
                user = bot.get_user(int(account["userId"])) or await bot.fetch_user(int(account["userId"]))
                await user.send(view=cards.notice("", (
                    f"**Your Rasmai data will be deleted {stamp(deletes, 'R')}** ({stamp(deletes, 'f')}). Nothing you linked can be read "
                    f"any more, and accounts left with no working link for {EXPIRED_ACCOUNT_DAYS} days are deleted: "
                    "your scores, play history, rating readings and settings. Run `/accounts` and link one again to keep "
                    "everything. To have it gone now instead, run `/delete-account`.")))
                reached = True
            except OUT_OF_REACH as error:
                logger.info("deletion warning did not reach Discord for %s: %s", account["userId"], error)
                reached = None
            except (discord.HTTPException, ValueError) as error:
                logger.info("deletion warning could not be sent to %s: %s", account["userId"], error)
        sent += bool(reached)
        if reached is not None:
            await asyncio.to_thread(mark_deletion_warned, account["userId"], lead=account["lead"])
    if due:
        logger.info("Deletion warnings: %d of %d delivered by DM", sent, len(due))


def _regions_down() -> list:
    """The regions whose maimai DX NET is not answering, where nobody can link again until it is back."""
    return [region for region in SUPPORTED_REGIONS if not _probe_once(region)]


@tasks.loop(hours=1)
async def _expired_account_sweep() -> None:
    from rasmai.storage.db import dev_flags_get, oauth_purge, postpone_account_deletions
    # a sign-in handed to an app is deleted within the hour after it runs out, whether or not anyone asks for another
    try:
        await asyncio.to_thread(oauth_purge)
    except Exception:
        logger.exception("deleting the run-out OAuth sign-ins failed")
    try:
        await sync_commands_if_changed()        # the season may have turned since the last hour
    except Exception:
        logger.exception("checking the slash commands failed")
    # scheduled maintenance is a few hours every day and already inside the allowance: the sweep waits, deadlines stay put
    if any(maintenance_at(region=region).active for region in SUPPORTED_REGIONS):
        return
    # deletions held from the developer page are treated as every region being down: the deadlines move with the hold, so lifting it deletes nobody at once
    held = dev_flags_get()["deletions"] is False
    down = list(SUPPORTED_REGIONS) if held else await asyncio.to_thread(_regions_down)
    if down:
        # an hour down is an hour added to their deadline, and nothing is warned about or deleted until the site is back
        try:
            moved = await asyncio.to_thread(postpone_account_deletions, down, timedelta(hours=1))
            logger.info("%s: %d expired account(s) get an hour more, and no deletion runs",
                        "deletions are held from the developer page" if held else f"maimai DX NET is down in {', '.join(down)}", moved)
        except Exception:
            logger.exception("postponing the deletions while maimai DX NET is down failed")
        return
    # first, so an account another source still reads is off the count before anybody is warned or deleted
    if not await asyncio.to_thread(_note_idle_accounts):
        return
    await _warn_expiring_accounts()
    await asyncio.get_running_loop().run_in_executor(None, _purge_expired_accounts)


def _crawl_wiki_titles() -> None:
    try:
        wiki.wiki_titles()
    except Exception as error:       # a wiki outage costs nothing but the aliases
        logger.info("wiki title crawl skipped: %s", error)


async def setup_hook() -> None:
    asyncio.get_running_loop().set_default_executor(EXECUTOR)
    # importing the module is what registers the slash commands: the decorators run on import and
    # nothing refers to it by name afterwards. It is imported here, next to the sync that needs it,
    # so the tree is never empty at sync time and no tidy-up can mistake it for an unused import.
    import rasmai.bot.commands  # noqa: F401
    await sync_commands_if_changed()


bot.setup_hook = setup_hook


watch = ServerWatch(bot)


history_watch = HistoryWatch(bot, watch)


news_watch = NewsWatch()
lag_watch = LagWatch()


@bot.event
async def on_ready():
    logger.info(
        f"Logged in as {bot.user}: {len(bot.guilds)} server(s) over {bot.shard_count or 1} shard(s); "
        f"up to {MAX_CONCURRENT_SCRAPES} analyses and {MAX_CONCURRENT_RENDERS} renders at once"
    )
    lag_watch.start()
    watch.start()
    history_watch.start()
    news_watch.start()
    await sync_application_emojis(bot)
    if not _chart_db_daily.is_running():
        _chart_db_daily.start()      # on_ready fires again after a reconnect; the loop must not
    if not _status_heartbeat.is_running():
        _status_heartbeat.start()    # the same again: one heartbeat however many times Discord reconnects
    if not _expired_account_sweep.is_running():
        _expired_account_sweep.start()   # accounts left expired past the allowance are deleted; once, not per reconnect
    # the chart table, and then the charts themselves: nothing to do with the wiki, so not behind its switch
    asyncio.get_running_loop().run_in_executor(None, _read_mai_notes_then_simai)
    asyncio.get_running_loop().run_in_executor(None, _warm_game_icons)
    if WIKI_VIDEOS:
        asyncio.get_running_loop().run_in_executor(None, _warm_area_pictures)


RELINK_QUIET = {"login", "delete-account"}      # linking again, or leaving: a reminder to link would only get in the way
# when each person was last told to link again; once a day is enough. shortcut: in memory, so a restart may say it a second time that day
_relink_said: Dict[str, datetime] = {}


def _relink(user_id: str, last_read: str = "") -> Tuple[str, discord.ui.Button]:
    """The one message saying an account needs relinking, with the button to do it. ``user_id`` is whose, for the deletion
    date, which an account another source still reads has none of; ``last_read`` is when the results shown with it were read,
    when there are any."""
    from rasmai.bot.ui.formatting import stamp
    from rasmai.config import PUBLIC_URL
    from rasmai.storage.db import account_deletes_at
    deletes = account_deletes_at(user_id)
    text = ("Your maimai account needs to be relinked, so I can't fetch anything new"
            + (f" - these are from your last read {last_read}" if last_read else "")
            + ". Run `/login` or hit the button below."
            + (f" If it's not relinked by {stamp(datetime.fromisoformat(deletes), 'D')}, everything I've stored for it gets deleted." if deletes else ""))
    return text, discord.ui.Button(label="Link it again", url=f"{PUBLIC_URL}/me/#relink")


def relink_notice(user_id: str, last_read: str = "") -> discord.ui.LayoutView:
    """The relink message as a card, which is what can replace a reply that is one, or be sent on its own."""
    from rasmai.bot.ui import cards
    text, button = _relink(user_id, last_read)
    return cards.notice("", text, buttons=[button])


def relink_told(user_id: str) -> None:
    """Note that this person was just told to relink, so no reminder says it again for a day."""
    _relink_said[user_id] = datetime.now()


def relink_due(user_id: str) -> bool:
    """Whether it is a day since this person was last told to relink."""
    return datetime.now() - _relink_said.get(user_id, datetime.min) >= timedelta(days=1)


@bot.event
async def on_app_command_completion(interaction: discord.Interaction, command: Any) -> None:
    """After a command, a private reminder at most once a day for someone whose maimai sign-in is refused: nothing new is fetched
    until they link again. After /recent, the one offer of the daily read to someone whose sign-in works."""
    from rasmai.storage.db import get_connected_account
    user_id = str(interaction.user.id)
    name = getattr(command, "qualified_name", "")
    if name in RELINK_QUIET or (name != "recent" and not relink_due(user_id)):
        return
    try:
        # without the stored scores: unpacking them after every command, for one date, was most of the work
        account = (await asyncio.to_thread(get_connected_account, user_id, False)) or {}
    except Exception:
        logger.exception("could not check whether %s needs to link again", interaction.user.id)
        return
    try:
        if account.get("sessionExpired"):
            if relink_due(user_id):
                await interaction.followup.send(view=await asyncio.to_thread(relink_notice, user_id), ephemeral=True)
                relink_told(user_id)
        elif name == "recent" and account.get("token"):
            from rasmai.bot.ui.daily_read import offer_daily_read
            await offer_daily_read(interaction)
    except discord.HTTPException:
        pass          # the command never answered, so there is nothing to follow up


@bot.event
async def on_guild_remove(guild: discord.Guild) -> None:
    # A server that removed the bot has no one left to change its switches, and one that adds it
    # back should start from the defaults like any new server.
    from rasmai.storage.db.settings import delete_guild_settings
    from rasmai.bot.commands.news import stop_channel
    from rasmai.storage.db.news import guild_news, remove_guild_news
    try:
        had = await asyncio.to_thread(delete_guild_settings, str(guild.id))
        # its channels follow nothing once the bot is gone, and their webhooks go too: a webhook's own URL deletes it from outside the server
        for channel_id in await asyncio.to_thread(guild_news, str(guild.id)):
            await stop_channel(channel_id)
        await asyncio.to_thread(remove_guild_news, str(guild.id))
    except Exception:
        logger.exception("Could not clear the settings of server %s after leaving it", guild.id)
        return
    logger.info("Left server %s (%s)%s", guild.id, guild.name, "; its settings are cleared" if had else "")
