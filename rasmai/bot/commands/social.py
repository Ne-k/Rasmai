from typing import Optional
import logging

import discord
from rasmai.bot.ui import cards, palette
from discord import app_commands

from rasmai.bot.core import bot, heavy_cooldown, light_cooldown
from rasmai.bot.state.prefs import NOTE_SPEEDS, TOUCH_SPEEDS, clean_speed, get_prefs, update_prefs
from rasmai.bot.builders.results import run_simple_command
from rasmai.bot.builders.charts import song_autocomplete
from rasmai.bot.builders.social import build_aquanet_export, build_compare, build_export, build_kamaitachi_export, build_leaderboard, settings_card
from rasmai.security import public_reason
from rasmai.storage.db import get_guild_settings, set_guild_settings
from rasmai.bot.commands.choices import CHALLENGE_CHOICES, DIFFICULTY_CHOICES, EXPORT_CHOICES, LAYOUT_CHOICES, level_autocomplete, speed_autocomplete

logger = logging.getLogger(__name__)


@bot.tree.command(name="compare", description="Compare your scores with another player who opted in")
@heavy_cooldown
@app_commands.describe(user="Who to compare with")
async def compare(interaction: discord.Interaction, user: discord.User):
    await run_simple_command(interaction, "Something went wrong comparing.", lambda cached: build_compare(cached, user))


@bot.tree.command(name="friends", description="Your DX NET friends' scores beside yours, by level, difficulty or song")
@heavy_cooldown
@app_commands.describe(friend="Their name on DX NET, or part of it (leave empty to pick from your list)",
                       level="Level like 13 or 13+, or a constant like 13.8", difficulty="Only this difficulty (default: Master, or all of a level)",
                       song="Only songs matching this title")
@app_commands.autocomplete(level=level_autocomplete, song=song_autocomplete)
@app_commands.choices(difficulty=DIFFICULTY_CHOICES[:5])
async def friends(interaction: discord.Interaction, friend: Optional[str] = None, level: Optional[str] = None,
                  difficulty: Optional[app_commands.Choice[str]] = None, song: Optional[str] = None):
    from rasmai.bot.builders.friends import open_friends, split_level
    from rasmai.bot.builders.results.view import ensure_linked
    chosen_level = (level or "").strip()
    if split_level(chosen_level) is None:
        await interaction.response.send_message(f"`{chosen_level[:12]}` is not a maimai level. Try one like `13` or `13+`, or a constant like `13.8`.", ephemeral=True)
        return
    # a friend shared their scores with the player and not with the channel, so only the player sees the reply
    await interaction.response.defer(ephemeral=True)
    if await ensure_linked(interaction):
        await open_friends(interaction, friend or "", chosen_level, difficulty.value if difficulty else "", (song or "").strip())


@bot.tree.command(name="leaderboard", description="Rating leaderboard for players in this server who opted in")
@light_cooldown
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
async def leaderboard(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("Leaderboards only work inside a server.", ephemeral=True)
        return
    if not interaction.is_guild_integration():
        await interaction.response.send_message(
            "I need to be added to this server to read who is in it. Every other command works here as-is.",
            ephemeral=True,
        )
        return
    if get_guild_settings(str(interaction.guild_id)).get("leaderboard") is False:
        await interaction.response.send_message("Leaderboards are turned off in this server. Someone with **Manage Server** can turn them on with `/server leaderboard:True`.", ephemeral=True)
        return
    await interaction.response.defer()
    try:
        _, files, view = await build_leaderboard(interaction.guild, interaction.user.id)
    except Exception as error:
        logger.exception("leaderboard failed")
        await cards.edit(interaction, [], cards.notice("", "Couldn't build the leaderboard.", f"-# Details: {public_reason(error)}"))
        return
    await cards.edit(interaction, files, view)


@bot.tree.command(name="settings", description="Your defaults and who can see your scores")
@app_commands.describe(
    layout="Default layout for the result commands",
    challenge="Default ambition of the targets, from easier through to long shots",
    new_difficulty="Default difficulty for /new",
    compare="Let other people run /compare against you",
    leaderboard="Show up on /leaderboard in servers you share with the bot",
    history="Read your recent plays once a day so none fall off the list (needs your account linked)",
    notify="DM you when the daily read finds new bests or your rating moved",
    note_speed="Note speed for chart videos and the site's viewer, as the game shows it: 1.00 to 10.00 or Sonic",
    touch_speed="Touch speed for chart videos and the site's viewer, as the game shows it: 1.00 to 10.00 or Sonic",
)
@app_commands.choices(layout=LAYOUT_CHOICES, challenge=CHALLENGE_CHOICES, new_difficulty=DIFFICULTY_CHOICES)
@app_commands.autocomplete(note_speed=speed_autocomplete, touch_speed=speed_autocomplete)
async def settings(interaction: discord.Interaction, layout: Optional[app_commands.Choice[str]] = None,
                   challenge: Optional[app_commands.Choice[str]] = None,
                   new_difficulty: Optional[app_commands.Choice[str]] = None,
                   compare: Optional[bool] = None, leaderboard: Optional[bool] = None, history: Optional[bool] = None,
                   notify: Optional[bool] = None, note_speed: Optional[str] = None, touch_speed: Optional[str] = None):
    user_id = str(interaction.user.id)
    # autocomplete only suggests, so whatever was typed is checked against the game's list before anything is saved
    speeds = {"note_speed": clean_speed(note_speed, NOTE_SPEEDS) if note_speed else None,
              "touch_speed": clean_speed(touch_speed, TOUCH_SPEEDS) if touch_speed else None}
    if (note_speed and speeds["note_speed"] is None) or (touch_speed and speeds["touch_speed"] is None):
        await interaction.response.send_message("Speeds are the game's: 1.00 to 10.00 in steps of 0.25, or Sonic. Nothing was changed.", ephemeral=True)
        return
    changes = {
        "layout": layout.value if layout else None,
        "challenge": challenge.value if challenge else None,
        "new_difficulty": new_difficulty.value if new_difficulty else None,
        "compare": compare,
        "leaderboard": leaderboard,
        "history": history,
        "notify": notify,
        **speeds,
    }
    changed = any(value is not None for value in changes.values())
    prefs = update_prefs(user_id, **changes) if changed else get_prefs(user_id)
    await interaction.response.send_message(view=settings_card(prefs, changed, user_id=user_id), ephemeral=True)


@bot.tree.command(name="server", description="Switches for this server: whether /leaderboard is available here")
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.describe(leaderboard="Allow /leaderboard in this server (default on)")
async def server_settings(interaction: discord.Interaction, leaderboard: Optional[bool] = None):
    guild_id = str(interaction.guild_id)
    current = get_guild_settings(guild_id)
    if leaderboard is not None:
        current["leaderboard"] = leaderboard
        set_guild_settings(guild_id, current)
    board = "on" if current.get("leaderboard", True) else "off"
    saved = " · saved" if leaderboard is not None else ""
    await interaction.response.send_message(
        f"**Server settings{saved}**\n`/leaderboard` here: **{board}**\n-# people still choose for themselves whether they appear on it, with `/settings leaderboard`",
        ephemeral=True)


def export_card(title: str, text: str, file: discord.File) -> discord.ui.LayoutView:
    """The words over the file, which a card shows only when it names it."""
    return cards.wrap(cards.add(cards.card(palette.PLAYER, title), discord.ui.Separator(), text, discord.ui.File(f"attachment://{file.filename}")))


@bot.tree.command(name="export", description="Download your scores as a file")
@heavy_cooldown
@app_commands.describe(format="File format")
@app_commands.choices(format=EXPORT_CHOICES)
async def export(interaction: discord.Interaction, format: Optional[app_commands.Choice[str]] = None):
    fmt = format.value if format else "json"

    async def build(cached):
        if fmt == "kamaitachi":
            file, counts = build_kamaitachi_export(cached)
            note = f"\n-# {counts['skipped']} left out: Utage charts, and songs the chart database cannot name" if counts["skipped"] else ""
            return None, [file], export_card("Your scores for Kamaitachi", (
                f"{counts['charts']} best scores and {counts['plays']} plays. On Kamaitachi, Import Scores > Batch Manual, "
                f"then choose this file. Only you can see this message.{note}"), file)
        if fmt == "aquanet":
            file, counts = build_aquanet_export(cached)
            note = f"\n-# {counts['skipped']} left out: Utage charts, and songs whose id in the game Rasmai does not know" if counts["skipped"] else ""
            return None, [file], export_card("Your scores for AquaNet", (
                f"{counts['charts']} best scores. On AquaNet's home page, choose Import Player Data and this file. It adds to the scores "
                f"there and keeps the better of each. Only you can see this message.{note}"), file)
        file = build_export(cached, fmt)
        return None, [file], export_card("Your scores", f"Every chart with a score, as {fmt.upper()}. Only you can see this message.", file)

    await run_simple_command(interaction, "Something went wrong exporting.", build, ephemeral=True)
