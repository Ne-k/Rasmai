from typing import Any, Awaitable, Callable, Dict, Generator, Optional
import os

import discord
from discord.enums import ComponentType, try_enum

# discord.py 2.7 stops at type 23, so the components Discord added after it are written out here, and nowhere else
COLLAPSIBLE = try_enum(ComponentType, 24)
OVERFLOW_MENU = try_enum(ComponentType, 25)
MENU_ACTION = try_enum(ComponentType, 26)
# a menu entry's styles, which are not a button's
ACTION_DEFAULT, ACTION_LINK = 1, 3
# a thumbnail drawn at medium size, smaller again on a narrow screen; without a size it is large
MEDIUM = 2


class Thumbnail(discord.ui.Thumbnail):
    """A thumbnail drawn at a size of its own, for art that only says which song or area a card is about."""

    def __init__(self, media: str, size: int):
        super().__init__(media)
        self.size = size

    def to_component_dict(self) -> Dict[str, Any]:
        return {**super().to_component_dict(), "size": self.size}


class MenuAction(discord.ui.Item):
    """One entry of an overflow menu: a link, or an action answered as a button's press is, through its view's check.

    :param label: What the entry says.
    :type label: str
    :param url: Where a link entry goes; "" for one that is answered here.
    :type url: str
    :param callback: What answers a press, as a button's callback does.
    :type callback: Optional[Callable[[discord.Interaction], Awaitable[Any]]]
    """

    def __init__(self, label: str, *, url: str = "", callback: Optional[Callable[[discord.Interaction], Awaitable[Any]]] = None):
        super().__init__()
        self.label, self.url, self.disabled = label, url, False
        self.custom_id = "" if url else os.urandom(16).hex()
        if callback is not None:
            self.callback = callback

    @classmethod
    def of(cls, button: discord.ui.Button) -> "MenuAction":
        """The entry that does what a button does: opens its link, or runs its callback.

        :param button: A link button, or one with a callback.
        :type button: discord.ui.Button
        :rtype: MenuAction
        """
        return cls(button.label, url=button.url or "", callback=None if button.url else button.callback)

    @property
    def type(self) -> ComponentType:
        return MENU_ACTION

    @property
    def view(self) -> Optional[discord.ui.LayoutView]:
        # a row hands its view to the menu alone, so an entry asks its menu
        return self._parent.view if self._parent is not None else None

    def is_dispatchable(self) -> bool:
        return not self.url

    def _is_v2(self) -> bool:
        return True

    def to_component_dict(self) -> Dict[str, Any]:
        base: Dict[str, Any] = {"type": MENU_ACTION.value, "label": self.label[:80], "disabled": self.disabled}
        if self.url:
            return {**base, "style": ACTION_LINK, "url": self.url}
        return {**base, "style": ACTION_DEFAULT, "custom_id": self.custom_id}


class OverflowMenu(discord.ui.Item):
    """A button that opens a menu of up to eight entries. It sits in a row beside buttons, never beside a select.

    :param actions: The entries, in one group.
    :type actions: MenuAction
    """

    def __init__(self, *actions: MenuAction):
        super().__init__()
        if not 1 <= len(actions) <= 8:
            raise ValueError("an overflow menu holds one to eight entries")
        self.actions = list(actions)
        for action in self.actions:
            action._parent = self

    @property
    def type(self) -> ComponentType:
        return OVERFLOW_MENU

    def _is_v2(self) -> bool:
        return True

    def to_component_dict(self) -> Dict[str, Any]:
        return {"type": OVERFLOW_MENU.value, "groups": [{"components": [action.to_component_dict() for action in self.actions]}]}


class Collapsible(discord.ui.Item):
    """A labelled part of a card that the reader opens and closes; opening it sends the bot nothing.

    :param label: What the closed part says, plain text.
    :type label: str
    :param children: What it holds: texts, sections, galleries, rows or separators.
    :type children: discord.ui.Item
    :param expanded: Whether it starts open.
    :type expanded: bool
    """

    def __init__(self, label: str, *children: discord.ui.Item, expanded: bool = False):
        super().__init__()
        if not children:
            raise ValueError("a collapsible holds at least one component")
        self.label, self.expanded = label, expanded
        self.children = list(children)
        for child in self.children:
            child._parent = self

    @property
    def type(self) -> ComponentType:
        return COLLAPSIBLE

    @property
    def width(self) -> int:
        return 5

    @property
    def _total_count(self) -> int:
        return 1 + sum(1 for _ in self.walk_children())

    def _is_v2(self) -> bool:
        return True

    def _has_children(self) -> bool:
        return True

    def _update_view(self, view: Any) -> None:
        self._view = view
        for child in self.children:
            child._update_view(view)

    def walk_children(self) -> Generator[discord.ui.Item, None, None]:
        for child in self.children:
            yield child
            if child._has_children():
                yield from child.walk_children()

    def to_component_dict(self) -> Dict[str, Any]:
        return {"type": COLLAPSIBLE.value, "items": [{
            "label": self.label[:100], "expanded": self.expanded,
            "components": [child.to_component_dict() for child in self.children]}]}


def walk(box: Any) -> Generator[discord.ui.Item, None, None]:
    """Every component in a card or a view, as Discord counts them: discord.py's own walk, and each menu's entries, which
    a row or a section does not reach into.

    :param box: The Container or LayoutView.
    :rtype: Generator[discord.ui.Item, None, None]
    """
    # a Reply's own walk is this one, so a view is read with discord.py's
    for item in (discord.ui.LayoutView.walk_children(box) if isinstance(box, discord.ui.LayoutView) else box.walk_children()):
        yield item
        if isinstance(item, OverflowMenu):
            yield from item.actions
