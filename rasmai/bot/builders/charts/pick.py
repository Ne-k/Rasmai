from typing import List, Optional, Tuple
import random
import discord
from rasmai.bot.ui import cards, palette

from rasmai.engine.analysis import DIFFICULTY_ORDER
from rasmai.bot.state.cache import CachedAnalysis
from rasmai.bot.ui.formatting import TIER_NAMES, image_files
from rasmai.bot.ui.views import OwnerOnlyLayout
from rasmai.bot.builders.charts.index import charts_for, jacket_file, song_for_chart, songs_by_loose_key
from rasmai.bot.builders.charts.rows import _chart_rows, _song_card
from rasmai.bot.builders.charts.page import page_index
from rasmai.bot.builders.charts.song import _title_link, build_song
from rasmai.bot.builders.charts.ladder import entry_note


async def build_random(cached: CachedAnalysis, owner_id: int, level: Optional[str], difficulty: Optional[str],
                       unplayed: bool) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    a = cached.analyzer
    loose_map = songs_by_loose_key(cached)
    pool = [
        ref for ref in a.chart_index.values()
        if ref.difficulty in DIFFICULTY_ORDER and a.chart_index.playable(ref)
        and (not level or str(ref.level).strip() == level)
        and (not difficulty or ref.difficulty == difficulty)
        # a random pick is something to go and play, so a song still behind an unlock is no use
        and (not unplayed or (song_for_chart(loose_map, ref) is None and not ref.locked))
    ]
    if not pool:
        return None, [], cards.notice("Nothing matches", "No chart fits those filters. Loosen the level or difficulty.", colour=palette.LOOKUP)
    ref = random.choice(pool)
    song = song_for_chart(loose_map, ref)
    refs = charts_for(ref.title, a.chart_index)
    expected = a.play_profile.expected_for(ref.constant, ref.difficulty) if song is None and a.play_profile else 0.0
    usual = [f"you'd usually land ~{expected:.1f}% here"] if expected else []
    # the picture names the pick over its table, where the reply's text used to
    rows = _chart_rows(cached, refs)
    for other, row in zip(refs, rows):
        row["notes"] = other.notes
        if other is ref:
            row["about"] = [f"{TIER_NAMES.get(ref.difficulty, ref.difficulty.upper())} {ref.level} {ref.chart_type.upper()}", *usual]
    shot = await _song_card(cached, ref.title, refs, rows, highlight=f"{ref.chart_type} {ref.difficulty}", eyebrow="Random chart")
    subtext = ""
    said: List[str] = []
    if shot is None:
        subtext = f"**{TIER_NAMES.get(ref.difficulty, ref.difficulty.upper())} {ref.level}** · {ref.chart_type.upper()} · const {ref.constant:.1f}\n{ref.artist} · {ref.genre}"
        if song is None:
            said.append("**Your score**\nnever played" + "".join(f"\n-# {line}" for line in usual))
        else:
            said.append(f"**Your score**\n**{float(song.accuracy):.4f}%** {song.current_rank} · rating {int(song.rating)}")
        said.append(f"**Best-50**\n{entry_note(cached, ref, song)}")
    files = image_files(shot, "rasmai-song.png")
    thumb = jacket_file(cached, ref.cover)
    if thumb:
        files.append(thumb)
    box = cards.card(palette.LOOKUP, _title_link(ref.title, ref), subtext, above=discord.utils.escape_markdown(a.player.name),
                     thumbnail=f"attachment://{thumb.filename}" if thumb else "")
    cards.add(box, discord.ui.Separator() if said else None, *said)
    cards.footer(cards.image(box, "rasmai-song.png" if shot else None), f"one of {len(pool)} charts that fit")
    view = RandomView(owner_id, level, difficulty, unplayed, ref.title, page_index(refs, ref.chart_type, ref.difficulty))
    return None, files, view.add_item(cards.controls(box, *view.buttons))


class RandomView(OwnerOnlyLayout):
    def __init__(self, owner_id: int, level: Optional[str], difficulty: Optional[str], unplayed: bool,
                 title: str = "", page: Optional[int] = None):
        super().__init__(owner_id, timeout=600)
        self.level, self.difficulty, self.unplayed = level, difficulty, unplayed
        self.title, self.page = title, page
        self.message: Optional[discord.Message] = None
        again = discord.ui.Button(label="Another", style=discord.ButtonStyle.primary)
        again.callback = self._again
        self.buttons = [again]
        if title:
            details = discord.ui.Button(label="Chart details", style=discord.ButtonStyle.secondary)
            details.callback = self._details
            self.buttons.append(details)

    async def _details(self, interaction: discord.Interaction) -> None:
        from rasmai.bot.state.cache import cache_get
        await interaction.response.defer()
        cached = cache_get(str(self.owner_id))
        _, files, view = await build_song(cached, self.title, self.page, self.owner_id)
        await cards.edit(interaction, files, view)
        if view is not None:
            view.message = self.message

    async def _again(self, interaction: discord.Interaction) -> None:
        from rasmai.bot.state.cache import cache_get
        await interaction.response.defer()
        cached = cache_get(str(self.owner_id))
        if cached is None:
            await interaction.followup.send("Those results have expired - run the command again.", ephemeral=True)
            return
        _, files, view = await build_random(cached, self.owner_id, self.level, self.difficulty, self.unplayed)
        await cards.edit(interaction, files, view)
        if view is not None:
            view.message = self.message
