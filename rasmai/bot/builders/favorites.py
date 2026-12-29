from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
import asyncio
import io
import logging
import re
import threading

import discord

from rasmai.bot.core import try_render
from rasmai.bot.state.cache import cache_get
from rasmai.bot.state.reads import running
from rasmai.bot.state.snapshots import snapshot_charts
from rasmai.bot.ui import cards, palette
from rasmai.bot.ui.formatting import TIER_SHORT, today
from rasmai.bot.ui.views import OwnerOnlyLayout
from rasmai.config import get_public_base_url
from rasmai.engine.analysis import loose_title, rank_for
from rasmai.images.pages import favorites_image_html
from rasmai.images.render import cover_html_factory
from rasmai.scraping.scraper import SessionRejected, SignedOutMidRead
from rasmai.scraping.scraper.favorites import (FAVORITES_LIMIT, Favorite, FavoriteChange, FavoritePages, FavoritesPageChanged,
                                               FavoritesUnconfirmed, Song, find_favorite)
from rasmai.storage.db import (favorites_added, favorites_agree, favorites_agreed, favorites_agreement, favorites_keep,
                               favorites_turn_off, get_connected_account, mark_session_expired)

logger = logging.getLogger(__name__)

AGREEMENT = """**Favorites on DX NET**
This is off until you turn it on. It lets Rasmai use your stored DX NET sign-in to change the favorite songs on your account. Everything else Rasmai does only reads.

What it does
- Reads your favorite songs on DX NET when you open /favorites or press a favorites button or menu, in Discord or on the dashboard, and at no other time. Only you see the list, and Rasmai doesn't keep it.
- Adds a song only when you press a button or menu to add it. It removes only songs it added, and only when you press the button to remove them. It never removes a favorite you ticked yourself.
- Keeps the titles of the songs it added, so it can tell them apart from yours, and the date you agreed to this.

What it doesn't do
- Read or change your favorites on its own, when a page loads, on a schedule, or because of your picks.
- Show your favorites to anyone else, on your public profile, in /compare or on leaderboards.

Turn it off from /favorites or the dashboard's Account tab at any time. Rasmai then forgets the songs it added and this agreement. Your favorites on DX NET stay as they are, so remove the ones Rasmai added first if you want them gone. /delete-account also forgets all of it.

DX NET allows 30 favorites. If SEGA changes the page and Rasmai can't read it cleanly, it stops and changes nothing."""

OFF = "Favorites are off. Run `/favorites` to read what turning them on means."
TOGGLE = "Add or remove favorite"

Choose = Callable[[List[Favorite]], Tuple[Iterable[Song], Iterable[Song]]]

# one save at a time for each player: two presses reading the same page would each send a list without the other's song.
# A thread lock, because the dashboard saves and turns favorites off from threads of its own
_locks: Dict[str, threading.Lock] = {}


class SaveInFlight(ValueError):
    """A save or a full read for this player is still running, so this press was refused before anything was read or sent."""


def sign_in(user_id: str, pages: Any, what: str) -> Tuple[Any, str]:
    """Sign `pages` in to DX NET with the player's saved sign-in, and say which region it is for. ``what`` is the feature asking."""
    account = get_connected_account(user_id, False)
    if not account or not account.get("token"):
        raise ValueError(f"{what} need a maimai DX NET sign-in. Run `/login` to link one.")
    if running(user_id) is not None:
        # an international account holds one sign-in at a time, so this one would sign that read out part way
        raise SaveInFlight("Rasmai is reading your scores right now. Try again once that's done.")
    region = str(account.get("region") or "intl")
    try:
        pages.fetch_official_player_profile(str(account["token"]), region)
    except SessionRejected:
        mark_session_expired(user_id, token=str(account["token"]))
        raise
    return pages, region


def _open(user_id: str) -> Tuple[FavoritePages, str]:
    """Sign in to DX NET for a player who agreed to the favorites feature. Nobody else's sign-in is used for it."""
    if not favorites_agreed(user_id):
        raise ValueError("Favorites are off for this account.")
    return sign_in(user_id, FavoritePages(), "Favorites")


def signed_in(opened: Callable[[], Tuple[Any, str]], work: Callable[[Any, str], Any]) -> Any:
    """Run `work` on a fresh sign-in, and once more on another when DX NET signs the first out before anything was sent."""
    pages, region = opened()
    try:
        return work(pages, region)
    except (SessionRejected, SignedOutMidRead):
        pass
    pages, region = opened()
    try:
        return work(pages, region)
    except SessionRejected as error:
        # the sign-in just worked, so this is the account open somewhere else, not a dead login
        raise SignedOutMidRead("maimai DX NET signed this read out part way through, usually because your account is open on the "
                               "site or at a cabinet. Try again once you're done there.") from error


def save(user_id: str, choose: Choose) -> FavoriteChange:
    lock = _locks.setdefault(user_id, threading.Lock())
    # a second save is refused, not queued: waiting would hold one of the worker threads every command shares
    if not lock.acquire(blocking=False):
        raise SaveInFlight("Rasmai is still saving your last favorites change. Try again in a moment.")
    try:
        change = signed_in(lambda: _open(user_id), lambda pages, region: pages.change_favorites(region, choose))
        favorites_keep(user_id, [song.song for song in change.page if song.checked], change.added)
    finally:
        lock.release()
    if change.added or change.removed or change.lost:
        logger.info("favorites for %s: %d added, %d removed, %d lost, restored=%s",
                    user_id, len(change.added), len(change.removed), len(change.lost), change.restored)
    return change


async def change(user_id: str, choose: Choose) -> FavoriteChange:
    """Read the player's favorites page, make the change `choose` picks from it, and bring the record of added songs in line.

    :param user_id: The Discord user id.
    :type user_id: str
    :param choose: Given the page, the songs to tick and the songs to untick; two empty lists only read the page.
    :returns: What the page showed afterwards.
    :rtype: FavoriteChange
    """
    return await asyncio.to_thread(save, user_id, choose)


def forget(user_id: str) -> List[Song]:
    """Forget the agreement and the added songs once any save in flight has finished, so none lands after the player said stop.
    Discord and the dashboard both turn favorites off through here.

    :param user_id: The Discord user id.
    :type user_id: str
    :returns: The songs Rasmai had recorded as added, now forgotten.
    :rtype: List[Song]
    """
    with _locks.setdefault(user_id, threading.Lock()):
        added = favorites_added(user_id)
        favorites_turn_off(user_id)
        return added


async def turn_off(user_id: str) -> List[Song]:
    """`forget`, off the event loop."""
    return await asyncio.to_thread(forget, user_id)


def place(title: str, index: Any) -> Optional[Song]:
    """A song as the favorites page lists it: its title and genre block, from the chart database. None for a title the
    database does not know, or one the page has no block for (宴会場).

    :param title: The song title, as the chart database writes it.
    :type title: str
    :param index: The chart database.
    :rtype: Optional[Song]
    """
    from rasmai.bot.builders.charts.details import FAVORITE_GENRES
    from rasmai.bot.builders.charts.index import charts_for
    refs = charts_for(title, index)
    # shortcut: a title two songs share (Link) always places as the first one's genre, upgrade by having the song page send
    # its genre and taking it only when it is one of that title's genres
    genre = FAVORITE_GENRES.get(refs[0].genre) if refs else None
    return (title, genre) if genre else None


def choose_toggle(user_id: str, title: str, genre: int, own: List[Favorite]) -> Choose:
    """Tick one song, or untick it when Rasmai was the one to tick it. A song the player ticked is left alone and put in ``own``."""
    def choose(page: List[Favorite]) -> Tuple[Iterable[Song], Iterable[Song]]:
        song = find_favorite(page, title, genre)
        if song is None:
            raise FavoritesPageChanged("Rasmai couldn't find that song on DX NET's favorites page, or found it twice, so nothing was changed.")
        if not song.checked:
            return [song.song], ()
        if song.song in favorites_added(user_id):
            return (), [song.song]
        own.append(song)
        return (), ()
    return choose


def choose_add(songs: List[Song], already: List[Favorite]) -> Choose:
    """Tick every one of these songs that is not ticked yet. The ones that are go in ``already``."""
    def choose(page: List[Favorite]) -> Tuple[Iterable[Song], Iterable[Song]]:
        found = [find_favorite(page, title, genre) for title, genre in songs]
        if None in found:
            raise FavoritesPageChanged("Rasmai couldn't find one of those songs on DX NET's favorites page, or found it twice, so nothing was changed.")
        already.extend(song for song in found if song.checked)
        return [song.song for song in found if not song.checked], ()
    return choose


def choose_added(user_id: str, only: Optional[Iterable[Song]] = None) -> Choose:
    """Untick the songs Rasmai added that are still ticked, or just those of them in ``only``, and nothing else."""
    def choose(page: List[Favorite]) -> Tuple[Iterable[Song], Iterable[Song]]:
        ticked = {song.song for song in page if song.checked}
        picked = None if only is None else set(only)
        return (), [song for song in favorites_added(user_id) if song in ticked and (picked is None or song in picked)]
    return choose


def read_note(count: int) -> str:
    return f"{count} of {FAVORITES_LIMIT} · read from DX NET just now and not kept"


def toggle_text(done: FavoriteChange, own: List[Favorite], name: Callable[[str], str] = discord.utils.escape_markdown) -> str:
    """What to say after `choose_toggle`. ``name`` writes a title for where the text is shown."""
    count = sum(song.checked for song in done.page)
    if done.lost:
        return lost_text(done, name)
    if done.free is not None:
        return f"Your favorites on DX NET are full ({FAVORITES_LIMIT} of {FAVORITES_LIMIT}), so nothing was added."
    if done.added:
        return f"Added to your favorites on DX NET. That's {count} of {FAVORITES_LIMIT}."
    if done.removed:
        return f"Removed from your favorites on DX NET. Rasmai had added it. That's {count} of {FAVORITES_LIMIT}."
    if own:
        return "That's already a favorite, and one you ticked yourself, so Rasmai left it alone."
    return "DX NET didn't take the change, so nothing was recorded. Try again in a moment."


def add_text(done: FavoriteChange, asked: int, already: List[Favorite], name: Callable[[str], str] = discord.utils.escape_markdown) -> str:
    """What to say after `choose_add` for ``asked`` songs."""
    count = sum(song.checked for song in done.page)
    wanted = asked - len(already)
    if done.lost:
        return lost_text(done, name)
    if done.free is not None:
        text = f"Those picks need {wanted} slots and DX NET has {done.free} free of {FAVORITES_LIMIT}, so none were added."
    elif done.added:
        text = f"Added {len(done.added)} to your favorites on DX NET. That's {count} of {FAVORITES_LIMIT}."
    elif wanted:
        text = "DX NET didn't take the change, so nothing was recorded. Try again in a moment."
    else:
        text = "Nothing to add."
    return text + (f" Already favorites: {len(already)}." if already else "")


def lost_text(done: FavoriteChange, name: Callable[[str], str] = discord.utils.escape_markdown) -> str:
    """What to say when a save dropped favorites the player ticked themselves."""
    if done.restored:
        return (f"DX NET dropped {len(done.lost)} of your own favorites during that save, so Rasmai sent your old list back "
                "and nothing changed.")
    names = ", ".join(name(title) for title, _genre in done.lost)
    return (f"DX NET dropped {len(done.lost)} of your own favorites during that save, and Rasmai couldn't restore them by sending "
            f"your old list again. Tick them again on DX NET: {names}"[:1900])


def _scores(snapshot: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """The player's best on each song's hardest played chart, by loose title, from the stored copy of their scores."""
    best: Dict[str, Dict] = {}
    for row in snapshot_charts(snapshot):
        key = loose_title(str(row.get("name") or ""))
        if float(row.get("accuracy") or 0) > 0 and float(row.get("constant") or 0) >= float(best.get(key, {}).get("constant") or 0):
            best[key] = row
    return {key: {"difficulty": row["difficulty_type"], "type": row.get("chart_type") or "std", "level": row["level"],
                  "accuracy": float(row["accuracy"]), "rank": rank_for(float(row["accuracy"]))} for key, row in best.items()}


@dataclass
class Tracker:
    """The favorites as one read of DX NET showed them, for the image or the text in its place. Shown and never kept."""
    songs: List[Dict[str, Any]]     # in the page's order: title, added, cover, best (None, or the player's best as `_scores` gives it)
    added: List[Song]               # the favorites Rasmai added, in the page's order
    name: str
    avatar: str
    jacket_path: str


def tracker(user_id: str, page: List[Favorite]) -> Tracker:
    """The player's favorites as DX NET shows them now, with the ones Rasmai added marked. The list is shown and not kept.

    :param user_id: The Discord user id.
    :type user_id: str
    :param page: The favorites page, just read.
    :type page: List[Favorite]
    :returns: The songs with their jackets and the player's best, how many Rasmai added, and the player to put at the head.
    :rtype: Tracker
    """
    from rasmai.bot.builders.charts.details import FAVORITE_GENRES
    from rasmai.bot.builders.charts.index import shared_index
    ticked = [song for song in page if song.checked]
    added = set(favorites_added(user_id))
    cached = cache_get(user_id)
    snapshot = (get_connected_account(user_id) or {}).get("latestSnapshot")
    scores = _scores(snapshot)
    index = cached.analyzer.chart_index if cached else shared_index()
    covers = {(loose_title(ref.title), FAVORITE_GENRES.get(ref.genre)): ref.cover for ref in index.values() if ref.cover}
    songs = []
    for song in ticked:
        # a title in two genres is two songs, and the stored scores cannot say which one a score belongs to
        best = scores.get(loose_title(song.title)) if sum(other.title == song.title for other in page) == 1 else None
        songs.append({"title": song.title, "added": song.song in added, "cover": covers.get((loose_title(song.title), song.genre), ""), "best": best})
    player = cached.analyzer.player if cached else None
    return Tracker(songs, [song.song for song in ticked if song.song in added], player.name if player else str((snapshot or {}).get("name") or ""),
                   getattr(player, "avatar_base64", "") or "", cached.analyzer.jacket_path if cached else "otoge_cache/jackets/")


def tracker_text(board: Tracker, limit: int = 2000) -> str:
    """The tracker as message text, for when the image could not be drawn: at most ``limit`` characters, the songs that do not fit counted.

    :param board: The favorites, from `tracker`.
    :type board: Tracker
    :param limit: The most characters the text may take.
    :type limit: int
    :rtype: str
    """
    head, foot = "**Favorites on DX NET**\n", f"\n-# {read_note(len(board.songs))}"
    if not board.songs:
        return head + "No favorite songs on DX NET yet." + foot
    lines = []
    for song in board.songs:
        best = song["best"]
        score = (f"\n-# {TIER_SHORT.get(best['difficulty'], str(best['difficulty'])[:3].upper())} {best['level']} · "
                 f"{best['accuracy']:.4f}% {best['rank']}") if best else ""
        lines.append(f"- {discord.utils.escape_markdown(song['title'][:60])}" + (" · added by Rasmai" if song["added"] else "") + score)
    shown = len(lines)
    text = head + "\n".join(lines) + foot
    while len(text) > limit and shown:
        shown -= 1
        text = head + "\n".join(lines[:shown]) + f"\n+{len(lines) - shown} more" + foot
    return text


def alt_text(board: Tracker) -> str:
    return f"Your favorites on DX NET: {len(board.songs)} of {FAVORITES_LIMIT}, {len(board.added)} added by Rasmai."


async def _failed(interaction: discord.Interaction, owner_id: int, error: Exception, sorry: str) -> None:
    from rasmai.bot.builders.history.lastplay import play_failed
    if isinstance(error, FavoritesUnconfirmed):
        # the page couldn't be read back after the save, so the player gets the list from before to compare
        # the cause is Rasmai's own text (an HTTP status and where DX NET sent the request), never a title; queries are cut
        logger.info("favorites failed: unconfirmed after %s: %s", type(error.__cause__).__name__,
                    re.sub(r"\?\S*", "", str(error.__cause__))[:300])
        names = ", ".join(discord.utils.escape_markdown(title) for title in error.before)
        before = f" Your favorites before the change: {names}" if names else " You had no favorites before the change."
        await interaction.followup.send(f"{error}{before}"[:1900], ephemeral=True)
        return
    await play_failed(interaction, owner_id, error, "favorites failed", sorry)


async def _show(interaction: discord.Interaction, owner_id: int, choose=lambda page: ((), ())) -> None:
    """Put the tracker on the message, after the change `choose` asks for; with none, after a plain read."""
    try:
        done = await change(str(owner_id), choose)
    except Exception as error:
        await _failed(interaction, owner_id, error, "Couldn't open your favorites")
        return
    # the stored scores are large, so they are read off the event loop
    board = await asyncio.to_thread(tracker, str(owner_id), done.page)
    shot = await try_render(await asyncio.to_thread(favorites_image_html, board.songs, board.name, board.avatar,
                                                    cover_html_factory(board.jacket_path), today()))
    lost = lost_text(done) if done.lost else None
    if shot is None:
        files = []
        box = cards.add(discord.ui.Container(accent_colour=palette.PLAYER), lost, tracker_text(board, 2000 - len(lost or "")))
    else:
        files = [discord.File(io.BytesIO(shot), filename="rasmai-favorites.png", description=alt_text(board))]
        box = cards.image(cards.add(cards.card(palette.PLAYER, "Favorites on DX NET", read_note(len(board.songs))), discord.ui.Separator(), lost),
                          *files)
    view = FavoritesView(owner_id, board.added, box)
    await cards.edit(interaction, files, view)


class FavoritesAgreeView(OwnerOnlyLayout):
    """The favorites agreement's two answers."""

    def __init__(self, owner_id: int, again: bool = False):
        super().__init__(owner_id, timeout=600)
        self.agree = discord.ui.Button(label="I agree, turn it on", style=discord.ButtonStyle.success)
        self.decline = discord.ui.Button(label="No thanks", style=discord.ButtonStyle.secondary)
        self.agree.callback, self.decline.callback = self._agree, self._decline
        words = ("-# The wording changed since you agreed, so Rasmai is asking again.\n" if again else "") + AGREEMENT
        privacy = discord.ui.Button(label="Favorites privacy", style=discord.ButtonStyle.link, url=f"{get_public_base_url()}/privacy/favorites/")
        self.add_item(cards.controls(cards.add(discord.ui.Container(accent_colour=palette.WAIT), words), self.agree, self.decline, privacy))

    async def _agree(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await asyncio.to_thread(favorites_agree, str(self.owner_id))
        await _show(interaction, self.owner_id)

    async def _decline(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        # an agreement to older wording goes too: saying no to the new one leaves nothing switched on
        left = len(await turn_off(str(self.owner_id)))
        await cards.edit(interaction, [], cards.notice("Favorites stay off", "Nothing was read or changed." + (
            f" Rasmai had added {left} song{'s' if left != 1 else ''} to your favorites on DX NET. Any still there stay, and Rasmai no "
            "longer knows which ones they were."
            if left else "")))


class FavoritesView(OwnerOnlyLayout):
    """Under the tracker: take back some or all of the songs Rasmai added, or turn the feature off."""

    def __init__(self, owner_id: int, added: List[Song], box: discord.ui.Container, leaving: bool = False):
        super().__init__(owner_id, timeout=600)
        if added and not leaving:
            # shortcut: a menu holds 25 options, so past 25 added songs only the first 25 can be picked; the button still removes all
            self.pick = discord.ui.Select(placeholder="Pick songs Rasmai added to remove", min_values=1, max_values=min(len(added), 25),
                                          options=[discord.SelectOption(label=title[:100], value=str(n)) for n, (title, _genre) in enumerate(added[:25])])
            self.pick.callback = self._remove_picked
            cards.controls(box, self.pick)
        buttons = []
        if added:
            remove = discord.ui.Button(label="Remove the ones Rasmai added", style=discord.ButtonStyle.primary if leaving else discord.ButtonStyle.secondary)
            remove.callback = self._remove
            buttons.append(remove)
        off = discord.ui.Button(label="Turn off and leave them" if leaving else "Turn off", style=discord.ButtonStyle.danger)
        off.callback = self._off
        cards.controls(box, *buttons, off)
        self.add_item(box)
        self.added, self.leaving = added, leaving

    async def _remove(self, interaction: discord.Interaction, only: Optional[List[Song]] = None) -> None:
        await interaction.response.defer()
        user_id = str(self.owner_id)
        if not await asyncio.to_thread(favorites_agreed, user_id):
            await interaction.followup.send(OFF, ephemeral=True)
            return
        await _show(interaction, self.owner_id, choose_added(user_id, only))

    async def _remove_picked(self, interaction: discord.Interaction) -> None:
        await self._remove(interaction, [self.added[int(value)] for value in self.pick.values])

    async def _off(self, interaction: discord.Interaction) -> None:
        if self.added and not self.leaving:
            # turning off forgets which songs Rasmai added, so this is the last chance to take them back
            words = (f"Rasmai added {len(self.added)} of your favorites on DX NET. Turning this off leaves them there and forgets "
                     "which ones they were. Remove them first?")
            view = FavoritesView(self.owner_id, self.added, cards.add(discord.ui.Container(accent_colour=palette.WAIT), words), leaving=True)
            await interaction.response.edit_message(attachments=[], view=view)
            view.message = self.message
            self.stop()
            return
        await interaction.response.defer()
        await turn_off(str(self.owner_id))
        await cards.edit(interaction, [], cards.notice(
            "Favorites are off", "Rasmai forgot the songs it added and your agreement. Your favorites on DX NET stay as they are."))


async def open_favorites(interaction: discord.Interaction) -> None:
    """Answer ``/favorites``: the agreement for someone who has not given it, the tracker for someone who has.

    :param interaction: The command's interaction, already deferred as the person's alone.
    :type interaction: discord.Interaction
    """
    user_id = str(interaction.user.id)
    account = await asyncio.to_thread(get_connected_account, user_id, False)
    if not (account or {}).get("token"):
        await cards.edit(interaction, [], cards.notice("", "Favorites need a maimai DX NET sign-in, and this account has none. Run `/login` to link one."))
        return
    if not await asyncio.to_thread(favorites_agreed, user_id):
        again = await asyncio.to_thread(favorites_agreement, user_id)
        view = FavoritesAgreeView(interaction.user.id, bool(again))
        await cards.edit(interaction, [], view)
        return
    await _show(interaction, interaction.user.id)


def toggle_button(owner_id: int, title: str, genre: int, row: int) -> discord.ui.Button:
    """The button that ticks one song as a favorite, or unticks it when Rasmai was the one to tick it.

    :param owner_id: Whose results these are; they have agreed to the favorites feature.
    :type owner_id: int
    :param title: The song title, as the chart database writes it.
    :type title: str
    :param genre: The song's genre block on the favorites page, 1 to 6.
    :type genre: int
    :param row: The row of the view it sits on.
    :type row: int
    :rtype: discord.ui.Button
    """
    user_id = str(owner_id)
    # one label whatever the song's state: the message may be public, and a label that changed would show the player's favorites
    button = discord.ui.Button(label=TOGGLE, style=discord.ButtonStyle.secondary, row=row)

    async def callback(interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        if not await asyncio.to_thread(favorites_agreed, user_id):
            await interaction.followup.send(OFF, ephemeral=True)
            return
        own: List[Favorite] = []
        try:
            done = await change(user_id, choose_toggle(user_id, title, genre, own))
        except Exception as error:
            await _failed(interaction, owner_id, error, "Couldn't change your favorites")
            return
        await interaction.followup.send(toggle_text(done, own), ephemeral=True)
    button.callback = callback
    return button


async def add_songs(interaction: discord.Interaction, owner_id: int, songs: List[Song]) -> None:
    """Tick a list of songs as favorites in one save, all of them or none, and say what happened.

    :param interaction: The button press, already deferred.
    :type interaction: discord.Interaction
    :param owner_id: Whose results these are.
    :type owner_id: int
    :param songs: Each song as (title from the chart database, genre block number).
    :type songs: List[Song]
    """
    user_id = str(owner_id)
    if not await asyncio.to_thread(favorites_agreed, user_id):
        await interaction.followup.send(OFF, ephemeral=True)
        return
    already: List[Favorite] = []
    try:
        done = await change(user_id, choose_add(songs, already))
    except Exception as error:
        await _failed(interaction, owner_id, error, "Couldn't change your favorites")
        return
    await interaction.followup.send(add_text(done, len(songs), already), ephemeral=True)
