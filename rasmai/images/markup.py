import base64
import re
from functools import lru_cache
from pathlib import Path

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
# the site's typefaces, so an image reads as the site does on every machine that draws one
FONT_DIR = Path(__file__).resolve().parents[2] / "web" / "app" / "fonts"
# Rasmai's own marks, the ones the bot uploads as emoji: ranks, lamps, difficulties, DX and STD
MARK_DIR = Path(__file__).resolve().parents[2] / "brand" / "emoji" / "png"
FONTS = (("Zen Maru Gothic", 700, "ZenMaruGothic-700"), ("Zen Maru Gothic", 900, "ZenMaruGothic-900"),
         ("Zen Kaku Gothic New", 400, "ZenKakuGothicNew-400"), ("Zen Kaku Gothic New", 700, "ZenKakuGothicNew-700"))
# one display face per holiday theme, Latin only: Japanese falls through to the faces above. Each is declared at 900, the weight
# the name and the headings ask for, so no browser thickens a lighter file and the Japanese beside it keeps its 900 face
HOLIDAY_FONTS = {"christmas": ("Berkshire Swash", 900, "BerkshireSwash-400"), "halloween": ("Londrina Solid", 900, "LondrinaSolid-900"),
                 "newyear": ("Zen Antique", 900, "ZenAntique-400"), "valentine": ("Dancing Script", 900, "DancingScript-700"),
                 "tanabata": ("Klee One", 900, "KleeOne-600")}

# mark class to its GAME_ICONS key; game_css draws that picture over our mark once it is cached
def _game_marks():
    from rasmai.scraping.scraper.game_icons import GAME_ICONS
    mark_of = {"rank": "rank", "fc": "lamp", "sync": "lamp", "dxstar": "dxstar", "diff": "gdiff"}
    return {f"{mark_of[kind]}_{name}": key for key in GAME_ICONS for kind, name in [key.split("-", 1)] if kind in mark_of}


GAME_MARKS = _game_marks()
# the game's rank and difficulty pictures are wider than tall, so these marks keep the picture's aspect ratio
_WIDE = ("rank_", "gdiff_")

_MARKER = re.compile(r"^<!--\s*@([\w-]+)\s*-->.*$", re.M)


def _face(family: str, weight: int, name: str) -> str:
    path = FONT_DIR / f"{name}.woff2"
    if not path.is_file():
        return ""
    return (f'@font-face {{ font-family: "{family}"; font-weight: {weight}; '
            f'src: url("data:font/woff2;base64,{base64.b64encode(path.read_bytes()).decode()}") format("woff2"); }}\n')


@lru_cache(maxsize=None)
def holiday_face(holiday: str) -> str:
    """The @font-face of a holiday theme's display typeface, or an empty string for no holiday or a missing file.

    :param holiday: A theme's name from ``HOLIDAYS``, or an empty string.
    :type holiday: str
    :rtype: str
    """
    return _face(*HOLIDAY_FONTS[holiday]) if holiday in HOLIDAY_FONTS else ""


@lru_cache(maxsize=1)
def styleimage() -> str:
    """Every style used by the generated images, from templates/rasmai.css, under the typefaces it names and with Rasmai's marks.

    A rendered page has no address to fetch a font or a picture from, so each file is written into its rule: a typeface into
    its @font-face, a mark into ``.mk-<name>``. A file that is not there is left out; the font stacks then fall through to
    what the machine has, and a mark draws nothing.

    :rtype: str
    """
    faces = "".join(_face(*font) for font in FONTS)
    marks = "".join(f'.mk-{path.stem} {{ background-image: url("data:image/png;base64,{base64.b64encode(path.read_bytes()).decode()}"); }}\n'
                    for path in sorted(MARK_DIR.glob("*.png")) if not path.stem.startswith("rasmai"))     # the logo is drawn by the stylesheet itself
    return faces + (TEMPLATE_DIR / "rasmai.css").read_text(encoding="utf-8") + marks


@lru_cache(maxsize=1)
def _blocks() -> dict:
    """templates/rasmai.html split on its <!-- @name --> markers.

    :rtype: dict
    """
    parts = _MARKER.split((TEMPLATE_DIR / "rasmai.html").read_text(encoding="utf-8"))
    return {parts[i]: parts[i + 1].strip("\n") for i in range(1, len(parts), 2)}


def template(name: str, /) -> str:
    blocks = _blocks()
    if name not in blocks:
        raise KeyError(f"rasmai.html has no <!-- @{name} --> block")
    return blocks[name]


def render(name: str, /, **values) -> str:
    """One block with its {placeholders} filled in.

    Placeholders are str.format fields, so attribute access and format specs work
    but expressions do not: anything computed is passed in by the caller.

    :rtype: str
    """
    return template(name).format(**values)


def game_has(key: str) -> bool:
    """Whether the game's picture for one of the names in ``GAME_ICONS`` is cached, so a page can use it; never fetches.

    :param key: Our name for the picture, such as ``"plate-gold"``.
    :type key: str
    :rtype: bool
    """
    from rasmai.scraping.scraper.game_icons import game_icon_path
    return game_icon_path(key) is not None


def game_css(page: str) -> str:
    """CSS that draws the game's cached pictures over the marks and rating plates a page uses.

    Only the marks the page shows get a rule, so a page embeds a few pictures rather than the whole set; an uncached one keeps Rasmai's drawing.

    :param page: The page's markup.
    :type page: str
    :rtype: str
    """
    from rasmai.scraping.scraper.game_icons import game_icon_path

    def data(key: str) -> tuple:
        path = game_icon_path(key)
        try:
            body = path.read_bytes() if path else b""
        except OSError:
            body = b""
        if len(body) < 24:
            return "", 1, 1
        # a PNG's width and height sit at fixed offsets in its header
        return f"data:image/png;base64,{base64.b64encode(body).decode()}", int.from_bytes(body[16:20], "big"), int.from_bytes(body[20:24], "big")

    rules = ""
    for name in sorted(set(re.findall(r"\bmk-([a-z0-9_]+)", page)) & GAME_MARKS.keys()):
        uri, width, height = data(GAME_MARKS[name])
        if uri:
            wide = f" width: auto !important; max-width: 100%; aspect-ratio: {width} / {height};" if name.startswith(_WIDE) else ""
            rules += f'.mk.mk-{name} {{ background-image: url("{uri}");{wide} }}\n'
    for band in sorted(set(re.findall(r"\brplate(?: sm)? game rp-([a-z]+)", page))):
        uri, _width, _height = data(f"plate-{band}")
        if uri:
            rules += f'.rplate.game.rp-{band} {{ background-image: url("{uri}"); }}\n'
    return rules
