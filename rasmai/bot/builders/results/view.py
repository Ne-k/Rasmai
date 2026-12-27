from typing import List, Optional, Sequence, Tuple
import asyncio
import discord
import logging
import math

from rasmai.engine import analysis
from rasmai.bot.state.cache import ANALYSIS_TTL, VIEWING, CachedAnalysis, cache_get
from rasmai.bot.core import command_context, interaction_gone, private_only, refresh_wait, relink_notice, relink_told, tell_it_is_ready
from rasmai.errors import report
from rasmai.bot.ui import cards
from rasmai.bot.ui.views import OwnerOnlyLayout
from rasmai.scraping.scraper import SessionRejected, SignedOutMidRead
from rasmai.config import support_line
from rasmai.security import public_reason
from rasmai.bot.ui.login import send_login_card
from rasmai.storage.db import get_connected_account, home_view, third_party_servers
from rasmai.storage.db.servers import UNSAFE
from rasmai.bot.builders.results.embeds import (
    FOCUS_LABELS, PAGE_TITLES, SESSION_DEFAULT, build_analyze, build_new, build_plan, build_profile, build_session,
)
from rasmai.bot.builders.results.loading import ensure_target_play_counts, load_analysis
from rasmai.bot.builders.results.stored import note_read_age
from rasmai.bot.builders.traits import traits_card
from rasmai.bot.builders import favorites
from rasmai.bot.builders.charts.details import favorites_button

logger = logging.getLogger(__name__)


OUTPUT_LABELS = {"both": "Image + text", "image": "Image only", "embed": "Text only"}


# a shade under Discord's fifteen-minute interaction token, so the edit that greys the buttons out still lands
VIEW_TIMEOUT = min(ANALYSIS_TTL.total_seconds(), 14 * 60)


NOT_LINKED_INTRO = "It seems like you haven't created an account yet - run `/login` to get started."


async def failure_reply(interaction: discord.Interaction, failure: str, error: Exception) -> dict:
    """What a failed command's reply becomes: the plain reason, or when maimai refused the login, the relink message and its button.

    :param interaction: The command's interaction.
    :type interaction: discord.Interaction
    :param failure: The command's own sentence, such as "Something went wrong building your route."
    :type failure: str
    :param error: What went wrong.
    :type error: Exception
    :returns: The ``content`` and ``view`` to edit the reply to: a notice card, which can replace a reply that is one.
    :rtype: dict
    """
    if isinstance(error, SessionRejected):
        user_id = str(interaction.user.id)
        account = await asyncio.to_thread(get_connected_account, user_id, False)
        relink_told(interaction)        # this reply says it, so the reminder after the command does not
        return {"content": None, "view": relink_notice((account or {}).get("sessionExpired") or "")}
    if isinstance(error, SignedOutMidRead):
        # the stored sign-in still works and only this read was signed out, so the reason's try-again is the reply and there is no bug to report
        return {"content": None, "view": cards.notice(failure, f"-# {public_reason(error)}")}
    if interaction_gone(error):
        # the read outlasted the fifteen minutes Discord keeps a command open for: nothing broke, and the reply cannot be edited any more,
        # so they are told by message. The edit this returns for will be refused too, which every caller already shrugs off
        await tell_it_is_ready(interaction)
        return {"content": None, "view": None}
    error_id = report(error, failure, await command_context(interaction))
    return {"content": None, "view": cards.notice(failure, f"-# {public_reason(error)}", support_line(error_id))}


UNKNOWN_MESSAGE = 10008


async def deliver(interaction: discord.Interaction, ephemeral: bool, *, files: Sequence[discord.File],
                  view: Optional[discord.ui.LayoutView]) -> Optional[discord.Message]:
    """Put a finished reply on the message the person is waiting at, or in a new one when that message is gone.

    The "thinking" message can be deleted while the scores are read, and Discord then refuses the edit as an unknown message.
    The reply goes out as a new message and is not reported as an error.

    :param interaction: The command's interaction.
    :type interaction: discord.Interaction
    :param ephemeral: Whether the reply was deferred as the person's alone.
    :type ephemeral: bool
    :param files: The files to attach.
    :type files: Sequence[discord.File]
    :param view: The card, or None for a picture alone.
    :type view: Optional[discord.ui.LayoutView]
    :returns: The message the reply is on, or None when it could not be put anywhere.
    :rtype: Optional[discord.Message]
    """
    try:
        return await cards.edit(interaction, files, view)
    except discord.NotFound as error:
        if error.code != UNKNOWN_MESSAGE:
            raise
    logger.info("the reply to %s for %s was deleted while it was built; sending it as a new message",
                getattr(interaction.command, "qualified_name", "?"), interaction.user.id)
    for file in files:
        file.reset()        # the refused edit read them to the end
    extra = {"view": view} if view is not None else {}
    try:
        return await interaction.followup.send(files=list(files), ephemeral=ephemeral, wait=True,
                                               allowed_mentions=discord.AllowedMentions.none(), **extra)
    except discord.NotFound:
        return None         # the interaction is gone with it: there is nowhere left to answer


async def ensure_linked(interaction: discord.Interaction) -> bool:
    """Whether there is an account for the command to show; when not, answer with the login card (ephemeral) and say so.

    This settles which scores the reply is about too: the server the command named, or else the player's own, which for
    somebody without one official score are those of their largest server.

    :param interaction: The Discord interaction the command arrived on.
    :type interaction: discord.Interaction
    :rtype: bool
    """
    user_id = str(interaction.user.id)
    asked = VIEWING.get()
    if asked:
        servers = await asyncio.to_thread(third_party_servers, user_id)
        found = next((name for name in servers if name.casefold() == asked.casefold()), "")
        VIEWING.set(found)
        if found:
            return True
        yours = ", ".join(f"**{discord.utils.escape_markdown(name)}**" for name in servers)
        await cards.edit(interaction, [], cards.notice(
            f"No scores from {discord.utils.escape_markdown(UNSAFE.sub("", asked))}",
            f"You have scores from {yours}." if yours else "You have no scores from private servers like Mythos or Missless. `/accounts` shows what you have linked.",
            hint="leave `server` out for your official scores"))
        return False
    home = await asyncio.to_thread(home_view, user_id)
    if home is not None:
        VIEWING.set(home)
        return True
    await send_login_card(interaction, "intl", intro=NOT_LINKED_INTRO)
    return False


# the levels the /new dropdown offers; with the six tiers and "any level" that is 24 options, under Discord's 25
NEW_LEVELS = ("7+", "8", "8+", "9", "9+", "10", "10+", "11", "11+", "12", "12+", "13", "13+", "14", "14+", "15")


class ResultsView(OwnerOnlyLayout):
    """Switch between the four views of one analysis without scraping again. The controls are made here, each with the row it
    takes, and go under the card with `holding`."""

    MODES = (("analyze", "Analyze"), ("plan", "Plan"), ("session", "Session"), ("new", "New charts"), ("profile", "Profile"), ("traits", "Traits"))

    def __init__(self, owner_id: int, mode: str, *, target: Optional[int] = None, stretch: bool = False,
                 page: int = 0, difficulty: Optional[str] = None, output: str = "both", challenge: str = "balanced",
                 min_level: Optional[str] = None, credits: int = SESSION_DEFAULT, focus: Optional[str] = None,
                 level: Optional[str] = None, region: str = "intl", picks: Sequence[Tuple[str, int]] = ()):
        super().__init__(owner_id, timeout=VIEW_TIMEOUT)
        self.picks = list(picks)[:25]
        self.min_level = min_level
        self.level = level
        self.credits = max(1, min(20, credits))
        self.focus = focus if focus in FOCUS_LABELS else None
        self.output = output if output in OUTPUT_LABELS else "both"
        self.challenge = challenge if challenge in analysis.CHALLENGES else "balanced"
        self.mode = mode
        self.target = target
        self.stretch = stretch
        self.page = page
        self.difficulty = difficulty
        self.message: Optional[discord.Message] = None
        self.controls: List[discord.ui.Item] = []

        for key, label in self.MODES:
            button = discord.ui.Button(
                label=label, row=0 if key != "traits" else 4,      # five per row: traits sits beside Refresh
                style=discord.ButtonStyle.primary if key == mode else discord.ButtonStyle.secondary,
                disabled=key == mode,
            )
            button.callback = self._switcher(key)
            self.controls.append(button)
        refresh = discord.ui.Button(label="Refresh", row=4, style=discord.ButtonStyle.success)
        refresh.callback = self._refresh
        self.controls.append(refresh)
        if mode in ("analyze", "plan", "session", "new"):
            # the picks are played at the cabinet, where a favorite is one press away, so offer the DX NET page or, with favorites on, a menu that ticks them
            self.controls.append(self._favorites_item(region, mode))
        if mode == "session":
            fewer = discord.ui.Button(label="- 1 credit", row=1, style=discord.ButtonStyle.secondary, disabled=self.credits <= 1)
            fewer.callback = self._credits(-1)
            self.controls.append(fewer)
            self.controls.append(discord.ui.Button(label=f"{self.credits} credit{'s' if self.credits != 1 else ''}", row=1,
                                                   style=discord.ButtonStyle.primary, disabled=True))
            more = discord.ui.Button(label="+ 1 credit", row=1, style=discord.ButtonStyle.secondary, disabled=self.credits >= 20)
            more.callback = self._credits(1)
            self.controls.append(more)
            three = discord.ui.Button(label="+ 3", row=1, style=discord.ButtonStyle.secondary, disabled=self.credits >= 18)
            three.callback = self._credits(3)
            self.controls.append(three)
        if mode not in ("profile", "traits"):
            targets = discord.ui.Select(
                placeholder=f"Targets: {analysis.challenge_for(self.challenge).label}", row=2, min_values=1, max_values=1,
                options=[
                    discord.SelectOption(label=mode_.label, value=key, default=key == self.challenge,
                                         description={"easy": "the surest step, about a coin flip", "balanced": "best expected gain, one in four",
                                                      "hard": "a stretch, about one in six",
                                                      "extreme": "the biggest gain on the board, about one in ten"}.get(key, ""))
                    for key, mode_ in analysis.CHALLENGES.items()
                ],
            )
            targets.callback = self._pick_challenge(targets)
            self.controls.append(targets)

        if mode in ("plan", "new"):
            prev_button = discord.ui.Button(label="Prev", row=1 if mode == "plan" else 4, style=discord.ButtonStyle.secondary)
            prev_button.callback = self._pager(-1)
            self.controls.append(prev_button)
            next_button = discord.ui.Button(label="Next", row=1 if mode == "plan" else 4, style=discord.ButtonStyle.secondary)
            next_button.callback = self._pager(1)
            self.controls.append(next_button)
        if mode == "plan":
            toggle = discord.ui.Button(
                label="Grind targets" if stretch else "Stretch targets", row=1,
                style=discord.ButtonStyle.success if stretch else discord.ButtonStyle.danger,
            )
            toggle.callback = self._toggle_stretch
            self.controls.append(toggle)
        if mode == "analyze":
            # hold the picks to one level; a single constant or a range is typed on the command itself
            options = [discord.SelectOption(label="Any level", value="lv:any", default=level is None, description="everything your scores reach")]
            options += [discord.SelectOption(label=f"Level {lv}", value=f"lv:{lv}", default=(lv == level), description="only this level")
                        for lv in reversed(NEW_LEVELS)]
            shown_scope = analysis.describe_span(level) if level else "any level"
            level_select = discord.ui.Select(placeholder=f"Picks: {shown_scope}", row=1, min_values=1, max_values=1, options=options[:25])
            level_select.callback = self._pick_level(level_select)
            self.controls.append(level_select)
        if mode == "new":
            # one dropdown carries both filters: the difficulty tiers, then the levels; either half keeps the other as it is
            tiers = (("Expert and up", "any"), ("Master", "master"), ("Re:Master", "remaster"), ("Expert", "expert"),
                     ("Advanced", "advanced"), ("Basic", "basic"))
            tier_label = dict(tiers).get("any") if not difficulty else next((lb for lb, v in tiers if v == difficulty), difficulty)
            # the menu holds two filters but Discord allows one pre-selected option, so the level is
            # marked when one is chosen and the tier otherwise; the placeholder carries both either way
            options = [discord.SelectOption(label=label, value=value, default=(level is None and value == (difficulty or "any")),
                                            description="difficulty")
                       for label, value in tiers]
            options.append(discord.SelectOption(label="Any level", value="lv:any", description="the range your scores suggest"))
            options += [discord.SelectOption(label=f"Level {lv}", value=f"lv:{lv}", default=(lv == level), description="only this level")
                        for lv in reversed(NEW_LEVELS)]
            shown = options[:25]
            for extra in [option for option in shown if option.default][1:]:
                extra.default = False          # one default, whatever a later edit adds to the menu
            select = discord.ui.Select(placeholder=f"{tier_label} · level {level or 'any'}", row=1, min_values=1, max_values=1, options=shown)
            select.callback = self._pick_difficulty(select)
            self.controls.append(select)
            focus = discord.ui.Select(
                placeholder="Focus: " + (FOCUS_LABELS[self.focus] if self.focus else "none"), row=3, min_values=1, max_values=1,
                options=[
                    discord.SelectOption(label="No focus", value="none", default=self.focus is None),
                    discord.SelectOption(label="Where you lose points", value="weak", default=self.focus == "weak",
                                         description="charts with the traits you score below your curve on"),
                    discord.SelectOption(label="Where you shine", value="strong", default=self.focus == "strong",
                                         description="charts with the traits you score above your curve on"),
                ],
            )
            focus.callback = self._pick_focus(focus)
            self.controls.append(focus)

    @property
    def cost(self) -> int:
        """The components the controls take under a card: each, and the row holding it."""
        return len(self.controls) + len({item.row for item in self.controls})

    def holding(self, box: discord.ui.Container) -> "ResultsView":
        """Put the controls under the card in the rows they had under an embed, and the card in the view."""
        for row in range(5):
            cards.controls(box, *(item for item in self.controls if item.row == row))
        return self.add_item(box)

    def _favorites_item(self, region: str, mode: str) -> discord.ui.Item:
        """The DX NET link, or with the favorites feature on and picks on the page, a menu of them to tick; on /new,
        whose rows are all taken, one button that ticks the whole page."""
        user_id = str(self.owner_id)
        if not self.picks or not favorites.favorites_agreed(user_id):
            return favorites_button(region)
        if mode == "new":
            button = discord.ui.Button(label="Add picks to favorites", row=4, style=discord.ButtonStyle.secondary)
            button.callback = self._add_favorites(lambda: self.picks)
            return button
        # no option says which picks are favorites already: the menu may sit on a public message
        menu = discord.ui.Select(
            placeholder="Add picks to favorites", row=3, min_values=1, max_values=len(self.picks),
            options=[discord.SelectOption(label=title[:100], value=str(index)) for index, (title, _genre) in enumerate(self.picks)])
        menu.callback = self._add_favorites(lambda: [self.picks[int(value)] for value in menu.values])
        return menu

    def _add_favorites(self, chosen):
        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            await favorites.add_songs(interaction, self.owner_id, chosen())
        return callback

    def _credits(self, delta: int):
        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            cached = await self._cached(interaction)
            if cached:
                await show_results(interaction, cached, "session", target=self.target, stretch=self.stretch, page=0,
                                   difficulty=self.difficulty, min_level=self.min_level, level=self.level, credits=self.credits + delta,
                                   focus=self.focus, output=self.output, challenge=self.challenge)
        return callback

    def _pick_focus(self, select: discord.ui.Select):
        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            cached = await self._cached(interaction)
            if cached:
                chosen = select.values[0]
                await show_results(interaction, cached, "new", target=self.target, stretch=self.stretch, page=0,
                                   difficulty=self.difficulty, min_level=self.min_level, level=self.level, credits=self.credits,
                                   focus=None if chosen == "none" else chosen, output=self.output, challenge=self.challenge)
        return callback

    async def _cached(self, interaction: discord.Interaction) -> Optional[CachedAnalysis]:
        cached = cache_get(str(self.owner_id))
        if cached is None:
            await interaction.followup.send("Those results have expired - run the command again for fresh ones.", ephemeral=True)
        return cached

    def _switcher(self, mode: str):
        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            cached = await self._cached(interaction)
            if cached:
                await show_results(interaction, cached, mode, target=self.target, stretch=self.stretch,
                                   page=0, difficulty=self.difficulty, min_level=self.min_level, level=self.level, credits=self.credits, focus=self.focus, output=self.output, challenge=self.challenge)
        return callback

    def _pager(self, delta: int):
        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            cached = await self._cached(interaction)
            if cached:
                await show_results(interaction, cached, self.mode, target=self.target, stretch=self.stretch,
                                   page=max(0, self.page + delta), difficulty=self.difficulty, min_level=self.min_level, level=self.level, credits=self.credits, focus=self.focus, output=self.output, challenge=self.challenge)
        return callback

    async def _toggle_stretch(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        cached = await self._cached(interaction)
        if cached:
            await show_results(interaction, cached, "plan", target=self.target, stretch=not self.stretch,
                               page=0, difficulty=self.difficulty, min_level=self.min_level, level=self.level, credits=self.credits, focus=self.focus, output=self.output, challenge=self.challenge)

    def _pick_difficulty(self, select: discord.ui.Select):
        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            cached = await self._cached(interaction)
            if cached:
                chosen = select.values[0]
                difficulty, level = self.difficulty, self.level
                if chosen.startswith("lv:"):
                    level = None if chosen == "lv:any" else chosen[3:]
                else:
                    difficulty = None if chosen == "any" else chosen
                await show_results(interaction, cached, "new", target=self.target, stretch=self.stretch,
                                   page=0, difficulty=difficulty, min_level=self.min_level, level=level, credits=self.credits, focus=self.focus, output=self.output, challenge=self.challenge)
        return callback

    def _pick_level(self, select: discord.ui.Select):
        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            cached = await self._cached(interaction)
            if cached:
                chosen = select.values[0]
                level = None if chosen == "lv:any" else chosen[3:]
                await show_results(interaction, cached, "analyze", target=self.target, stretch=self.stretch,
                                   page=0, difficulty=self.difficulty, min_level=self.min_level, level=level, credits=self.credits, focus=self.focus, output=self.output, challenge=self.challenge)
        return callback

    def _pick_challenge(self, select: discord.ui.Select):
        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            cached = await self._cached(interaction)
            if cached:
                await show_results(interaction, cached, self.mode, target=self.target, stretch=self.stretch,
                                   page=0, difficulty=self.difficulty, min_level=self.min_level, level=self.level, credits=self.credits, focus=self.focus, output=self.output, challenge=select.values[0])
        return callback


    async def _refresh(self, interaction: discord.Interaction) -> None:
        left = refresh_wait(interaction.user.id)
        if left:
            await interaction.response.send_message(f"Give it a moment - try again in {math.ceil(left)}s.", ephemeral=True)
            return
        await interaction.response.defer()
        try:
            cached = await load_analysis(interaction, force=True)
        except Exception as error:
            await cards.edit(interaction, [], (await failure_reply(interaction, "Couldn't refresh your scores.", error))["view"])
            return
        if cached:
            await show_results(interaction, cached, self.mode, target=self.target, stretch=self.stretch,
                               page=self.page, difficulty=self.difficulty, min_level=self.min_level, level=self.level, credits=self.credits, focus=self.focus, output=self.output, challenge=self.challenge)


def page_picks(cached: CachedAnalysis, mode: str) -> List[Tuple[str, int]]:
    """The songs on the results page just built, each once, as (title, genre block on DX NET's favorites page).
    A song the favorites page has no block for (宴会場) is left out.

    :param cached: The player's analysis, held in memory.
    :type cached: CachedAnalysis
    :param mode: Which results page was built.
    :type mode: str
    :rtype: List[Tuple[str, int]]
    """
    if mode not in ("analyze", "plan", "session", "new"):
        return []
    placed = (favorites.place(title, cached.analyzer.chart_index) for title in dict.fromkeys(cached.extras.get(PAGE_TITLES) or []))
    return [song for song in placed if song]


async def show_results(interaction: discord.Interaction, cached: CachedAnalysis, mode: str, *,
                       target: Optional[int] = None, stretch: bool = False, page: int = 0,
                       difficulty: Optional[str] = None, output: str = "both", challenge: str = "balanced",
                       min_level: Optional[str] = None, credits: int = SESSION_DEFAULT, focus: Optional[str] = None,
                       level: Optional[str] = None) -> None:
    if mode not in ("profile", "traits"):
        await ensure_target_play_counts(interaction, cached, challenge)
    text_only = output == "embed"
    state = dict(target=target, stretch=stretch, difficulty=difficulty, challenge=challenge, min_level=min_level,
                 credits=credits, focus=focus, level=level, region=cached.region)
    # the card leaves room for the controls under it, counting the favorites control at its largest: the page's picks come later
    after = ResultsView(interaction.user.id, mode, page=page, output=output, picks=[("", 0)], **state).cost
    if mode == "traits":
        box, files = await traits_card(cached, text_only=text_only)
    elif mode == "plan":
        box, files, page = await build_plan(cached, target, stretch, page, challenge, difficulty, min_level, text_only=text_only, after=after)
    elif mode == "session":
        box, files = await build_session(cached, credits, challenge, difficulty, text_only=text_only, after=after)
    elif mode == "new":
        box, files, page = await build_new(cached, difficulty, challenge, focus, level, page, text_only=text_only, after=after)
    elif mode == "profile":
        box, files = await build_profile(cached, text_only=text_only, after=after)
    else:
        box, files = await build_analyze(cached, challenge, level, text_only=text_only, after=after)
    note_read_age(box, cached)
    if output == "image" and not files:
        output = "both"          # nothing rendered, so text is all there is
    ephemeral = private_only(interaction)
    if output == "image":
        # the picture stands alone: buttons only travel with the text
        await deliver(interaction, ephemeral, files=files, view=None)
        return
    view = ResultsView(interaction.user.id, mode, page=page, output=output, picks=page_picks(cached, mode), **state).holding(box)
    view.message = await deliver(interaction, ephemeral, files=files, view=view)


async def run_view_command(interaction: discord.Interaction, mode: str, failure: str, **state) -> None:
    await interaction.response.defer(ephemeral=private_only(interaction))
    if not await ensure_linked(interaction):
        return
    force = bool(state.pop("force", False))
    try:
        cached = await load_analysis(interaction, force=force)
        if cached is None:
            return
        await show_results(interaction, cached, mode, **state)
    except Exception as error:
        try:
            await cards.edit(interaction, [], (await failure_reply(interaction, failure, error))["view"])
        except discord.HTTPException:
            pass


# a reply built from scores already in hand takes seconds; one still going after two minutes has hung
# somewhere, and without a limit the person watches "thinking" until Discord drops the interaction
BUILD_LIMIT = 120


async def build_in_time(interaction: discord.Interaction, build, cached: Optional[CachedAnalysis]):
    """Run `build(cached)`, or tell the person it took too long and return None.

    The reading of scores from maimai happens before this and has no such limit: it can rightly take minutes.

    :param interaction: The Discord interaction the command arrived on.
    :type interaction: discord.Interaction
    :param build: Builds the reply.
    :param cached: The player's analysis, or None when there is none.
    :type cached: Optional[CachedAnalysis]
    :returns: Whatever `build` returned, or None when it ran out of time.
    """
    # shielded rather than cancelled: most of a build renders in worker threads that a cancel cannot stop,
    # and a render allowed to finish is kept in the analysis, so the retry answers at once
    work = asyncio.ensure_future(build(cached))
    try:
        return await asyncio.wait_for(asyncio.shield(work), timeout=BUILD_LIMIT)
    except asyncio.TimeoutError:
        command = getattr(interaction.command, "qualified_name", "?")
        # nobody awaits it now, so a failure after the limit would otherwise vanish without a word
        work.add_done_callback(lambda done: done.cancelled() or done.exception() is None or logger.error(
            "/%s for user %s failed after running out of time", command, interaction.user.id, exc_info=done.exception()))
        logger.warning("/%s for user %s took over %ss to build; told them to try again", command, interaction.user.id, BUILD_LIMIT)
        try:
            await cards.edit(interaction, [], cards.notice("", "That took too long to put together. Please try again in a moment."))
        except discord.HTTPException:
            pass
        return None


async def run_simple_command(interaction: discord.Interaction, failure: str, build, *, ephemeral: bool = False) -> None:
    """Defer, make sure the analysis is loaded, then send whatever `build(cached)` returns.

    `build` is an async callable returning ``(None, files, layout)``.

    :param interaction: The Discord interaction the command arrived on.
    :type interaction: discord.Interaction

    :param build: Builds the reply.
    """
    ephemeral = ephemeral or private_only(interaction)
    await interaction.response.defer(ephemeral=ephemeral)
    if not await ensure_linked(interaction):
        return
    try:
        cached = await load_analysis(interaction)
        if cached is None:
            return
        built = await build_in_time(interaction, build, cached)
        if built is None:
            return
        _, files, view = built
        note_read_age(view, cached)
        message = await deliver(interaction, ephemeral, files=files or [], view=view)
        if view is not None and hasattr(view, "message"):
            view.message = message
    except Exception as error:
        try:
            await cards.edit(interaction, [], (await failure_reply(interaction, failure, error))["view"])
        except discord.HTTPException:
            pass
