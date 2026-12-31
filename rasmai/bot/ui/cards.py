from contextvars import ContextVar
from typing import Any, Generator, Optional, Sequence, Tuple, Union
import logging
import re

import discord

from rasmai.bot.ui import palette
from rasmai.bot.ui.components import Collapsible, Thumbnail, walk
from rasmai.scraping.news import COMPONENTS_MAX, TEXT_ROOM

logger = logging.getLogger(__name__)

# One row of a card: its words, or its words with the button or thumbnail that sits beside them.
Row = Union[str, Tuple[str, Optional[discord.ui.Item]]]
IN_VIEW = 14            # lines a card shows before the rest of a list goes under a bar the reader opens
FOOTER_ROOM = 200       # characters a list leaves free for the footer line that follows it
# The view whose button or menu is being answered, set by its check in the task that runs the press
PRESSED: ContextVar[Optional[discord.ui.View]] = ContextVar("rasmai_pressed", default=None)


class Footer(discord.ui.TextDisplay):
    """A card's last small line, told apart from its other text so a note can be added to it later."""


def heading(title: str, subtext: str = "", above: str = "", size: str = "##") -> str:
    """A card's opening text: the title as a heading, with small lines over it (whose reply it is) and under it.

    :param title: The heading, with its emoji in front when it has one.
    :type title: str
    :param subtext: Small lines under the heading, one a line.
    :type subtext: str
    :param above: Small lines over the heading, such as the player's name.
    :type above: str
    :param size: The markdown heading mark: ``##`` on a card, ``###`` on a notice.
    :type size: str
    :rtype: str
    """
    def small(words: str) -> str:
        return "\n".join(f"-# {line}" for line in words.split("\n") if line.strip())
    return "\n".join(part for part in (small(above), f"{size} {title}" if title else "", small(subtext)) if part)


def add(box: Any, *parts: Any) -> Any:
    """Put parts into a card, or a view, in order, and hand it back.

    Words become a TextDisplay; ``(words, accessory)`` a Section with the button or Thumbnail beside the words, or plain words
    when the accessory is None; any discord.ui item goes in as it is. None and "" are left out.

    :param box: The Container or LayoutView being filled.
    :param parts: What to add.
    """
    for part in parts:
        if part is None or part == "":
            continue
        if isinstance(part, tuple):
            words, accessory = part
            part = discord.ui.Section(discord.ui.TextDisplay(words), accessory=accessory) if accessory is not None else words
        box.add_item(discord.ui.TextDisplay(part) if isinstance(part, str) else part)
    return box


def card(colour: Union[discord.Colour, int], title: str, subtext: str = "", *, above: str = "", thumbnail: str = "",
         size: int = 0) -> discord.ui.Container:
    """A card with its stripe and heading, ready for rows.

    :param colour: The stripe, one of :mod:`rasmai.bot.ui.palette`.
    :param title: The heading, with its emoji in front when it has one.
    :type title: str
    :param subtext: Small lines under the heading.
    :type subtext: str
    :param above: Small lines over the heading, such as the player's name.
    :type above: str
    :param thumbnail: What an embed had as its thumbnail: ``attachment://name.png`` or an address, shown beside the heading.
    :type thumbnail: str
    :param size: How large the thumbnail is drawn, such as ``components.MEDIUM``; 0 leaves it large.
    :type size: int
    :rtype: discord.ui.Container
    """
    picture = (Thumbnail(thumbnail, size) if size else discord.ui.Thumbnail(thumbnail)) if thumbnail else None
    return add(discord.ui.Container(accent_colour=colour), (heading(title, subtext, above), picture))


def _lines(words: str) -> int:
    """About how many lines a text takes on screen: links and emoji show less than they hold, and a long line wraps."""
    shown = re.sub(r"\]\([^)\s]*\)|<a?:\w+:\d+>", "", words)
    return sum(1 + len(line) // 75 for line in shown.split("\n"))


def _in_view(box: discord.ui.Container, rows: Sequence[Row]) -> int:
    """How many of a list's rows stay in view: what brings the card to ``IN_VIEW`` lines, one row at the least, and all of them when
    a bar would hide under three lines."""
    used = sum(_lines(item.content) for item in walk(box) if isinstance(item, discord.ui.TextDisplay))
    sizes = [_lines(words) for words, _accessory in rows]
    seen = 1
    while seen < len(rows) and used + sum(sizes[:seen + 1]) <= IN_VIEW:
        seen += 1
    return seen if sum(sizes[seen:]) > 2 else len(rows)


def _bar(rows: Sequence[Row]) -> str:
    """What a bar over these rows says: their bold names when each has a plain one, a bar drawing no markdown, or how many there are."""
    names = [re.match(r"\*\*([^*\n\[\\]+)\*\*\n", words) for words, _accessory in rows]
    said = " · ".join(name[1] for name in names) if all(names) else ""
    return said if 0 < len(said) <= 100 else f"{len(rows)} more"


def listing(box: discord.ui.Container, rows: Sequence[Row], *, after: int, show: Optional[int] = None, label: str = "") -> int:
    """Add a list's rows to a card so the message stays inside Discord's 40 components and 4000 characters, and say how many went in.

    A row with a button is a Section, three components; a row of words is one. When the rows do not fit as given, with
    ``after`` components still to come, they lose their buttons, and when they do not fit even then they share one
    TextDisplay. So a list whose buttons matter is given few enough rows to keep them, and one whose links are in its
    words can be as long as its text allows. Rows past the text limit are left off and logged: the page size is what to shrink.
    A list that would make the card long keeps its first rows in view and puts the rest under a bar, as :func:`fold` does.

    :param box: The card, already holding everything above the list.
    :type box: discord.ui.Container
    :param rows: The rows, each words or ``(words, button)``.
    :type rows: Sequence[Row]
    :param after: Components the message gets after the list: 1 for a separator, a footer line, a gallery, an ActionRow and each
        control in it, and for a TextDisplay outside the card.
    :type after: int
    :param show: How many rows stay in view; None goes by the card's length.
    :type show: Optional[int]
    :param label: What the bar says; "" names what is under it.
    :type label: str
    :returns: How many rows were added.
    :rtype: int
    """
    pairs = [row if isinstance(row, tuple) else (row, None) for row in rows]
    text_left = TEXT_ROOM - FOOTER_ROOM - box.content_length()
    kept = []
    for words, accessory in pairs:
        text_left -= len(words) + 1
        if text_left < 0:
            logger.warning("a list of %d rows was cut to %d to fit a message's text", len(pairs), len(kept))
            break
        kept.append((words, accessory))
    left = COMPONENTS_MAX - 1 - sum(1 for _ in walk(box)) - after
    if not kept or left < 1:
        return 0
    seen = _in_view(box, kept) if show is None else show
    shown, under = kept[:seen], kept[seen:]
    label = label or (_bar(under) if under else "")
    if sum(3 if accessory is not None else 1 for _words, accessory in kept) + bool(under) > left:
        shown, under = [(words, None) for words, _accessory in shown], [(words, None) for words, _accessory in under]
    if len(under) == 1:     # the bar already says its name
        under = [(under[0][0].removeprefix(f"**{label}**\n"), under[0][1])]
    if not any(accessory for _words, accessory in under):
        under = [("\n".join(words for words, _accessory in under), None)] if under else []
        if len(shown) + 2 * len(under) > left:
            shown = [("\n".join(words for words, _accessory in shown), None)]
    if under and left < 2 + bool(shown):
        shown, under = [("\n".join(words for words, _accessory in kept), None)], []       # no room for a bar
    add(box, *shown)
    if under:
        box.add_item(Collapsible(label, *add(discord.ui.Container(), *under).children))
    return len(kept)


def fold(box: discord.ui.Container, label: str, words: str, *, expanded: bool = False) -> discord.ui.Container:
    """Add words to a card under a label the reader opens and closes, for detail few need at a glance. It is two components,
    and words the message's text has no room for are left off, as :func:`listing` leaves off a row.

    :param box: The card.
    :type box: discord.ui.Container
    :param label: What the closed part says, plain text.
    :type label: str
    :param words: What it holds; "" adds nothing.
    :type words: str
    :param expanded: Whether it starts open.
    :type expanded: bool
    """
    if words and box.content_length() + len(words) + FOOTER_ROOM <= TEXT_ROOM:
        box.add_item(Collapsible(label, discord.ui.TextDisplay(words), expanded=expanded))
    return box


def image(box: discord.ui.Container, *names: Any) -> discord.ui.Container:
    """Show attached files with a card, as a message shows its attachments: above the card, not inside it. The pictures go on
    the card and :class:`Reply` puts them in the message when the card is added. A message shows no attachment it does not name.

    :param box: The card.
    :type box: discord.ui.Container
    :param names: The attached files, or their file names; None is left out.
    """
    shown = [name for name in names if name]
    if shown:
        box.pictures = discord.ui.MediaGallery(*(discord.MediaGalleryItem(f"attachment://{getattr(name, 'filename', name)}",
                                                                          description=getattr(name, "description", None))
                                                 for name in shown))
    return box


def footer(box: discord.ui.Container, *parts: Any) -> discord.ui.Container:
    """Close a card's text with a line and its small last words: the parts that say something, joined with dots.

    :param box: The card.
    :type box: discord.ui.Container
    :param parts: What the footer says; empty ones are left out.
    """
    said = " · ".join(str(part) for part in parts if part)
    return add(box, discord.ui.Separator(), Footer(f"-# {said}")) if said else box


def footnote(reply: Any, note: str) -> None:
    """Add a note to the footer of a card already built, or give it a footer when it has none and there is room.

    :param reply: The LayoutView or Container.
    :param note: What to add.
    :type note: str
    """
    items = list(walk(reply))
    used = sum(len(item.content) for item in items if isinstance(item, discord.ui.TextDisplay))
    if used + len(note) + 8 > TEXT_ROOM:
        return
    last = next((item for item in items if isinstance(item, Footer)), None)
    if last is not None:
        last.content += f" · {note}"
        return
    box = reply if isinstance(reply, discord.ui.Container) else next((item for item in reply.children if isinstance(item, discord.ui.Container)), None)
    if box is not None and len(items) + isinstance(reply, discord.ui.Container) < COMPONENTS_MAX:
        # before the controls there is no place to put it, so a card that ends in controls gets it under them
        box.add_item(Footer(f"-# {note}"))


def controls(box: Any, *items: Optional[discord.ui.Item]) -> Any:
    """Put buttons and menus under a card: buttons five to a row in the order given, a menu on a row of its own.

    Each call starts a new row, so calling it twice is how two short rows are kept apart.

    :param box: The Container, or the LayoutView for rows outside any card.
    :param items: The buttons and selects; None is left out.
    """
    row: Optional[discord.ui.ActionRow] = None
    for item in items:
        if item is None:
            continue
        if row is None or sum(child.width for child in row.children) + item.width > 5:
            row = discord.ui.ActionRow()
            box.add_item(row)
        row.add_item(item)
    return box


class Reply(discord.ui.LayoutView):
    """A message of cards: a card given pictures by :func:`image` brings them along, set above it as attachments."""

    def add_item(self, item: discord.ui.Item) -> "Reply":
        pictures = getattr(item, "pictures", None)
        if pictures is not None:
            super().add_item(pictures)
        return super().add_item(item)

    def walk_children(self) -> Generator[discord.ui.Item, None, None]:
        # discord.py finds what answers a press by this walk, and a menu's entries have to be in it
        return walk(self)


def wrap(*parts: Any) -> discord.ui.LayoutView:
    """A view with nothing to time out, around a card whose buttons, if it has any, are links: ``wrap(box)``, or
    ``wrap(intro, box)`` for words above the card, or ``wrap(words)`` for words alone.

    :param parts: What the message holds, as :func:`add` takes them.
    :rtype: discord.ui.LayoutView
    """
    return add(Reply(timeout=None), *parts)


def notice(title: str, *lines: str, hint: str = "", colour: Union[discord.Colour, int] = palette.WAIT,
           buttons: Sequence[discord.ui.Item] = ()) -> discord.ui.LayoutView:
    """A short reply as a card: the state as a heading, a line or two, and a small hint. What a failure, an empty result or
    "connected" is shown as, and what any words that replace a reply have to be: a reply that is a card takes no content.

    :param title: The state in a few words; "" for a notice that is its lines alone.
    :type title: str
    :param lines: What there is to say about it.
    :type lines: str
    :param hint: Small words under the lines.
    :type hint: str
    :param colour: The stripe: amber unless it is good news.
    :param buttons: Link buttons under the words.
    :type buttons: Sequence[discord.ui.Item]
    :rtype: discord.ui.LayoutView
    """
    words = "\n".join(part for part in (heading(title, size="###"), *lines, heading("", hint)) if part)
    return wrap(controls(add(discord.ui.Container(accent_colour=colour), words[:TEXT_ROOM]), *buttons))


def on_card(interaction: discord.Interaction) -> bool:
    """Whether the message this interaction's edits land on is a card already. Such a message never takes content or an
    embed again, so words edited into it have to be a card too.

    :param interaction: A command, or a press on a button or menu.
    :type interaction: discord.Interaction
    :rtype: bool
    """
    message = getattr(interaction, "message", None)
    if message is None or not message.flags.components_v2:
        return False
    # a press answered with a new message edits that one, not the message its button is on
    return interaction.response.type not in (discord.InteractionResponseType.channel_message, discord.InteractionResponseType.deferred_channel_message)


async def edit(interaction: discord.Interaction, files: Optional[Sequence[discord.File]],
               view: Optional[discord.ui.LayoutView]) -> Optional[discord.Message]:
    """Put a built reply, ``(None, files, layout)``, on the message the interaction answers.

    :param interaction: The command or press, already answered or deferred.
    :type interaction: discord.Interaction
    :param files: The files the reply shows.
    :type files: Optional[Sequence[discord.File]]
    :param view: The card, or None for a picture alone.
    :type view: Optional[discord.ui.LayoutView]
    :returns: The message the reply is on.
    :rtype: Optional[discord.Message]
    """
    # a mention in a card's text pings, which one in an embed never did
    message = await interaction.edit_original_response(content=None, embed=None, attachments=list(files or []), view=view,
                                                       allowed_mentions=discord.AllowedMentions.none())
    if view is not None:
        # the newest press's copy of the message: an edit through an older one stops working fifteen minutes after its own press
        view.message = message
    pressed = PRESSED.get()
    # a view whose card was replaced is stopped, or its timeout would draw its old card back over the new one
    if pressed is not None and pressed is not view and interaction.message is not None and message.id == interaction.message.id:
        pressed.stop()
    return message
