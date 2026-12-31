from typing import List, Optional
import asyncio
import re

import discord
from discord import app_commands

from rasmai.bot.builders.charts import LAMPS, LEVEL_PATTERN, LEVEL_SORTS, SCORE_SORTS
from rasmai.engine.analysis import constant_span
from rasmai.bot.state.cache import VIEWING
from rasmai.bot.state.prefs import SPEED_LABELS, get_prefs
from rasmai.bot.builders.results import OUTPUT_LABELS
from rasmai.config import REGION_NAMES, SUPPORTED_REGIONS
from rasmai.storage.db import third_party_servers


OUTPUT_CHOICES = [
    app_commands.Choice(name="Image + text", value="both"),
    app_commands.Choice(name="Image only", value="image"),
    app_commands.Choice(name="Text only", value="embed"),
]


DIFFICULTY_CHOICES = [
    app_commands.Choice(name="Master", value="master"),
    app_commands.Choice(name="Re:Master", value="remaster"),
    app_commands.Choice(name="Expert", value="expert"),
    app_commands.Choice(name="Advanced", value="advanced"),
    app_commands.Choice(name="Basic", value="basic"),
    app_commands.Choice(name="Any (Expert and up)", value="any"),
]


SORT_CHOICES = [app_commands.Choice(name=label.capitalize(), value=value) for value, label in LEVEL_SORTS.items()]


SCORE_SORT_CHOICES = [app_commands.Choice(name=label.capitalize(), value=value) for value, (label, _key) in SCORE_SORTS.items()]


LAMP_CHOICES = [app_commands.Choice(name=label[0].upper() + label[1:], value=value) for value, (label, _test) in LAMPS.items()]


RANK_CHOICES = [app_commands.Choice(name=name, value=name) for name in ("SSS+", "SSS", "SS+", "SS", "S+", "S", "AAA", "AA", "A", "BBB", "BB", "B", "C", "D")]


OUTPUT_HELP = "What to send: the image and the text, or just one of them (default: your /settings layout)"


CHALLENGE_HELP = "How ambitious the targets are (default: your /settings choice)"


CHALLENGE_CHOICES = [
    app_commands.Choice(name="Easier - targets you land about half the time", value="easy"),
    app_commands.Choice(name="Balanced - one time in four", value="balanced"),
    app_commands.Choice(name="Challenging - a stretch, about one in six", value="hard"),
    app_commands.Choice(name="Long shots - the biggest gain on the board, about one in ten", value="extreme"),
]


SERVER_HELP = "Show your scores from a private server like Mythos or Missless (default: your official scores)"


class ServerOption(app_commands.Transformer):
    """The `server` option. It sets the server for the whole reply, so a command only has to take it, and `ensure_linked` checks it."""

    async def transform(self, _interaction: discord.Interaction, value: str) -> str:
        VIEWING.set(value.strip()[:40])
        return value

    async def autocomplete(self, interaction: discord.Interaction, current: str) -> List[app_commands.Choice[str]]:
        names = await asyncio.to_thread(third_party_servers, str(interaction.user.id))
        return [app_commands.Choice(name=name, value=name) for name in names if current.strip().casefold() in name.casefold()][:25]


Server = app_commands.Transform[str, ServerOption]


def _output_value(choice: Optional[app_commands.Choice[str]], user_id: int) -> str:
    if choice and choice.value in OUTPUT_LABELS:
        return choice.value
    return get_prefs(str(user_id))["layout"]


def _challenge_value(choice: Optional[app_commands.Choice[str]], user_id: int) -> str:
    if choice and choice.value in {c.value for c in CHALLENGE_CHOICES}:
        return choice.value
    return get_prefs(str(user_id))["challenge"]


async def constant_autocomplete(_interaction: discord.Interaction, current: str) -> List[app_commands.Choice[str]]:
    """Levels, and the ten constants inside a level once a digit or a dot is typed: `13` offers 13, 13+ and 13.0 to 13.9."""
    needle = (current or "").strip()
    out: List[tuple] = []
    if not needle:
        out = [(lv, f"level {lv}") for lv in LEVEL_PATTERN[-8:]]
    else:
        out = [(lv, f"level {lv}") for lv in LEVEL_PATTERN if lv.startswith(needle)]
        match = re.fullmatch(r"(\d{1,2})(?:\.\d?)?", needle)
        if match:
            out += [(f"{match.group(1)}.{d}", f"constant {match.group(1)}.{d}") for d in range(10) if f"{match.group(1)}.{d}".startswith(needle)]
        if "-" in needle and constant_span(needle):
            out.insert(0, (needle, f"constants {needle}"))
    return [app_commands.Choice(name=name, value=value) for value, name in out[:25]]


async def level_autocomplete(_interaction: discord.Interaction, current: str) -> List[app_commands.Choice[str]]:
    needle = (current or "").strip()
    if re.fullmatch(r"\d{1,2}\.\d", needle):
        return [app_commands.Choice(name=f"constant {needle}", value=needle)]
    levels = [lv for lv in LEVEL_PATTERN if lv.startswith(needle)] if needle else list(LEVEL_PATTERN[-10:])
    return [app_commands.Choice(name=lv, value=lv) for lv in levels[:25]]


async def speed_autocomplete(_interaction: discord.Interaction, current: str) -> List[app_commands.Choice[str]]:
    """The game's speeds, which are more than Discord's 25 fixed choices: the whole numbers and Sonic until something is typed."""
    needle = (current or "").strip().casefold()
    labels = [label for label in SPEED_LABELS if label.casefold().startswith(needle)] if needle else [label for label in SPEED_LABELS if label.endswith(".00") or label == "Sonic"]
    return [app_commands.Choice(name=label, value=label) for label in labels[:25]]


FOCUS_CHOICES = [
    app_commands.Choice(name="Where you lose points - traits you score below your curve on", value="weak"),
    app_commands.Choice(name="Where you shine - traits you score above your curve on", value="strong"),
]


LAYOUT_CHOICES = OUTPUT_CHOICES


EXPORT_CHOICES = [app_commands.Choice(name="JSON", value="json"), app_commands.Choice(name="CSV", value="csv"),
                  app_commands.Choice(name="Kamaitachi", value="kamaitachi"), app_commands.Choice(name="AquaNet", value="aquanet")]


# only the regions an account can be linked from: China stays out of the picker until it has a sign-in
REGION_CHOICES = [app_commands.Choice(name=REGION_NAMES[region], value=region) for region in SUPPORTED_REGIONS]
