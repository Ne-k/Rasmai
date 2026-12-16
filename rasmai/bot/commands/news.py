from typing import Dict, Iterable, List, Optional, Set, Union
import asyncio
import logging
import time

import aiohttp
import discord
from rasmai.bot.ui import cards, palette
from discord import app_commands

from rasmai.bot.core import bot, cannot_see_channel, news_watch, server_invite_url
from rasmai.bot.tasks.news import NO_MENTIONS, all_sources, load_sources
from rasmai.bot.ui.views import OwnerOnlyLayout
from rasmai.config import ADMIN_USER_ID, CONTROL_GUILD_ID
from rasmai.scraping import news as feeds
from rasmai.scraping.news import SOURCES, Source
from rasmai.storage.db import (
    add_news_source, add_news_subscription, channel_sources, guild_maimai_only, set_channel_maimai_only, followed_news_keys, followed_news_source_count, guild_news, news_subscription_count,
    news_webhook, remove_news_subscription, replace_channel_webhook,
)

logger = logging.getLogger(__name__)

MAX_PER_SERVER = 10          # channel-and-account pairs one server may follow, so a server cannot make the bot do unbounded work
MAX_HISTORY = 10             # earlier posts of each account that can be sent on subscribing
HISTORY_SPACING = 300        # seconds a server must leave between two requests for earlier posts: each one is a read, a translation and maybe a video
WEBHOOK_NAME = "Rasmai news"
MENU_TIMEOUT = 600           # seconds a menu answers for
CHANNEL_TYPES = [discord.ChannelType.text, discord.ChannelType.news]     # the kinds of channel a webhook can post in
MAX_EXTRA_PER_SERVER = 5     # accounts of its own choosing one server may follow, so a few servers cannot take every one of the MAX_ADDED
LOOKUP_SPACING = 15          # seconds between one person's lookups of an account to add: each is up to three reads of a public Nitter instance
MAX_ADDED = 50               # accounts servers added that the bot reads at once: each X one is a Nitter read every few minutes, and those are public servers
MAX_CHOICES = 25             # what one Discord select can list
ADDED_FULL = "Rasmai already follows as many extra accounts as it can. Ask in the support server if you need one added."

_history_at: Dict[int, float] = {}
_lookup_at: Dict[int, float] = {}

news = app_commands.Group(
    name="news", description="Get maimai news posted in a channel",
    default_permissions=discord.Permissions(manage_webhooks=True),
    # a webhook belongs to a server channel, so no DMs. An app installed to someone's account runs commands in servers it is not in, and
    # there picking a channel answers with a link that adds the bot with the permissions it needs, so the group is offered there too
    allowed_contexts=app_commands.AppCommandContext(guild=True, dm_channel=False, private_channel=False),
    allowed_installs=app_commands.AppInstallationType(guild=True, user=True),
)


def _name(key: str, plain: bool = False) -> str:
    """An account's name; escaped unless ``plain``, since an added account picks its own and markdown would let it pose as a link."""
    source = all_sources().get(key)
    name = source.label if source is not None else key
    return name if plain else discord.utils.escape_markdown(name)


def _names(keys: List[str], plain: bool = False, maimai_only: Iterable[str] = ()) -> str:
    """Account names in the order the picker lists them, so every list of them in a message reads the same way, with those in
    ``maimai_only`` marked as sending only their maimai posts."""
    order = {key: n for n, key in enumerate(all_sources())}
    return ", ".join(_name(key, plain) + (" (maimai only)" if key in maimai_only else "")
                     for key in sorted(keys, key=lambda key: order.get(key, len(order)))) or "nothing"


def _channel_label(guild: discord.Guild, channel_id: str) -> str:
    channel = guild.get_channel(int(channel_id)) if channel_id.isdigit() else None
    return f"#{channel.name}" if channel is not None else "A deleted channel"


async def _reply(interaction: discord.Interaction, text: Optional[str], view: Optional[Union[discord.ui.View, discord.ui.LayoutView]] = None) -> None:
    """Answer only the person who asked, and never let anything in the text ping anyone. A reply that is a card holds its own words, so ``text`` is None."""
    options = {"ephemeral": True, "allowed_mentions": NO_MENTIONS}
    if view is not None:
        options["view"] = view
    words = [text] if text else []
    if interaction.response.is_done():
        await interaction.followup.send(*words, **options)
    else:
        await interaction.response.send_message(*words, **options)


async def _ask_for_permission(interaction: discord.Interaction, channel: discord.TextChannel) -> None:
    """The bot cannot give itself a permission, so say what to do: a fresh invite link for this server, or the permission by hand."""
    button = discord.ui.Button(label="Give Rasmai Manage Webhooks", url=server_invite_url(channel.guild.id, channel.guild.me.guild_permissions))
    await _reply(
        interaction, None,
        cards.notice(
            "",
            f"I need **Manage Webhooks** to post news in {channel.mention}. Either:\n"
            "- Someone with **Manage Server** uses the button below to add me again with it (nothing else changes)\n"
            f"- Or give my role **Manage Webhooks** in Server Settings > Roles, or in {channel.mention}'s permissions\n"
            "Then try again.", buttons=[button]))


async def _webhook_for(channel: discord.TextChannel) -> str:
    """The webhook URL that posts into this channel: the one already made for it when it still works, otherwise a new one.

    :raises discord.Forbidden: When the bot may not manage webhooks there.
    """
    channel_id = str(channel.id)
    existing = await asyncio.to_thread(news_webhook, channel_id)
    if existing:
        try:
            if (await discord.Webhook.from_url(existing, session=news_watch.session).fetch()).channel_id == channel.id:
                return existing
        except (discord.NotFound, discord.Forbidden, ValueError):
            pass            # deleted by hand
        except discord.HTTPException:
            return existing     # Discord is busy or failing, which says nothing about the webhook
    # a channel that follows nobody keeps no rows, so the hook made for it before is found on the channel itself rather than made again
    for hook in await channel.webhooks():
        if hook.name == WEBHOOK_NAME and hook.token and hook.user == channel.guild.me:
            await asyncio.to_thread(replace_channel_webhook, channel_id, hook.url)
            return hook.url
    created = await channel.create_webhook(name=WEBHOOK_NAME, reason="Rasmai news subscription")
    # every row of the channel moves to it, including any sealed under a key this install no longer has, which news_webhook cannot open
    await asyncio.to_thread(replace_channel_webhook, channel_id, created.url)
    return created.url


async def _webhook_or_explain(interaction: discord.Interaction, channel: discord.TextChannel) -> Optional[str]:
    """``_webhook_for``, or None once the person has been told why there is none: the permission, Discord's limit, or Discord itself."""
    try:
        return await _webhook_for(channel)
    except discord.Forbidden:
        await _ask_for_permission(interaction, channel)       # the permission was lost between the check and the call, or a channel rule overrides it
    except discord.HTTPException as error:
        logger.warning("news: making a webhook failed with %s", error.status)
        if error.code == 30007:         # Discord's "maximum number of webhooks reached"
            await _reply(interaction, "That channel already has 15 webhooks, which is Discord's limit. Remove one and try again.")
        else:
            await _reply(interaction, "Discord wouldn't let me make a webhook there - try again in a minute.")
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        logger.warning("news: making a webhook failed with %s", type(error).__name__)
        await _reply(interaction, "Couldn't reach Discord - try again in a minute.")
    return None


def _refusal(interaction: discord.Interaction, channel: discord.TextChannel) -> str:
    """Why this person may not do this in this channel, or an empty string."""
    if channel.guild.id != interaction.guild_id:
        return "Pick a channel in this server."
    if not channel.permissions_for(interaction.user).manage_webhooks:      # type: ignore[arg-type]
        return f"You need **Manage Webhooks** in {channel.mention} to do that. Ask a server admin to give it to you (Server Settings > Roles, or that channel's permissions)."
    return ""


async def _refusal_for(interaction: discord.Interaction, guild: Optional[discord.Guild], channel: Optional[discord.TextChannel], channel_id: str) -> str:
    """``_refusal`` for a channel that may not be in the bot's view: one it cannot find is looked up, or anybody with Manage Webhooks in
    some channel could stop the news of one they have no say over. A deleted one has nobody to ask, and only its rows are left."""
    if channel is not None:
        return _refusal(interaction, channel)
    try:
        found = await guild.fetch_channel(int(channel_id)) if guild is not None else None
    except discord.NotFound:
        return ""
    except (discord.HTTPException, ValueError):
        found = None            # it exists but the bot cannot read it: only the server-wide right will do
    if found is not None:
        return _refusal(interaction, found)
    rights = getattr(interaction.user, "guild_permissions", None)
    return "" if rights is not None and rights.manage_webhooks else "I can't see that channel, so I can't check your access to it. You need **Manage Webhooks** for the whole server to change it. Ask a server admin."


async def _drop_webhook(url: Optional[str]) -> None:
    """Delete the webhook a channel was sent news through, now that nothing is left to send there."""
    if url:
        try:
            await discord.Webhook.from_url(url, session=news_watch.session).delete()
        except (discord.HTTPException, ValueError, aiohttp.ClientError, asyncio.TimeoutError):
            pass


async def save_channel(interaction: discord.Interaction, channel: discord.TextChannel, wanted: List[str], previous: int = 0,
                       added: Optional[Dict[str, Source]] = None) -> Optional[str]:
    """Make a channel follow exactly these accounts: start the new ones, stop the ones left out.

    ``added`` holds the accounts typed into the menu, which are kept only once a channel follows them.
    Returns what changed, to show; None when it could not be done, which has been explained to the person already.
    """
    refused = _refusal(interaction, channel)
    if refused:
        await _reply(interaction, refused)
        return None
    guild_id, channel_id = str(interaction.guild_id), str(channel.id)
    already = await asyncio.to_thread(channel_sources, channel_id)
    fresh = [key for key in wanted if key not in already]
    dropped = [key for key in already if key not in wanted]
    if not fresh and not dropped:
        return f"Nothing changed - {channel.mention} already gets {_names(already)}."
    if fresh:
        if not channel.permissions_for(channel.guild.me).manage_webhooks:
            await _ask_for_permission(interaction, channel)
            return None
        wait = HISTORY_SPACING - (time.monotonic() - _history_at.get(interaction.guild_id or 0, float("-inf")))
        if previous and wait > 0:
            await _reply(interaction, f"This server asked for earlier posts a moment ago. Try again in {int(wait // 60) + 1} min, or leave `previous` out.")
            return None
        if await asyncio.to_thread(news_subscription_count, guild_id) - len(dropped) + len(fresh) > MAX_PER_SERVER:
            await _reply(interaction, f"A server can follow up to {MAX_PER_SERVER} accounts across all its channels. Untick some here or in another channel first.")
            return None
        # checked again here: the check on adding counts only saved accounts, and many menus can be adding at once
        followed = await asyncio.to_thread(followed_news_keys)
        extra = [key for key in fresh if key not in SOURCES and key not in followed]
        elsewhere = await asyncio.to_thread(guild_news, guild_id)
        own = {key for cid, keys in elsewhere.items() if cid != channel_id for key in keys if key not in SOURCES} | {key for key in wanted if key not in SOURCES}
        if len(own) > MAX_EXTRA_PER_SERVER:
            await _reply(interaction, f"A server can follow up to {MAX_EXTRA_PER_SERVER} accounts of its own choosing. Stop one before adding another.")
            return None
        if extra and await asyncio.to_thread(followed_news_source_count) + len(extra) > MAX_ADDED:
            await _reply(interaction, ADDED_FULL)
            return None
        url = await _webhook_or_explain(interaction, channel)
        if url is None:
            return None
        for key in fresh:
            if added and key in added:
                source = added[key]
                await asyncio.to_thread(add_news_source, key, source.platform, source.handle, source.did, source.label)
            # a new one starts with the account's own default: only maimai posts for an account that covers other games too
            await asyncio.to_thread(add_news_subscription, guild_id, channel_id, key, url, getattr(all_sources().get(key), "maimai_only", False))
        await asyncio.to_thread(load_sources)
    gone = await asyncio.to_thread(news_webhook, channel_id) if not wanted else None       # nothing left to send there, so its webhook goes too
    for key in dropped:
        await asyncio.to_thread(remove_news_subscription, channel_id, key)
    await _drop_webhook(gone)
    lines = []
    if fresh:
        lines.append(f"{channel.mention} now gets {_names(fresh)}.")
    if dropped:
        lines.append(f"{channel.mention} no longer gets {_names(dropped)}.")
    if fresh and previous:
        _history_at[interaction.guild_id or 0] = time.monotonic()
        news_watch.spawn(news_watch.history(channel_id, url, fresh, previous))
        lines.append(f"Sending the last {previous} post(s) from each now.")
        filtered = [key for key in fresh if getattr(all_sources().get(key), "maimai_only", False)]
        if filtered:
            lines[-1] += f" For {_names(filtered)} that's only the maimai ones, same as what gets posted from now on."
    return "\n".join(lines)


async def stop_channel(channel_id: str) -> int:
    """Stop everything a channel follows and delete the webhook it came through; returns how many accounts it was."""
    url = await asyncio.to_thread(news_webhook, channel_id)
    removed = await asyncio.to_thread(remove_news_subscription, channel_id)
    await _drop_webhook(url)
    return removed


class AddAccount(discord.ui.Modal, title="Add an account"):
    """The box an account is typed into: a Bluesky handle, an X username, or a link to either."""

    account = discord.ui.TextInput(label="Bluesky handle or X username", placeholder="someone.bsky.social or @someone", max_length=200)

    def __init__(self, menu: "SubscribeMenu"):
        super().__init__(timeout=MENU_TIMEOUT)
        self.menu = menu

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.menu.add_account(interaction, self.account.value)


class TestPosts(discord.ui.Modal, title="Send test posts"):
    """How many of an account's latest posts to send as a test."""

    count = discord.ui.TextInput(label=f"How many of its latest posts (1-{MAX_HISTORY})", default="1", min_length=1, max_length=2)

    def __init__(self, menu: "SubscribeMenu", key: str):
        super().__init__(timeout=MENU_TIMEOUT)
        self.menu, self.key = menu, key

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.menu.send_test(interaction, self.key, self.count.value)


class MaimaiOnly(OwnerOnlyLayout):
    """Which of a channel's accounts send it only their posts about maimai, applied as soon as they are picked."""

    def __init__(self, menu: "SubscribeMenu"):
        super().__init__(menu.owner_id, timeout=MENU_TIMEOUT)
        self.menu = menu
        on = menu.filtered.get(str(menu.channel.id), set()) if menu.channel is not None else set()
        self.pick = discord.ui.Select(placeholder="Only maimai posts from...", min_values=0, max_values=max(1, len(menu.current)),
                                      options=[discord.SelectOption(label=_name(key, plain=True)[:100], value=key, default=key in on) for key in menu.current[:MAX_CHOICES]])
        self.pick.callback = self.choose
        self.said = discord.ui.TextDisplay(f"Pick the accounts that should send {menu.channel.mention} only their posts about maimai.")
        self.add_item(cards.controls(discord.ui.Container(self.said, accent_colour=palette.LOOKUP), self.pick))

    async def choose(self, interaction: discord.Interaction) -> None:
        menu, channel = self.menu, self.menu.channel
        refused = _refusal(interaction, channel) if channel is not None else "Pick a channel first."
        if refused:
            await _reply(interaction, refused)
            return
        chosen = [key for key in self.pick.values if key in menu.current]
        for option in self.pick.options:
            option.default = option.value in chosen
        await asyncio.to_thread(set_channel_maimai_only, str(channel.id), chosen)
        await menu.reload()
        text = (f"{channel.mention} now gets only the maimai posts from {_names(chosen)}, and everything from the rest."
                if chosen else f"{channel.mention} now gets every post from all its accounts.")
        self.said.content = text
        await interaction.response.edit_message(view=self, allowed_mentions=NO_MENTIONS)
        if menu.message is not None:
            menu.draw()
            try:
                await menu.message.edit(view=menu)       # the menu's list shows the change too
            except discord.HTTPException:
                pass


class SubscribeMenu(OwnerOnlyLayout):
    """Where the news goes and from which accounts: a channel, the accounts ticked for it, and Save.

    Picking a channel that already gets news ticks what it follows, so this is also where accounts are switched on and off.
    Besides the built-in accounts it lists the ones this server added, and any typed in with "Add an account";
    the last picker removes an added account from every channel here.
    """

    INTRO = "Pick a channel, tick the accounts you want posted there, then hit **Save**. Untick one to stop it."

    def __init__(self, owner_id: int, guild_id: int, following: Dict[str, List[str]], previous: int = 0):
        super().__init__(owner_id, timeout=MENU_TIMEOUT)
        self.guild_id, self.following, self.previous = guild_id, following, previous
        self.channel: Optional[discord.TextChannel] = None
        self.current: List[str] = []
        self.added: Dict[str, Source] = {}      # typed in here and not followed by any channel yet
        self.filtered: Dict[str, Set[str]] = {}     # for each channel here, the accounts it gets only the maimai posts of
        self.where = discord.ui.ChannelSelect(placeholder="Pick a channel", channel_types=CHANNEL_TYPES)
        self.which = discord.ui.Select(placeholder="Pick the accounts", min_values=0)
        self.save = discord.ui.Button(label="Save", style=discord.ButtonStyle.success, disabled=True)
        self.test = discord.ui.Select(placeholder="Send a test post from...", disabled=True)
        self.add = discord.ui.Button(label="Add an account", style=discord.ButtonStyle.secondary)
        self.only = discord.ui.Button(label="Maimai posts only...", style=discord.ButtonStyle.secondary, disabled=True)
        self.only.callback = self.open_only
        self.drop = discord.ui.Select(placeholder="Remove an added account")
        self.where.callback, self.which.callback, self.save.callback, self.test.callback = self.pick_channel, self.pick_accounts, self.submit, self.pick_test
        self.add.callback, self.drop.callback = self.open_add, self.remove_account
        self.said, self.now = discord.ui.TextDisplay("## News"), discord.ui.TextDisplay("**Getting news now**")
        box = cards.add(discord.ui.Container(accent_colour=palette.LOOKUP), self.said, discord.ui.Separator(), self.now)
        cards.footer(box, f"Bluesky posts show up within a minute and X posts within about 5. They come through a webhook called \"{WEBHOOK_NAME}\".")
        self.add_item(cards.controls(box, self.where, self.which, self.save, self.add, self.only, self.drop, self.test))
        self._fill(set(SOURCES))
        self.draw()

    def choices(self) -> Dict[str, Source]:
        """The accounts the picker lists: the built-in ones, the ones a channel here follows, and the ones typed in here."""
        known = all_sources()
        here = {key: known[key] for keys in self.following.values() for key in keys if key in known}
        return {**SOURCES, **here, **self.added}

    def _fill(self, ticked: set) -> None:
        self.which.options = [discord.SelectOption(label=source.label[:100], value=key, default=key in ticked)
                              for key, source in list(self.choices().items())[:MAX_CHOICES]]
        self.which.max_values = len(self.which.options)
        self.add.disabled = len(self.which.options) >= MAX_CHOICES
        extra = [(key, source) for key, source in self.choices().items() if key not in SOURCES][:MAX_CHOICES]
        self.drop.options = [discord.SelectOption(label=source.label[:100], value=key) for key, source in extra] \
            or [discord.SelectOption(label="No added accounts", value="none")]      # a select needs one, even greyed out
        self.drop.disabled = not extra
        # an account typed in but not saved has no feed the bot reads yet, so it has nothing to test with
        self.test.options = [discord.SelectOption(label=source.label[:100], value=key)
                             for key, source in list(self.choices().items())[:MAX_CHOICES] if key not in self.added]

    @property
    def ticked(self) -> List[str]:
        return [option.value for option in self.which.options if option.default]

    def draw(self, note: str = "") -> None:
        """Write the card's words again from what the menu holds, with ``note`` under them."""
        lines = [self.INTRO]
        # what a channel gets is in the list below and in the ticks, so it is only said here when there is nothing to list
        if self.channel is not None and not self.current:
            lines.append(f"\n{self.channel.mention} doesn't get any news yet.")
        if note:
            lines.append("\n" + note)
        self.said.content = "## News\n" + "\n".join(lines)
        where = [f"<#{cid}>: {_names(keys, maimai_only=self.filtered.get(cid, set()))}" for cid, keys in self.following.items()]
        self.now.content = "**Getting news now**\n" + ("\n".join(where)[:1024] if where else "No channels yet.")

    async def pick_channel(self, interaction: discord.Interaction) -> None:
        chosen = self.where.values[0]
        channel = interaction.guild.get_channel(chosen.id) if interaction.guild is not None else None
        if channel is None:
            # the picker lists every text channel the person can see, and the bot may not see this one
            message, view = cannot_see_channel(interaction, getattr(chosen, "mention", "that channel"))
            await _reply(interaction, message, view)
            return
        self.where.default_values = [discord.Object(id=channel.id)]       # it stays shown as picked when the message is redrawn
        await self.show(interaction, channel)

    async def show(self, interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        """Open a channel in the menu: tick what it gets, and let it be saved and tested."""
        self.channel = channel
        self.current = await asyncio.to_thread(channel_sources, str(channel.id))
        self._fill(set(self.current) or set(SOURCES))       # a channel that gets nothing yet starts with every built-in account ticked
        self.save.disabled = False
        self.test.disabled = self.only.disabled = not self.current
        self.draw()
        await interaction.response.edit_message(view=self)

    async def pick_accounts(self, interaction: discord.Interaction) -> None:
        chosen = set(self.which.values)
        for option in self.which.options:
            option.default = option.value in chosen       # kept, so the ticks survive the message being redrawn
        await interaction.response.defer()

    async def submit(self, interaction: discord.Interaction) -> None:
        if self.channel is None:
            await _reply(interaction, "Pick a channel first.")
            return
        await interaction.response.defer()
        done = await save_channel(interaction, self.channel, self.ticked, self.previous, self.added)
        if done is None:
            return
        self.current = await asyncio.to_thread(channel_sources, str(self.channel.id))
        await self.reload()
        self.added = {key: source for key, source in self.added.items() if key not in all_sources()}
        self._fill(set(self.ticked))
        self.test.disabled = self.only.disabled = not self.current
        self.draw(done)
        await cards.edit(interaction, [], self)

    async def reload(self) -> None:
        """Read again which channels here get news, from what, and which of it only about maimai."""
        self.following = await asyncio.to_thread(guild_news, str(self.guild_id))
        self.filtered = await asyncio.to_thread(guild_maimai_only, str(self.guild_id))

    async def open_only(self, interaction: discord.Interaction) -> None:
        if self.channel is None or not self.current:
            await _reply(interaction, "Save a channel with at least one account first.")
            return
        await _reply(interaction, None, MaimaiOnly(self))

    async def open_add(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(AddAccount(self))

    async def add_account(self, interaction: discord.Interaction, text: str) -> None:
        """Look up an account someone typed and list it, ticked; Save then starts it in the picked channel."""
        wait = LOOKUP_SPACING - (time.monotonic() - _lookup_at.get(interaction.user.id, float("-inf")))
        if wait > 0:
            await _reply(interaction, f"One lookup at a time - try again in {int(wait) + 1}s.")
            return
        if len(_lookup_at) > 1000:
            _lookup_at.clear()
        _lookup_at[interaction.user.id] = time.monotonic()
        await interaction.response.defer()
        try:
            source = await feeds.find_account(news_watch.session, text)
        except Exception:
            logger.exception("news: looking up an account failed")
            source = None
        if source is None:
            await _reply(interaction, "Couldn't find that account. A Bluesky handle looks like `someone.bsky.social`, an X username like `@someone`, "
                                      "and a private X account can't be followed.")
            return
        # an account the bot already has goes by its existing key, so it is read once however it was typed
        same = next((key for key, known in all_sources().items() if known.platform == source.platform
                     and ((source.did and known.did == source.did) or known.handle.lower() == source.handle.lower())), None)
        if same is None and await asyncio.to_thread(followed_news_source_count) >= MAX_ADDED:
            await _reply(interaction, ADDED_FULL)
            return
        key = same or source.key
        if key not in self.choices():
            self.added[key] = source
        self._fill(set(self.ticked) | {key})
        if key not in {option.value for option in self.which.options}:
            await _reply(interaction, "The list is full - untick and remove some accounts first.")
            return
        where = self.channel.mention if self.channel is not None else "the channel you pick"
        note = f"Added **{_name(key) if same else discord.utils.escape_markdown(source.label)}** and ticked it. Hit **Save** to start it in {where}."
        self.draw(note)
        await cards.edit(interaction, [], self)

    async def remove_account(self, interaction: discord.Interaction) -> None:
        """Stop an added account in every channel here that gets it, or drop it from the list when no channel does yet."""
        key = self.drop.values[0]
        await interaction.response.defer()
        # read again: the menu may have been open for minutes, and another manager may have changed what a channel gets since
        await self.reload()
        source = self.choices().get(key)
        if source is None or key in SOURCES:
            self._fill(set(self.ticked))
            self.draw("Nothing to remove - no channel here gets that account any more.")
            await cards.edit(interaction, [], self)
            return
        removed, refused = [], []
        for channel_id, keys in self.following.items():
            if key not in keys:
                continue
            channel = interaction.guild.get_channel(int(channel_id)) if interaction.guild is not None else None
            if await _refusal_for(interaction, interaction.guild, channel, channel_id):
                refused.append(f"<#{channel_id}>")
                continue
            if keys == [key]:
                await stop_channel(channel_id)      # it was all the channel got, so its webhook goes too
            else:
                await asyncio.to_thread(remove_news_subscription, channel_id, key)
            removed.append(f"<#{channel_id}>")
        self.added.pop(key, None)
        await self.reload()
        if self.channel is not None:
            self.current = await asyncio.to_thread(channel_sources, str(self.channel.id))
            self.test.disabled = self.only.disabled = not self.current
        self._fill({k for k in self.ticked if k != key or k in self.current})
        note = f"Removed **{discord.utils.escape_markdown(source.label)}**" + (f" from {', '.join(removed)}" if removed else "") + "." + \
               (f" You need **Manage Webhooks** in {', '.join(refused)} to remove it there." if refused else "")
        self.draw(note)
        await cards.edit(interaction, [], self)

    async def pick_test(self, interaction: discord.Interaction) -> None:
        """Ask how many posts to send from the account picked."""
        await interaction.response.send_modal(TestPosts(self, self.test.values[0] if self.test.values else ""))

    async def send_test(self, interaction: discord.Interaction, key: str, count: str = "1") -> None:
        """Send the channel the latest posts of an account, to see it working, or how an account's posts look, without waiting for news."""
        await interaction.response.edit_message(view=self)      # redrawn, so the picker is empty again and the same account can be picked twice
        amount = int(count) if count.strip().isdecimal() else 0      # isdigit() also passes ² and ①, which int() refuses
        if not 1 <= amount <= MAX_HISTORY:
            await _reply(interaction, f"Type a number from 1 to {MAX_HISTORY}.")
            return
        if self.channel is None or not self.current:
            await _reply(interaction, "Save a channel with at least one account first.")
            return
        if key not in self.choices() or key in self.added:
            await _reply(interaction, "Hit **Save** with that account ticked first, then try again.")
            return
        refused = _refusal(interaction, self.channel)
        if refused:
            await _reply(interaction, refused)
            return
        # it costs what earlier posts cost, a read, a translation and maybe a video, so it shares their wait
        wait = HISTORY_SPACING - (time.monotonic() - _history_at.get(self.guild_id, float("-inf")))
        if wait > 0:
            await _reply(interaction, f"This server asked for a post a moment ago. Try again in {int(wait // 60) + 1} min.")
            return
        channel_id = str(self.channel.id)
        url = await asyncio.to_thread(news_webhook, channel_id)
        if not url:
            await _reply(interaction, f"{self.channel.mention}'s webhook is gone - hit **Save** to make a new one.")
            return
        _history_at[self.guild_id] = time.monotonic()
        news_watch.spawn(news_watch.history(channel_id, url, [key], amount))
        what = f"latest {_name(key)} post" if amount == 1 else f"latest {amount} {_name(key)} posts"
        await _reply(interaction, f"Sending the {what} to {self.channel.mention} so you can see how it looks. It can take a moment.")


class UnsubscribeMenu(OwnerOnlyLayout):
    """Every channel here that gets news and from what, with a picker of channels to stop it in."""

    def __init__(self, owner_id: int, guild: discord.Guild, following: Dict[str, List[str]]):
        super().__init__(owner_id, timeout=MENU_TIMEOUT)
        self.guild, self.following = guild, following
        self.which = discord.ui.Select(placeholder="Pick the channels to stop")
        self.stop_button = discord.ui.Button(label="Stop news", style=discord.ButtonStyle.danger, disabled=True)
        self.which.callback, self.stop_button.callback = self.pick, self.submit
        self.said = discord.ui.TextDisplay("## News in this server")
        self.add_item(cards.controls(discord.ui.Container(self.said, accent_colour=palette.LOOKUP), self.which, self.stop_button))
        self._fill()
        self.draw()

    def _fill(self) -> None:
        self.which.options = [discord.SelectOption(label=_channel_label(self.guild, cid)[:100], value=cid, description=_names(keys, plain=True)[:100])
                              for cid, keys in list(self.following.items())[:25]]
        self.which.max_values = max(1, len(self.which.options))
        self.which.disabled = self.stop_button.disabled = not self.which.options
        if not self.which.options:
            self.which.options = [discord.SelectOption(label="Nothing left", value="none")]       # a select needs one, even greyed out

    def draw(self, note: str = "") -> None:
        """Write the card's words again from the channels the menu holds, with ``note`` under them."""
        if self.following:
            lines = [f"<#{cid}>: {_names(keys)}" for cid, keys in self.following.items()]
            lines.append("\nPick the channels to stop. To turn single accounts on or off, use `/news subscribe` and pick the channel.")
        else:
            lines = ["No channels here get news right now. Use `/news subscribe` to set one up."]
        if note:
            lines.append("\n" + note)
        self.said.content = "## News in this server\n" + "\n".join(lines)

    async def pick(self, interaction: discord.Interaction) -> None:
        chosen = set(self.which.values)
        for option in self.which.options:
            option.default = option.value in chosen
        self.stop_button.disabled = not chosen
        await interaction.response.edit_message(view=self)

    async def submit(self, interaction: discord.Interaction) -> None:
        chosen = [option.value for option in self.which.options if option.default and option.value in self.following]
        await interaction.response.defer()
        stopped, refused = [], []
        for channel_id in chosen:
            channel = self.guild.get_channel(int(channel_id))
            if await _refusal_for(interaction, self.guild, channel, channel_id):
                refused.append(f"<#{channel_id}>")
                continue
            await stop_channel(channel_id)
            stopped.append(f"<#{channel_id}>")
        self.following = await asyncio.to_thread(guild_news, str(self.guild.id))
        self._fill()
        note = (f"Stopped news in {', '.join(stopped)}." if stopped else "") + \
               (f" You need **Manage Webhooks** in {', '.join(refused)} to stop it there." if refused else "")
        self.draw(note.strip())
        await cards.edit(interaction, [], self)


# the group's default permission is only where Discord starts: a server can let anyone run the commands in its settings, so it is checked here too
@news.command(name="subscribe", description="Pick a channel and which accounts post maimai news there")
@app_commands.checks.has_permissions(manage_webhooks=True)
@app_commands.describe(previous=f"Earlier posts to send from each newly ticked account, up to {MAX_HISTORY} (default 0)")
async def subscribe(interaction: discord.Interaction, previous: app_commands.Range[int, 0, MAX_HISTORY] = 0):
    await asyncio.to_thread(load_sources)
    following = await asyncio.to_thread(guild_news, str(interaction.guild_id))
    menu = SubscribeMenu(interaction.user.id, interaction.guild_id or 0, following, previous)
    menu.filtered = await asyncio.to_thread(guild_maimai_only, str(interaction.guild_id))
    menu.draw()
    await interaction.response.send_message(view=menu, ephemeral=True, allowed_mentions=NO_MENTIONS)
    menu.message = await interaction.original_response()


@news.command(name="unsubscribe", description="See which channels get maimai news and stop them")
@app_commands.checks.has_permissions(manage_webhooks=True)
async def unsubscribe(interaction: discord.Interaction):
    await asyncio.to_thread(load_sources)
    following = await asyncio.to_thread(guild_news, str(interaction.guild_id))
    if not following or interaction.guild is None:
        await _reply(interaction, "No channels here get news right now. Use `/news subscribe` to set one up.")
        return
    menu = UnsubscribeMenu(interaction.user.id, interaction.guild, following)
    await interaction.response.send_message(view=menu, ephemeral=True, allowed_mentions=NO_MENTIONS)
    menu.message = await interaction.original_response()


# the owner's own: a post from any account, sent to the channel it is run in as news. Registered against the control server
# like /notice, so it is in that server's picker alone; with no server set it falls back to global, and the admin check still decides
_SCOPE = {"guilds": [discord.Object(id=CONTROL_GUILD_ID)]} if CONTROL_GUILD_ID else {}
if ADMIN_USER_ID and not CONTROL_GUILD_ID:
    logger.info("MAIMAI_CONTROL_GUILD_ID is not set, so /news-post is registered globally; only MAIMAI_ADMIN_ID can run it")


@app_commands.describe(link="The post's address, from Share > Copy link")
async def news_post(interaction: discord.Interaction, link: str):
    # a guild command is invisible outside its server, but a user-installed bot carries it into DMs, so this line decides who may run it
    if not ADMIN_USER_ID or str(interaction.user.id) != ADMIN_USER_ID:
        await _reply(interaction, "That command is not yours to run.")
        return
    channel = interaction.channel
    if interaction.guild is None or getattr(channel, "type", None) not in CHANNEL_TYPES:
        await _reply(interaction, "Run this in a server text channel.")
        return
    refused = _refusal(interaction, channel)      # type: ignore[arg-type]
    if refused:
        await _reply(interaction, refused)
        return
    if not channel.permissions_for(channel.guild.me).manage_webhooks:      # type: ignore[union-attr]
        await _ask_for_permission(interaction, channel)      # type: ignore[arg-type]
        return
    # not spaced like test posts: a thread is two or three links in a row, and the reads are the owner's own machine's
    await interaction.response.defer(ephemeral=True)        # reading the post takes seconds, more with a video
    url = await _webhook_or_explain(interaction, channel)      # type: ignore[arg-type]
    if url is None:
        return
    problem = await news_watch.post_link(str(channel.id), url, link)      # type: ignore[union-attr]
    await _reply(interaction, problem or f"Posted to {channel.mention}. The translation follows in a moment if it's in Japanese.")      # type: ignore[union-attr]


if ADMIN_USER_ID:
    news_post = bot.tree.command(name="news-post", description="Send one X or Bluesky post to this channel as a news card", **_SCOPE)(news_post)

bot.tree.add_command(news)
