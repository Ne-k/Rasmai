from typing import Any, Dict, Sequence

from rasmai.images.pages.common import _image
from rasmai.images.pages.scores import _stub, _tally, _ticket
from rasmai.images.posters import CoverFn, _esc, kind_mark, lamp_marks, panel, rank_mark, rating_plate, stats, tier, tier_mark


def found_scores_image_html(rows: Sequence[Dict[str, Any]], eyebrow: str, name: str, avatar_b64: str, rating: int, order: str, cover_html: CoverFn,
                            figures: Sequence[tuple], start: int, total: int, date_text: str = "") -> str:
    """One page of the scores a search found: a jacket tile per chart with the score on it and a line of words under that.

    :param rows: The page's scores, each with ``score``, ``rank``, ``rating``, ``fc``, ``fs`` and a ``note``, the line under the score.
    :type rows: Sequence[Dict[str, Any]]
    :param eyebrow: The search in words, over the name.
    :type eyebrow: str
    :param name: Whose scores they are, as maimai DX NET has it.
    :type name: str
    :param avatar_b64: Their avatar, base64 encoded, or "".
    :type avatar_b64: str
    :param rating: Their rating.
    :type rating: int
    :param order: The chosen order, as it is shown.
    :type order: str
    :param cover_html: Renders a jacket as markup.
    :type cover_html: CoverFn
    :param figures: ``(name, value)`` pairs for the banner, about the whole search.
    :type figures: Sequence[tuple]
    :param start: The first tile's number.
    :type start: int
    :param total: How many scores the search found.
    :type total: int
    :param date_text: The date to print on the image.
    :type date_text: str
    :rtype: str
    """
    tiles = "".join(
        _ticket(_stub(str(number), row, row["rating"] or ""), tier(row["difficulty"])[1], row, cover_html,
                f'<b>{row["score"]:.4f}%</b><small>{_esc(row["note"])}</small>',
                f'<span>{rank_mark(row["rank"])}{lamp_marks(row["fc"], row["fs"])}</span>', shape=" fr-tile")
        for number, row in enumerate(rows, start))
    banner = f'<div class="banner">{stats(figures)}<div class="tally">{_tally(rows)}</div></div>'
    body = banner + panel("purple run sc-day", order, f'<div class="tracks square" style="--across:6">{tiles}</div>',
                          f"{start}–{start + len(rows) - 1} of {total}")
    return _image(eyebrow, name, avatar_b64, rating_plate(rating), "rating", body, date_text)


def chart_friends_image_html(rows: Sequence[Dict[str, Any]], title: str, chart: str, ref: Any, counted: str, cover_html: CoverFn, date_text: str = "",
                             avatar_b64: str = "") -> str:
    """The player and their friends on one chart, best score first.

    :param rows: The scores in order, each with ``name``, ``score``, ``rank``, ``fc``, ``fs``, ``you``, ``favorite`` and a ``note``.
    :type rows: Sequence[Dict[str, Any]]
    :param title: The song title.
    :type title: str
    :param chart: The chart in words, such as ``Master 13+ DX``.
    :type chart: str
    :param ref: The chart, for its jacket and constant.
    :type ref: Any
    :param counted: How many friends were read.
    :type counted: str
    :param cover_html: Renders a jacket as markup.
    :type cover_html: CoverFn
    :param date_text: The date to print on the image.
    :type date_text: str
    :param avatar_b64: The player's avatar, base64 encoded, or "".
    :type avatar_b64: str
    :rtype: str
    """
    lines = "".join(
        f'<li class="{"you" if row["you"] else ""}"><b>{place}</b><span class="fb-name">{"★ " if row["favorite"] else ""}{_esc(row["name"])}</span>'
        f'<span class="fb-marks">{rank_mark(row["rank"])}{lamp_marks(row["fc"], row["fs"])}</span>'
        f'<span class="fb-score"><strong>{row["score"]:.4f}%</strong><small>{_esc(row["note"])}</small></span></li>'
        for place, row in enumerate(rows, 1))
    side = (f'<div class="fb-chart" style="--tier:{tier(ref.difficulty)[1]};">{cover_html(ref.cover, "fb-jacket")}'
            f'<p>{tier_mark(ref.difficulty)}{kind_mark(ref.chart_type)}<b>{ref.constant:.1f}</b></p></div>')
    body = panel("purple run", "Best score first", f'<div class="fb">{side}<ol>{lines}</ol></div>', counted)
    return _image(f"Friends on {chart}", title, avatar_b64, str(len([row for row in rows if not row["you"]])), "friends with a score", body, date_text)
