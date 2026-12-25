from typing import Optional
import asyncio
import logging

import discord

from rasmai.bot.ui import cards, palette
from rasmai.bot.ui.views import OwnerOnlyLayout
from rasmai.scraping import mythos
from rasmai.security import login_attempt_allowed
from rasmai.storage.db import get_mythos_account, link_mythos

logger = logging.getLogger(__name__)

TIMEOUT = 600.0
SITE = "https://solips.app/maimai/"
CARD = "https://uni.mythos.fun/"


class AccessCode(discord.ui.Modal, title="Link your Mythos account"):
    """The box the access code is typed into. A modal is private to the person who opened it, so the code never lands
    in a channel, in the command's arguments, or in anyone's message history."""

    code = discord.ui.TextInput(label="Access code", placeholder="twenty digits, no spaces",
                                min_length=20, max_length=32)

    def __init__(self, card: "MythosCard"):
        super().__init__(timeout=TIMEOUT)
        self.card = card

    async def on_submit(self, interaction: discord.Interaction) -> None:
        # uni.mythos.fun shows the code in groups, so a paste often carries spaces or dashes: keep the digits
        await self.card.link(interaction, "".join(ch for ch in self.code.value if ch.isdigit()))


class MythosCard(OwnerOnlyLayout):
    """The /login card for Mythos: the way in while nothing is linked, and what is linked plus the way out once there is.

    Mythos is a whole separate account on a separate server, so this neither reads nor touches a linked SEGA one."""

    def __init__(self, owner_id: int, account: Optional[dict] = None, said: str = ""):
        super().__init__(owner_id, timeout=TIMEOUT)
        self.account, self.said, self.sure, self.helper = account, said, False, ""
        self._draw()

    def _draw(self) -> None:
        self.clear_items()
        linked = bool(self.account and self.account.get("linked"))
        box = discord.ui.Container(accent_colour=palette.OK if linked else palette.WAIT)
        if linked:
            cards.add(box, cards.heading("Mythos", f"Linked as **{discord.utils.escape_markdown(str(self.account.get('player') or 'your account'))}**"))
            cards.add(box, "Pick `server:Mythos` on `/b50`, `/recent` or `/analyze` to see these scores. They stay out of your official rating.")
            remove = discord.ui.Button(label="Remove for good?" if self.sure else "Remove from Rasmai",
                                       style=discord.ButtonStyle.danger)
            remove.callback = self._remove
            cards.controls(box, discord.ui.Button(label="Open Mythos", url=SITE), remove)
            cards.footer(box, "Rasmai keeps the sign-in, not your access code. Removing deletes it and every Mythos score.")
        else:
            cards.add(box, cards.heading("Link your Mythos account",
                                         "Mythos scores stay separate from your official ones."))
            cards.add(box, f"1. Open [uni.mythos.fun]({CARD}) and sign in with Discord\n"
                           "2. Open your card and reveal the access code\n"
                           "3. Press **Enter access code** below and paste the twenty digits")
            enter = discord.ui.Button(label="Enter access code", style=discord.ButtonStyle.primary)
            enter.callback = self._ask
            buttons = [discord.ui.Button(label="Your card", url=CARD), enter]
            if not self.helper:
                instead = discord.ui.Button(label="Use the extension instead", style=discord.ButtonStyle.secondary)
                instead.callback = self._extension
                buttons.append(instead)
            cards.controls(box, *buttons)
            if self.helper:
                # the helper reads the sign-in Mythos already gave your browser, so the code is typed on Mythos and nowhere else
                cards.add(box, "**Or use the Aime sign-in helper**\nYour link page has the steps. It works once and lasts ten minutes.")
                cards.controls(box, discord.ui.Button(label="Open your link page", url=self.helper))
            cards.footer(box, "Anyone with the access code has your card, so keep it out of chat. Rasmai swaps it for a "
                              "sign-in and doesn't keep the code.")
        if self.said:
            cards.add(box, self.said)
        cards.add(self, box)

    async def _ask(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(AccessCode(self))

    async def _extension(self, interaction: discord.Interaction) -> None:
        """Mint the single-use link page, which has the human check and then the link for the helper. Only on asking, so no code is spent by looking."""
        from rasmai.web.links import build_login_session_payload
        made = await asyncio.to_thread(build_login_session_payload, str(interaction.user.id), "mythos",
                                       f"{interaction.user.name} on Discord")
        self.helper = made["connectUrl"]
        await self._redraw(interaction)

    async def _redraw(self, interaction: discord.Interaction) -> None:
        self._draw()
        if interaction.response.is_done():
            await interaction.edit_original_response(view=self)
        else:
            await interaction.response.edit_message(view=self)

    async def link(self, interaction: discord.Interaction, code: str) -> None:
        """Trade the typed access code for a session, keep the session, and read the scores behind it.

        :param interaction: The modal's submission.
        :type interaction: discord.Interaction
        :param code: What was typed. Never logged and never stored.
        :type code: str
        """
        await interaction.response.defer()
        user_id = str(interaction.user.id)
        # the site's sign-in path is rate limited and this one reaches the same server: without this, a modal reopened
        # in a loop would make Rasmai somebody's way of hammering Mythos with guesses
        if not login_attempt_allowed(f"mythos:{user_id}"):
            self.said = "-# Too many tries. Wait a minute and press the button again."
            await self._redraw(interaction)
            return
        try:
            session = await asyncio.to_thread(mythos.link, code)
            player = await asyncio.to_thread(mythos.verify, session)
        except mythos.MythosError as error:
            self.said = f"-# {error}"
            await self._redraw(interaction)
            return
        await asyncio.to_thread(link_mythos, user_id, player, session)
        self.account, self.said, self.sure = {"linked": True, "player": player}, "", False
        await self._redraw(interaction)
        # the playlog is the only place Mythos gives a score, so read it now rather than on the first command
        from rasmai.web.dashboard.imports import mythos_linked
        try:
            await asyncio.to_thread(mythos_linked, user_id)
            counted = await asyncio.to_thread(mythos.refresh, user_id)
        except Exception:
            logger.exception("Could not read Mythos scores after linking")
            return
        if not counted["seen"]:
            return          # a read already running for this account answered first, or there was nothing to read
        self.said = f"-# Read {counted['seen']} plays, with {counted['bests']} new charts or bests."
        if counted["unmatched"]:
            self.said += f" {counted['unmatched']} are on songs Rasmai doesn't know yet."
        try:
            await self._redraw(interaction)
        except discord.HTTPException:
            pass

    async def _remove(self, interaction: discord.Interaction) -> None:
        # the first press only asks: a card sits in a channel long enough for a stray click to find it
        if not self.sure:
            self.sure = True
            self.said = "-# Press it again to remove Mythos and its scores."
            await self._redraw(interaction)
            return
        from rasmai.web.dashboard.imports import remove_mythos
        await asyncio.to_thread(remove_mythos, str(interaction.user.id))
        self.account, self.sure = None, False
        self.said = "-# Removed, along with every Mythos score. Rasmai skips the ones on Kamaitachi too, until you link Mythos again."
        await self._redraw(interaction)


async def send_mythos_card(interaction: discord.Interaction) -> MythosCard:
    """Reply to /login region: Mythos with the card for whichever state this person is in.

    :param interaction: The Discord interaction the command arrived on.
    :type interaction: discord.Interaction
    :rtype: MythosCard
    """
    account = await asyncio.to_thread(get_mythos_account, str(interaction.user.id))
    view = MythosCard(interaction.user.id, account)
    if interaction.response.is_done():
        await cards.edit(interaction, [], view)
    else:
        await interaction.response.send_message(view=view, ephemeral=True)
    try:
        view.message = await interaction.original_response()
    except discord.HTTPException:
        pass
    return view
