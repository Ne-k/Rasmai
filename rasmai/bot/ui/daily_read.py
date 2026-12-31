import asyncio

import discord

from rasmai.bot.state.prefs import get_prefs, update_prefs
from rasmai.bot.ui import cards, palette
from rasmai.bot.ui.views import OwnerOnlyLayout


class DailyReadOffer(OwnerOnlyLayout):
    """The one offer to switch the daily read on, with its two answers."""

    def __init__(self, owner_id: int):
        super().__init__(owner_id, timeout=600)
        accept = discord.ui.Button(label="Turn on", style=discord.ButtonStyle.success)
        decline = discord.ui.Button(label="No thanks", style=discord.ButtonStyle.secondary)
        accept.callback, decline.callback = self._accept, self._decline
        self.add_item(cards.controls(cards.add(discord.ui.Container(accent_colour=palette.LOOKUP), (
            "**Keep every play?**\nmaimai DX NET only shows your last 50 plays, so older ones are lost if nothing reads them first. "
            "Rasmai can read your recent plays once a day and keep them. It sends no messages.\n"
            "-# I won't ask again. `/settings history:` changes it at any time.")), accept, decline))

    async def _accept(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await asyncio.to_thread(update_prefs, str(self.owner_id), history=True)
        await cards.edit(interaction, [], cards.notice("Daily read on", "Rasmai now reads your recent plays once a day.", colour=palette.OK))

    async def _decline(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await cards.edit(interaction, [], cards.notice("Daily read stays off", "`/settings history:True` turns it on if you change your mind."))


async def offer_daily_read(interaction: discord.Interaction) -> None:
    """Once ever, after /recent: offer the daily read to somebody whose maimai sign-in could use it."""
    user_id = str(interaction.user.id)
    prefs = await asyncio.to_thread(get_prefs, user_id)
    if prefs["history"] or prefs["history_offered"]:
        return
    view = DailyReadOffer(interaction.user.id)
    view.message = await interaction.followup.send(view=view, ephemeral=True, wait=True)
    await asyncio.to_thread(update_prefs, user_id, history_offered=True)
