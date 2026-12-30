from typing import Any, Dict, List, Optional, Tuple
import asyncio
import io
import math
import re

import discord

from rasmai.bot.builders.charts.index import search_titles, shared_index, song_for_chart, songs_by_loose_key
from rasmai.bot.builders.favorites import sign_in, signed_in
from rasmai.bot.core import try_render
from rasmai.bot.state.cache import cache_get
from rasmai.bot.ui import cards, palette
from rasmai.bot.ui.formatting import TIER_SHORT, chart_link, level_text, today
from rasmai.bot.ui.views import OwnerOnlyLayout, PagedLayout
from rasmai.engine.analysis import ChartRef, calculate_rating, constant_span, has_ap_bonus, level_range, loose_title, rank_for
from rasmai.images.pages import chart_friends_image_html, found_scores_image_html
from rasmai.images.render import cover_html_factory
from rasmai.scraping.scraper.friends import DIFFICULTIES, LEVELS, Friend, FriendPages
from rasmai.security import RateLimiter
from rasmai.storage.db import get_connected_account

FRIEND_SORTS = {"rating": "their highest rating first", "score": "their highest score first",
                "behind": "their biggest leads first", "ahead": "your biggest leads first"}
FRIEND_PAGE = 12     # two rows of six on the image
TIER_NAMES = {"basic": "Basic", "advanced": "Advanced", "expert": "Expert", "master": "Master", "remaster": "Re:Master"}
BUSY = "That's a lot of friend reads at once. Give it a minute, then try again."
# reads per account from Discord and the dashboard together: each is a sign-in and a page of up to 2.5 MB from maimai DX NET
reads = RateLimiter(10, 60)
# one chart's scores cost a page for each friend, so a press reads this many friends, the favorites first, and there are fewer presses
CHART_FRIENDS = 10
chart_reads = RateLimiter(4, 60)


def split_level(text: str) -> Optional[Tuple[str, str]]:
    """What was typed as a level, as the level DX NET is asked for and the constant to keep from it: ``13.8`` is ``("13+", "13.8")``.

    :param text: A level such as ``13+``, a constant such as ``13.8``, or nothing.
    :type text: str
    :returns: The two, either of them "", or None for text that is neither a level nor a constant.
    :rtype: Optional[Tuple[str, str]]
    """
    text = text.strip()
    if not text or text in LEVELS:
        return text, ""
    if re.fullmatch(r"\d{1,2}\.\d", text):
        level = next((level for level in LEVELS if level_range(level)[0] - 1e-6 <= float(text) <= level_range(level)[1] + 1e-6), "")
        return (level, text) if level else None
    return None


def read_friends(user_id: str) -> List[Friend]:
    """The player's friends on DX NET, read now and kept nowhere."""
    return signed_in(lambda: sign_in(user_id, FriendPages(), "Friends"), lambda pages, region: pages.read_friends(region))


def read_scores(user_id: str, idx: str, level: str = "", difficulty: str = "") -> List[Dict[str, Any]]:
    """A friend's scores on a level, a constant or a difficulty (Master when nothing is asked for), read now and kept nowhere.

    :param user_id: The Discord or site user id whose friend it is.
    :type user_id: str
    :param idx: The friend's number on DX NET.
    :type idx: str
    :param level: A level or a constant, as `split_level` takes it.
    :type level: str
    :param difficulty: The difficulty tier, such as ``"master"``.
    :type difficulty: str
    :returns: The rows of `parse_friend_scores` with each chart's constant, jacket, and the friend's rank and rating on it.
    :rtype: List[Dict[str, Any]]
    """
    asked = split_level(level)
    if asked is None or (difficulty and difficulty not in DIFFICULTIES):
        raise ValueError("That isn't a level or a difficulty.")
    rows = signed_in(lambda: sign_in(user_id, FriendPages(), "Friends"), lambda pages, region: pages.read_friend_scores(
        region, idx, asked[0], difficulty or ("" if asked[0] else "master")))
    cached = cache_get(user_id)
    index = cached.analyzer.chart_index if cached else shared_index()
    span = constant_span(asked[1])
    out = []
    for row in rows:
        ref = index.get((row["title"], row["chart_type"], row["difficulty"]), row["level"])
        constant = ref.constant if ref else 0.0
        if span and not span[0] < constant < span[1]:
            continue
        out.append({**row, "title": ref.title if ref else row["title"], "constant": constant, "cover": ref.cover if ref else "",
                    "rank": rank_for(row["theirs"]), "rating": calculate_rating(constant, row["theirs"], has_ap_bonus(row["fc"]))})
    return out


def read_chart(user_id: str, ref: ChartRef, skip: int = 0) -> Dict[str, Any]:
    """The player's and their friends' scores on one chart, best first, read now and kept nowhere.

    :param user_id: The Discord or site user id whose friends they are.
    :type user_id: str
    :param ref: The chart.
    :type ref: ChartRef
    :param skip: How many friends earlier reads of this chart have covered.
    :type skip: int
    :returns: ``rows``, each with ``name``, ``score``, ``rank``, ``fc``, ``fs``, ``favorite`` and ``you``; ``without``, the names of the friends read
        who have no score on it; ``read``, how many friends have been covered so far; and ``friends``, how many there are.
    :rtype: Dict[str, Any]
    """
    cached = cache_get(user_id)
    index = cached.analyzer.chart_index if cached else shared_index()
    song = song_for_chart(songs_by_loose_key(cached), ref) if cached else None
    # DX NET files the chart under the level its own region shows, which the player's score carries
    level = str(song.level) if song is not None and str(song.level) in LEVELS else ref.level

    def work(pages: FriendPages, region: str) -> Tuple[List[Friend], List[Tuple[Friend, Optional[Dict[str, Any]]]]]:
        everyone = pages.read_friends(region)
        found = []
        for friend in everyone[skip:skip + CHART_FRIENDS]:
            rows = pages.read_friend_scores(region, friend.idx, level, ref.difficulty)
            found.append((friend, next((row for row in rows if row["chart_type"] == ref.chart_type and same_chart(index, row, ref)), None)))
        return everyone, found
    everyone, found = signed_in(lambda: sign_in(user_id, FriendPages(), "Friends"), work)
    rows = [{"name": friend.name, "favorite": friend.favorite, "you": False, "score": row["theirs"], "rank": rank_for(row["theirs"]), "fc": row["fc"], "fs": row["fs"]}
            for friend, row in found if row]
    mine = next((row["mine"] for _friend, row in found if row), None)
    if mine is not None:
        # the friend pages leave the player's own lamps out of what is read, and the stored score has them
        lamps = {name: "" if value in (None, "NONE") else value for name, value in (("fc", getattr(song, "fc_status", "")), ("fs", getattr(song, "fs_status", "")))}
        rows.append({"name": "You", "favorite": False, "you": True, "score": mine, "rank": rank_for(mine), **lamps})
    return {"rows": sorted(rows, key=lambda row: (-row["score"], not row["you"])), "without": [friend.name for friend, row in found if not row],
            "read": min(skip + CHART_FRIENDS, len(everyone)), "friends": len(everyone)}


def same_chart(index: Any, row: Dict[str, Any], ref: ChartRef) -> bool:
    """Whether a row of a friend's page is this chart, told from another song's by the level where two share a title."""
    found = index.get((row["title"], row["chart_type"], row["difficulty"]), row["level"])
    return found is not None and (found.key, found.artist) == (ref.key, ref.artist)


def with_title(rows: List[Dict[str, Any]], song: str) -> List[Dict[str, Any]]:
    """The rows whose song matches what was typed, by any spelling the song search knows."""
    if not song.strip():
        return rows
    titles = set(search_titles(song, 100))
    return [row for row in rows if row["title"] in titles or song.strip().casefold() in row["title"].casefold()]


def sort_rows(rows: List[Dict[str, Any]], sort: str) -> List[Dict[str, Any]]:
    """The rows in one of the orders of ``FRIEND_SORTS``. A chart the player has not played has no lead, so it goes last in both lead orders."""
    def lead(row: Dict[str, Any]) -> float:
        return row["theirs"] - row["mine"]
    if sort in ("behind", "ahead"):
        sign = -1 if sort == "behind" else 1
        return sorted(rows, key=lambda row: (row["mine"] is None, 0 if row["mine"] is None else sign * lead(row), -row["theirs"]))
    first, second = ("theirs", "rating") if sort == "score" else ("rating", "theirs")
    return sorted(rows, key=lambda row: (-row[first], -row[second]))


def _yours(row: Dict[str, Any]) -> str:
    if row["mine"] is None:
        return "you haven't played it"
    gap = row["theirs"] - row["mine"]
    return f"you {row['mine']:.4f} · " + ("tied" if abs(gap) < 0.00005 else f"they lead by {gap:.4f}" if gap > 0 else f"you lead by {-gap:.4f}")


def _line(number: int, row: Dict[str, Any]) -> str:
    kind = " DX" if row["chart_type"] == "dx" else ""
    lamps = " ".join(filter(None, (row["fc"], row["fs"])))
    return (f"{number} · {chart_link(row['title'], row['chart_type'], row['difficulty'], row['cover'])} "
            f"{TIER_SHORT.get(row['difficulty'], '')}{kind} {level_text(row['level'], row['constant'])}\n"
            f"-# **{row['theirs']:.4f}** {row['rank']}{f' {lamps}' if lamps else ''}{f' · {row['rating']}' if row['rating'] else ''} · {_yours(row)}")


async def build_scores(owner_id: int, friend: Friend, rows: List[Dict[str, Any]], asked: str, sort: str = "rating",
                       page: int = 0) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    """One page of a friend's scores beside the player's, as an image, or in words when it can't be drawn. The rows are the ones read for this message, so a page turn asks DX NET for nothing.

    :param owner_id: The Discord user the buttons answer to.
    :type owner_id: int
    :param friend: The friend.
    :type friend: Friend
    :param rows: The scores, from `read_scores`.
    :type rows: List[Dict[str, Any]]
    :param asked: The search in words, for the heading.
    :type asked: str
    :param sort: One of ``FRIEND_SORTS``.
    :type sort: str
    """
    title = discord.utils.escape_markdown(f"{friend.name} · {asked}")
    if not rows:
        return None, [], cards.notice(title, "No scores there. Try another level or difficulty.", colour=palette.PLAYER)
    pages = math.ceil(len(rows) / FRIEND_PAGE)
    view = FriendScoresView(owner_id, friend, rows, asked, sort, page, pages)
    both = [row["theirs"] - row["mine"] for row in rows if row["mine"] is not None]
    they, you = sum(gap >= 0.00005 for gap in both), sum(gap <= -0.00005 for gap in both)
    counted = f"{len(rows)} charts played, {len(both)} of them by you too\nthey lead {they}, you lead {you}"
    start = page * FRIEND_PAGE
    shown = sort_rows(rows, sort)[start:start + FRIEND_PAGE]
    # the jackets are read from disk, so off the event loop
    shot = await try_render(await asyncio.to_thread(
        found_scores_image_html, [{**row, "score": row["theirs"], "note": _yours(row)} for row in shown], f"Friend's scores, {asked}", friend.name, "", friend.rating,
        FRIEND_SORTS[sort].capitalize(), cover_html_factory("otoge_cache/jackets/"),
        [("Charts played", len(rows)), ("By you too", len(both)), ("They lead", they), ("You lead", you), ("Page", f"{page + 1} / {pages}")],
        start + 1, len(rows), today()))
    files = [discord.File(io.BytesIO(shot), filename="rasmai-friend.png", description=f"{friend.name}, {asked}: {counted}"[:1024])] if shot else []
    box = cards.card(palette.PLAYER, title, "" if shot else counted)
    if shot:
        cards.image(box, *files)
    else:
        cards.add(box, discord.ui.Separator())
        # after the rows: the footer and its line, the pager's row and the menu's
        cards.listing(box, [_line(n, row) for n, row in enumerate(shown, start + 1)], after=2 + (1 + len(view.pager) if view.pager else 0) + 2)
    cards.footer(box, f"Charts {start + 1}-{min(start + FRIEND_PAGE, len(rows))} of {len(rows)}", "read from DX NET just now and not kept")
    cards.controls(box, *view.pager)
    cards.controls(box, view.sort_menu)
    return None, files, view.add_item(box)


class FriendScoresView(PagedLayout):
    def __init__(self, owner_id: int, friend: Friend, rows: List[Dict[str, Any]], asked: str, sort: str, page: int, pages: int):
        super().__init__(owner_id, page, pages, lambda at: build_scores(owner_id, friend, rows, asked, sort, at))
        self.sort_menu = discord.ui.Select(placeholder="Sort", options=[
            discord.SelectOption(label=label.capitalize(), value=value, default=value == sort) for value, label in FRIEND_SORTS.items()])

        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            _, files, view = await build_scores(owner_id, friend, rows, asked, self.sort_menu.values[0])
            await cards.edit(interaction, files, view)
        self.sort_menu.callback = callback


class FriendsView(OwnerOnlyLayout):
    """The friends to pick from, 25 to a menu, for one search."""

    def __init__(self, owner_id: int, friends: List[Friend], level: str, difficulty: str, song: str, note: str = ""):
        super().__init__(owner_id, timeout=600)
        self.friends = {friend.idx: friend for friend in friends}
        self.search = level, difficulty, song
        box = cards.card(palette.PLAYER, "Friends on DX NET", f"{len(friends)} friends · pick one to see their {discord.utils.escape_markdown(search_text(level, difficulty, song))} scores")
        cards.add(box, note)
        for start in range(0, len(friends), 25):
            part = friends[start:start + 25]
            menu = discord.ui.Select(placeholder=f"Friends {start + 1}-{start + len(part)}" if len(friends) > 25 else "Pick a friend", options=[
                discord.SelectOption(label=friend.name[:100], value=friend.idx,
                                     description=f"{friend.rating} rating" + (" · favorite" if friend.favorite else "")) for friend in part])
            menu.callback = self._picker(menu)
            cards.controls(box, menu)
        self.add_item(box)

    def _picker(self, menu: discord.ui.Select):
        async def callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            await show_scores(interaction, self.owner_id, self.friends[menu.values[0]], *self.search)
        return callback


def search_text(level: str, difficulty: str, song: str = "") -> str:
    """A search in words, not yet escaped for Discord: ``Master 13+``, or ``Master`` for one that named nothing."""
    words = [TIER_NAMES.get(difficulty, "") or ("" if level else "Master"), level, f"“{song[:40]}”" if song else ""]
    return " ".join(filter(None, words))


async def _read(interaction: discord.Interaction, owner_id: int, work: Any, *args: Any, limit: RateLimiter = reads) -> Any:
    """What a live read gives, or None once the player has been told why there is nothing."""
    from rasmai.bot.builders.history.lastplay import play_failed
    if not limit.allow(str(owner_id)):
        await interaction.followup.send(BUSY, ephemeral=True)
        return None
    try:
        return await asyncio.to_thread(work, str(owner_id), *args)
    except Exception as error:
        await play_failed(interaction, owner_id, error, "friends failed", "Couldn't read that from DX NET")
        return None


async def _linked(interaction: discord.Interaction) -> bool:
    """Whether this person has a DX NET sign-in to read friends with, told how to get one when not."""
    account = await asyncio.to_thread(get_connected_account, str(interaction.user.id), False)
    if (account or {}).get("token"):
        return True
    await cards.edit(interaction, [], cards.notice("", "Friends need a maimai DX NET sign-in, and this account has none. Run `/login` to link one."))
    return False


async def show_scores(interaction: discord.Interaction, owner_id: int, friend: Friend, level: str, difficulty: str, song: str) -> None:
    """Read one friend's scores and put them on the message."""
    rows = await _read(interaction, owner_id, read_scores, friend.idx, level, difficulty)
    if rows is None:
        return
    rows = await asyncio.to_thread(with_title, rows, song)
    _, files, view = await build_scores(owner_id, friend, rows, search_text(level, difficulty, song))
    await cards.edit(interaction, files, view)


async def open_friends(interaction: discord.Interaction, name: str, level: str, difficulty: str, song: str) -> None:
    """Answer ``/friends``: the scores of the friend whose name was typed, or the list to pick one from.

    :param interaction: The command's interaction, already deferred as the person's alone.
    :type interaction: discord.Interaction
    :param name: The friend's name or part of it, or "".
    :type name: str
    :param level: A level or a constant, checked by `split_level`.
    :type level: str
    :param difficulty: The difficulty tier, or "".
    :type difficulty: str
    :param song: Part of a song title, or "".
    :type song: str
    """
    owner_id = interaction.user.id
    if not await _linked(interaction):
        return
    friends = await _read(interaction, owner_id, read_friends)
    if friends is None:
        return
    if not friends:
        await cards.edit(interaction, [], cards.notice("No friends on DX NET", "Add them on maimai DX NET first, then run this again."))
        return
    # names are typed in full-width letters in the game, and loosely here
    wanted = loose_title(name)
    found = [friend for friend in friends if name.strip() == friend.name or wanted and wanted in loose_title(friend.name)] if name.strip() else []
    if len(found) == 1:
        await show_scores(interaction, owner_id, found[0], level, difficulty, song)
        return
    note = f"Nobody on your list is called {discord.utils.escape_markdown(name.strip()[:40])}." if name.strip() and not found else ""
    view = FriendsView(owner_id, found or friends, level, difficulty, song, note)
    await cards.edit(interaction, [], view)


def _standing(place: int, row: Dict[str, Any], mine: Optional[float]) -> str:
    lamps = " ".join(filter(None, (row["fc"], row["fs"])))
    name = discord.utils.escape_markdown(row["name"])
    return (f"{place} · {'★ ' if row['favorite'] else ''}{f'**{name}**' if row['you'] else name}\n"
            f"-# **{row['score']:.4f}** {row['rank']}{f' {lamps}' if lamps else ''}{f' · {gap_text(row, mine)}' if gap_text(row, mine) else ''}")


def gap_text(row: Dict[str, Any], mine: Optional[float]) -> str:
    """How far a friend's score is from the player's, or "" for the player's own row and a chart they have not played."""
    if row["you"] or mine is None:
        return ""
    gap = row["score"] - mine
    return "tied with you" if abs(gap) < 0.00005 else f"{abs(gap):.4f} {'above' if gap > 0 else 'below'} you"


async def build_chart_friends(owner_id: int, title: str, ref: ChartRef, board: Dict[str, Any]) -> Tuple[None, List[discord.File], discord.ui.LayoutView]:
    """The friends' scores on one chart as an image, best first with the player among them, or in words when it can't be drawn.

    :param owner_id: The Discord user the button answers to.
    :type owner_id: int
    :param title: The song title.
    :type title: str
    :param ref: The chart.
    :type ref: ChartRef
    :param board: What `read_chart` gave, with the rows of any earlier read of this chart added.
    :type board: Dict[str, Any]
    """
    chart = f"{TIER_NAMES.get(ref.difficulty, ref.difficulty)} {ref.level} {ref.chart_type.upper()}"
    heading = f"{discord.utils.escape_markdown(title)} · {chart}"
    rows, mine = board["rows"], next((row["score"] for row in board["rows"] if row["you"]), None)
    counted = f"{board['read']} of {board['friends']} friends read" if board["read"] < board["friends"] else f"{board['friends']} friends"
    view = ChartFriendsView(owner_id, title, ref, board)
    shot = None
    if rows:
        cached = cache_get(str(owner_id))
        shot = await try_render(await asyncio.to_thread(
            chart_friends_image_html, [{**row, "note": gap_text(row, mine)} for row in rows], title, chart, ref, counted,
            cover_html_factory("otoge_cache/jackets/"), today(), getattr(cached.analyzer.player, "avatar_base64", "") or "" if cached else ""))
    files = [discord.File(io.BytesIO(shot), filename="rasmai-chart-friends.png", description="; ".join(
        f"{place} {row['name']} {row['score']:.4f}" for place, row in enumerate(rows, 1))[:1024])] if shot else []
    box = cards.card(palette.difficulty(ref.difficulty), heading, counted)
    if shot:
        cards.image(box, *files)
    else:
        cards.add(box, discord.ui.Separator())
        cards.listing(box, [_standing(place, row, mine) for place, row in enumerate(rows, 1)] or ["None of them has a score on this chart."], after=1 + 2 + 2)
    without = ", ".join(discord.utils.escape_markdown(name) for name in board["without"][:20])
    hidden = len(board["without"]) - 20
    cards.add(box, f"-# No score here: {without}{f' and {hidden} more' if hidden > 0 else ''}" if without and rows else None)
    cards.footer(box, "read from DX NET just now and not kept")
    cards.controls(box, view.more)
    return None, files, view.add_item(box)


class ChartFriendsView(OwnerOnlyLayout):
    """One chart's friend scores, with a button that reads the next friends while there are any."""

    def __init__(self, owner_id: int, title: str, ref: ChartRef, board: Dict[str, Any]):
        super().__init__(owner_id, timeout=600)
        self.more: Optional[discord.ui.Button] = None
        left = board["friends"] - board["read"]
        if left > 0:
            self.more = discord.ui.Button(label=f"Read {min(left, CHART_FRIENDS)} more friends", style=discord.ButtonStyle.secondary)

            async def callback(interaction: discord.Interaction) -> None:
                await interaction.response.defer()
                await show_chart_friends(interaction, owner_id, title, ref, board)
            self.more.callback = callback


def merged(board: Optional[Dict[str, Any]], more: Dict[str, Any]) -> Dict[str, Any]:
    """Two reads of one chart as one, the player in it once."""
    if board is None:
        return more
    rows = [*board["rows"], *(row for row in more["rows"] if not (row["you"] and any(held["you"] for held in board["rows"])))]
    return {**more, "rows": sorted(rows, key=lambda row: (-row["score"], not row["you"])), "without": board["without"] + more["without"]}


async def show_chart_friends(interaction: discord.Interaction, owner_id: int, title: str, ref: ChartRef, board: Optional[Dict[str, Any]] = None) -> None:
    """Read the next friends' scores on a chart and put them on the message, after the ones in ``board``."""
    if board is None and not await _linked(interaction):
        return
    more = await _read(interaction, owner_id, read_chart, ref, board["read"] if board else 0, limit=chart_reads)
    if more is None:
        return
    if not more["friends"]:
        await cards.edit(interaction, [], cards.notice("No friends on DX NET", "Add them on maimai DX NET first, then try again."))
        return
    _, files, view = await build_chart_friends(owner_id, title, ref, merged(board, more))
    await cards.edit(interaction, files, view)
