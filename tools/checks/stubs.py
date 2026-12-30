import contextlib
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


@contextlib.contextmanager
def internal_api():
    """The bot's side of the website on a port of its own; yields ``call(path, body, query)``, which answers ``(status, json)``."""
    import json
    import urllib.error
    import urllib.request
    from unittest.mock import patch
    from urllib.parse import urlencode

    from rasmai.web import web_server

    def call(path, body=None, query=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.httpd.server_address[1]}{path}?{urlencode(query or {})}", data=None if body is None else json.dumps(body).encode(),
            headers={"X-Rasmai-Internal": "check-only-secret", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return answer.status, json.loads(answer.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")

    with patch.object(web_server, "INTERNAL_API_SECRET", "check-only-secret"):
        server = web_server.InternalApiServer(host="127.0.0.1", port=0)
        server.start()
        try:
            yield call
        finally:
            server.stop()
