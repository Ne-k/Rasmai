from typing import Optional
import asyncio

import discord
from rasmai.bot.ui import cards, palette
from discord import app_commands

from rasmai.bot.core import bot, light_cooldown, server_invite_url
from rasmai.bot.ui.accounts import accounts_held, send_accounts_card
from rasmai.bot.ui.login import send_login_card, start_kamaitachi_login
from rasmai.bot.ui.private import send_server_card
from rasmai.bot.tasks.presence import describe
from rasmai.bot.ui.views import DeleteAccountView
from rasmai.config import DISCORD_BOT_INVITE, MAIMAI_BASE_URLS, SUPPORT_INVITE, get_public_base_url, region_supported, unsupported_region_text
from rasmai.scraping.kamaitachi import REGION as KAMAITACHI
from rasmai.storage.db import LINKED, account_exists, get_user_settings
from rasmai.bot.commands.choices import REGION_CHOICES


@bot.tree.command(name="help", description="What this bot does and how to use it")
async def help_command(interaction: discord.Interaction):
    site = get_public_base_url()
    sections = (
        ("Getting started",
         "**`/login`** - connect your maimai account (once, takes a minute)\n"
         "**`/accounts`** - everything you have linked, and which scores count as official; ones from private servers like Mythos and Missless stay out of your rating\n"
         "**`/refresh`** - read your scores again now; other commands reuse the saved copy while a quick check says nothing changed"),
        ("What to play",
         "**`/analyze`** - your recommendation poster, ranked best first; `challenge` sets how bold, `level` holds it to a level, a constant or a range\n"
         "**`/plan`** - your route to the next thousand (or any target)\n"
         "**`/session`** - tonight's credits, each spent where it pays the most\n"
         "**`/new`** - charts you haven't played that fit your level, leaning into your weak spots if you like\n"
         "**`/random`** - a random chart, filtered by level or difficulty"),
        ("Your scores",
         "**`/profile`** - how you play, and how well the model has predicted you; the Traits button shows what your own scores confirm\n"
         "**`/b50`** or **`/top`** - the 50 charts that make up your rating\n"
         "**`/chart`** - one chart: your score, the prediction, what each rank is worth, and what the chart asks of you; the Song button opens the whole song, Last play your newest run of it with its judgements\n"
         "**`/charts`** - browse by pattern (streams, hand swaps, slow rotations) or by level, with your scores beside each chart\n"
         "**`/scores`** - find your own scores by level, difficulty, rank, lamp or song\n"
         "**`/dxscore`** - DX stars and the charts closest to the next one\n"
         "**`/recent`** - your last sessions, new bests marked; pick a play from the menu under it, or pass `play:1`, to see one in full with its judgements\n"
         "**`/progress`** - your rating over time, and when the next thousand lands at your pace\n"
         + ("**`/wrapped`** - a year looked back on, from the plays Rasmai read: your most played charts, new bests and rating, as a picture to share\n" if bot.tree.get_command("wrapped") else "")
         + "**`/area`** - area travel: distance in each area, the next reward, and how many plays away it is\n"
         "**`/plates`** - version plates (FC, SSS, AP, FDX on a whole version) and what each still needs"),
        ("With others",
         "**`/compare`** - your scores against a player who opted in\n"
         "**`/friends`** - your DX NET friends' scores beside yours, by level, difficulty or song\n"
         "**`/leaderboard`** - opted-in players in this server\n"
         "**`/settings`** - defaults, a daily read that keeps your history complete, and who can see you\n"
         "**`/export`** - your scores as JSON, CSV or a file for Kamaitachi or AquaNet · **`/delete-account`** - remove one linked account, or delete everything stored about you\n"
         "**`/favorites`** - your favorite songs on DX NET, and adding to them from here; off until you turn it on"),
        ("Server and more",
         "**`/invite`** - add the bot to a server or your account · **`/ping`** - is maimai DX NET up, and when the next maintenance is\n"
         "**`/support`** - the support server, for problems and questions\n"
         "**`/server`** - switches for this server (Manage Server)"
         + f"\nEverything here is also on the web: [{site.split('://', 1)[-1]}/me]({site}/me/), sign in with Discord"),
        ("How picks are chosen",
         "Every chart is scored by the rating you'd **actually** gain once your "
         "best-50 is counted - a big jump on a chart outside your best-50 is worth "
         "nothing, so I don't suggest it. That's weighted by how likely you are to "
         "hit the target, read off your own accuracy curve, and by what you like playing.\n"
         "-# the numbers are a starting point. Knowing what a chart asks of you, and noticing what cost you on the last run, is the part that makes you better"),
    )
    box = cards.add(
        cards.card(palette.BRAND, "Rasmai"),
        "I keep all your maimai DX scores in one place: best 50, rating history, "
        "the patterns you lose points on, and what to play next based on how *you* play.")
    for name, value in sections:
        cards.fold(box, name, value, expanded=name == sections[0][0])
    cards.footer(box, "The first command after a session reads your scores, which takes 20-40 seconds")
    await interaction.response.send_message(view=cards.wrap(box), ephemeral=True)


@bot.tree.command(name="login", description="Connect your maimai account to the bot")
@app_commands.describe(region="Your maimai region (default International; Japan uses a SEGA ID), or a private server or Kamaitachi")
@app_commands.choices(region=[*REGION_CHOICES, *(app_commands.Choice(name=server, value=server) for server in LINKED), app_commands.Choice(name="Kamaitachi", value=KAMAITACHI)])
async def login(interaction: discord.Interaction, region: Optional[app_commands.Choice[str]] = None):
    chosen = region.value if region else "intl"
    if chosen == KAMAITACHI:
        await start_kamaitachi_login(interaction)
        return
    if chosen in LINKED:
        await send_server_card(interaction, chosen)
        return
    if chosen not in MAIMAI_BASE_URLS:
        chosen = "intl"
    if not region_supported(chosen):
        # a link that can never finish is worse than none: say so before anyone signs in anywhere
        await interaction.response.send_message(
            f"**{unsupported_region_text(chosen)}**\n\nSupport for more regions is planned. If you also play on an "
            "International or Japan account, run `/login` and pick its region to link that one.", ephemeral=True)
        return
    await send_login_card(interaction, chosen)


@bot.tree.command(name="accounts", description="Your linked accounts: official maimai, private servers like Mythos, and Kamaitachi")
@light_cooldown
async def accounts(interaction: discord.Interaction):
    await send_accounts_card(interaction)


@bot.tree.command(name="ping", description="Check that the bot is responding")
async def ping(interaction: discord.Interaction):
    latency = round(bot.latency * 1000)
    view = cards.notice("Pong", f"Round trip to Discord: **{latency}ms**", f"maimai servers: {describe()}",
                        hint="maintenance is 01:00-02:00 JST daily, 01:00-04:00 on Wednesdays",
                        colour=palette.OK if latency < 200 else palette.WAIT)
    await interaction.response.send_message(view=view, ephemeral=True)


@bot.tree.command(name="invite", description="Add Rasmai to your server or to your account, or open the web dashboard")
async def invite(interaction: discord.Interaction):
    site = get_public_base_url()
    # adds the bot to any server the person picks, with the permissions it needs, wherever /invite is run
    server = discord.ui.Button(label="Invite (Server)", url=server_invite_url())
    box = cards.card(palette.BRAND, "Rasmai")
    if DISCORD_BOT_INVITE:
        cards.add(box, (f"**Add Rasmai**\n[Install the bot]({DISCORD_BOT_INVITE})\n-# add it to a server, or to your own account so the commands work in DMs and in every server you are in",
                        discord.ui.Button(label="Invite (App Install)", url=DISCORD_BOT_INVITE)))
    else:
        cards.add(box, ("**Add Rasmai**\nNo invite link is set up on this instance.", server))
    cards.add(box, (f"**Your scores on the web**\n[{site.split('://', 1)[-1]}/me]({site}/me/) · sign in with Discord",
                    discord.ui.Button(label="Dashboard", url=f"{site}/me/")))
    # a button sits beside the row it belongs to; the server install has no row of its own unless it stood in for the app install
    cards.controls(box, server if DISCORD_BOT_INVITE else None)
    await interaction.response.send_message(view=cards.wrap(box), ephemeral=True)


@bot.tree.command(name="support", description="Join the Rasmai support server for problems, questions and suggestions")
async def support(interaction: discord.Interaction):
    view = cards.notice(
        "Rasmai support",
        "Something not working, or a question? Ask in the support server.\n"
        "Say which region you play on, what you ran and the exact error. "
        "**Never post your `/login` link, SEGA ID or password.**",
        colour=palette.BRAND, buttons=[discord.ui.Button(label="Support server", url=SUPPORT_INVITE)])
    await interaction.response.send_message(view=view, ephemeral=True)


@bot.tree.command(name="favorites", description="Your favorite songs on DX NET, and adding to them from Rasmai; off until you turn it on")
@light_cooldown
async def favorites(interaction: discord.Interaction):
    from rasmai.bot.builders.favorites import open_favorites
    from rasmai.bot.builders.results.view import ensure_linked
    await interaction.response.defer(ephemeral=True)
    if await ensure_linked(interaction):
        await open_favorites(interaction)


@bot.tree.command(name="delete-account", description="Remove one linked account with its scores, or delete everything stored about you")
async def delete_account(interaction: discord.Interaction):
    user_id = str(interaction.user.id)
    await interaction.response.defer(ephemeral=True)
    held = await asyncio.to_thread(accounts_held, user_id)
    # a private server's profile is stored on its own, and settings, a site sign-in or an application outlive every source, so someone with only those still has something to delete
    if not held["linked"] and not await asyncio.to_thread(account_exists, user_id) and not await asyncio.to_thread(get_user_settings, user_id):
        await interaction.followup.send("There is nothing stored about you to delete.", ephemeral=True)
        return
    view = DeleteAccountView(interaction.user.id, held)
    view.message = await interaction.followup.send(view=view, ephemeral=True, wait=True)
