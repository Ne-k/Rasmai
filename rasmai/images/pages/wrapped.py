from typing import Any, Dict

from rasmai.config import site_label
from rasmai.images.markup import game_css, holiday_css, render
from rasmai.images.posters import CSS, CoverFn, _avatar, _esc, rating_plate, tier, tier_label
from rasmai.storage.db import holiday_now

STYLES = {
    "climber": ("Climber", lambda d: f"{d['newBests']:,} runs beat an earlier best"),
    "collector": ("Collector", lambda d: f"{d['fullCombos'] + d['allPerfects']:,} charts with a full combo or all perfect"),
    "explorer": ("Explorer", lambda d: f"{d['firstTime']:,} charts with no earlier score"),
    "regular": ("Regular", lambda d: f"{d['plays'] / max(1, d['charts']):.1f} plays a chart, back to the same ones"),
}


def _count(number: int, one: str) -> str:
    return f"{number:,} {one}{'' if number == 1 else 's'}"


def wrapped_image_html(data: Dict[str, Any], avatar_b64: str, cover_html: CoverFn, date_text: str = "") -> str:
    """The year's share picture: a 1080×1920 portrait, the one board that floods colour (rasmai/images/DESIGN.md).

    :param data: The year as ``rasmai.engine.wrapped.wrapped`` sums it up, with ``enough`` true.
    :param avatar_b64: The player's icon.
    :param cover_html: Draws a jacket for a cover and a class.
    :param date_text: Today's date, for the foot.
    :rtype: str
    """
    def jacket(chart: Dict[str, Any], size: str) -> str:
        return f'<div class="wr-jk {size}" style="--tier:{tier(chart["difficulty"])[1]}">{cover_html(chart["cover"], "wr-art")}</div>'

    def level(chart: Dict[str, Any]) -> str:
        return f'{tier_label(chart["difficulty"])} {_esc(chart["level"])}'

    so_far = " so far" if data["soFar"] else ""
    name, line = STYLES.get(data["style"], ("", lambda d: ""))
    style = f'<div class="wr-style"><b>{name}</b><span>{_esc(line(data))}</span></div>' if name else ""
    top = data["top"]
    charts = ""
    if top:
        first = top[0]["chart"]
        charts = (f'<div class="wr-first">{jacket(first, "big")}<div class="wr-first-words"><span>Most played</span><b>{_esc(first["title"])}</b>'
                  f'<small>{level(first)}</small><strong>{top[0]["plays"]:,}<i> play{"" if top[0]["plays"] == 1 else "s"}</i></strong></div></div>')
        rest = "".join(f'<div class="wr-chart">{jacket(entry["chart"], "")}<b>{_esc(entry["chart"]["title"])}</b>'
                       f'<span>{_count(entry["plays"], "play")}</span></div>' for entry in top[1:5])
        charts += f'<div class="wr-rest">{rest}</div>' if rest else ""
    rating = data["rating"]
    if rating:
        way = "up" if rating["change"] > 0 else "down" if rating["change"] < 0 else ""
        lead = (f'<div class="wr-fig {way}"><dt>Rating{so_far}</dt><dd>{rating["change"]:+,d}</dd>'
                f'<small>{rating["from"]:,} to {rating_plate(rating["to"], small=True)}</small></div>')
    else:
        lead = (f'<div class="wr-fig"><dt>Charts played</dt><dd>{data["charts"]:,}</dd>'
                f'<small>{data["firstTime"]:,} with no earlier score</small></div>')
    lamps = data["fullCombos"] + data["allPerfects"]
    figures = (lead
               + f'<div class="wr-fig"><dt>New bests</dt><dd>{data["newBests"]:,}</dd>'
               + (f'<small>{_count(data["charts"], "chart")} played</small>' if rating else "") + "</div>"
               + f'<div class="wr-fig"><dt>Full combos</dt><dd>{lamps:,}</dd>'
               + (f'<small>{_count(data["allPerfects"], "all perfect")} among them</small>' if data["allPerfects"] else "") + "</div>")
    body = f"""
<div class="wr-disc"></div>
<div class="wr-top">
  <div class="wr-who"><div class="wr-emblem">{_avatar(avatar_b64)}</div><b class="wr-name">{_esc(data["player"])}</b><span>Rasmai Wrapped</span></div>
  <div class="wr-year">{int(data["year"])}</div>
  {style}
</div>
<div class="wr-sums">
  <div><b>{data["plays"]:,}</b><span>plays Rasmai read{so_far}</span></div>
  <div><b>{data["days"]:,}</b><span>day{"" if data["days"] == 1 else "s"} at the cabinet</span></div>
</div>
<div class="wr-list">{charts}</div>
<dl class="wr-figs">{figures}</dl>
<div class="wr-foot"><span>{_esc(site_label())}/me/wrapped</span><span>{_esc(date_text)}</span></div>"""
    holiday = holiday_now()
    return render("wrapped", css=holiday_css(holiday) + CSS + game_css(body),
                  body_class="wrapped" + (f" holiday-{holiday}" if holiday else ""), body=body)
