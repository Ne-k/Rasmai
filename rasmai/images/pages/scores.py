from typing import Any, Dict, List, Sequence, Tuple

from rasmai.images.markup import game_has
from rasmai.images.posters import _esc, CoverFn, STAR_POINTS, kind_mark, lamp_marks, mark, panel, rank_mark, rating_plate, stats, tier, tier_mark
from rasmai.bot.ui.emoji import RANKS
from rasmai.images.pages.common import _image


def best50_image_html(new_entries: Sequence[Dict[str, Any]], old_entries: Sequence[Dict[str, Any]],
                      player_name: str, avatar_b64: str, cover_html: CoverFn,
                      new_total: int, old_total: int, date_text: str = "") -> str:
    def tickets(entries: Sequence[Dict[str, Any]], size: int) -> str:
        out = ""
        for position, e in enumerate(entries, 1):
            _label, ink = tier(e["difficulty"])
            constant = f'<small>{e["constant"]:.1f}</small>' if e.get("constant") else ""
            out += f"""
            <div class="track" style="--tier:{ink};">
              <div class="track-stub"><b>{position}</b>{tier_mark(e["difficulty"])}{constant}<strong>{e["rating"]}</strong></div>
              <div class="track-body">
                <div class="track-name"><b title="{_esc(e["title"])}">{_esc(e["title"])}</b>{kind_mark(e["chart_type"])}</div>
                {cover_html(e.get("cover", ""), "track-jacket")}
                <div class="track-score"><b>{e["accuracy"]:.4f}%</b><small>{_esc(e["level"])}</small></div>
                <div class="track-foot"><span>{rank_mark(e["rank"])}{lamp_marks(e.get("fc"), e.get("fs"))}</span></div>
              </div>
            </div>"""
        for _ in range(max(0, size - len(entries))):
            out += ('<div class="track open"><div class="track-stub"></div><div class="track-body"><div class="track-name"><b>open slot</b></div>'
                    '<div class="track-jacket no-cover"></div></div></div>')
        return out

    everything = [*new_entries, *old_entries]
    banner = ""
    if everything:
        n = len(everything)

        def tally(field: str, order: Sequence[str], draw) -> str:
            # one of each mark the fifty hold, best first, with how many
            held = [str(e.get(field) or "").upper() for e in everything]
            return "".join(f"<span>{draw(name)}{held.count(name)}</span>" for name in order if name in held)
        tiers = [str(e["difficulty"]).lower() for e in everything]
        figures = [("Lowest in", f"{min([e['rating'] for e in new_entries] or [0])} / {min([e['rating'] for e in old_entries] or [0])}"),
                   ("Average constant", f"{sum(e['constant'] for e in everything) / n:.2f}"),
                   ("Average achievement", f"{sum(e['accuracy'] for e in everything) / n:.4f}%"),
                   ("Rating per chart", f"{sum(e['rating'] for e in everything) / n:.1f}")]
        if n < 50:
            figures.append(("Open slots", str(50 - n)))
        banner = f"""
    <div class="banner b50-sums">
      <div class="sum"><span>{new_total}<small>new charts</small></span><i>+</i><span>{old_total}<small>old charts</small></span>
        <i>=</i><span><b>{new_total + old_total}</b><small>best-50 total</small></span></div>
      {stats(figures)}
      <div class="tally">{tally("rank", list(RANKS), rank_mark)}{"".join(f"<span>{tier_mark(name)}{tiers.count(name)}</span>" for name in sorted(set(tiers), key=tiers.count, reverse=True))}</div>
      <div class="tally">{tally("fc", ("AP+", "AP", "FC+", "FC"), lambda name: lamp_marks(name, None))}{tally("fs", ("FDX+", "FDX", "FS+", "FS", "SYNC"), lambda name: lamp_marks(None, name))}</div>
    </div>"""
    # side by side, as the community's boards lay them out: the 15 three across and the 35 seven across, both five rows deep
    body = (banner
            + '<div class="b50-pair">'
            + panel("pink run", "New charts", f'<div class="tracks" style="--across:3">{tickets(new_entries, 15)}</div>', "this version")
            + panel("cyan run", "Old charts", f'<div class="tracks" style="--across:7">{tickets(old_entries, 35)}</div>', "every earlier version")
            + "</div>")
    return _image("Best 50", player_name, avatar_b64, rating_plate(new_total + old_total), "best-50 total", body, date_text)


def _ticket(stub: str, ink: str, row: Dict[str, Any], cover_html: CoverFn, score: str, foot: str, flags: str = "", shape: str = "") -> str:
    return (f'<div class="track{shape}" style="--tier:{ink};"><div class="track-stub">{stub}</div><div class="track-body">'
            f'<div class="track-name"><b>{_esc(row["title"])}</b>{flags}{kind_mark(row["chart_type"])}</div>'
            f'{cover_html(row.get("cover", ""), "track-jacket")}<div class="track-score">{score}</div>'
            f'<div class="track-foot">{foot}</div></div></div>')


def _stub(first: str, row: Dict[str, Any], loud: Any) -> str:
    constant = f'<small>{row["constant"]:.1f}</small>' if row.get("constant") else "<small></small>"
    return f"<b>{first}</b>{tier_mark(row['difficulty'])}{constant}<strong>{loud}</strong>"


def _tally(rows: Sequence[Dict[str, Any]]) -> str:
    held = [str(r.get("rank") or "").upper() for r in rows]
    fcs = [str(r.get("fc") or "").upper() for r in rows]
    fss = [str(r.get("fs") or "").upper() for r in rows]
    return ("".join(f"<span>{rank_mark(name)}{held.count(name)}</span>" for name in RANKS if name in held)
            + "".join(f"<span>{lamp_marks(name, None)}{fcs.count(name)}</span>" for name in ("AP+", "AP", "FC+", "FC") if name in fcs)
            + "".join(f"<span>{lamp_marks(None, name)}{fss.count(name)}</span>" for name in ("FDX+", "FDX", "FS+", "FS", "SYNC") if name in fss))


_ACROSS = 8
_RUNS = ("pink", "cyan", "gold")
# a full /recent page is three rows of eight, under the 25 choices a Discord menu holds
_RECENT_PAGE = 24
# _ROOM: 1026px measured between banner and footer, less 6px of slack for Blitz and Chromium; _MARK: a 44px strip plus .sc-marks' 11px margin,
# and no more than 55, or five rows at 11 across no longer fit
_ROOM, _MARK = 1020, 55


def recent_pages(days: Sequence[Tuple[str, Sequence[Dict[str, Any]]]], most: int = _RECENT_PAGE) -> List[List[Tuple[str, Sequence[Dict[str, Any]], int]]]:
    """Split the recent days into pages of at most ``most`` plays, keeping each day on one page unless it is longer than a page;
    such a day fills what its first page has left, then runs over the next.

    :param days: ``(label, plays)`` for each day, newest first.
    :type days: Sequence[Tuple[str, Sequence[Dict[str, Any]]]]
    :param most: The most plays a page holds.
    :type most: int
    :returns: Each page's days as ``(label, plays on this page, plays that day in all)``.
    :rtype: List[List[Tuple[str, Sequence[Dict[str, Any]], int]]]
    """
    pages: List[List[Tuple[str, Sequence[Dict[str, Any]], int]]] = []
    held = 0
    for label, group in days:
        at = 0
        while at < len(group):
            if not pages or held == most or (len(group) <= most and held + len(group) > most):
                pages.append([])
                held = 0
            part = group[at:at + most - held]
            pages[-1].append((label, part, len(group)))
            held += len(part)
            at += len(part)
    return pages


def recent_image_html(days: Sequence[Tuple[str, Sequence[Dict[str, Any]], int]], player_name: str, rating: int,
                      avatar_b64: str, cover_html: CoverFn, pbs: int, date_text: str = "",
                      page: int = 0, pages: int = 1, total: int = 0, span: int = 0) -> str:
    """One page of the recent plays as a single run of tiles, newest first, with a strip over each row naming its days.

    :param days: The page's days as ``(label, plays on this page, plays that day in all)``, one page from :func:`recent_pages`.
    :type days: Sequence[Tuple[str, Sequence[Dict[str, Any]], int]]
    :param player_name: The player's name on maimai DX NET.
    :type player_name: str
    :param rating: The player's rating.
    :type rating: int
    :param avatar_b64: The player's avatar, base64 encoded.
    :type avatar_b64: str
    :param cover_html: Renders a jacket as markup.
    :type cover_html: CoverFn
    :param pbs: Unused here; the classic image, which shares this signature, prints it.
    :type pbs: int
    :param date_text: The date to print on the image.
    :type date_text: str
    :param page: Which page this is, from 0.
    :type page: int
    :param pages: How many pages the list has.
    :type pages: int
    :param total: The play count of the whole list; the banner shows it when it is more than this page's.
    :type total: int
    :param span: The day count of the whole list.
    :type span: int
    :rtype: str
    """
    def average(plays: Sequence[Dict[str, Any]]) -> str:
        scored = [p["achievement"] for p in plays if p.get("achievement") is not None]
        return f"{sum(scored) / len(scored) if scored else 0.0:.2f}%"

    def date(label: str, year: bool = True) -> str:
        # "Mon 01 Aug 2026" as "1 Aug 2026"
        parts = label.split()
        if len(parts) != 4 or not parts[1].isdigit():
            return label
        return f"{int(parts[1])} {parts[2]}" + (f" {parts[3]}" if year else "")

    def count(n: int, word: str) -> str:
        return f"{n} {word}{'s' * (n != 1)}"

    def play(p: Dict[str, Any]) -> str:
        label, ink = tier(p["difficulty"])
        score = f"{p['achievement']:.4f}%" if p.get("achievement") is not None else "—"
        dx = f"<small>DX {p['dx_pct']:.1f}%</small>" if p.get("max_dx") else ""
        flags = (mark("pb") if p.get("pb") else "") + (mark("best50") if p.get("in_b50") else "")
        return _ticket(_stub(_esc(p["time"]), p, p["chart_rating"] or "—"), ink, p, cover_html,
                       f"<b>{score}</b><small>{label} {_esc(p['level'])}</small>{dx}",
                       f'<span>{rank_mark(p.get("rank"))}{lamp_marks(p.get("fc"), p.get("fs"))}</span>', flags, " sc-play")

    def strip(at: int, tiles: int, opens: bool) -> str:
        label, group, whole = days[at]
        if not opens:
            # a single tile 210px or narrower (11 across) has room for the date alone
            words = [date(label, False)] + (["continued"] if tiles > 1 or wide > 210 else [])
        else:
            new = sum(1 for p in group if p.get("pb"))
            words = [date(label, tiles > 1), f"{len(group)} of {whole} plays" if whole > len(group) else count(len(group), "play"),
                     count(new, "new best") if new else "", f"average {average(group)}"]
            # estimate 11px a character, 17px for the 34px date; drop the average, then the new bests, until it fits, but keep the date and count
            while len(words) > 2 and 11 * len("  ".join(w for w in words if w)) + 6 * len(words[0]) > tiles * wide + 14 * (tiles - 1):
                words.pop()
        return (f'<div class="sc-mark" style="grid-column:span {tiles};--edge:var(--{_RUNS[at % len(_RUNS)]})"><b>{_esc(words[0])}</b>'
                + "".join(f"<span>{_esc(w)}</span>" for w in words[1:] if w) + "</div>")

    def width(n: int) -> float:
        return (2320 - 14 * (n - 1)) / n

    cells = [(at, p) for at, day in enumerate(days) for p in day[1]]
    plays = [p for _at, p in cells]
    # the fewest tiles across whose rows fit with tiles no flatter than 4:3; the rows then grow into the room left, up to square.
    # Past 11 across a tile is too small to read, so more than 55 plays stay at 11 and the page grows taller
    across = next((n for n in range(6, 12) if -(-len(cells) // n) * (0.75 * width(n) + _MARK) <= _ROOM), 11)
    wide = width(across)
    high = max(0.75 * wide, min(wide, _ROOM / max(1, -(-len(cells) // across)) - _MARK))
    sheets = ""
    for start in range(0, len(cells), across):
        row = cells[start:start + across]
        marks = ""
        for i, (at, _p) in enumerate(row):
            if i == 0 or row[i - 1][0] != at:
                marks += strip(at, sum(1 for other, _q in row[i:] if other == at), start + i == 0 or cells[start + i - 1][0] != at)
        sheets += (f'<div class="sc-marks" style="--across:{across}">{marks}</div>'
                   f'<div class="tracks" style="--across:{across}">{"".join(play(p) for _at, p in row)}</div>')
    figures = [("Page", f"{page + 1} / {pages}")] if pages > 1 else []
    figures += [("Plays", f"{len(plays)}<small>of {total}</small>" if total > len(plays) else str(len(plays))),
                ("Days", f"{len(days)}<small>of {span}</small>" if span > len(days) else str(len(days))),
                ("Average", average(plays)), ("Times", "JST")]
    banner = (f'<div class="banner">{stats(figures)}'
              f'<div class="tally"><span>{mark("pb")}{sum(1 for p in plays if p.get("pb"))}</span>'
              f'<span>{mark("best50")}{sum(1 for p in plays if p.get("in_b50"))}</span></div>'
              f'<div class="tally">{_tally(plays)}</div></div>')
    # --k is 1 at 11 across; text and marks grow slower than the tile, so a bigger tile shows more jacket
    grid = f'<div class="sc-days" style="--k:{(wide / 198) ** 0.8:.2f};--shape:{wide / high:.3f}">{sheets}</div>'
    body = banner + grid if plays else '<p class="sc-empty">No recent plays yet.</p>'
    return _image("Recent plays", player_name, avatar_b64, rating_plate(rating), "rating", body, date_text)


def level_image_html(rows: Sequence[Dict[str, Any]], level_label: str, sort_label: str, player_name: str,
                     rating: int, avatar_b64: str, cover_html: CoverFn, total: int, played: int,
                     start: int = 1, date_text: str = "", page: int = 1, pages: int = 1) -> str:
    """One page of a level: a dozen jacket tiles, six across, the row's number on each.

    A table of sixty rows was legible only at full size; Discord's preview shrinks the image
    to a few hundred pixels, so the image carries the same charts as the embed page, large.

    :param rows: The rows to render.
    :type rows: Sequence[Dict[str, Any]]
    :param player_name: The player's name on maimai DX NET.
    :type player_name: str
    :param rating: The player's rating.
    :type rating: int
    :param avatar_b64: The player's avatar, base64 encoded.
    :type avatar_b64: str
    :param cover_html: Renders a jacket as markup.
    :type cover_html: CoverFn
    :param total: The total to measure against.
    :type total: int
    :param played: Whether the player has a score on the chart.
    :type played: int
    :param start: Where to start from.
    :type start: int
    :param date_text: The date to print on the image.
    :type date_text: str
    :param level_label: The level as it is shown.
    :type level_label: str
    :param sort_label: The chosen order, as it is shown.
    :type sort_label: str
    :param page: Which page this is, from 1.
    :type page: int
    :param pages: How many pages the level has.
    :type pages: int
    :rtype: str
    """
    def tag(number: int, r: Dict[str, Any]) -> str:
        label, ink = tier(r["difficulty"])
        if r.get("unplayed"):
            score, marks = "<b>never played</b>", mark("unknown")
        else:
            score, marks = f'<b>{r["accuracy"]:.4f}%</b>', rank_mark(r["rank"]) + lamp_marks(r.get("fc"), r.get("fs"))
        note = _esc(r.get("note")) or f"{label} {_esc(r['level'])}"
        return _ticket(_stub(str(number), r, "" if r.get("unplayed") else r["rating"]), ink, r, cover_html, f"{score}<small>{note}</small>",
                       f"<span>{marks}</span>", shape=" sc-unplayed" if r.get("unplayed") else "")

    scored = [r for r in rows if not r.get("unplayed")]
    shelf = "".join(tag(number, r) for number, r in enumerate(rows, start))
    figures = [("Charts", str(total)), ("Played", str(played)), ("Never played", str(total - played)), ("Page", f"{page} / {pages}")]
    if scored:
        figures.append(("Average", f"{sum(r['accuracy'] for r in scored) / len(scored):.4f}%"))
    banner = f'<div class="banner">{stats(figures)}' + (f'<div class="tally">{_tally(scored)}</div>' if scored else "") + "</div>"
    counted = f"{start}–{start + len(rows) - 1} of {total}"
    body = (banner + panel("cyan run sc-day", sort_label[:1].upper() + sort_label[1:], f'<div class="tracks square" style="--across:6">{shelf}</div>', counted)
            if rows else '<p class="sc-empty">No charts on this page.</p>')
    return _image(f"Level {level_label}", player_name, avatar_b64, rating_plate(rating), "rating", body, date_text)


STAR_STEPS = ((0.85, 1), (0.90, 2), (0.93, 3), (0.95, 4), (0.97, 5))


def stars_for(ratio: float) -> int:
    stars = 0
    for threshold, count in STAR_STEPS:
        if ratio >= threshold:
            stars = count
    return stars


# brand/emoji/svg/dxstar.svg, drawn inline: an image is one HTML string with no files beside it
_STAR_ON = (f'<svg class="dxstar" viewBox="0 0 128 128"><polygon class="halo" points="{STAR_POINTS}"/>'
            f'<polygon points="{STAR_POINTS}"/><circle cx="64" cy="70" r="8"/></svg>')
_STAR_OFF = f'<svg class="dxstar off" viewBox="0 0 128 128"><polygon points="{STAR_POINTS}"/></svg>'


def star_marks(stars: int) -> str:
    """The DX stars for an image: the game's star picture for the count once cached, otherwise five dxstar marks with the unearned ones as dim outlines.

    :param stars: How many of the five are earned.
    :type stars: int
    :rtype: str
    """
    stars = max(0, min(5, int(stars)))
    if stars and game_has(f"dxstar-{stars}"):
        return mark(f"dxstar_{stars}")
    return _STAR_ON * stars + _STAR_OFF * (5 - stars)


def dxscore_image_html(tiles: Dict[int, int], rows: Sequence[Dict[str, Any]], player_name: str,
                       avatar_b64: str, cover_html: CoverFn, average: float, date_text: str = "") -> str:
    floors = {count: threshold for threshold, count in STAR_STEPS}
    total = sum(tiles.values())
    stars = "".join(
        f'<span class="sc-rung"><span class="stars">{star_marks(s)}</span><b>{tiles.get(s, 0)}</b>'
        f'<small>{f"{floors[s] * 100:.0f}%+" if s else f"under {floors[1] * 100:.0f}%"}</small></span>'
        for s in (5, 4, 3, 2, 1, 0)
    )
    banner = (f'<div class="banner">{stats([("Charts", str(total)), ("Average", f"{average * 100:.1f}%")])}'
              f'<div class="tally sc-starcount">{stars}</div></div>')

    def ticket(number: int, r: Dict[str, Any]) -> str:
        _label, ink = tier(r["difficulty"])
        return _ticket(_stub(str(number), r, r["short"]), ink, r, cover_html,
                       f'<b>{r["dx"]:,}</b><small>of {r["max_dx"]:,}, {r["ratio"] * 100:.2f}%</small>',
                       f'<span class="sc-next"><span class="stars">{star_marks(r["stars"])}</span>'
                       f'<span class="stars">{star_marks(min(5, r["stars"] + 1))}</span></span>', shape=" sc-near")

    tickets = "".join(ticket(number, r) for number, r in enumerate(rows, 1))
    body = banner + (panel("gold run sc-day", "Closest to the next star", f'<div class="tracks" style="--across:{_ACROSS}">{tickets}</div>', "points short of the next star")
                     if rows else '<p class="sc-empty">Every chart is already five stars.</p>')
    return _image("DX score", player_name, avatar_b64, str(tiles.get(5, 0)), "five-star charts", body, date_text)
