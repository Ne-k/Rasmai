from typing import List, Optional

from selectolax.lexbor import LexborHTMLParser, LexborNode

# BeautifulSoup kept these out of an element's text, and the parsers were written against that
_NOT_TEXT = {"script", "style", "template", "rt", "rp"}


def parse(html: str) -> LexborHTMLParser:
    return LexborHTMLParser(html or "")


def select(node: LexborNode, selector: str) -> List[LexborNode]:
    """The elements under `node` that match, in page order; selectolax would count `node` itself."""
    found = node.css(selector)
    return found[1:] if found and found[0] == node else found


def select_one(node: LexborNode, selector: str) -> Optional[LexborNode]:
    found = node.css_first(selector)
    return found if found is None or found != node else next(iter(select(node, selector)), None)


def text(node: LexborNode, separator: str = " ") -> str:
    """The text under `node`, each piece stripped and the empty ones dropped, joined with `separator`."""
    return separator.join(filter(None, (
        piece.text_content.strip() for piece in node.traverse(include_text=True)
        if piece.is_text_node and piece.parent.tag not in _NOT_TEXT)))


def attr(node: LexborNode, name: str) -> str:
    return node.attributes.get(name) or ""
