from typing import Any, Dict, List, Optional, Tuple
import asyncio

import discord
from rasmai.bot.ui import cards, palette

from rasmai.bot.state.cache import CachedAnalysis
from rasmai.bot.ui.formatting import TIER_SHORT, chart_link, image_files, level_text, today
from rasmai.bot.ui.views import OwnerOnlyLayout
from rasmai.engine.plates import GOAL_LABELS, ORDERS, PLATE_KEYS, chance_text, plate_choices, plate_missing, plate_overview, plate_standing
from rasmai.images.pages import plate_detail_image_html, plates_image_html
from rasmai.images.render import cover_html_factory

# missing charts listed in one reply; the rest are counted
SHOWN = 20

LEGEND = "-# FC full combo · SSS 100% · AP all perfect · FDX full sync DX · Clear 80%"

# the sort menu, and the heading over the charts it orders
ORDER_LABELS = {"likely": "Most likely first", "unlikely": "Least likely first"}


def _line(plate: Dict[str, Any]) -> str:
    goals = " · ".join(f"{g['label']} {'✓' if g['met'] >= g['required'] else g['met']}" for g in plate["goals"])
    name = f"**{plate['reading']}** {plate['name']}" if plate["reading"] else f"**{plate['name']}**"
    return f"{name} · {goals} · of {plate['required']}"


async def build_plates(cached: CachedAnalysis, owner_id: int, plate: Optional[str] = None, goal: Optional[str] = None,
                       order: str = "likely") -> Tuple[None, List[discord.File], "PlatesView"]:
    """Every plate at a glance with its picture, or with `plate` the charts one plate still needs.

    :param cached: The player's analysis, held in memory.
    :type cached: CachedAnalysis
    :param owner_id: The Discord user the menus answer to.
    :type owner_id: int
    :param plate: The plate's key, its kanji such as ``"真"``.
    :type plate: Optional[str]
    :param goal: The condition's kanji, such as ``"極"``; defaults to the first one not yet met.
    :type goal: Optional[str]
    :param order: ``"likely"`` to list the charts most likely to meet it first, ``"unlikely"`` the longest shots first.
    :type order: str
    :rtype: Tuple[None, List[discord.File], PlatesView]
    """
    a = cached.analyzer
    plates = [p for p in await asyncio.to_thread(plate_overview, a.songs, a.chart_index) if p["required"]]
    order = order if order in ORDERS else "likely"
    if plate in PLATE_KEYS:
        files, goal, box = await _detail(cached, plates, plate, goal, order)
        view = PlatesView(owner_id, plate, goal, order)
        return None, files, view.fill(box)
    from rasmai.bot.builders.results import _image
    player = a.player
    shot = await _image(cached, "plates", lambda: plates_image_html(plates, player.name, player.avatar_base64, date_text=today()))
    earned, closest = plate_standing(plates)
    near = ""
    if closest:
        nearest, nearest_goal = closest
        near = (f" · closest: **{nearest_goal['title'] or nearest['name'] + ' ' + nearest_goal['label']}**, "
                f"{nearest_goal['required'] - nearest_goal['met']} to go")
    head = f"**{earned}** earned{near}"
    files = image_files(shot, "rasmai-plates.png")
    # the image carries every plate's bars and counts
    box = cards.card(palette.RATING, "Version plates", head + ("\n-# pick a plate below to list the charts it still needs" if shot is not None else ""),
                     above=discord.utils.escape_markdown(player.name))
    cards.add(box, discord.ui.Separator())
    if shot is None:
        cards.listing(cards.add(box, LEGEND), [_line(p) for p in plates], after=2 + 2 * 2)     # the footer and its line, and the two menus
    cards.footer(cards.image(box, *files), "BASIC to MASTER of every chart in the version; Mai is every standard chart to FiNALE, Re:MASTER too")
    return None, files, PlatesView(owner_id, None, None, order).fill(box)


async def _detail(cached: CachedAnalysis, plates: List[Dict[str, Any]], key: str,
                  goal: Optional[str], order: str) -> Tuple[List[discord.File], str, discord.ui.Container]:
    a = cached.analyzer
    rule = PLATE_KEYS[key]
    progress = next((p for p in plates if p["key"] == key), None)
    if goal not in rule.goals:
        # the first condition still open, so picking a plate answers the question being asked
        open_goals = [g["goal"] for g in (progress or {}).get("goals", []) if g["met"] < g["required"]]
        goal = open_goals[0] if open_goals else rule.goals[-1]
    detail = await asyncio.to_thread(plate_missing, a.songs, a.chart_index, key, goal, a.play_profile, order)
    rows = detail["missing"]
    heading = ORDER_LABELS[order] if detail["odds"] else "Closest first"
    shot = None
    if detail["required"]:
        from rasmai.bot.builders.results import _image
        shot = await _image(cached, f"plate:{key}:{goal}:{order}", lambda: plate_detail_image_html(
            detail, a.player.name, a.player.avatar_base64, rows[:SHOWN], heading, date_text=today(), cover_html=cover_html_factory(a.jacket_path)))
    files = image_files(shot, "rasmai-plate.png")
    name = f"{detail['title']} · {detail['name']}" if detail["title"] else f"{detail['name']} {detail['label']}"
    box = cards.card(palette.RATING, f"{name}: {detail['met']} of {detail['required']}" if detail["required"] and shot is None else name,
                     above=discord.utils.escape_markdown(a.player.name))
    if not detail["required"]:
        return files, goal, cards.add(box, "Your region has no charts for this plate yet.")
    if not rows:
        return files, goal, cards.add(box, "Every chart meets it. Plate earned.")
    cards.add(box, discord.ui.Separator())
    # the plate's own controls: two plate menus, condition, sort, and the button back
    after = 1 + 2 + 2 + 2 + 2 + 2 + 2
    if shot is not None:
        # the image draws each chart's level, what it lacks and its chance under the same number, so the card links the first three
        cards.add(box, f"{len(rows)} to go\n**{heading}**")
        cards.listing(box, [f"`{n}` {chart_link(r['title'], r['type'], r['difficulty'], r['cover'])}" for n, r in enumerate(rows[:3], 1)], after=after)
        cards.image(box, *files)
        return files, goal, box
    lines = [f"{chart_link(r['title'], r['type'], r['difficulty'], r['cover'], limit=28)} "
             f"{TIER_SHORT.get(r['difficulty'], '')}{' DX' if r['type'] == 'dx' else ''} {level_text(r['level'], r['constant'])} · {r['need']}"
             + (f" · **{chance_text(r['chance'])}** chance" if r["chance"] is not None else "")
             for r in rows[:SHOWN]]
    more = len(rows) - len(lines)
    cards.add(box, f"{len(rows)} to go, {heading.lower()}")
    # listing keeps what the text room allows and logs the rest, so the count says how many were left off
    kept = cards.listing(box, lines, after=after)
    more += len(lines) - kept
    return files, goal, cards.add(box, f"-# and {more} more" if more > 0 else "")


class PlatesView(OwnerOnlyLayout):
    def __init__(self, owner_id: int, plate: Optional[str], goal: Optional[str], order: str):
        super().__init__(owner_id, timeout=600)
        self.plate, self.goal, self.order = plate, goal, order
        # 28 plates is over a menu's 25, so the plates up to FiNALE and the DX ones get a menu each
        choices = plate_choices()
        self.menus: List[discord.ui.Item] = []
        for row, (placeholder, older) in enumerate((("Plates to FiNALE", True), ("DX plates", False))):
            options = [discord.SelectOption(label=label, value=key, default=key == plate)
                       for label, key in choices if (PLATE_KEYS[key].versions[-1] < "200") == older]
            pick = discord.ui.Select(placeholder=placeholder, options=options)
            pick.callback = self._picker(pick, plate=True)
            self.menus.append(pick)
        if plate:
            goals = discord.ui.Select(placeholder="Condition", options=[
                discord.SelectOption(label=GOAL_LABELS[g], value=g, default=g == goal) for g in PLATE_KEYS[plate].goals])
            goals.callback = self._picker(goals, plate=False)
            self.menus.append(goals)
            sort = discord.ui.Select(placeholder="Sort", options=[
                discord.SelectOption(label=label, value=value, default=value == order) for value, label in ORDER_LABELS.items()])
            sort.callback = self._sorter(sort)
            self.menus.append(sort)
            back = discord.ui.Button(label="All plates", style=discord.ButtonStyle.secondary)
            back.callback = self._back
            self.menus.append(back)

    def fill(self, box: discord.ui.Container) -> "PlatesView":
        for item in self.menus:
            cards.controls(box, item)
        return self.add_item(box)

    async def _redraw(self, interaction: discord.Interaction, plate: Optional[str], goal: Optional[str], order: Optional[str] = None) -> None:
        from rasmai.bot.state.cache import cache_get
        await interaction.response.defer()
        cached = cache_get(str(self.owner_id))
        if cached is None:
            await interaction.followup.send("Those results have expired - run the command again.", ephemeral=True)
            return
        _, files, view = await build_plates(cached, self.owner_id, plate, goal, order or self.order)
        await cards.edit(interaction, files, view)

    def _picker(self, select: discord.ui.Select, plate: bool):
        async def callback(interaction: discord.Interaction) -> None:
            if plate:
                await self._redraw(interaction, select.values[0], None)
            else:
                await self._redraw(interaction, self.plate, select.values[0])
        return callback

    def _sorter(self, select: discord.ui.Select):
        async def callback(interaction: discord.Interaction) -> None:
            await self._redraw(interaction, self.plate, self.goal, select.values[0])
        return callback

    async def _back(self, interaction: discord.Interaction) -> None:
        await self._redraw(interaction, None, None)
