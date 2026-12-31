from contextvars import ContextVar
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Set
import asyncio
import logging
import discord

from rasmai.bot.state.cache import VIEWING, cache_get
from rasmai.bot.state.forget import forget_user
from rasmai.bot.ui import cards, palette
from rasmai.config import REGION_NAMES, get_public_base_url
from rasmai.storage.db import delete_connected_account, get_connected_account
from rasmai.security import LOGIN_CODE_TTL, public_reason

logger = logging.getLogger(__name__)


# The command being answered, for the views made while answering it. The gate sets it as a command starts and a view's own
# check as one of its buttons is pressed; each runs in the task that then builds the reply, so every view made there reads it.
COMMAND: ContextVar[str] = ContextVar("rasmai_command", default="")

# Presses one person may have running at once, over every message of theirs. A press can draw an image and the whole bot
# shares a few render slots, so without a limit one person pressing fast holds all of them. Two, so a long score read
# started from a button does not lock the rest of their buttons.
PRESSES_AT_ONCE = 2
_pressing: Dict[int, Set["asyncio.Task[Any]"]] = {}


def _press_done(user_id: int, task: "asyncio.Task[Any]") -> None:
    running = _pressing.get(user_id)
    if running is not None:
        running.discard(task)
        if not running:
            del _pressing[user_id]


class OwnerOnlyLayout(cards.Reply):
    """A reply that is a card, its buttons and menus answering only to the user who ran the command.

    A subclass makes its controls, puts them in the card with ``cards.controls`` or beside a row as its accessory, and adds
    the card to itself; a button is checked against the owner wherever in the card it sits."""

    def __init__(self, owner_id: int, *, timeout: Optional[float]):
        super().__init__(timeout=timeout)
        self.owner_id = owner_id
        self.command, self.server = COMMAND.get(), VIEWING.get()
        self.message: Optional[discord.Message] = None

    def disable(self) -> None:
        """Grey out every button and menu, wherever in a card it sits."""
        for item in self.walk_children():
            if hasattr(item, "disabled"):
                item.disabled = True

    async def on_timeout(self) -> None:
        """Grey the components out once they stop answering, so a dead button never looks live."""
        self.disable()
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        """A button or menu that broke: reported, and the person told so with the id, rather than Discord's "interaction failed"."""
        from rasmai.bot.core import command_context, interaction_gone, tell_it_is_ready
        from rasmai.config import support_line
        from rasmai.errors import report
        if interaction_gone(error):
            await tell_it_is_ready(interaction)         # a late reply, not a broken button
            return
        context = await command_context(interaction)
        context["Component"] = f"{type(item).__name__} {getattr(item, 'label', None) or getattr(item, 'placeholder', None) or ''} in {type(self).__name__}"
        error_id = report(error, "A button or menu failed", context)
        text = f"Something went wrong with that.\n{support_line(error_id)}"
        try:
            if interaction.response.is_done():
                await interaction.followup.send(text, ephemeral=True)
            else:
                await interaction.response.send_message(text, ephemeral=True)
        except discord.HTTPException:
            pass

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Those buttons belong to someone else - run the command to get your own.", ephemeral=True
            )
            return False
        from rasmai.bot.commands.dev import turned_away
        COMMAND.set(self.command)       # what this press draws is the same command's reply, about the same server's scores
        VIEWING.set(self.server)
        if await turned_away(interaction, self.command):
            return False
        # discord.py runs this check and the button's callback in one task, so the press is over when that task is
        task, user_id = asyncio.current_task(), interaction.user.id
        running = _pressing.setdefault(user_id, set())
        if task not in running:
            if len(running) >= PRESSES_AT_ONCE:
                await interaction.response.send_message("Still working on your last press - give it a moment.", ephemeral=True)
                return False
            running.add(task)
            task.add_done_callback(lambda done: _press_done(user_id, done))
        cards.PRESSED.set(self)
        return True


class Expired(Exception):
    """The analysis behind a message is no longer held; the command has to be run again."""


class PagedLayout(OwnerOnlyLayout):
    """A card whose list spans pages; `draw(page)` builds the page asked for. `pager` holds Prev, the page shown and Next, or
    nothing when there is one page; the builder puts them in the card with ``cards.controls(box, *view.pager)`` and adds the
    card to the view."""

    def __init__(self, owner_id: int, page: int, pages: int, draw: Callable[[int], Awaitable[Any]], timeout: float = 600):
        super().__init__(owner_id, timeout=timeout)
        self.pager = self._pager(page, pages, draw)

    def _pager(self, page: int, pages: int, draw: Callable[[int], Awaitable[Any]]) -> List[discord.ui.Button]:
        """The three buttons, or none when there is one page, so a subclass can add its own components either way."""
        self.page, self.pages, self.draw = page, pages, draw
        if pages <= 1:
            return []
        prev_button = discord.ui.Button(label="Prev", style=discord.ButtonStyle.secondary, disabled=page <= 0)
        prev_button.callback = self._mover(-1)
        next_button = discord.ui.Button(label="Next", style=discord.ButtonStyle.secondary, disabled=page >= pages - 1)
        next_button.callback = self._mover(1)
        return [prev_button, discord.ui.Button(label=f"page {page + 1} of {pages}", style=discord.ButtonStyle.secondary, disabled=True), next_button]

    def _mover(self, delta: int):
        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            try:
                _, files, view = await self.draw(max(0, min(self.page + delta, self.pages - 1)))
            except Expired:
                await interaction.followup.send("Those results have expired - run the command again.", ephemeral=True)
                return
            except Exception as error:
                logger.exception("page turn failed")
                await interaction.followup.send(f"Couldn't turn the page: {public_reason(error)}", ephemeral=True)
                return
            await cards.edit(interaction, files, view)
        return callback


def paged_card(box: discord.ui.Container, owner_id: Optional[int], page: int, pages: int, draw: Callable[[int], Awaitable[Any]]) -> discord.ui.LayoutView:
    """The view a paged card is sent in: with Prev and Next under it for its owner, and with none when it is one page or
    was built for nobody to press, such as a picture for the site.

    :param box: The page's card, complete but for the page buttons.
    :type box: discord.ui.Container
    :param owner_id: The Discord user the buttons answer to, or None.
    :type owner_id: Optional[int]
    :param draw: Builds the reply for a page: ``draw(page)``.
    :rtype: discord.ui.LayoutView
    """
    if owner_id is None or pages <= 1:
        return cards.wrap(box)
    view = PagedLayout(owner_id, page, pages, draw)
    return view.add_item(cards.controls(box, *view.pager))


def from_cache(owner_id: int, build: Callable[..., Awaitable[Any]]) -> Callable[[int], Awaitable[Any]]:
    """A page drawer over the owner's analysis, fetched again at every turn: ``build(cached, page)``.

    :param owner_id: The Discord user the components answer to.
    :type owner_id: int
    :param build: Builds the reply for one page.
    """
    async def draw(page: int):
        cached = cache_get(str(owner_id))
        if cached is None:
            raise Expired()
        return await build(cached, page)
    return draw


class LoginView(OwnerOnlyLayout):
    """The login card and the buttons in it. Where the card has a page a way of linking, a button a way shows its page, and the
    link beside it opens the setup page on that same way.

    The pages are shown in this one view rather than each drawing a new one: the watcher and the timeout hold on to it."""

    # a page's own button, its link to the setup page and what that page is told to open, in the order of the card's pages
    WAYS = (("Approve in the extension", "Link with the extension", "extension"), ("By hand", "Open setup", "hand"))
    EXPIRED = "This link has expired. Run `/login` for a new one."

    def __init__(self, owner_id: int, connect_url: str, region: str = "intl", pages: Sequence[Sequence[str]] = (), intro: Optional[str] = None):
        super().__init__(owner_id, timeout=LOGIN_CODE_TTL.total_seconds())
        self.pages, self.page, self.intro = list(pages), 0, intro
        self.connect_url, self.region = connect_url, region
        self._draw()

    def _draw(self, expired: bool = False) -> None:
        """The card for the page shown with its buttons, or once the link has expired, the words saying so over the buttons greyed out."""
        self.clear_items()
        box = discord.ui.Container(accent_colour=palette.WAIT)
        if expired:
            cards.add(box, self.EXPIRED)
        else:
            *said, last = self.pages[self.page]
            cards.footer(cards.add(box, *said), last)
        several = len(self.pages) == len(self.WAYS)
        links = []
        if self.region != "jp":
            # a Japan account is linked with its SEGA ID on the setup page itself, with no gateway to sign in at first
            from rasmai.web.links import GATEWAY_LOGIN
            links.append(discord.ui.Button(label="Sign in at the gateway", url=GATEWAY_LOGIN))
        _name, label, way = self.WAYS[self.page] if several else ("", "Open setup", "")
        links.append(discord.ui.Button(label=label, url=self.connect_url + (f"&way={way}" if way else "")))
        check = discord.ui.Button(label="Check connection", style=discord.ButtonStyle.success)
        check.callback = self._check
        cards.controls(box, *links, check)
        ways = []
        if several:
            for at, (name, _label, _way) in enumerate(self.WAYS):
                # the way shown is the one that cannot be pressed
                button = discord.ui.Button(label=name, disabled=at == self.page,
                                           style=discord.ButtonStyle.primary if at == self.page else discord.ButtonStyle.secondary)
                button.callback = self._show(at)
                ways.append(button)
        cards.controls(box, *ways)
        # the line saying why the card came stands above it, as the message's words stood above the embed
        cards.add(self, None if expired else self.intro, box)
        if expired:
            self.disable()

    def _show(self, at: int):
        async def callback(interaction: discord.Interaction) -> None:
            self.page = at
            self._draw()
            await interaction.response.edit_message(view=self)
        return callback

    async def on_timeout(self) -> None:
        self._draw(expired=True)
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    async def _check(self, interaction: discord.Interaction) -> None:
        account = get_connected_account(str(self.owner_id))
        if account and account.get("token"):
            profile = account.get("officialProfile") or {}
            who = profile.get("name") or "your maimai account"
            await interaction.response.send_message(
                f"Connected as **{who}** ({str(account.get('region', 'intl')).upper()}). Try `/analyze`.", ephemeral=True
            )
        else:
            await interaction.response.send_message(
                "Not connected yet. Finish the steps on the setup page, then check again.", ephemeral=True
            )


class DeleteAccountView(OwnerOnlyLayout):
    """The /delete-account card: each source the person has, with a button that removes it alone, and one that deletes everything.

    A press that deletes only asks, on a card naming what goes; the press on that card is the one that deletes, and going back
    changes nothing. ``held`` is what ``accounts_held`` gives."""

    EVERYTHING = "everything"
    GOES = {"maimai": "your saved maimai DX NET sign-in and every score, play, judgement page and rating reading read with it",
            "Kamaitachi": "the Kamaitachi profile link, its key and every score it brought",
            EVERYTHING: "every sign-in and linked account, your scores, play history, judgement pages, areas and settings, "
                        "and your site sign-ins and applications if you have any"}

    def __init__(self, owner_id: int, held: Dict[str, Any], said: str = ""):
        super().__init__(owner_id, timeout=120)
        self.held, self.said = held, said
        self.asking: Optional[str] = None       # what the confirm card is about, while it is up
        self._draw()

    def _sources(self) -> Dict[str, str]:
        """Each source held, by the name ``remove_source`` takes, with the words that say whose it is."""
        safe = discord.utils.escape_markdown
        account, found = self.held["account"], {}
        if account.get("token"):
            region = str(account.get("region") or "")
            name = safe(str((account.get("officialProfile") or {}).get("name") or "your account"))
            found["maimai"] = f"**maimai DX NET**\n{REGION_NAMES.get(region, region)} · {name}"
        if account.get("kamaitachi"):
            found["Kamaitachi"] = f"**Kamaitachi**\nFollowing {safe(str(account['kamaitachi']))}"
        for server, mine in self.held["linked"].items():
            found[server] = f"**{server}**\n" + (f"Linked as {safe(mine['player'] or 'your account')}" if mine["linked"] else "The sign-in has expired")
        return found

    def _draw(self) -> None:
        self.clear_items()

        def button(label: str, press: Any, style: discord.ButtonStyle = discord.ButtonStyle.secondary) -> discord.ui.Button:
            made = discord.ui.Button(label=label, style=style)
            made.callback = press
            return made

        if self.asking is None:
            sources = self._sources()
            box = cards.card(palette.WAIT, "Remove an account or delete everything",
                             "Removing one deletes its sign-in and the scores that came from it. The rest stays." if sources else "")
            for source, words in sources.items():
                cards.add(box, discord.ui.Separator(), (words, button("Remove", self._ask(source))))
            cards.add(box, discord.ui.Separator(), f"**Everything**\nDeletes {self.GOES[self.EVERYTHING]}.")
            cards.controls(box, button("Delete everything", self._ask(self.EVERYTHING), discord.ButtonStyle.danger), button("Keep it", self._cancel))
            cards.footer(box, self.said)
        else:
            everything = self.asking == self.EVERYTHING
            name = {"maimai": "maimai DX NET"}.get(self.asking, self.asking)
            goes = self.GOES.get(self.asking, f"your {self.asking} sign-in and every {self.asking} score")
            box = cards.card(palette.WAIT, "Delete everything?" if everything else f"Remove {name}?", f"This deletes {goes}. It cannot be undone.")
            cards.controls(box, button("Yes, delete everything" if everything else f"Yes, remove {name}", self._confirm, discord.ButtonStyle.danger),
                           button("Go back", self._back))
        cards.add(self, box)

    def _close(self, said: str) -> None:
        """The card once the question is settled: what came of it, with nothing left to press."""
        self.clear_items()
        cards.add(self, cards.add(discord.ui.Container(accent_colour=palette.WAIT), said))
        self.stop()

    async def on_timeout(self) -> None:
        self._close("This card has timed out. Run `/delete-account` again if you still want to.")
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    def _ask(self, what: str):
        async def callback(interaction: discord.Interaction) -> None:
            self.asking = what
            self._draw()
            await interaction.response.edit_message(view=self)
        return callback

    async def _back(self, interaction: discord.Interaction) -> None:
        self.asking, self.said = None, ""
        self._draw()
        await interaction.response.edit_message(view=self)

    async def _confirm(self, interaction: discord.Interaction) -> None:
        # the delete also rewrites the backup, which can outlast Discord's three seconds, and must not hold up the loop
        await interaction.response.defer()
        user_id = str(self.owner_id)
        if self.asking in (None, self.EVERYTHING):
            await asyncio.to_thread(delete_connected_account, user_id)
            await asyncio.to_thread(forget_user, user_id)
            self._close("Deleted. Everything Rasmai stored about you is gone.")
        else:
            from rasmai.bot.ui.accounts import accounts_held
            from rasmai.web.dashboard.imports import remove_source
            await asyncio.to_thread(remove_source, user_id, self.asking)
            name = {"maimai": "maimai DX NET"}.get(self.asking, self.asking)
            self.held, self.said, self.asking = await asyncio.to_thread(accounts_held, user_id), f"Removed {name}, with its scores", None
            self._draw()
        await interaction.edit_original_response(view=self)

    async def _cancel(self, interaction: discord.Interaction) -> None:
        self._close("Kept. Nothing changed." if not self.said else "Kept. Nothing else changed.")
        await interaction.response.edit_message(view=self)
