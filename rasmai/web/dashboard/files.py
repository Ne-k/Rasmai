from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Optional
import logging
import re
import threading

logger = logging.getLogger(__name__)


JACKET_DIR = Path("otoge_cache/jackets")

# who has a picture being drawn for the site right now. Each ask holds one of the API's threads for as long as the
# browser takes to draw, so an account gets one at a time
_drawing: set = set()
_drawing_lock = threading.Lock()


def _send_file(handler: BaseHTTPRequestHandler, path: Path, content_type: str, cache: str = "public, max-age=2592000, immutable") -> None:
    body = path.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", cache)
    handler.end_headers()
    handler.wfile.write(body)


def jacket(handler: BaseHTTPRequestHandler, name: str) -> bool:
    """A song jacket from the chart-database cache, or 404.

    :param handler: The request being answered.
    :type handler: BaseHTTPRequestHandler
    :param name: The name to look up.
    :type name: str
    :rtype: bool
    """
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", name):
        handler._send_json(404, {"ok": False, "error": "not_found"})
        return False
    stem = Path(name).stem
    for candidate in (JACKET_DIR / f"{stem}{ext}" for ext in (".webp", ".png", ".jpg")):
        if candidate.is_file():
            suffix = candidate.suffix.lower()
            _send_file(handler, candidate, {".webp": "image/webp", ".png": "image/png"}.get(suffix, "image/jpeg"))
            return True
    handler.send_response(404)
    handler.send_header("Content-Length", "0")
    handler.end_headers()
    return True


def nameplate(handler: BaseHTTPRequestHandler, key: str) -> None:
    """A cached name plate by key, or 404. Never fetches: the key is a hash, so only a plate already cached can answer.

    :param handler: The request being answered.
    :type handler: BaseHTTPRequestHandler
    :param key: The key from ``nameplate_key``.
    :type key: str
    """
    from rasmai.scraping.scraper.nameplates import nameplate_path
    path = nameplate_path(key)
    if path is None:
        handler._send_json(404, {"ok": False, "error": "not_found"})
        return
    kinds = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
    _send_file(handler, path, kinds.get(path.suffix, "image/png"))


def game_icon(handler: BaseHTTPRequestHandler, key: str) -> None:
    """Serve one of the game's pictures by our name for it, fetched from maimai DX NET on first request; 404 for a name outside the table or a picture that cannot be had.

    The name only ever picks a row of the table in game_icons.py: nothing from the request reaches an address or a file path.

    :param handler: The request being answered.
    :type handler: BaseHTTPRequestHandler
    :param key: Our name for the picture, such as ``"rank-sssp"``.
    :type key: str
    """
    from rasmai.scraping.scraper.game_icons import ensure_game_icon
    path = ensure_game_icon(key)
    if path is None:
        handler._send_json(404, {"ok": False, "error": "not_found"})
        return
    _send_file(handler, path, "image/png")


def image_export(handler: Any, cached: Any, kind: str, year: Optional[int] = None) -> None:
    """Hand over the picture a command would attach, as a download.

    Rendering is a browser screenshot on the bot's event loop, so the request waits on that loop
    rather than starting a second one; a render that will not finish is a 503, never a hung page.

    :param handler: The request being answered.
    :type handler: Any
    :param cached: The player's analysis, held in memory.
    :type cached: Any
    :param kind: Which picture, one of the keys in the export table.
    :type kind: str
    :param year: The year, for the picture that looks back on one.
    :type year: Optional[int]
    """
    import asyncio
    from rasmai.bot.builders.exports import KINDS, render_export

    if kind not in KINDS:
        handler._send_json(404, {"ok": False, "error": "unknown_image"})
        return
    with _drawing_lock:
        busy = cached.user_id in _drawing
        _drawing.add(cached.user_id)
    if busy:
        handler._send_json(429, {"ok": False, "error": "busy", "retryAfter": 5})
        return
    drawing = None
    try:
        from rasmai.bot.core import bot
        loop = getattr(bot, "loop", None)
        if loop is None or not loop.is_running():
            handler._send_json(503, {"ok": False, "error": "not_running"})
            return
        drawing = asyncio.run_coroutine_threadsafe(render_export(cached, kind, **({} if year is None else {"year": year})), loop)
        png = drawing.result(timeout=60)
    except Exception:
        if drawing is not None:
            drawing.cancel()        # given up on here, so it is stopped on the loop too and does not go on holding a render slot
        logger.exception("could not draw the %s image for the website", kind)
        handler._send_json(502, {"ok": False, "error": "render_failed"})
        return
    finally:
        with _drawing_lock:
            _drawing.discard(cached.user_id)
    if not png:
        handler._send_json(404, {"ok": False, "error": "nothing_to_draw"})
        return
    handler.send_response(200)
    handler.send_header("Content-Type", "image/png")
    handler.send_header("Content-Length", str(len(png)))
    handler.send_header("Content-Disposition", f'attachment; filename="rasmai-{kind}{"" if year is None else f"-{year}"}.png"')
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(png)
