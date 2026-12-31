from functools import partial
from typing import Any, Dict, List
import asyncio

import discord

from rasmai.bot.ui import cards, palette
from rasmai.bot.ui.login import send_login_card, start_kamaitachi_login
from rasmai.bot.ui.private import send_server_card
from rasmai.bot.ui.views import OwnerOnlyLayout
from rasmai.config import MAIMAI_BASE_URLS, REGION_NAMES
from rasmai.engine import analysis
from rasmai.scraping.kamaitachi import link_ready
from rasmai.storage.db import LINKED, get_connected_account, get_linked, score_servers, third_party_servers

SHOWN = 6           # private servers with a row of their own; nobody plays on more, and an importer can make up any number of names


def _best50(user_id: str, server: str) -> int:
    from rasmai.bot.state.snapshots import analyzer_from_server
    analyzer = analyzer_from_server(user_id, server)
    if analyzer is None:
        return 0
    analyzer.build_profile()
    return analysis.build_best50(analyzer.songs).total


def accounts_held(user_id: str) -> Dict[str, Any]:
    """Everything the /accounts card says: the maimai account, the private servers with their best 50, the Kamaitachi profile and its sources.

    :param user_id: The Discord user id.
    :type user_id: str
    :rtype: Dict[str, Any]
    """
    sources = score_servers(user_id)
    charts = {row["server"]: row["charts"] for row in sources}
    names = third_party_servers(user_id)
    return {"account": get_connected_account(user_id, False) or {}, "linked": {server: held for server in LINKED if (held := get_linked(user_id, server))}, "sources": sources, "more": max(0, len(names) - SHOWN),
            "servers": [{"server": name, "charts": charts.get(name, 0), "best50": _best50(user_id, name)} for name in names[:SHOWN]]}


def _count(charts: int) -> str:
    return f"{charts:,} chart{'' if charts == 1 else 's'}"


class AccountsCard(OwnerOnlyLayout):
    """The /accounts card: what is linked, which scores are official, and the way to change either."""

    def __init__(self, owner_id: int, held: Dict[str, Any], said: str = ""):
        super().__init__(owner_id, timeout=600)
        self.held, self.said = held, said
        self._draw()

    def _draw(self) -> None:
        self.clear_items()
        safe = discord.utils.escape_markdown
        account, linked, sources = self.held["account"], self.held["linked"], self.held["sources"]
        profile = account.get("officialProfile") or {}
        box = cards.card(palette.PLAYER, "Your accounts", "Your rating, best 50 and history come from official scores. Scores from private servers like Mythos and Missless only help predict what you'd score.")

        def button(label: str, press: Any, style: discord.ButtonStyle = discord.ButtonStyle.secondary) -> discord.ui.Button:
            made = discord.ui.Button(label=label, style=style)
            made.callback = press
            return made

        region = str(account.get("region") or "")
        rating = int(profile.get("rating") or 0) if not profile.get("server") else 0
        signed_in = bool(account.get("token"))
        if signed_in:
            line = f"{REGION_NAMES.get(region, region)} · {safe(str(profile.get('name') or 'your account'))}" + (f" · **{rating:,}**" if rating else "")
            state = "The sign-in has expired. Link it again to read new scores." if account.get("sessionExpired") else "Read from maimai DX NET"
        else:
            came = "so these come through Kamaitachi" if account.get("kamaitachi") else "so these are from your last read"
            line = f"Not linked, {came} · **{rating:,}**" if rating else "Not linked"
            state = "" if rating else "Link maimai DX NET to see your official scores"
        cards.add(box, discord.ui.Separator(), (
            f"**Official**\n{line}" + (f"\n-# {state}" if state else ""),
            button("Link again" if signed_in else "Link maimai", self._maimai,
                   discord.ButtonStyle.primary if not signed_in or account.get("sessionExpired") else discord.ButtonStyle.secondary)))

        cards.add(box, discord.ui.Separator(), "**Private servers**" if self.held["servers"] else "")
        for row in self.held["servers"]:
            words = f"{safe(row['server'])} · " + (f"{_count(row['charts'])} · best 50 **{row['best50']:,}**" if row["charts"] else "no scores yet")
            mine = linked.get(row["server"])
            if mine:
                words += f"\n-# Linked as {safe(mine['player'] or 'your account')}" if mine["linked"] else "\n-# The sign-in has expired. Link it again to read new scores."
            cards.add(box, (words, button("Manage", partial(send_server_card, server=row["server"]))) if mine else words)
        if self.held["more"]:
            cards.add(box, f"-# and {self.held['more']} more")
        for server in LINKED:
            if server not in linked:
                cards.add(box, (f"**{server}**\nNot linked", button(f"Link {server}", partial(send_server_card, server=server))))

        follows = str(account.get("kamaitachi") or "")
        if follows or link_ready():
            cards.add(box, discord.ui.Separator(), (
                "**Kamaitachi**\n" + (f"Following {safe(follows)}" if follows else "Not linked"),
                button("Connect again" if follows else "Connect", self._kamaitachi) if link_ready() else None))
        sources = [row for row in sources if not row["fixed"]]
        if sources:
            menu = discord.ui.Select(placeholder="None of them are official", min_values=0, max_values=min(25, len(sources)), options=[
                discord.SelectOption(label=row["server"], value=str(at), default=row["official"], description=_count(row["charts"]))
                for at, row in enumerate(sources[:25])])
            menu.callback = self._sort(menu, [row["server"] for row in sources[:25]], [row["server"] for row in sources[25:] if row["official"]])
            cards.add(box, "**Which of these are official?**\n-# maimai DX NET always is. Rasmai sorted the rest, so fix any it got wrong.")
            cards.controls(box, menu)
        servers = [row["server"] for row in self.held["servers"]]
        typed = servers[0].replace("`", "") if servers else ""       # not escaped: inside code a backslash shows
        cards.footer(box, f"`server:{typed}` on /b50, /recent or /analyze shows that server's scores" if servers else "", self.said)
        cards.add(self, box)

    async def _maimai(self, interaction: discord.Interaction) -> None:
        region = str(self.held["account"].get("region") or "")
        await send_login_card(interaction, region if region in MAIMAI_BASE_URLS else "intl")

    async def _kamaitachi(self, interaction: discord.Interaction) -> None:
        await start_kamaitachi_login(interaction)

    def _sort(self, menu: discord.ui.Select, names: List[str], unlisted: List[str]) -> Any:
        async def callback(interaction: discord.Interaction) -> None:
            from rasmai.web.dashboard.imports import choose_sources
            await interaction.response.defer()
            user_id = str(self.owner_id)
            await asyncio.to_thread(choose_sources, user_id, [names[int(at)] for at in menu.values] + unlisted)
            self.held, self.said = await asyncio.to_thread(accounts_held, user_id), "Saved"
            self._draw()
            await interaction.edit_original_response(view=self)
        return callback


async def send_accounts_card(interaction: discord.Interaction) -> None:
    """Reply to /accounts, privately.

    :param interaction: The Discord interaction the command arrived on.
    :type interaction: discord.Interaction
    """
    await interaction.response.defer(ephemeral=True)
    view = AccountsCard(interaction.user.id, await asyncio.to_thread(accounts_held, str(interaction.user.id)))
    await cards.edit(interaction, [], view)
