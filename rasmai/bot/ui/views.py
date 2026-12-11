from contextvars import ContextVar
from typing import Any, Awaitable, Callable, Dict, Optional, Sequence, Set
import asyncio
import logging
import discord

from rasmai.bot.state.cache import cache_get
from rasmai.bot.state.forget import forget_user
from rasmai.config import get_public_base_url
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


class OwnerOnlyView(discord.ui.View):
    """Components answer only to the user who ran the command."""

    def __init__(self, owner_id: int, *, timeout: Optional[float]):
        super().__init__(timeout=timeout)
        self.owner_id = owner_id
        self.command = COMMAND.get()
        self.message: Optional[discord.Message] = None

    async def on_timeout(self) -> None:
        """Grey the components out once they stop answering, so a dead button never looks live."""
        for item in self.children:
            item.disabled = True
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
        COMMAND.set(self.command)       # what this press draws is the same command's reply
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
        return True


class Expired(Exception):
    """The analysis behind a message is no longer held; the command has to be run again."""


class PagedView(OwnerOnlyView):
    """Prev and Next under a list that spans pages; `draw(page)` builds the page asked for.

    The buttons only appear when there is more than one page, so a subclass can add its
    own components either way."""

    def __init__(self, owner_id: int, page: int, pages: int, draw: Callable[[int], Awaitable[Any]], timeout: float = 600):
        super().__init__(owner_id, timeout=timeout)
        self.page, self.pages, self.draw = page, pages, draw
        if pages > 1:
            prev_button = discord.ui.Button(label="Prev", row=0, style=discord.ButtonStyle.secondary, disabled=page <= 0)
            prev_button.callback = self._mover(-1)
            self.add_item(prev_button)
            self.add_item(discord.ui.Button(label=f"page {page + 1} of {pages}", row=0, style=discord.ButtonStyle.secondary, disabled=True))
            next_button = discord.ui.Button(label="Next", row=0, style=discord.ButtonStyle.secondary, disabled=page >= pages - 1)
            next_button.callback = self._mover(1)
            self.add_item(next_button)

    def _mover(self, delta: int):
        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            try:
                embed, files, view = await self.draw(max(0, min(self.page + delta, self.pages - 1)))
            except Expired:
                await interaction.followup.send("Those results have expired - run the command again.", ephemeral=True)
                return
            except Exception as error:
                logger.exception("page turn failed")
                await interaction.followup.send(f"Couldn't turn the page: {public_reason(error)}", ephemeral=True)
                return
            await interaction.edit_original_response(embed=embed, attachments=files, view=view)
            if view is not None:
                view.message = self.message
        return callback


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


class LoginView(OwnerOnlyView):
    """The buttons under the login card. Where the card has a page a way of linking, a button a way shows its page, and the
    link beside it opens the setup page on that same way.

    The pages are shown in this one view rather than each drawing a new one: the watcher and the timeout hold on to it."""

    # a page's own button, its link to the setup page and what that page is told to open, in the order of the card's pages
    WAYS = (("Approve in the extension", "Link with the extension", "extension"), ("Paste your link", "Open setup", "paste"), ("By hand", "Open setup", "hand"))

    def __init__(self, owner_id: int, connect_url: str, region: str = "intl", pages: Sequence[discord.Embed] = ()):
        super().__init__(owner_id, timeout=LOGIN_CODE_TTL.total_seconds())
        self.pages, self.page = list(pages), 0
        self.connect_url, self.region = connect_url, region
        self._draw()

    def _draw(self) -> None:
        """The buttons for the page shown."""
        self.clear_items()
        several = len(self.pages) == len(self.WAYS)
        if self.region != "jp":
            # a Japan account is linked with its SEGA ID on the setup page itself, with no gateway to sign in at first
            from rasmai.web.links import GATEWAY_LOGIN
            self.add_item(discord.ui.Button(label="Sign in at the gateway", url=GATEWAY_LOGIN))
        _name, label, way = self.WAYS[self.page] if several else ("", "Open setup", "")
        self.add_item(discord.ui.Button(label=label, url=self.connect_url + (f"&way={way}" if way else "")))
        check = discord.ui.Button(label="Check connection", style=discord.ButtonStyle.success)
        check.callback = self._check
        self.add_item(check)
        if several:
            for at, (name, _label, _way) in enumerate(self.WAYS):
                # the way shown is the one that cannot be pressed
                button = discord.ui.Button(label=name, row=1, disabled=at == self.page,
                                           style=discord.ButtonStyle.primary if at == self.page else discord.ButtonStyle.secondary)
                button.callback = self._show(at)
                self.add_item(button)

    def _show(self, at: int):
        async def callback(interaction: discord.Interaction) -> None:
            self.page = at
            self._draw()
            await interaction.response.edit_message(embed=self.pages[at], view=self)
        return callback

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(content="This link has expired. Run `/login` for a new one.", embed=None, view=self)
            except discord.HTTPException:
                pass

    def finished(self) -> "LoginView":
        """The view once the link landed: nothing left to press.

        :rtype: 'LoginView'
        """
        self.clear_items()
        self.stop()
        return self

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


class DeleteAccountView(OwnerOnlyView):
    def __init__(self, owner_id: int):
        super().__init__(owner_id, timeout=120)

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(content="Nothing changed. Run `/delete-account` again if you still want to.", view=self)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Disconnect", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        delete_connected_account(str(self.owner_id))
        forget_user(str(self.owner_id))
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(content="Disconnected. Your session key and cached data are gone.", view=self)

    @discord.ui.button(label="Keep it", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(content="Kept. Nothing changed.", view=self)
