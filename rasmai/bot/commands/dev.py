from typing import Dict, List, Tuple

import discord

from rasmai.bot.core import bot
from rasmai.bot.ui.views import COMMAND
from rasmai.config import ADMIN_USER_ID, SUPPORT_INVITE
from rasmai.storage.db import dev_flags_get
from rasmai.web.grants import clean_origin

# these only read text out, so there is nothing in them to switch off
NOT_SWITCHABLE = {"help", "invite", "ping", "support"}
MAINTENANCE_SAID = "Rasmai is under maintenance for a moment. Try again in a few minutes."


async def turned_away(interaction: discord.Interaction, name: str) -> bool:
    """Whether this person may not use the command `name` right now, having told them so: maintenance is on or the command
    is switched off, and they are not the developer."""
    if str(interaction.user.id) == ADMIN_USER_ID:
        return False
    flags = dev_flags_get()
    if flags["maintenance"]:
        said = MAINTENANCE_SAID
    elif name in flags["disabled"]:
        said = f"`/{name}` is switched off for a moment while something is being fixed."
    else:
        return False
    # the support server is where the news of it is, and the reply has no cooldown to fall back on
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label="Support server", style=discord.ButtonStyle.link, url=SUPPORT_INVITE))
    await interaction.response.send_message(said, view=view, ephemeral=True)
    return True


async def gate(interaction: discord.Interaction) -> bool:
    """Every command passes here first: while maintenance is on, or a command is switched off, everyone but the developer is told so.

    A button or menu is asked the same in its view's own check, about the command the view was made under, so a command
    switched off stops its replies already on screen too. Autocomplete passes: it only reads the chart database.
    """
    if interaction.type is not discord.InteractionType.application_command:
        return True
    name = str((interaction.data or {}).get("name", ""))
    COMMAND.set(name)       # the views made while answering remember which command they belong to
    return not await turned_away(interaction, name)


bot.tree.interaction_check = gate


def switchable() -> List[str]:
    return sorted(c.name for c in bot.tree.get_commands() if c.name not in NOT_SWITCHABLE)


def parse_bots(text: str) -> Tuple[Dict[str, str], List[str]]:
    """The verified bots typed on the developer page, one a line as ``Name https://its.site``: origin to name, and the lines that are not one.

    :param text: What was typed.
    :type text: str
    :rtype: Tuple[Dict[str, str], List[str]]
    """
    bots, refused = {}, []
    for line in (line.strip() for line in text.splitlines()):
        if not line:
            continue
        name, _space, address = line.rpartition(" ")
        origin = clean_origin(address)
        if name.strip() and origin:
            bots[origin] = name.strip()[:40]
        else:
            refused.append(line[:80])
    return bots, refused
