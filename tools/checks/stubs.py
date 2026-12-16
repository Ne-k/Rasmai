from unittest.mock import patch


def stub_get(module, handler):
    """Context manager: ``module.requests.get`` is ``handler`` inside the block and whatever it was after."""
    return patch.object(module.requests, "get", handler)


def card_text(layout):
    """Every line a card, or the layout holding it, shows; "" for None."""
    import discord
    if layout is None:
        return ""
    return "\n".join(item.content for item in layout.walk_children() if isinstance(item, discord.ui.TextDisplay))


def card_controls(layout):
    """The buttons and menus in a card, or the layout holding it, wherever they sit."""
    import discord
    from discord.ui.select import BaseSelect
    if layout is None:
        return []
    return [item for item in layout.walk_children() if isinstance(item, (discord.ui.Button, BaseSelect))]
