from dataclasses import dataclass
from datetime import datetime
from typing import Optional
import asyncio
import logging
import sqlite3

import discord

from rasmai.bot.ui import cards, palette
from rasmai.bot.ui.views import OwnerOnlyLayout
from rasmai.config import get_public_base_url
from rasmai.scraping import private
from rasmai.security import LOGIN_CODE_TTL, login_attempt_allowed
from rasmai.storage.db import MISSLESS, MYTHOS, get_linked, link_server
from rasmai.web.oauth import missless_link

logger = logging.getLogger(__name__)

TIMEOUT = 600.0
WHICH_CODE = "You'll likely need the code a Mythos-connected cabinet shows, not the one on the back of your Aime."


@dataclass(frozen=True)
class Way:
    """What the card says for one server: where its scores are, how to get what links it, and what Rasmai does with that."""

    site: str
    source: str         # the button to the page the steps start from, and its address
    source_url: str
    steps: str
    enter: str          # the button that opens the box
    label: str
    hint: str
    placeholder: str
    shortest: int
    longest: int
    warning: str
    kept: str
    extension: str = ""     # the steps with the browser extension, for a server it can sign in to


WAYS = {
    MYTHOS: Way(
        site="https://solips.app/maimai/", source="Your card", source_url="https://uni.mythos.fun/",
        steps="1. Open [uni.mythos.fun](https://uni.mythos.fun/) and sign in with Discord\n"
              "2. Open your card and reveal the access code\n"
              "3. Press **Enter access code** below and paste the twenty digits\n"
              f"-# {WHICH_CODE}",
        enter="Enter access code", label="Access code", hint=WHICH_CODE, placeholder="twenty digits, no spaces", shortest=20, longest=32,
        warning="Anyone with the access code has your card, so keep it out of chat. Rasmai swaps it for a sign-in and doesn't keep the code.",
        kept="Rasmai keeps the sign-in, not your access code. Removing deletes it and every Mythos score."),
    MISSLESS: Way(
        site="https://mai.missless.net/home", source="Open Missless", source_url="https://missless.net/home",
        extension=f"1. Add the [Aime sign-in helper]({get_public_base_url()}/extension/) to your browser\n"
                  "2. Sign in to [missless.net](https://missless.net/home) with Discord there\n"
                  "3. Press **Link with extension** and approve. The link lasts 10 minutes; run `/login` again for a new one",
        steps="1. On a computer, open [missless.net](https://missless.net/home) and sign in with Discord\n"
              "2. Press F12, open **Application** (**Storage** in Firefox), then **Cookies** and `https://missless.net`\n"
              "3. Copy the value of `UserSession`\n"
              "4. Press **Paste sign-in** below and paste it",
        enter="Paste sign-in", label="UserSession value", hint="From the cookies your browser keeps for missless.net. It starts with s%3A.", placeholder="s%3A…",
        shortest=60, longest=300,
        warning="Anyone with the sign-in can use your Missless account, so keep it out of chat. Rasmai encrypts it and only reads your plays with it. "
                "Logging out of Missless may end it.",
        kept="Rasmai keeps the sign-in encrypted. Removing deletes it and every Missless score."),
}


class SignIn(discord.ui.Modal):
    """The box the access code or the sign-in is typed into. A modal is private to the person who opened it, so what is typed never
    lands in a channel, in the command's arguments, or in anyone's message history."""

    def __init__(self, card: "ServerCard"):
        super().__init__(title=f"Link your {card.server} account", timeout=TIMEOUT)
        self.card, way = card, WAYS[card.server]
        self.typed = discord.ui.Label(text=way.label, description=way.hint, component=discord.ui.TextInput(
            placeholder=way.placeholder, min_length=way.shortest, max_length=way.longest))
        self.add_item(self.typed)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.card.link(interaction, self.typed.component.value)


class ServerCard(OwnerOnlyLayout):
    """The /login card for a private server: the way in while nothing is linked, and what is linked plus the way out once there is.

    It is a whole separate account on a separate server, so this neither reads nor touches a linked SEGA one."""

    def __init__(self, owner_id: int, server: str, account: Optional[dict] = None, said: str = ""):
        super().__init__(owner_id, timeout=TIMEOUT)
        self.server, self.account, self.said, self.sure = server, account, said, False
        self.extension = ""
        self._watching: Optional[asyncio.Task] = None
        self._draw()

    async def offer_extension(self, interaction: discord.Interaction, every: float = 5.0) -> None:
        """Put the extension's button on a card with nothing linked, for a server it can sign in to, and watch for the link to land.

        :param interaction: What the card answers, or the press on it that needs a new button.
        :type interaction: discord.Interaction
        :param every: Seconds between looks.
        :type every: float
        """
        if not WAYS[self.server].extension or (self.account and self.account.get("linked")):
            return
        self.extension = await asyncio.to_thread(missless_link, str(interaction.user.id), f"{interaction.user.name} on Discord")
        self._draw()
        if self._watching:
            self._watching.cancel()
        self._watching = asyncio.create_task(self._watch(interaction, every)) if self.extension else None

    async def _watch(self, interaction: discord.Interaction, every: float) -> None:
        deadline = datetime.now() + LOGIN_CODE_TTL
        while datetime.now() < deadline and not self.is_finished():
            await asyncio.sleep(every)
            if self.account and self.account.get("linked"):
                return          # pasted instead
            try:
                account = await asyncio.to_thread(get_linked, str(interaction.user.id), self.server)
            except sqlite3.Error as error:
                logger.info("%s card could not look for its link: %s", self.server, error)
                continue
            if not account or not account["linked"]:
                continue
            self.account, self.said, self.sure = account, "", False
            self._draw()
            try:
                await interaction.edit_original_response(view=self)
            except discord.HTTPException as error:
                logger.info("%s card could not be updated: %s", self.server, error)
            return

    def _draw(self) -> None:
        self.clear_items()
        server, way = self.server, WAYS[self.server]
        linked = bool(self.account and self.account.get("linked"))
        remove = discord.ui.Button(label="Remove for good?" if self.sure else "Remove from Rasmai", style=discord.ButtonStyle.danger)
        remove.callback = self._remove
        box = discord.ui.Container(accent_colour=palette.OK if linked else palette.WAIT)
        if linked:
            cards.add(box, cards.heading(server, f"Linked as **{discord.utils.escape_markdown(str(self.account.get('player') or 'your account'))}**"))
            cards.add(box, f"Pick `server:{server}` on `/b50`, `/recent` or `/analyze` to see these scores. They stay out of your official rating.")
            cards.controls(box, discord.ui.Button(label=f"Open {server}", url=way.site), remove)
            cards.footer(box, way.kept)
        else:
            cards.add(box, cards.heading(f"Link your {server} account",
                                         "The sign-in has expired. Link it again to read new scores, or remove it." if self.account else
                                         f"{server} scores stay separate from your official ones."))
            if self.extension:
                cards.add(box, way.extension)
                cards.controls(box, discord.ui.Button(label="Link with extension", url=self.extension))
            cards.add(box, f"**Or copy the sign-in yourself**\n{way.steps}" if self.extension else way.steps)
            enter = discord.ui.Button(label=way.enter, style=discord.ButtonStyle.primary)
            enter.callback = self._ask
            cards.controls(box, discord.ui.Button(label=way.source, url=way.source_url), enter, remove if self.account else None)
            cards.footer(box, way.warning)
        if self.said:
            cards.add(box, self.said)
        cards.add(self, box)

    async def _ask(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(SignIn(self))

    async def _redraw(self, interaction: discord.Interaction) -> None:
        self._draw()
        if interaction.response.is_done():
            await interaction.edit_original_response(view=self)
        else:
            await interaction.response.edit_message(view=self)

    async def link(self, interaction: discord.Interaction, typed: str) -> None:
        """Turn what was typed into a session, keep the session, and read the scores behind it.

        :param interaction: The modal's submission.
        :type interaction: discord.Interaction
        :param typed: What was typed. Never logged, and a Mythos access code is never stored.
        :type typed: str
        """
        await interaction.response.defer()
        user_id = str(interaction.user.id)
        # the site's sign-in path is rate limited and this one reaches the same server: without this, a modal reopened
        # in a loop would make Rasmai somebody's way of hammering that server with guesses
        if not login_attempt_allowed(f"{self.server.lower()}:{user_id}"):
            self.said = "-# Too many tries. Wait a few minutes and press the button again."
            await self._redraw(interaction)
            return
        try:
            client = private.client(self.server)
            session = await asyncio.to_thread(client.link, typed)
            player = await asyncio.to_thread(client.verify, session)
        except private.ServerError as error:
            self.said = f"-# {error}"
            await self._redraw(interaction)
            return
        await asyncio.to_thread(link_server, user_id, self.server, player, session)
        self.account, self.said, self.sure = {"linked": True, "player": player}, "", False
        await self._redraw(interaction)
        # the plays are the only place either server gives a score, so read them now rather than on the first command
        from rasmai.web.dashboard.imports import server_linked
        try:
            await asyncio.to_thread(server_linked, user_id)
            counted = await asyncio.get_running_loop().run_in_executor(private.READS[self.server], private.refresh, user_id, self.server)
        except Exception:
            logger.exception("Could not read %s scores after linking", self.server)
            return
        if not counted["seen"]:
            return          # a read already running for this account answered first, or there was nothing to read
        self.said = f"-# Read {counted['seen']} play{'' if counted['seen'] == 1 else 's'}, with {counted['bests']} new charts or bests."
        if counted["unmatched"]:
            self.said += f" {counted['unmatched']} {'is' if counted['unmatched'] == 1 else 'are'} on songs Rasmai doesn't know yet."
        try:
            await self._redraw(interaction)
        except discord.HTTPException:
            pass

    async def _remove(self, interaction: discord.Interaction) -> None:
        # the first press only asks: a card sits in a channel long enough for a stray click to find it
        if not self.sure:
            self.sure = True
            self.said = f"-# Press it again to remove {self.server} and its scores."
            await self._redraw(interaction)
            return
        from rasmai.web.dashboard.imports import remove_server
        await asyncio.to_thread(remove_server, str(interaction.user.id), self.server)
        self.account, self.sure = None, False
        self.said = f"-# Removed, along with every {self.server} score. Rasmai skips the ones on Kamaitachi too, until you link {self.server} again."
        await self.offer_extension(interaction)
        await self._redraw(interaction)


async def send_server_card(interaction: discord.Interaction, server: str) -> ServerCard:
    """Reply to /login for a private server with the card for whichever state this person is in.

    :param interaction: The Discord interaction the command arrived on.
    :type interaction: discord.Interaction
    :param server: The server to link or manage.
    :type server: str
    :rtype: ServerCard
    """
    account = await asyncio.to_thread(get_linked, str(interaction.user.id), server)
    view = ServerCard(interaction.user.id, server, account)
    await view.offer_extension(interaction)
    if interaction.response.is_done():
        await cards.edit(interaction, [], view)
    else:
        await interaction.response.send_message(view=view, ephemeral=True)
    try:
        view.message = await interaction.original_response()
    except discord.HTTPException:
        pass
    return view
