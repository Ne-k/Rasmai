from typing import Any, Dict, List, Optional, Sequence, Tuple
import discord
import logging
import math

from rasmai.engine.analysis import ChartRef
from rasmai.bot.ui.formatting import TIER_SHORT, level_text
from rasmai.bot.ui import cards, emoji
from rasmai.bot.ui.components import MenuAction, OverflowMenu
from rasmai.bot.ui.views import OwnerOnlyLayout
from rasmai.scraping import wiki
from rasmai.bot.builders.charts.page import DIFFICULTY_STYLE
from rasmai.bot.builders.charts.song import build_song, build_song_details
from rasmai.bot.builders.charts.details import favorite_button, video_button
# from rasmai.bot.builders.charts.preview import preview_button        # Preview is off until it is tested
# from rasmai.bot.builders.charts.preview import full_video_button     # Video is off until the AstroDX folders are back on the server
from rasmai.bot.builders.charts.song_history import build_song_history
from rasmai.security import public_reason

logger = logging.getLogger(__name__)


def row_cost(buttons: Sequence[discord.ui.Button]) -> int:
    """Components a run of buttons takes in a card: the buttons, and a row for every five."""
    return len(buttons) + math.ceil(len(buttons) / 5)


def _chart_button(ref: ChartRef, row: Dict[str, Any], both_types: bool, disabled: bool = False) -> discord.ui.Button:
    """A chart's button: its tier, level and type, and the player's rank on it."""
    label = f"{TIER_SHORT.get(ref.difficulty, ref.difficulty[:3].upper())} {level_text(ref.level, ref.constant)}"
    if both_types:
        label += f" {ref.chart_type.upper()}"
    if row.get("played"):
        label += f" · {row['rank']}"
    return discord.ui.Button(label=label[:80], emoji=emoji.partial(f"diff_{ref.difficulty}"),
                             style=DIFFICULTY_STYLE.get(ref.difficulty, discord.ButtonStyle.secondary), disabled=disabled)


class SongDetailsView(OwnerOnlyLayout):
    """The song card's buttons: one per chart, beside that chart's row, opening its /chart page in place, and the links under the card."""

    def __init__(self, owner_id: int, title: str, refs: List[ChartRef], rows: List[Dict[str, Any]],
                 official: Optional[str] = None, wiki_url: str = "", region: str = "intl"):
        super().__init__(owner_id, timeout=600)
        self.title = title
        self.links: List[discord.ui.Button] = []
        if official:
            self.links.append(discord.ui.Button(label="Official video", style=discord.ButtonStyle.link, url=wiki.video_url(official)))
        if wiki_url:
            self.links.append(discord.ui.Button(label="Wiki page", style=discord.ButtonStyle.link, url=wiki_url))
        # where the song is ticked as a favorite, so it is one press away at the cabinet; a player who turned favorites on ticks it from here
        self.links.append(favorite_button(owner_id, region, title, refs[0].genre if refs else ""))
        both_types = len({r.chart_type for r in refs}) > 1
        self.openers: List[discord.ui.Button] = []
        for index, (ref, row) in enumerate(zip(refs, rows)):
            button = _chart_button(ref, row, both_types)
            button.callback = self._opener(index)
            self.openers.append(button)

    def _opener(self, page: int):
        async def callback(interaction: discord.Interaction) -> None:
            from rasmai.bot.state.cache import cache_get
            await interaction.response.defer()
            cached = cache_get(str(self.owner_id))
            try:
                _, files, view = await build_song(cached, self.title, page, self.owner_id)
            except Exception as error:
                logger.exception("song details button failed")
                await interaction.followup.send(f"Couldn't open that chart: {public_reason(error)}", ephemeral=True)
                return
            await cards.edit(interaction, files, view)
        return callback


class SongView(OwnerOnlyLayout):
    """A button per chart of the song; the one on screen is lit and disabled.

    In history mode the same buttons move between charts' score graphs, and the
    toggle in the last row flips between the chart page and its history."""

    # the footer's pointer to the menu, whose button alone does not say what is in it
    HINT = "video and favorites under ⋯"

    def __init__(self, owner_id: int, title: str, refs: List[ChartRef], rows: List[Dict[str, Any]], page: int,
                 history: bool = False, videos: Optional[Dict[Tuple[str, str], str]] = None, last_play: Optional[int] = None,
                 region: str = "intl"):
        super().__init__(owner_id, timeout=600)
        self.title = title
        self.history = history
        self.page = page
        self.videos = videos or {}
        both_types = len({r.chart_type for r in refs}) > 1
        self.charts: List[discord.ui.Button] = []
        if len(refs) > 1:
            for index, (ref, row) in enumerate(zip(refs, rows)):
                button = _chart_button(ref, row, both_types, disabled=index == page)
                button.callback = self._switcher(index)
                self.charts.append(button)
        toggle = discord.ui.Button(
            label="Chart details" if history else "Score history",
            style=discord.ButtonStyle.success if history else discord.ButtonStyle.secondary,
            emoji=emoji.partial("up") if not history else None,
        )
        toggle.callback = self._toggle
        overview = discord.ui.Button(label="Song", style=discord.ButtonStyle.secondary)
        overview.callback = self._overview
        friends = discord.ui.Button(label="Rival scores", style=discord.ButtonStyle.secondary)
        friends.callback = self._friends(refs[page])
        self.actions: List[discord.ui.Item] = [toggle, overview, friends]
        if last_play:
            # the chart's newest run on the recent list: judgements, timing, what each note type cost
            recent = discord.ui.Button(label="Last play", style=discord.ButtonStyle.secondary)
            recent.callback = self._last_play(last_play)
            self.actions.append(recent)
        # Preview, a short looping picture of the chart's busiest stretch, is off until it is tested: its code is kept, and this puts the button back
        # preview = preview_button(refs[page])
        # if preview is not None:
        #     self.actions.append(preview)
        # Video, the whole chart played with its song on a row of its own as the last row is full, is off until the AstroDX folders are back on the server: its code is kept, and this puts the button back
        # full_video = full_video_button(refs[page])
        # if full_video is not None:
        #     self.actions.append(full_video)
        # the video and the favorite open from one menu, the least pressed of the row
        self.more = OverflowMenu(MenuAction.of(video_button(refs[page], self.videos, both_types)),
                                 MenuAction.of(favorite_button(owner_id, region, title, refs[page].genre)))
        self.actions.append(self.more)

    @property
    def cost(self) -> int:
        """Components its buttons take in the card, the menu's entries among them."""
        return row_cost(self.charts) + row_cost(self.actions) + len(self.more.actions)

    def place(self, box: discord.ui.Container) -> "SongView":
        """Put the chart buttons and the row under them at the foot of the card, and the card in this view."""
        cards.controls(box, *self.charts)
        cards.controls(box, *self.actions)
        return self.add_item(box)

    async def _overview(self, interaction: discord.Interaction) -> None:
        """The song page: artist, BPM, version, every chart with a button to open it."""
        from rasmai.bot.state.cache import cache_get
        await interaction.response.defer()
        cached = cache_get(str(self.owner_id))
        try:
            _, files, view = await build_song_details(cached, self.title, owner_id=self.owner_id)
        except Exception as error:
            logger.exception("song overview button failed")
            await interaction.followup.send(f"Couldn't open the song: {public_reason(error)}", ephemeral=True)
            return
        await cards.edit(interaction, files, view)

    async def _show(self, interaction: discord.Interaction, page: int, history: bool) -> None:
        from rasmai.bot.state.cache import cache_get
        await interaction.response.defer()
        cached = cache_get(str(self.owner_id))
        try:
            if history:
                _, files, view = await build_song_history(cached, self.title, page, self.owner_id)
            else:
                _, files, view = await build_song(cached, self.title, page, self.owner_id)
        except Exception as error:
            logger.exception("song view button failed")
            await interaction.followup.send(f"Couldn't open that chart: {public_reason(error)}", ephemeral=True)
            return
        await cards.edit(interaction, files, view)

    def _switcher(self, page: int):
        async def callback(interaction: discord.Interaction) -> None:
            await self._show(interaction, page, self.history)
        return callback

    def _last_play(self, position: int):
        async def callback(interaction: discord.Interaction) -> None:
            from rasmai.bot.state.cache import cache_get
            from rasmai.bot.builders.history import build_lastplay
            from rasmai.bot.builders.history.lastplay import play_failed
            await interaction.response.defer()
            cached = cache_get(str(self.owner_id))
            if cached is None:
                await interaction.followup.send("Those results have expired - run the command again.", ephemeral=True)
                return
            try:
                _, files, view = await build_lastplay(cached, self.owner_id, position)
            except Exception as error:
                await play_failed(interaction, self.owner_id, error, "last play button failed")
                return
            await cards.edit(interaction, files, view)
        return callback

    def _friends(self, ref: ChartRef):
        async def callback(interaction: discord.Interaction) -> None:
            from rasmai.bot.builders.friends import show_chart_friends
            # friends' scores are the player's alone to see, so they come as a new private message, not on this one
            await interaction.response.defer(ephemeral=True, thinking=True)
            await show_chart_friends(interaction, self.owner_id, self.title, ref)
        return callback

    async def _toggle(self, interaction: discord.Interaction) -> None:
        await self._show(interaction, self.page, not self.history)
