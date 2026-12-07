import hashlib
import json

from tools.checks import check

B = "https://maimaidx-eng.com/maimai-mobile"


def _score_row(difficulty, title, score="", dx="", kind="dx", icons=(), idx="i1", level="13+"):
    scores = (f'<div class="music_score_block w_112 t_r f_l f_12">{score}</div>\n<div class="music_score_block w_190 t_r f_l f_12">\n'
              f'<img src="{B}/img/deluxscore.png" class="v_b f_l"/>\n {dx}\n</div>' if score else "")
    marks = "".join(f'<img src="{B}/img/music_icon_{icon}.png?ver=1.50" class="h_30 f_r"/>' for icon in icons)
    return (f'<div class="w_450 m_15 p_r f_0" >\n<div class="music_{difficulty}_score_back pointer p_3">'
            f'<form action="{B}/record/musicDetail/" method="get" accept-charset="utf-8">\n'
            f'<img src="{B}/img/diff_{difficulty}.png" class="h_20 f_l"><div class="clearfix"></div>\n'
            f'<div class="music_lv_block f_r t_c f_14">{level}</div>\n<div class="music_name_block t_l f_13 break">{title}</div>\n'
            f'{scores}{marks}<div class="clearfix"></div>\n<input type="hidden" name="idx" value="{idx}" />\n</form></div>\n'
            f'<img src="{B}/img/music_{kind}.png" class="music_kind_icon "/>\n</div>\n')


def _recent_row(track, when, title, diff="master", kind="dx", idx="7,1000000001", marks=("fc_dummy", "sync_dummy")):
    return (f'<div class="p_10 t_l f_0 v_b">\n<div class="playlog_top_container p_r">\n<img src="{B}/img/diff_{diff}.png" class="playlog_diff v_b" />\n'
            f'<div class="sub_title t_c f_r f_11">\n<span class="red f_b v_b">{track}</span>　<span class="v_b">{when}</span>\n</div><div class="clearfix"></div></div>\n'
            f'<div class="playlog_{diff}_container">\n<div class="basic_block m_5 m_t_17 m_r_60 p_5 p_l_10 f_13 break">\n<div class="w_80 f_r">'
            f'<div class="music_lv_back m_3 m_b_0 f_r t_c f_14 p_a playlog_level_icon">12+</div></div>\n   {title}\n  </div>\n<div class="p_r f_0">\n'
            f'<img\n loading="lazy"\n src="{B}/img/Music/1111111111111111.png"\n class="music_img m_5 m_b_17 m_r_0 f_l"\n/>\n'
            f'<img src="{B}/img/music_{kind}.png" class="playlog_music_kind_icon" />\n<div class="playlog_result_block m_t_5 f_l">\n'
            f'<div class="playlog_achievement_txt t_r">92<span class="f_20">.9762%</span></div>\n'
            f'<div class="playlog_result_innerblock basic_block p_5 f_13">\n<div class="playlog_score_block f_0">\n<img src="{B}/img/playlog/deluxscore.png" class="w_80" />\n'
            f'<div class="white p_r_5 f_15 f_r">1,488 / 2,064</div>\n</div>\n'
            + "".join(f'<img src="{B}/img/playlog/{mark}.png?ver=1.65" class="h_35 m_5 f_l" />\n' for mark in marks)
            + f'<div class="clearfix"></div></div>\n<form action="{B}/record/playlogDetail/" method="get" class="m_t_5 t_r">\n'
            + (f'<input type="hidden" name="idx" value="{idx}" />\n' if idx else "")
            + f'<button type="submit" class="f_0"><img src="{B}/img/btn_detail.png" class="w_84" /></button></form>\n</div></div></div></div>\n')


def _area(name, distance, note, image="Map/Body/aa11.png", container="m_10 m_t_0 f_0", period=""):
    return (f'<div class="{container}">\n<div class="map_name_block t_c"><div class="map_name_block_inner f_14 break">{name}</div></div>\n'
            f'<img src="/maimai-mobile/img/{image}" class="w_180 f_l">\n<div class="w_250 f_l">\n<div class="basic_block p_5 t_r f_20">{distance}</div>\n'
            f'{note}{period}</div><div class="clearfix"></div></div>\n')


PAGE_HEAD = ('<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<title>maimai DX NET－Sample－</title>\n'
             '<script type="text/javascript">var note = "PLAY COUNT: 99999 <div class=\\"music_master_score_back\\">";</script>\n'
             '<style>.music_name_block { color: red }</style>\n</head>\n<body>\n<div class="wrapper main_wrapper t_c">\n<!-- <div class="music_master_score_back">gone</div> -->\n')
PAGE_FOOT = '\n</div>\n<script>console.log("100.0000%")</script>\n</body>\n</html>\n'

# shaped like maimai DX NET's own pages, with what trips a parser: entities, full-width and musical characters, a title that is one
# ideographic space, valueless and unquoted attributes, comments, scripts, rows missing a piece, and tags left open
PAGES = {
    "scores": PAGE_HEAD + "".join([
        _score_row("master", "ビビデバ", "100.6868%", "1,796 / 2,004", icons=("sync", "fcp", "sssp")),
        _score_row("master", "Help me, ERINNNNNN!! &amp; Rock &lt;Live&gt;", "99.5000%", "1,000 / 1,920", "standard", ("back", "app", "ss"), "i2", "12"),
        _score_row("master", "Ｌｉｎｋ♭ ♪ -Dreaming&nbsp;Voltage-", "97.0000%", "900 / 1,500", icons=("fdxp", "back", "s"), idx="i3"),
        _score_row("master", "　", "80.1234%", "500 / 900", "standard", ("fs", "ap", "a"), "i4", "9"),
        _score_row("master", "Unplayed &#9837; Song", kind="standard", idx="i5"),
        _score_row("master", "", "50.0000%", "1 / 2", idx="i6"),
        _score_row("expert", "Expert Row", "100.0000%", "1,111 / 1,200", icons=("fsp", "fc", "sss"), idx="i7", level="11"),
        _score_row("utage", "[協]Utage Row", "95.0000%", "700 / 800", icons=("back", "back", "aaa"), idx="i8", level="14?"),
        '<div class="music_remaster_score_back"><div class="music_lv_block">14</div><div class="music_name_block">No Parent Icon<br>Two Lines</div>'
        '<div class=music_score_block>100.5000%</div><div class=music_score_block>2 / 3</div><img class="h_30"><input name=idx value=i9 disabled>',
    ]) + PAGE_FOOT,
    "recent": PAGE_HEAD + "".join([
        _recent_row("TRACK 03", "2026/10/24 13:38", "蒼穹舞楽", "expert"),
        _recent_row("TRACK 02", "2026/10/24 13:35", "Rock &amp; Roll ♪&nbsp;", "remaster", "standard", "6,1000000002", ("app", "fsdplus")),
        _recent_row("TRACK 01", "2026/10/24 13:31", "[宴]Utage &lt;x&gt;", "utage", "dx", "5,1000000003", ("fcplus", "sync")),
        _recent_row("曲目 4", "2026/10/23 09:05", "Ｂａｓｉｃ", "basic", "standard", "4,1000000004", ("ap", "fsp")),
        _recent_row("TRACK 01", "not a date", "No Time"),
        _recent_row("TRACK 01", "2026/10/22 09:05", "No Idx", idx=""),
        _recent_row("TRACK 01", "2026/10/22 09:01", "   "),
    ]) + PAGE_FOOT,
    "playlog": PAGE_HEAD + (
        '<div class="p_10 t_l f_0 v_b"><div class="sub_title t_c f_r f_11"><span class="red f_b v_b">TRACK 01</span>　<span class="v_b">2026/10/24 13:38</span></div>\n'
        '<div class="playlog_achievement_txt t_r">100<span class="f_20">.5123%</span></div>\n'
        '<div class="playlog_score_block f_0"><div class="white p_r_5 f_15 f_r">1,488 / 2,064</div></div>\n'
        '<div class="playlog_score_block f_0"><img class="w_80"><div class="f_r f_14 white">567/1,000</div></div>\n'
        '<div class="playlog_score_block f_0"><div class="f_r f_14 white">―</div></div>\n'
        '<div class="playlog_rating_detail_block"><div class="p_r p_3"><div class="rating_block">15,123</div></div><span class="f_11"><img class="h_10">(+12)</span></div>\n'
        '<div class="playlog_fl_block m_b_5 f_r f_12"><div class="w_96 f_l t_r"><img class="h_10"><div class="p_t_5">31</div></div>'
        '<div class="w_96 f_l t_r"><img class="h_10"><div class="p_t_5">1,018</div></div></div>\n'
        '<table class="playlog_notes_detail t_r f_l f_11 f_b">\n<tr><th></th><td class="t_c f_0"><img src="/img/playlog/criticalperfect.png" /></td><td></td><td></td><td></td><td></td></tr>\n'
        '<tr><th class="f_0"><img src="/maimai-mobile/img/playlog/tap.png" /></th><td>301</td><td>140</td><td>7</td><td>1</td><td>2</td></tr>\n'
        '<tr><th class="f_0"><img src="/maimai-mobile/img/playlog/hold.png" /></th><td>1,030</td><td>4</td><td></td><td>&nbsp;</td><td>0</td></tr>\n'
        '<tr><th class="f_0"><img src="/maimai-mobile/img/playlog/slide.png" /></th><td>30</td><td>4</td><td>3</td><td>2</td><td>1</td></tr>\n'
        '<tr><th class="f_0"><img src="/maimai-mobile/img/playlog/touch.png" /></th><td></td><td></td><td></td><td></td><td></td></tr>\n'
        '<tr><th class="f_0"><img src="/maimai-mobile/img/playlog/BREAK.png?v=2" /></th><td>9</td><td>8</td><td>7</td><td>6</td><td>5</td></tr>\n'
        '<tr><th class="f_0"><img src="/maimai-mobile/img/playlog/other.png" /></th><td>9</td><td>8</td><td>7</td><td>6</td><td>5</td></tr>\n</table></div>'
    ) + PAGE_FOOT,
    "music detail": PAGE_HEAD + "".join(
        f'<div class="t_l f_0 p_r"><div class="music_{name}_score_back"><img src="{B}/img/diff_{name}.png" class="h_20 f_l"/>\n'
        f'<table class="f_12"><tr><td class="f_r">{label}</td></tr></table></div></div>\n'
        for name, label in (("basic", "PLAY COUNT：<span>12</span>"), ("advanced", "プレイ回数: 1,234"), ("expert", "Last played 2026"),
                            ("master", "play&nbsp;count 7"), ("remaster", "游玩次数：３"))) + PAGE_FOOT,
    "player": PAGE_HEAD + (
        '<div class="see_through_block m_15 m_t_0 m_b_15 p_10 p_r t_l f_0">\n<div class="basic_block p_10 f_0">\n'
        f'<img loading="lazy" src="{B}/img/Icon/2222222222222222.png" class="w_112 f_l"/>\n<div class="p_l_10 f_l">\n'
        '<div class="trophy_block trophy_Rainbow p_3 t_c f_0"><div class="trophy_inner_block f_13">\n<span>でびゅー &amp; ♪</span>\n</div></div>\n'
        '<div class="m_b_5"><div class="name_block f_l f_16">ＴＥＳＴ　♭</div><div class="f_r t_r f_0"><div class="p_r p_3">'
        f'<img src="{B}/img/rating_base_silver.png?ver=1.50" class="h_30 f_r"/><div class="rating_block">12345</div></div></div></div>\n'
        f'<img src="{B}/img/course/course_rank_00.png" class="h_35 f_l"/>\n<img src="/maimai-mobile/img/class/class_rank_s_10.png" class="p_l_10 h_35 f_l">\n'
        f'<div class="p_l_10 f_l f_14"><img src="{B}/img/icon_star.png" class="h_30 m_3 v_m"/>×123</div>\n</div></div>\n'
        '<div class="m_5 m_b_5 t_r f_12">play count of current version：1,111<br>maimaiDX total play count：2,222</div>\n</div>'
    ) + PAGE_FOOT,
    "collection": PAGE_HEAD + (
        f'<div class="see_through_block m_15 m_t_0 p_10 t_l f_0 p_r"><div class="f_0"><img src="{B}/img/Frame/abc.png" class="w_396 m_r_10">'
        '<img src="/maimai-mobile/img/NamePlate/9b1f0c6a2d3e4f50.png?a=1&amp;b=2" class="w_396 m_r_10"></div></div>'
        f'<div class="see_through_block m_15 p_10"><form><img src="{B}/img/NamePlate/000000000000aaaa.png" class="w_396 m_r_10"></form></div>'
    ) + PAGE_FOOT,
    "albums": PAGE_HEAD + "".join(
        f'<div class="m_10 p_5 f_0"><div class="p_r {diff} t_l"><img src="{B}/img/music_{kind}.png" class="music_kind_icon f_r">'
        f'<div class="block_info p_3 f_11 white">{when}</div><div class="black_block w_430 m_3 m_b_5 p_5 t_l f_15 break">{title}</div>'
        f'{image}{venue}</div></div>\n'
        for diff, kind, when, title, image, venue in (
            ("album_master_block", "dx", "2026/10/24 13:38", "蒼穹舞楽 &amp; ♪", f'<img src="{B}/img/photo/a.jpg" class="w_430">', '<div class="see_through_block">SEGA&nbsp;Akiba</div>'),
            ("album_utage_block", "standard", "2026/10/23 01:02", "Ｕｔａｇｅ", '<img src="/maimai-mobile/img/photo/b.jpg" class="w_430">', ""),
            ("album_remaster_block", "standard", "no date", "No Date", '<img src="/c.jpg" class="w_430">', ""),
            ("album_expert_block", "dx", "2026/10/22 01:02", "No Picture", '<img class="w_430">', ""))) + PAGE_FOOT,
    "areas": PAGE_HEAD + "".join([
        _area("スカイストリート &amp; 1", "1,234 Km", '<div class="f_11 t_r">NEXT REWARD <span class="f_14">56 Km</span></div>'),
        _area("Done Area", "999Km", '<div class="f_11">NEXT REWARD <span class="f_14">--</span></div>', "Map/Body/bb22.png"),
        _area("Gift Area", "0 Km", '<div class="f_11 f_14">Play once for a gift</div>', "https://maimaidx-eng.com/maimai-mobile/img/Map/Body/cc33.png"),
        _area("Travelling Area", "12 Km", ""),
        _area("Event ♪ Area", "40 Km", '<div class="f_11">NEXT REWARD <span class="f_14">0 Km</span></div>', "EventMap/Banner/dd44.png", "eventmap_container m_10",
              '<div class="t_r f_11 white">Event period：2026/10/01 07:00～2026/11/01 05:00</div>'),
        _area("Event No Period", "", '<div class="f_11">NEXT REWARD <span class="f_14">words only</span></div>', "EventMap/Banner/ee55.png", "eventmap_container"),
    ]) + PAGE_FOOT,
    "ended events": PAGE_HEAD + "".join(
        f'<div class="m_10 f_0">{banner}<!-- banner --> <div class="w_250 f_l"><div class="map_name_block_s"><div class="map_name_block_s_inner f_12">{name}</div></div>'
        f'<div class="f_11">{period}</div></div></div>\n'
        for banner, name, period in (
            ('<img src="/maimai-mobile/img/EventMap/Banner/ff66.png" class="w_180 f_l">', "Past &amp; Gone", "2026/08/01 07:00～2026/09/01 05:00"),
            ('<span>no banner</span>', "No Banner ♭", "2026/07/01 07:00～2026/08/01 05:00"),
            ('<img src="https://maimaidx.jp/maimai-mobile/img/EventMap/Banner/gg77.png">', "", "2026/06/01 07:00～2026/07/01 05:00"))) + PAGE_FOOT,
    "nothing": "", "error": "<html><body><div class='error'>ERROR CODE：200002</div></body></html>",
}

# digests from the last known-good run
EXPECTED = {
    "albums / albums": "8316efc269", "albums / areas": "4d1628e91a", "albums / player": "c923fa9b31", "albums / playlog": "1c3df03cae",
    "areas / areas": "5dcf209e1c", "areas / player": "59c60faa6c", "areas / playlog": "1c3df03cae", "collection / areas": "4d1628e91a",
    "collection / name plate": "7e12311e72", "collection / player": "2ffba136df", "collection / playlog": "1c3df03cae",
    "ended events / areas": "4d1628e91a", "ended events / ended events": "9e1ce2c9ec", "ended events / player": "59c60faa6c",
    "ended events / playlog": "1c3df03cae", "error / areas": "4d1628e91a", "error / player": "59c60faa6c", "error / playlog": "1c3df03cae",
    "music detail / areas": "4d1628e91a", "music detail / play counts": "1f568cadcf", "music detail / player": "59c60faa6c",
    "music detail / playlog": "1c3df03cae", "nothing / areas": "4d1628e91a", "nothing / player": "59c60faa6c", "nothing / playlog": "1c3df03cae",
    "player / areas": "4d1628e91a", "player / player": "fde67e9c10", "player / playlog": "1c3df03cae", "playlog / areas": "4d1628e91a",
    "playlog / player": "59c60faa6c", "playlog / playlog": "4c22db8fe3", "recent / areas": "4d1628e91a", "recent / player": "59c60faa6c",
    "recent / playlog": "ffeaa2cdae", "recent / recent": "08ec6556bc", "scores / areas": "4d1628e91a", "scores / listed 2": "0b23a25a55",
    "scores / listed 3": "2a40799451", "scores / listed 4": "22878015bc", "scores / player": "59c60faa6c", "scores / playlog": "1c3df03cae",
    "scores / scores 10": "d0b96c5fa3", "scores / scores 2": "601310928e", "scores / scores 3": "7d47956e23", "scores / scores 4": "304b945e0c",
}


def read_pages():
    """Every parser's reading of every page above, as plain values.

    :rtype: dict
    """
    import dataclasses
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    from rasmai.scraping.scraper.profile import parse_nameplate_url
    reader = MaimaiRatingAnalyzer()

    def plain(value):
        if dataclasses.is_dataclass(value):
            # a score's artist and cover come from the chart database on this machine and its rating from the formula, none from the page
            left_out = ("artist", "cover_url", "rating") if hasattr(value, "accuracy") else ()
            return plain({key: item for key, item in dataclasses.asdict(value).items() if key not in left_out})
        if isinstance(value, dict):
            return {str(key): plain(item) for key, item in value.items()}
        if isinstance(value, (set, frozenset)):
            return sorted(plain(item) for item in value)
        if isinstance(value, (list, tuple)):
            return [plain(item) for item in value]
        return value if value is None or isinstance(value, (str, int, float, bool)) else str(value)

    parsers = {
        **{f"scores {number}": (lambda page, number=number: reader._parse_official_score_page(page, number)) for number in (2, 3, 4, 10)},
        **{f"listed {number}": (lambda page, number=number: reader._listed_official_charts(page, number)) for number in (2, 3, 4, 10)},
        "rating targets": lambda page: reader._parse_hidden_official_songs(page, {}),
        "recent": lambda page: reader._parse_official_recent_songs(page, "intl"),
        "albums": lambda page: reader._parse_official_albums(page, "intl"),
        "playlog": reader._parse_playlog_detail,
        "play counts": reader._parse_official_music_detail,
        "player": lambda page: reader._parse_official_player_info(page, "intl")[0],
        "name plate": lambda page: parse_nameplate_url(page, "https://maimaidx-eng.com"),
        "areas": lambda page: reader._parse_official_event_data(page, "intl"),
        "ended events": lambda page: reader._parse_official_ended_events(page, "intl"),
    }
    read = {}
    for page_name, page in PAGES.items():
        for parser_name, parse in parsers.items():
            try:
                value = plain(parse(page))
            except ValueError as error:
                value = f"ValueError: {error}"
            if value not in ([], {}, "", [[], 0]):
                read[f"{page_name} / {parser_name}"] = value
    return read


def _digest(value) -> str:
    return hashlib.sha1(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:10]


@check("every maimai DX NET page parser still reads the pinned pages as it did")
def _parsers_read_the_same():
    read = read_pages()
    assert len(EXPECTED) > 40, "the expected readings are missing"
    return [f"{name} no longer reads as it did: {json.dumps(read.get(name), ensure_ascii=False)[:300]}"
            for name in sorted(set(read) | set(EXPECTED)) if _digest(read.get(name)) != EXPECTED.get(name)]


@check("the song search remembers its answers for one song table and answers from the new table once it is replaced")
def _search_memo():
    from types import SimpleNamespace
    from rasmai.scraping.otoge.search import search_song

    def table(title):
        return SimpleNamespace(songs_data={"k": {"title": title, "artist": "A", "cover": "c.png"}})

    problems = []
    old = table("Memo Test Song")
    first = search_song(old, "Memo Test Song")
    if not first or search_song(old, "Memo Test Song") is not first:
        problems.append("a second call on the same table did not return the same answer")
    new = table("Another Song")
    if search_song(new, "Memo Test Song") is first or search_song(new, "Another Song").get("title") != "Another Song":
        problems.append("after the table was replaced the answer still came from the old one")
    return problems


@check("a player icon is cached only when the site answers 200 with an image, and the cache stays bounded")
def _picture_cache():
    import requests
    from types import SimpleNamespace
    from rasmai.scraping.scraper import session

    calls = []
    answers = {}

    def fake_get(url, *args, **kwargs):
        calls.append(url)
        answer = answers[url]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def reply(status, kind):
        return SimpleNamespace(status_code=status, headers={"Content-Type": kind}, content=b"png")

    problems = []
    kept = requests.get, dict(session._PICTURES)
    requests.get = fake_get
    session._PICTURES.clear()
    try:
        answers.update({"https://x.test/ok": reply(200, "image/png"), "https://x.test/404": reply(404, "image/png"),
                        "https://x.test/html": reply(200, "text/html"), "https://x.test/boom": OSError("down")})
        for name, cached in (("ok", True), ("404", False), ("html", False), ("boom", False)):
            url = f"https://x.test/{name}"
            session.download_image_base64(url)
            session.download_image_base64(url)
            if calls.count(url) != (1 if cached else 2):
                problems.append(f"{name}: asked {calls.count(url)} times, cached should be {cached}")
        for number in range(600):
            answers[f"https://x.test/{number}"] = reply(200, "image/png")
            session.download_image_base64(f"https://x.test/{number}")
        if len(session._PICTURES) > 512:
            problems.append(f"the cache grew to {len(session._PICTURES)}")
    finally:
        requests.get = kept[0]
        session._PICTURES.clear()
        session._PICTURES.update(kept[1])
    return problems
