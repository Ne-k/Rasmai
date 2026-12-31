from pathlib import Path
import json
import re

from tools.checks import ROOT, check
from tools.checks.stubs import card_controls, card_text, stub_get


@check("Mythos is linked with its access code in Discord alone: the browser extension and the login links know nothing of it, and the card and the "
       "box both say which code to type")
def _own_sign_in():
    from rasmai.bot.ui.private import WHICH_CODE, SignIn, ServerCard
    problems = []
    sources = [*(Path(ROOT) / "extension").glob("*.*"), Path(ROOT) / "web" / "app" / "connect" / "page.tsx",
               Path(ROOT) / "rasmai" / "web" / "links.py", Path(ROOT) / "rasmai" / "web" / "web_server.py"]
    named = [path.name for path in sources if path.suffix != ".png" and re.search("mythos|solips", path.read_text(encoding="utf-8"), re.I)]
    if named or len(sources) < 7:
        problems.append(f"the extension or the login links still know Mythos: {named} of {len(sources)}")
    buttons = [item.label for item in card_controls(ServerCard(1, "Mythos"))]
    if buttons != ["Your card", "Enter access code"]:
        problems.append(f"the Mythos card offers {buttons}")
    # an expired sign-in keeps its scores, so the way to remove them has to stay
    expired = [item.label for item in card_controls(ServerCard(1, "Mythos", {"linked": False, "player": "x"}))]
    if expired != ["Your card", "Enter access code", "Remove from Rasmai"]:
        problems.append(f"with the sign-in expired the Mythos card offers {expired}")
    box = SignIn(ServerCard(1, "Mythos")).to_dict()["components"][0]
    if WHICH_CODE not in card_text(ServerCard(1, "Mythos")) or box.get("description") != WHICH_CODE or len(WHICH_CODE) > 100:
        problems.append("the card or the box does not say which access code to type")
    return problems


@check("the access code typed into the box reaches Mythos as its digits alone, a name from Mythos or Kamaitachi cannot carry a masked link, and what "
       "solips says in an error is not shown")
def _outside_words():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import patch

    from rasmai.bot.ui.private import SignIn
    from rasmai.scraping import mythos as client, private
    from rasmai.storage.db.servers import server_name

    problems, typed = [], []
    refused = SimpleNamespace(status_code=404, cookies=[], close=lambda: None, iter_content=lambda size: [b"[]"])

    async def link(_interaction, code):
        with patch.object(client.requests, "post", lambda _url, data, **_kwargs: typed.append(json.loads(data)["0"]["json"]) or refused):
            try:
                client.link(code)
            except private.ServerError:
                pass

    async def submit():
        box = SignIn(SimpleNamespace(link=link, server="Mythos"))
        box.typed.component._value = "0000-0000 0000 0000-0000"
        await box.on_submit(None)
    asyncio.run(submit())
    if typed != ["0" * 20]:
        problems.append("the typed code did not reach Mythos as its digits")
    trick = "[a](b)[Nitro](https://x.test)"
    if any(mark in client._player({"userName": trick}) + server_name(trick) for mark in "[]"):
        problems.append("a name from outside kept the brackets of a masked link")
    kept = client.requests.get
    client.requests.get = lambda *args, **kwargs: SimpleNamespace(
        status_code=500, close=lambda: None, iter_content=lambda size: [json.dumps([{"error": {"json": {"message": trick}}}]).encode()])
    try:
        client._call("maimai.profile", cookie="sid=opaque")
        problems.append("an error from Mythos was taken as an answer")
    except private.ServerError as error:
        if "Nitro" in str(error):
            problems.append("what solips said in an error was shown to the player")
    finally:
        client.requests.get = kept
    return problems


@check("Mythos plays are stored under the names maimai DX NET gives, a reply about them stays about them when its buttons are pressed, never asks "
       "maimai DX NET, says where its scores are from, and removing Mythos takes every one of them")
def _view():
    import asyncio
    from types import SimpleNamespace

    from rasmai.bot.builders.charts.scores import build_b50
    from rasmai.bot.builders.results import loading, view as results
    from rasmai.bot.builders.results.stored import note_read_age
    from rasmai.bot.commands import dev
    from rasmai.bot.commands.account import delete_account
    from rasmai.bot.state.cache import VIEWING, cache_get, forget_analysis
    from rasmai.bot.ui.accounts import AccountsCard, accounts_held
    from rasmai.bot.ui.views import DeleteAccountView, OwnerOnlyLayout
    from rasmai.scraping import dxdata, private
    from rasmai.storage.db import best_recorded_scores, home_view, link_server, load_play_history, server_bests, third_party_servers
    from rasmai.web.dashboard import imports
    from tools.checks.kamaitachi import USER, _sample, _scratch

    problems = []
    play = lambda music, tier, score, when, combo=1, sync=1: {"info": {"musicId": music, "difficulty": tier, "score": score, "dxScore": 250, "comboStatus": combo,
                                                               "syncStatus": sync, "userPlayDate": when}}
    # numbered as solips.app's own page reads them: 4 is Master, and a combo or sync of 1 is none
    plays = [play(11001, 4, 1005000, "2026-12-23T03:16:48.000Z"), play(11001, 4, 990000, "2026-12-23T03:14:00.000Z", 4),
             play(11002, 3, 970000, "2026-12-22T03:14:00.000Z", 2, 5), play(99999, 4, 990000, "2026-12-22T03:10:00.000Z"),
             play(11001, 4, 9990000, "2026-12-22T03:14:00.000Z"), {"info": None}, {"info": {"musicId": 11001}}]
    kept = dxdata.cached, loading._fresh_analysis, dev.turned_away, private.refresh, results.send_login_card
    dxdata.cached = lambda: {"music": {"11001": "oshamascramble!|dx", "11002": "bringiton|dx"}}
    reads, said = [], []

    async def fresh(*_args):
        reads.append("maimai")

    async def welcome(*_args):
        return False

    async def login_card(*_args, **_kwargs):
        reads.append("login")
    loading._fresh_analysis, dev.turned_away, results.send_login_card = fresh, welcome, login_card
    private.refresh = lambda user_id, server: reads.append("mythos")

    class Press:
        def __init__(self):
            self.user, self.message, self.command = SimpleNamespace(id=int(USER), name="x"), None, None
            self.response = SimpleNamespace(is_done=lambda: True, type=None)
            self.followup = SimpleNamespace(send=self._say)

        async def _say(self, *args, **kwargs):
            said.append((args, kwargs))

        async def edit_original_response(self, **kwargs):
            said.append(kwargs.get("view"))
    try:
        with _scratch() as store, _sample():
            forget_analysis(USER)
            if home_view(USER) is not None:
                problems.append("somebody with nothing linked was shown scores instead of the login card")
            link_server(USER, "Mythos", "NEK", "sid=opaque")
            counted, again = private.store_plays(USER, "Mythos", plays, "sid=opaque"), private.store_plays(USER, "Mythos", plays, "sid=opaque")
            if {**counted, "waiting": None} != {"seen": 4, "bests": 2, "unmatched": 1, "waiting": None} or again["bests"]:
                problems.append(f"the playlog was counted as {counted}, then {again}")
            bests = server_bests(USER, "Mythos")
            if bests.get("oshamascramble!|dx|master") != {"achievement": 100.5, "dx_score": 250, "fc": "AP", "fs": ""} or len(bests) != 2 or best_recorded_scores(USER):
                problems.append(f"the Mythos bests are wrong, or passed for official: {bests}")
            if [(bests.get("bringiton|dx|expert") or {}).get(mark) for mark in ("fc", "fs")] != ["FC", "FDX+"]:
                problems.append(f"a full combo in sync on Mythos lost its marks: {bests}")
            if (list(dxdata.DIFFICULTIES.items()), private.COMBO, private.SYNC) != (
                    [(1, "basic"), (2, "advanced"), (3, "expert"), (4, "master"), (5, "remaster")],
                    {2: "FC", 3: "FC+", 4: "AP", 5: "AP+"}, {2: "FS", 3: "FS+", 4: "FDX", 5: "FDX+"}):
                problems.append("a difficulty, combo or sync is not numbered as Mythos numbers it")
            if [dxdata.chart_by_music_id(11001, tier) for tier in (0, 6, -1, None)] != [None] * 4:
                problems.append("a Utage or a difficulty Mythos never sends was taken for a chart")
            if len(load_play_history(USER, server="Mythos")) != 3 or home_view(USER) != "Mythos" or third_party_servers(USER) != ["Mythos"]:
                problems.append("the plays were not kept, or a Mythos-only player is not shown Mythos")

            async def command(server):
                VIEWING.set(server)
                if not await results.ensure_linked(Press()):
                    return None
                cached = await loading.load_analysis(Press())
                return cached, OwnerOnlyLayout(int(USER), timeout=1), (await build_b50(cached, int(USER)))[2] if cached else None

            async def pressed(layout):
                await layout.interaction_check(Press())
                return VIEWING.get(), cache_get(USER)
            for asked in ("mythos", ""):        # by name, in any case, and as the home of somebody with nothing else
                cached, layout, card = asyncio.run(command(asked))
                note_read_age(card, cached)
                if cached.analyzer.server != "Mythos" or cached.analyzer.player.rating != cached.analyzer.best50.total or len(cached.analyzer.recent_songs) != 3:
                    problems.append(f"the Mythos view asked for as {asked!r} is not made of its own scores")
                if card_text(card).count("Mythos") < 2:
                    problems.append(f"the card does not say its scores are from Mythos: {card_text(card)}")
                if asyncio.run(pressed(layout)) != ("Mythos", cached):
                    problems.append("a button on a Mythos card did not stay on Mythos")
            if reads or cache_get(USER) is not None:
                problems.append(f"a Mythos view read something it should not have, or was filed as the player's own: {reads}")
            if asyncio.run(command("Nowhere *x*[y](z)")) is not None or "Nowhere \\*x\\*y(z)" not in card_text(said[-1]) or "Mythos" not in card_text(said[-1]):
                problems.append("a server the player has no scores on was not refused by name, with the ones they have")

            card = AccountsCard(int(USER), accounts_held(USER))
            if "Linked as NEK" not in card_text(card) or "2 charts" not in card_text(card) or f"{cached.analyzer.best50.total}" not in card_text(card):
                problems.append(f"/accounts does not show the linked Mythos profile with its best 50: {card_text(card)}")

            imports.remove_server(USER, "Mythos")
            asyncio.run(delete_account.callback(SimpleNamespace(user=SimpleNamespace(id=int(USER)), response=SimpleNamespace(defer=Press()._say), followup=SimpleNamespace(send=Press()._say))))
            if not isinstance(said[-1][1].get("view"), DeleteAccountView):
                problems.append("with Mythos removed, /delete-account would not delete the settings still stored")
            if server_bests(USER, "Mythos") or load_play_history(USER, server="Mythos") or home_view(USER) is not None:
                problems.append("removing Mythos left scores behind")
            log = Path(f"{store.DATABASE_PATH}-wal")
            if log.exists() and log.stat().st_size:
                problems.append("removing Mythos left the sealed sign-in in the database's log")
    finally:
        dxdata.cached, loading._fresh_analysis, dev.turned_away, private.refresh, results.send_login_card = kept
        forget_analysis(USER)
    return problems


@check("a Mythos analysis in memory is answered without a wait, except to a player whose own scores maimai DX NET would have to give, and while Mythos is "
       "down it is asked once a minute with the stored scores shown")
def _kept_ready():
    import asyncio
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    from unittest.mock import patch

    from rasmai.bot.builders.results import servers
    from rasmai.bot.core import _heavy_bucket
    from rasmai.bot.state.cache import VIEWING, cache_get, forget_analysis
    from rasmai.bot.state.forget import forget_user
    from rasmai.scraping import private
    from rasmai.storage.db import get_database_connection, link_server, record_chart_scores, upsert_connected_account
    from tools.checks.kamaitachi import TIME, USER, _sample, _scratch

    problems, reads, said = [], [], []
    kept = private.refresh

    def down(user_id, server):
        reads.append(user_id)
        raise private.ServerError("unread", "Mythos is not answering.")

    async def say(*args, **_kwargs):
        said.append(args)
    press = SimpleNamespace(followup=SimpleNamespace(send=say))

    def waits(server=None):
        return _heavy_bucket(SimpleNamespace(user=SimpleNamespace(id=int(USER)), namespace=SimpleNamespace(server=server))) is not None

    async def ask(times, force=False):
        VIEWING.set("Mythos")
        for _ in range(times):
            shown = await servers.server_analysis(press, USER, "Mythos", force)
            if [song.accuracy for song in shown.analyzer.songs] != [100.5]:
                problems.append("the stored Mythos scores were not shown while Mythos was down")
        return cache_get(USER)
    private.refresh = down
    try:
        with _scratch(), _sample():
            forget_analysis(USER)
            link_server(USER, "Mythos", "NEK", "sid=opaque")
            record_chart_scores(USER, [("oshamascramble!|dx|master", TIME, 100.5, 1, "", "", "play")], imported=True, server="Mythos", third_party=True)
            connection = get_database_connection()
            with connection:
                connection.execute("UPDATE mythos_accounts SET updated_at = ?", ((datetime.now() - timedelta(hours=1)).isoformat(),))
            connection.close()
            if not waits() or not waits("Mythos"):
                problems.append("a command with nothing in memory has no wait")
            asyncio.run(ask(3))
            if len(reads) != 1 or len(said) != 1:
                problems.append(f"with Mythos down, three commands asked it {len(reads)} times and said so {len(said)} times")
            alone = waits(), waits("Mythos")
            upsert_connected_account(USER, "intl", "cookie://" + "a" * 64, {"name": "Real", "rating": 12000})
            signed_in = waits(), waits("Mythos")
            if not waits("  "):
                problems.append("a blank server skipped the wait for the player's own scores")
            if alone != (False, False) or signed_in != (True, False):
                problems.append(f"with a Mythos analysis in memory the waits are {alone} without a maimai sign-in and {signed_in} with one")
            servers._failed[USER, "Mythos"] -= servers.RETRY
            asyncio.run(ask(2))
            if len(reads) != 2:
                problems.append(f"Mythos was not asked again a minute later: {len(reads)}")
            asyncio.run(ask(1, force=True))
            if len(reads) != 3:
                problems.append("/refresh did not ask Mythos because of an earlier failure")

            # and somebody with nothing stored yet, so nothing in memory either, is not a way round the pause
            fresh, told = "100000000000000002", []
            link_server(fresh, "Mythos", "NEW", "sid=new")
            connection = get_database_connection()
            with connection:
                connection.execute("UPDATE mythos_accounts SET updated_at = ?", ((datetime.now() - timedelta(hours=1)).isoformat(),))
            connection.close()

            async def edit(_interaction, _files, card):
                told.append(card_text(card))

            async def nothing_stored():
                VIEWING.set("Mythos")
                forget_analysis(fresh)
                for _ in range(3):
                    await servers.server_analysis(press, fresh, "Mythos")
            with patch.object(servers.cards, "edit", edit):
                asyncio.run(nothing_stored())
            if len(reads) != 4 or len(told) != 3 or "not answering" not in told[0] or "in a minute" not in told[2]:
                problems.append(f"with Mythos down and no scores stored, it was asked {len(reads) - 3} times, and the player told {told}")
            forget_user(fresh)
            if (fresh, "Mythos") in servers._failed:
                problems.append("a deleted account is still remembered as one Mythos failed")
    finally:
        private.refresh = kept
        servers._failed.clear()
        forget_analysis(USER)
    return problems


@check("a song the official game dropped keeps its Mythos scores and its place in the Mythos best 50, after the chart database is fetched again too, "
       "and reaches neither the official charts nor anything suggested")
def _removed_songs():
    import contextlib
    import pathlib
    import tempfile
    from types import SimpleNamespace
    from unittest.mock import patch

    from rasmai.bot.builders import charts as charts_package
    from rasmai.bot.builders.charts import index as charts_index, resolve_title
    from rasmai.bot.state.snapshots import analyzer_from_server, rate_from_best50
    from rasmai.bot.tasks import chart_db
    from rasmai.scraping import dxdata, private
    from rasmai.scraping.otoge.db import CachedOtogeDB
    from rasmai.engine.analysis import chart_index_for
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    from rasmai.storage.db import best_recorded_scores, link_server, server_bests
    from rasmai.web.dashboard import imports
    from rasmai.web.dashboard.lookup import chart_payload
    from rasmai.web.dashboard.scores import recent_payload, source_payload
    from tools.checks.kamaitachi import SONGS, USER, _Answer, _connect, _network, _scratch, _tachi

    problems = []
    nowhere = {"jp": False, "intl": False, "cn": False}
    sheet = lambda number, tier, constant, regions: {"type": "dx", "difficulty": tier, "level": "12+", "internalLevelValue": constant, "internalId": number,
                                                     "version": "Splash", "regions": regions, "noteCounts": {"total": 400}}
    table = dxdata.distil({"songs": [
        {"title": "Inferno", "artist": "Apple", "category": "POPS", "bpm": 150, "imageName": "a" * 64, "sheets": [sheet(1, "master", 12.6, nowhere), sheet(1, "expert", 10.0, nowhere)]},
        {"title": "[協]Together!", "artist": "x", "sheets": [{"type": "utage", "difficulty": "【協】", "level": "13+?", "internalId": 100018, "regions": {}}]},
        {"title": "∀", "artist": "x", "sheets": [sheet(4, "master", 13.0, {})]},
        {"title": "Japan Only", "artist": "x", "sheets": [sheet(2, "master", 12.6, {**nowhere, "jp": True})]},
        {"title": "Oshama Scramble!", "artist": "Wanko", "imageName": "../../x", "sheets": [sheet(3, "master", 13.0, nowhere)]}]})
    if [row["title"] for row in table["removed"]] != ["Inferno", "Inferno", "Oshama Scramble!"]:
        problems.append(f"the charts taken as removed are {table['removed']}")
    if table["music"].get("4") != "∀|dx":
        problems.append("a song whose title is all symbols has no music id")
    if {row["cover"] for row in table["removed"]} != {"a" * 64 + ".jpg", ""}:
        problems.append(f"a jacket name that is no hash was kept: {table['removed']}")
    play = lambda number, score, minute: {"info": {"musicId": number, "difficulty": 4, "score": score, "dxScore": 900, "comboStatus": 1, "syncStatus": 1,
                                                   "userPlayDate": f"2026-12-23T03:{minute}:00.000Z"}}
    with _scratch(), patch.object(dxdata, "cached", lambda: table), patch.object(CachedOtogeDB, "songs_for", lambda *_: SONGS), \
            patch.object(CachedOtogeDB, "refresh_now", lambda *_: True), patch.object(chart_db, "refresh_shared_index", lambda: None):
        link_server(USER, "Mythos", "NEK", "sid=opaque")
        counted = private.store_plays(USER, "Mythos", [play(1, 990000, 16), play(3, 1000000, 14), play(100018, 1000000, 12)], "sid=opaque")
        analyzer = analyzer_from_server(USER, "Mythos")
        rate_from_best50(analyzer)
        held = {(song.name, song.difficulty, bool(song.rating)) for song in analyzer.songs}
        if counted["unmatched"] or held != {("Inferno", 12.6, True), ("OshamaScramble!", 13.0, True)} or analyzer.best50.total != sum(s.rating for s in analyzer.songs):
            problems.append(f"a removed song did not count on Mythos: {counted} {held} {analyzer.best50.total}")
        if [(p["songName"], p["difficulty"], p["level"]) for p in analyzer.recent_songs][2:] != [("[協]Together!", "utage", "13+?")]:
            problems.append(f"a Utage play is not in the recent plays: {analyzer.recent_songs}")
        listed = [(p["title"], p["level"]) for p in recent_payload(USER, SimpleNamespace(analyzer=analyzer)) if p["difficulty"] == "utage"]
        if listed != [("[協]Together!", "13+?")]:
            problems.append(f"the site lists a Utage play as {listed}")
        source = [(row["title"], row["level"]) for row in source_payload(USER, "Mythos")["charts"] if row["title"].casefold() == "inferno"]
        if source != [("Inferno", "12+")]:
            problems.append(f"the charts of a source name a removed song as {source}")
        lost = ("inferno", "dx", "master")
        chart = analyzer.chart_index.get(lost)
        if MaimaiRatingAnalyzer().chart_index.get(lost) is not None or chart is None or not chart.deleted or analyzer.chart_index.playable(chart):
            problems.append("a removed song is in the official charts, or may be suggested on Mythos")
        if analyzer.chart_index.get(("oshama scramble!", "dx", "master")).notes != 100:
            problems.append("a removed chart took the place of one the chart database has")
        chart_db._tried.clear()
        analyzer.songs.append(SimpleNamespace(name="Brand New", chart_type="dx", difficulty_type="master", level="13", constant_estimated=True))
        chart_db.resolve_unknown(analyzer)
        if analyzer._chart_index._exact is chart_index_for(SONGS, "intl", removed=True)._exact or analyzer.chart_index.get(lost) is None:
            problems.append("fetching the chart database again lost the removed songs")

        # through Kamaitachi, for a private server only; the official game cannot have a score on one
        other = "100000000000000002"
        body = _tachi([("Inferno", [], "DX Master", "12+", 99.0, "CLEAR", 1790458048000, "MYT"),
                       ("Inferno", [], "DX Expert", "12+", 98.0, "CLEAR", 1790458148000),
                       ("Oshama Scramble!", [], "DX Master", "13", 97.0, "CLEAR", 1790458248000)])
        with patch.object(charts_package, "shared_index", lambda: chart_index_for(SONGS, "intl")), _network(_Answer(body=body)):
            _connect(other)
            counts = imports.kamaitachi_account(other)[1]
        if set(server_bests(other, "Mythos")) != {"inferno|dx|master"} or set(best_recorded_scores(other)) != {"oshamascramble!|dx|master"} or counts["unmatched"] != 1:
            problems.append(f"Kamaitachi's scores on a removed song went to {server_bests(other, 'Mythos')} and {best_recorded_scores(other)}: {counts}")

        with patch.object(charts_index, "_shared_index", chart_index_for(SONGS, "intl")):
            pages = [chart_payload(None, "", "dx", "master", cover="a" * 64), chart_payload(None, "Inferno", "dx", "master")]
            with patch.object(charts_index, "search_titles", lambda *_args, **_kwargs: ["Bring it on"]):       # the nearest official title
                pages.append(chart_payload(None, "Inferno", "dx", "master"))
                typed = [resolve_title(text, index) for index in (analyzer.chart_index, chart_index_for(SONGS, "intl")) for text in ("Inferno", "inferno!")]
        if [(p or {}).get("title") for p in pages] != ["Inferno"] * 3 or not (pages[0]["bpm"] == "150" and pages[0]["version"]):
            problems.append(f"the pages of a removed song, by its jacket and by its title, are {pages}")
        if typed != ["Inferno", "Inferno", "Bring it on", "Bring it on"]:
            problems.append(f"a removed song's title typed on Mythos, then on the official game, opens {typed}")

    # a copy read again unchanged is the same one, or every chart index is built again for it
    with _scratch():
        dxdata.source_state_set(dxdata.SOURCE, payload=json.dumps(table))
        dxdata._forget()
        first = dxdata.cached()
        dxdata._memo = (float("-inf"), first)
        if dxdata.cached() is not first or not first.get("removed"):
            problems.append("an unchanged song table was swapped for a new copy of itself")
        dxdata._forget()

    # its jacket comes from dxrating once, and nothing but a picture is kept
    with tempfile.TemporaryDirectory() as folder, patch.object(dxdata, "JACKETS", pathlib.Path(folder)), patch.object(dxdata, "cached", lambda: table):
        asked = []
        for raw, status, want in ((b"<html>", 200, 0), (b"\xff\xd8" + b"x" * dxdata.MAX_COVER, 200, 0), (b"\xff\xd8ok", 404, 0), (b"\xff\xd8ok", 200, 1), (b"\xff\xd8ok", 200, 0)):
            answer = _Answer(status=status, raw=raw)
            with stub_get(dxdata, lambda url, **kwargs: asked.append((url, kwargs["allow_redirects"])) or contextlib.closing(answer)):
                came = dxdata.fetch_jackets()
            if came != want or sorted(p.name for p in pathlib.Path(folder).iterdir()) != ["a" * 64 + ".jpg"] * (len(asked) == 4):
                problems.append(f"a jacket answered {status} {raw[:8]} counted as {came}")
        if asked != [(dxdata.COVER_URL + "a" * 64 + ".jpg", False)] * 4:
            problems.append(f"the jackets were asked for as {asked}")
    return problems


class _Press:
    """Enough of an interaction for a card's own buttons to run against."""

    def __init__(self, user_id="100000000000000009"):
        import types
        self.user = types.SimpleNamespace(id=int(user_id), name="someone")
        self.drawn, self.modals = [], []
        outer = self

        class _Response:
            def is_done(self):
                return False

            async def edit_message(self, view=None):
                outer.drawn.append(view)

            async def defer(self):
                pass

            async def send_modal(self, modal):
                outer.modals.append(modal)

        self.response = _Response()

    async def edit_original_response(self, view=None):
        self.drawn.append(view)


@check("the Mythos card trades an access code for a session, stores neither the code nor shows it back, and unlinks only on a second press")
def _card():
    import asyncio
    import threading

    from rasmai.bot.ui import private as card_module
    from rasmai.scraping import mythos as client, private
    from rasmai.web.dashboard import imports

    problems = []
    CODE = "0" * 20
    SESSION = "sid=opaque"
    seen = {"linked": None, "unlinked": 0, "refreshed": 0}
    kept = (client.link, client.verify, private.refresh, card_module.link_server, imports.remove_server)
    client.link = lambda code: SESSION if code == CODE else (_ for _ in ()).throw(private.ServerError("no_such_player", "Mythos has no card with that access code."))
    client.verify = lambda cookie: "Ｎｅｋ"
    private.refresh = lambda user_id, server: seen.__setitem__("refreshed", seen["refreshed"] + threading.current_thread().name.startswith("Mythos")) or {"seen": 3, "bests": 2, "unmatched": 0}
    card_module.link_server = lambda user_id, server, player, session: seen.__setitem__("linked", (user_id, player, session))
    imports.remove_server = lambda user_id, server: seen.__setitem__("unlinked", seen["unlinked"] + 1)
    try:
        # a code Mythos does not know says so and links nothing
        view = card_module.ServerCard(100000000000000009, "Mythos")
        press = _Press()
        asyncio.run(view.link(press, "9" * 20))
        if seen["linked"] is not None:
            problems.append("a refused access code still linked an account")
        if "no card" not in card_text(view):
            problems.append("a refused access code did not say why")

        view = card_module.ServerCard(100000000000000009, "Mythos")
        press = _Press()
        asyncio.run(view.link(press, CODE))
        said = card_text(view)
        if seen["linked"] is None or seen["linked"][2] != SESSION:
            problems.append("a good access code did not store the session it bought")
        if seen["linked"] and CODE in repr(seen["linked"]):
            problems.append("the access code itself was stored")
        if CODE in said:
            problems.append("the card showed the access code back")
        if "Ｎｅｋ" not in said or seen["refreshed"] != 1:
            problems.append("linking did not name the player or did not read their scores, on the threads Mythos reads keep to")

        # removing asks once, then does it
        labels = lambda: [getattr(item, "label", "") for item in card_controls(view)]
        remove = next(item for item in card_controls(view) if getattr(item, "label", "") == "Remove from Rasmai")
        asyncio.run(remove.callback(_Press()))
        if seen["unlinked"]:
            problems.append("one press on Remove was enough to unlink")
        if "Remove for good?" not in labels():
            problems.append("the first press on Remove did not ask")
        again = next(item for item in card_controls(view) if getattr(item, "label", "") == "Remove for good?")
        asyncio.run(again.callback(_Press()))
        if seen["unlinked"] != 1:
            problems.append("the second press on Remove did not unlink")
        if "Enter access code" not in labels():
            problems.append("the card did not go back to offering a link after removing")
    finally:
        client.link, client.verify, private.refresh, card_module.link_server, imports.remove_server = kept
    return problems


@check("a Mythos session that will not open is dropped rather than left reading as linked, and one account is read once at a time")
def _refresh_guard():
    import threading
    import time

    from rasmai.scraping import mythos as client, private
    from rasmai.storage import db

    problems = []
    USER = "100000000000000011"
    state = {"session": "", "dropped": 0, "reads": 0, "at_once": 0}
    kept = (db.linked_session, db.drop_session, db.get_linked, db.save_linked, client.fetch_linked)
    running = threading.Semaphore(0)

    def read(cookie, until=""):
        state["reads"] += 1
        state["at_once"] += 1
        running.release()
        time.sleep(0.3)
        state["at_once"] -= 1
        return {"player": "P", "newest": "", "plays": []}

    db.linked_session = lambda user_id, server: state["session"]
    db.drop_session = lambda user_id, server, session: state.__setitem__("dropped", state["dropped"] + 1)
    db.get_linked = lambda user_id, server: {"profile": {}}
    db.save_linked = lambda user_id, server, profile, session: None
    client.fetch_linked = read
    try:
        # a row whose session cannot be opened, as after a key change: dropped, so the account stops reading as linked
        private.refresh(USER, "Mythos")
        if state["dropped"] != 1 or state["reads"]:
            problems.append("a session that would not open was not dropped, or Mythos was read with nothing")

        # two reads of one account at once: the second is turned away rather than walking the same playlog again
        state["session"] = "sid=opaque"
        first = threading.Thread(target=private.refresh, args=(USER, "Mythos"))
        first.start()
        running.acquire(timeout=5)              # the first read is inside fetch_linked by now
        private.refresh(USER, "Mythos")
        first.join(timeout=10)
        if state["reads"] != 1:
            problems.append(f"one account was read {state['reads']} times at once")
        if state["dropped"] != 1:
            problems.append("a live session was dropped")

        # and the account is readable again once the first read is done
        private.refresh(USER, "Mythos")
        if state["reads"] != 2:
            problems.append("the account stayed locked after its read finished")
    finally:
        db.linked_session, db.drop_session, db.get_linked, db.save_linked, client.fetch_linked = kept
    return problems


@check("no Mythos play is skipped for good: a read cut short, one that could not be stored and one of songs not known yet are all read again, "
       "and a read that outlives its link writes nothing")
def _nothing_skipped():
    from datetime import datetime, timedelta, timezone

    from rasmai.scraping import dxdata, mythos as client, private
    from rasmai.storage import db
    from tools.checks.kamaitachi import USER, _sample, _scratch

    problems = []
    now = datetime.now(timezone.utc)
    stamp = lambda n: (now - timedelta(hours=n)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    log = [{"info": {"musicId": 1, "difficulty": 4, "score": 1000000 - n * 1000, "dxScore": 1, "userPlayDate": stamp(n)}} for n in range(60)]
    kept = client._call, client.READ_DEADLINE, dxdata.chart_by_music_id, dxdata.cached, db.record_chart_scores
    asked, during = [], []

    def call(name, given=None, cookie=""):
        if name == "maimai.playlog":
            asked.append(given["page"])
            while during:
                during.pop()()
            return {"items": log[(given["page"] - 1) * 20:given["page"] * 20], "totalPages": 3}
        return {"userName": "NEK"} if name == "maimai.profile" else []
    known = lambda music, tier: ("oshamascramble!", "dx", "master")

    def stored():
        return len(db.load_play_history(USER, server="Mythos"))
    client._call, dxdata.cached = call, lambda: {"music": {"1": "x"}}
    try:
        def unknown_ids():
            dxdata.chart_by_music_id, dxdata.cached = lambda music, tier: None, lambda: {}

        def one_new_song():
            dxdata.chart_by_music_id = lambda music, tier: None

        def cut_short():
            during.append(lambda: setattr(client, "READ_DEADLINE", -1))         # once the first page is in

        def locked():
            def fail(*_args, **_kwargs):
                raise RuntimeError("database is locked")
            db.record_chart_scores = fail
        for name, spoil in (("no ids are held", unknown_ids), ("a song is new", one_new_song), ("the deadline passed", cut_short), ("the store failed", locked)):
            with _scratch(), _sample():
                db.link_server(USER, "Mythos", "NEK", "sid=a")
                dxdata.chart_by_music_id = known
                spoil()
                try:
                    private.refresh(USER, "Mythos")
                except RuntimeError:
                    pass
                client.READ_DEADLINE, dxdata.chart_by_music_id, dxdata.cached, db.record_chart_scores = kept[1], known, lambda: {"music": {"1": "x"}}, kept[4]
                private.refresh(USER, "Mythos")
                if stored() != 60:
                    problems.append(f"after a read where {name}, only {stored()} of 60 plays were ever stored")
                asked.clear()
                private.refresh(USER, "Mythos")
                if asked != [1]:
                    problems.append(f"with everything read the playlog was walked again: {asked}")

        with _scratch(), _sample():
            for name, act in (("unlinked", lambda: db.unlink_server(USER, "Mythos")), ("deleted", lambda: db.delete_connected_account(USER)),
                              ("linked again", lambda: db.link_server(USER, "Mythos", "OTHER", "sid=b"))):
                db.link_server(USER, "Mythos", "NEK", "sid=a")
                during.append(act)
                private.refresh(USER, "Mythos")
                account = db.get_linked(USER, "Mythos")
                if db.server_bests(USER, "Mythos") or (account and (account["player"], account["profile"]) != ("OTHER", {})):
                    problems.append(f"an account {name} during a read got what the old sign-in had read")
            during.append(lambda: db.link_server(USER, "Mythos", "THIRD", "sid=c"))

            def refused(name, given=None, cookie=""):
                call("maimai.playlog", {"page": 1})
                raise private.ServerError("relink", "ended")
            client._call = refused
            try:
                private.refresh(USER, "Mythos")
            except private.ServerError:
                pass
            if db.linked_session(USER, "Mythos") != "sid=c":
                problems.append("a read refused under the old sign-in dropped the new one")
    finally:
        client._call, client.READ_DEADLINE, dxdata.chart_by_music_id, dxdata.cached, db.record_chart_scores = kept
    return problems


SID, MARK = "a" * 32, "b" * 20 + "+/" + "c" * 21       # invented: a session id and signature in the shape Express writes
COOKIE = f"UserSession=s%3A{SID}.{MARK.replace('+', '%2B').replace('/', '%2F')}"


@check("a pasted Missless sign-in is taken however the browser shows it and as nothing else, goes to Missless alone, and one Missless refuses inside "
       "a 200 is dropped while an outage keeps it")
def _missless_sign_in():
    import contextlib
    from types import SimpleNamespace

    from rasmai.bot.ui.private import SignIn, ServerCard
    from rasmai.scraping import missless, private
    from rasmai.storage.db import get_linked, link_server, linked_session
    from tools.checks.kamaitachi import USER, _scratch

    problems = []
    plain = f"s:{SID}.{MARK}"
    for pasted in (COOKIE, COOKIE.split("=")[1], plain, f"  UserSession={plain}\n"):
        if missless.link(pasted) != COOKIE:
            problems.append(f"{pasted!r} was taken as {missless.link(pasted)!r}")
    for pasted in ("", None, SID, f"s:{SID}", plain[:-1], plain + "x", f"s:{SID[:-1]}\r\n.{MARK}"):
        with contextlib.suppress(private.ServerError):
            problems.append(f"{pasted!r} was taken as a sign-in: {missless.link(pasted)!r}")
    box = SignIn(ServerCard(1, "Missless")).to_dict()["components"][0]
    if len(box["description"]) > 100 or not box["component"]["min_length"] <= len(plain) <= len(COOKIE) <= box["component"]["max_length"]:
        problems.append("the box would not take a Missless sign-in")
    if [item.label for item in card_controls(ServerCard(1, "Missless"))] != ["Open Missless", "Paste sign-in"] or "Mythos" in card_text(ServerCard(1, "Missless")):
        problems.append("the Missless card offers something else")

    asked = []

    def answers(status, raw):
        def get(url, headers, allow_redirects, **_kwargs):
            asked.append((url, headers["Cookie"], allow_redirects))
            return SimpleNamespace(status_code=status, close=lambda: None, iter_content=lambda size: [raw])
        return stub_get(private, get)
    with answers(200, '<div class="name_block f_l f_16">N&amp;K [x]</div>'.encode()):
        if missless.verify(COOKIE) != "N&K x":
            problems.append(f"the player is named {missless.verify(COOKIE)!r}")
    with answers(302, b""):
        with contextlib.suppress(private.ServerError):
            missless.verify(COOKIE)
            problems.append("a page that led to the Discord sign-in passed for a live session")
    with _scratch():
        for status, raw, kept in ((200, b'{"message":"Authentication required","status":403}', False), (302, b"", True), (403, b"<html>blocked</html>", True),
                                  (502, b"<html>", True), (200, b"<html>", True), (200, b"[]", True), (200, b'{"message":"busy","status":500}', True), (200, b'{"status":{}}', True)):
            link_server(USER, "Missless", "NEK", COOKIE)
            link_server(USER, "Mythos", "NEK", "sid=opaque")
            with answers(status, raw):
                try:
                    private.refresh(USER, "Missless")
                    problems.append(f"{status} {raw!r} was taken as an export")
                except private.ServerError as error:
                    if (error.kind != "relink") != kept or "Missless" not in str(error):
                        problems.append(f"{status} {raw!r} was reported as {error.kind}: {error}")
            if bool(linked_session(USER, "Missless")) != kept or get_linked(USER, "Missless")["linked"] != kept or linked_session(USER, "Mythos") != "sid=opaque":
                problems.append(f"after {status} {raw!r} the wrong sign-in was kept or dropped")
    if {(url.split("/")[2], cookie, follow) for url, cookie, follow in asked} != {("mai.missless.net", COOKIE, False)}:
        problems.append("the sign-in went somewhere other than Missless, or a redirect would have been followed")
    return problems


@check("a linked Missless profile's plays are stored as Missless ones with their marks, once each even when Kamaitachi has them too, beside a Mythos link that "
       "neither reads nor loses anything, and joining accounts, unlinking maimai and removing Missless treat them as they do Mythos")
def _missless_plays():
    from unittest.mock import patch

    from rasmai.bot.ui.accounts import AccountsCard, accounts_held
    from rasmai.scraping import dxdata, missless, private
    from rasmai.storage import db
    from rasmai.storage.db import (best_recorded_scores, create_person, delete_connected_account, get_linked, home_view, link_server, linked_session, load_play_history,
                                   merge_accounts, server_bests, third_party_servers, upsert_connected_account)
    from rasmai.web.dashboard import imports
    from tools.checks.kamaitachi import USER, _Answer, _network, _sample, _scratch, _tachi

    problems = []
    WHEN = 1790458048000
    play = lambda song, difficulty, percent, lamp="CLEAR", when=WHEN: {"identifier": song, "matchType": "inGameID", "difficulty": difficulty, "percent": percent, "lamp": lamp,
                                                                       "timeAchieved": when, "judgements": {"perfect": 90, "great": 8, "good": 0, "miss": 2}}
    scores = [play("11001", "DX Master", 100.5, "ALL PERFECT+"), play("11001", "DX Master", 99.0, "FAILED", WHEN - 60000), play("11002", "DX Expert", 97.25, "FULL COMBO"),
              play("80091", "DX Basic", 65.8557), play("11002", "DX Expert", 101.0, when=WHEN * 2), play("11002", "DX Expert", None), {"identifier": "11002"}, None]
    export = json.dumps({"meta": {"service": "missless-mai2-export"}, "scores": scores}).encode()
    music = {"music": {"11001": "oshamascramble!|dx", "11002": "bringiton|dx"}}
    with _scratch(), _sample(), patch.object(dxdata, "cached", lambda: music):
        link_server(USER, "Mythos", "MYT", "sid=opaque")
        link_server(USER, "Missless", "NEK", COOKIE)
        if third_party_servers(USER) != ["Mythos", "Missless"]:
            problems.append(f"the servers a command can show are {third_party_servers(USER)}")
        with patch.object(missless, "ask", lambda *_args: (200, export)):
            first = private.refresh(USER, "Missless")
            with patch.object(db, "record_chart_scores", lambda _user, rows, **_kwargs: problems.extend(f"a play already stored was written again: {row}" for row in rows)):
                again = private.refresh(USER, "Missless")
        if first != {"seen": 4, "bests": 2, "unmatched": 1} or again["bests"]:
            problems.append(f"the export was counted as {first}, then {again}")
        want = {"oshamascramble!|dx|master": (100.5, "AP+"), "bringiton|dx|expert": (97.25, "FC")}
        if {key: (best["achievement"], best["fc"]) for key, best in server_bests(USER, "Missless").items()} != want or server_bests(USER, "Mythos") or best_recorded_scores(USER):
            problems.append(f"the Missless bests are wrong, or reached another side: {server_bests(USER, 'Missless')}")
        # the export counts critical perfects as perfects, so there is no DX score to show, and none may pass for zero out of the maximum
        if {(row["dx_score"], row["max_dx"]) for row in load_play_history(USER, server="Missless")} != {(0, 0)}:
            problems.append("a Missless play was given a DX score the export does not have")
        if get_linked(USER, "Missless")["player"] != "NEK":
            problems.append("a read of the export, which names nobody, took the player's name away")
        view = AccountsCard(int(USER), accounts_held(USER))
        labels = [item.label for item in card_controls(view)]
        if "Linked as NEK" not in card_text(view) or "Linked as MYT" not in card_text(view) or labels.count("Manage") != 2 or {"Link Mythos", "Link Missless"} & set(labels):
            problems.append(f"/accounts does not show both servers as linked: {card_text(view)} {labels}")

        with _network(_Answer(body=_tachi([("Oshama Scramble!", [], "DX Master", "13", 100.5, "ALL PERFECT+", WHEN, "missless-mai2-export (BATCH-MANUAL)")]))):
            imports.kamaitachi_account(USER, "someone")
        if len(load_play_history(USER, server="Missless")) != 3:
            problems.append("a play both Missless and Kamaitachi have was stored twice")

        upsert_connected_account(USER, "intl", "cookie://" + "a" * 64, {"name": "Real", "rating": 12000})
        delete_connected_account(USER, maimai_only=True)
        if linked_session(USER, "Missless") != COOKIE or set(server_bests(USER, "Missless")) != set(want):
            problems.append("unlinking maimai took the Missless link or its scores")
        account = db.get_connected_account(USER) or {}
        if account.get("token") or account.get("kamaitachi") != "someone":
            problems.append("unlinking maimai left its sign-in, or took the Kamaitachi profile followed beside it")

        web = create_person([{"provider": "google", "subject": "someone", "email": "", "verified": False}], "2026-10-02")["userId"]
        link_server(web, "Missless", "WEB", COOKIE)
        other = "100000000000000002"
        merge_accounts(web, other)
        if linked_session(other, "Missless") != COOKIE or get_linked(web, "Missless"):
            problems.append("a Missless sign-in did not open again after the accounts were joined")

        imports.remove_server(USER, "Missless")
        # the Kamaitachi profile is still followed, so with no score left the account shows its official side, empty
        if get_linked(USER, "Missless") or server_bests(USER, "Missless") or not get_linked(USER, "Mythos") or home_view(USER) != "":
            problems.append("removing Missless left something of it behind, or took Mythos along")
    return problems


@check("a Missless sign-in approved in the extension links the Discord account its button was made for, once, asks for nothing of maimai's, survives a refusal, and "
       "the card says so by itself")
def _missless_extension():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import patch
    from urllib.parse import parse_qs, urlsplit

    from rasmai.bot.ui.private import ServerCard
    from rasmai.scraping import missless, private
    from rasmai.storage.db import get_connected_account, get_linked, linked_session
    from rasmai.web import oauth, web_server
    from tools.checks.kamaitachi import USER, _scratch
    from tools.checks.stubs import internal_api

    problems = []
    edits, reads, answers = [], [], {"kind": "relink"}

    async def edit(**given):
        edits.append(card_text(given["view"]))
    press = SimpleNamespace(user=SimpleNamespace(id=int(USER), name="nek"), edit_original_response=edit)
    link_of = lambda view: next((item.url for item in card_controls(view) if item.label == "Link with extension"), "")

    def verify(cookie):
        if answers["kind"]:
            raise private.ServerError(answers["kind"], "Couldn't reach Missless.")
        return "NEK"

    async def run(call):
        view = ServerCard(int(USER), "Missless")
        await view.offer_extension(press, every=0.02)
        ticket = parse_qs(urlsplit(link_of(view)).query)["ticket"][0]
        approve = lambda **sent: call("/internal/oauth/approve", {"ticket": ticket, **sent})
        shown = call("/internal/oauth/begin", query={"ticket": ticket})[1]
        if (shown.get("for"), shown.get("scopes"), shown.get("cancel")) != ("nek on Discord", ["missless:session"], ""):
            problems.append(f"the consent page is told {shown}")
        refused = [await asyncio.to_thread(approve, clal="a" * 64), await asyncio.to_thread(approve, session="nonsense"), await asyncio.to_thread(approve, session=COOKIE.split("=")[1])]
        answers["kind"] = "unread"
        refused.append(await asyncio.to_thread(approve, session=COOKIE.split("=")[1]))
        if [(status, answer["ok"]) for status, answer in refused] != [(400, False), (401, False), (401, False), (503, False)] or "Update" not in refused[0][1]["error"] or get_linked(USER, "Missless"):
            problems.append(f"a sign-in that is missing, malformed or refused was answered {refused}")
        answers["kind"] = ""
        linked = await asyncio.to_thread(approve, session=COOKIE.split("=")[1])
        again = await asyncio.to_thread(approve, session=COOKIE.split("=")[1])
        if linked != (200, {"ok": True, "redirect": oauth.done_page()}) or again != (400, {"ok": False, "error": "expired"}):
            problems.append(f"approving was answered {linked}, then {again}")
        if linked_session(USER, "Missless") != COOKIE or get_linked(USER, "Missless")["player"] != "NEK" or get_connected_account(USER):
            problems.append("the wrong sign-in or the wrong account was linked")
        await asyncio.wait_for(view._watching, 5)
        if len(edits) != 1 or "Linked as **NEK**" not in edits[0]:
            problems.append(f"the card did not turn over by itself: {edits}")

        other = ServerCard(int(USER), "Missless")
        await other.offer_extension(press, every=60)
        other._watching.cancel()
        ticket = parse_qs(urlsplit(link_of(other)).query)["ticket"][0]
        declined = call("/internal/oauth/deny", {"ticket": ticket})
        if declined != (200, {"ok": True, "redirect": oauth.done_page() + "?error=access_denied"}) or call("/internal/oauth/approve", {"ticket": ticket, "session": COOKIE}) != (400, {"ok": False, "error": "expired"}):
            problems.append(f"declining was answered {declined}, or left the request open")
        mythos = ServerCard(int(USER), "Mythos")
        await mythos.offer_extension(press)
        if link_of(mythos):
            problems.append("the Mythos card offers the extension")

    with _scratch(), patch.object(missless, "verify", verify), patch.object(web_server, "read_linked", lambda *given: reads.append(given)), internal_api() as call:
        asyncio.run(run(call))
    if reads != [(USER, "Missless")]:
        problems.append(f"after linking these were read: {reads}")
    return problems


@check("the dashboard shows one private server at a time from that server's scores alone, to somebody with nothing else linked too, never another person's or "
       "an official number, and reads it again only when asked or old")
def _dashboard_servers():
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    from unittest.mock import patch

    from rasmai.bot.builders.results import servers
    from rasmai.bot.state.cache import VIEWING, cache_get
    from rasmai.bot.state.forget import forget_user
    from rasmai.scraping import private
    from rasmai.scraping.kamaitachi import KamaitachiError
    from rasmai.security import RateLimiter
    from rasmai.storage.db import drop_session, link_server, record_chart_scores, upsert_connected_account
    from rasmai.web.dashboard import analysis, routes
    from tools.checks.kamaitachi import USER, _scratch, _sample

    problems = []
    other, when = "100000000000000003", "2026-09-27T06:27:28+09:00"
    fields = ["name", "chart_type", "difficulty_type", "accuracy", "rating", "level", "constant", "fc_status", "fs_status", "is_new", "dx_score", "max_dx"]
    official = {"fields": fields, "charts": [["Oshama Scramble!", "dx", "master", 99.0, 280, "13", 13.0, "", "", False, 1, 0]], "recordedAt": when}

    def call(path, user=USER, body=None, **query):
        got = {}
        handler = SimpleNamespace(_send_json=lambda status, answer: got.update(status=status, body=answer))
        if body is not None:
            routes.handle_post(handler, f"/internal/me{path}", {"id": user}, body)
        else:
            routes.handle_get(handler, f"/internal/me{path}", {key: [value] for key, value in query.items()}, {"id": user, "name": "nek"})
        return got["status"], got["body"]

    def scores(server, key, percent, user=USER):
        record_chart_scores(user, [(key, when, percent, 1, "", "", "play")], imported=True, server=server, third_party=True)

    with _scratch(), _sample(), patch.object(routes, "server_limiter", RateLimiter(2, 900)), patch.object(analysis, "resolve_unknown_later", lambda *_args: False):
        try:
            for user in (USER, other):
                forget_user(user)
            upsert_connected_account(USER, "intl", "cookie://" + "a" * 64, {"name": "Real", "rating": 12000}, official)
            link_server(USER, "Mythos", "MYT", "sid=opaque")
            link_server(other, "Missless", "OTHER", COOKIE)
            if call("/server", server="Mythos")[1]["snapshot"]["charts"]:
                problems.append("a server with no scores was given some")
            # its first read lands, with nothing said to the page's builds
            scores("Mythos", "bringiton|dx|expert", 97.25)
            scores("Missless", "bringiton|dx|expert", 95.0, other)
            mine = {row["accuracy"] for row in call("/charts")[1]["charts"]}
            there = {row["accuracy"] for row in call("/charts", server="Mythos")[1]["charts"]}
            if mine != {99.0} or there != {97.25} or {row["accuracy"] for row in call("/charts")[1]["charts"]} != {99.0}:
                problems.append(f"official charts show {mine} and Mythos charts {there}")
            if [play["achievement"] for play in call("/recent", server="Mythos")[1]["plays"]] != [97.25]:
                problems.append("the recent plays of Mythos are not Mythos's")
            view, own = call("/server", server="Mythos")[1], call("")[1]
            if view["profile"]["name"] != "MYT" or view["profile"]["rating"] != view["snapshot"]["best50"] or not 0 < view["profile"]["rating"] < 400 or view["history"]:
                problems.append(f"the Mythos overview says {view['profile']}, {view['snapshot']}")
            if own["profile"]["rating"] != 12000 or own["servers"] != ["Mythos"] or own["home"]:
                problems.append(f"the account's own overview changed: {own['profile']}, {own['servers']}, {own['home']!r}")
            if VIEWING.get():
                problems.append("a request left its server behind for the next one on the same connection")
            for path in ("/server", "/charts", "/picks", "/image"):
                for name in ("Missless", "Nope", "mythos", "Mythos|x"):
                    if call(path, server=name)[0] != 404:
                        problems.append(f"{path} answered for {name}, which this person has no scores from")
            if call("/server")[0] != 404 or call("/image", server="Mythos", kind="progress")[0] != 404:
                problems.append("a view of no server, or the official rating's history under a server's name, was handed out")

            # nothing linked but a private server
            alone = call("", other)[1]
            if alone["linked"] or alone["servers"] != ["Missless"] or [row["accuracy"] for row in call("/charts", other, server="Missless")[1]["charts"]] != [95.0]:
                problems.append(f"somebody with only Missless is shown {alone}")
            if call("/charts", other)[0] != 404:
                problems.append("somebody with only Missless was given official charts")

            if view["stale"] or not view["live"] or view["relink"]:
                problems.append("a server linked just now is said to be old or signed out")
            with patch.object(servers, "KEPT", timedelta(0)):
                if not call("/server", server="Mythos")[1]["stale"]:
                    problems.append("an old copy is not said to be old")
                with patch.object(private, "refresh", side_effect=private.ServerError("unread", "sid=opaque")):
                    if call("/server", body={"server": "Mythos"}) != (502, {"ok": False, "error": "unread"}):
                        problems.append("a failed read was not reported, or quoted what the server said")
                if call("/server", server="Mythos")[1]["stale"]:
                    problems.append("a server that just failed is asked again straight away")
            asked = []
            with patch.object(private, "refresh", lambda *who: asked.append(who) or {"seen": 1, "bests": 1, "unmatched": 0}):
                if call("/server", body={"server": "Mythos"}) != (200, {"ok": True, "changed": True}) or call("/server", body={"server": "Mythos"})[0] != 429:
                    problems.append("reading again did not work, or had no limit")
                for body in ({"server": "Missless"}, {"server": ["Mythos"]}, {}):
                    if call("/server", body=body)[0] != 404:
                        problems.append(f"a read was started for {body}")
            if asked != [(USER, "Mythos")]:
                problems.append(f"what was read is {asked}")
            if datetime.fromisoformat(view["readAt"]).tzinfo is None or datetime.fromisoformat(own["profile"]["updatedAt"]).tzinfo is None:
                problems.append(f"a read is dated {view['readAt']} and {own['profile']['updatedAt']}, which a browser elsewhere takes for its own time")

            # a server only Kamaitachi brings: its own limit, and a refused key said on the page, whose view has nothing to say about it
            upsert_connected_account(other, "kamaitachi", "", {"name": "K"}, None)
            scores("AquaDX", "bringiton|dx|master", 96.0, other)
            with patch.object(routes, "get_connected_account", lambda *_given: {"kamaitachi": "someone"}), patch.object(routes, "kamaitachi_limiter", RateLimiter(1, 900)), \
                    patch.object(routes, "kamaitachi_account", side_effect=KamaitachiError("relink", "refused")):
                answers = [call("/server", other, body={"server": "AquaDX"}) for _ in range(2)]
            if [status for status, _ in answers] != [502, 429] or answers[0][1]["error"] != "unread":
                problems.append(f"a refused Kamaitachi key was answered {answers}")
            drop_session(USER, "Mythos", "sid=opaque")
            view = call("/server", server="Mythos")[1]
            if not view["relink"] or view["readable"] or not view["snapshot"]["charts"] or call("/server", body={"server": "Mythos"})[0] != 409:
                problems.append("an expired sign-in is not said, or took the scores with it")
            VIEWING.set("Mythos")
            held = cache_get(USER)
            VIEWING.set("")
            forget_user(USER)
            if held is None or any(key.split("|")[0] == USER for key in (*analysis._pending, *analysis._finished)):
                problems.append("a deleted account's server analysis or build was kept")
        finally:
            servers._failed.clear()
            for user in (USER, other):
                forget_user(user)
    return problems


@check("somebody with nothing but a Mythos link that stopped working is warned once by DM to link again from /accounts, with no word of maimai DX NET and no "
       "login card, and is deleted with the Mythos scores at 60 days; a Mythos link that works is never counted")
def _idle_mythos():
    import asyncio
    from datetime import datetime, timedelta

    from rasmai.bot import core
    from rasmai.bot.ui import login
    from rasmai.storage.db import (accounts_to_warn, drop_session, get_linked, link_server, note_idle_accounts, purge_expired_accounts, record_chart_scores,
                                   server_bests)
    from tools.checks.kamaitachi import USER, _scratch

    problems, sent, cards_sent = [], [], []
    works = "100000000000000002"

    class Someone:
        async def send(self, view=None, **_options):
            sent.append(card_text(view))

    async def login_card(*args):
        cards_sent.append(args)
        return True
    kept = core.bot.get_user, login.dm_login_card
    core.bot.get_user, login.dm_login_card = lambda _id: Someone(), login_card
    try:
        with _scratch():
            for user in (USER, works):
                link_server(user, "Mythos", "NEK", "sid=opaque")
                record_chart_scores(user, [("song|dx|master", "2026-09-27T06:27:00+09:00", 100.5, 1, "", "", "play")], imported=True, server="Mythos", third_party=True)
            drop_session(USER, "Mythos", "sid=opaque")
            seen = datetime.now() - timedelta(days=58, hours=1)
            note_idle_accounts(seen)
            asyncio.run(core._warn_expiring_accounts())
            asyncio.run(core._warn_expiring_accounts())
            if len(sent) != 1 or cards_sent or "/accounts" not in sent[0] or "maimai DX NET" in sent[0] or "/delete-account" not in sent[0]:
                problems.append(f"the warning for an account with no source left went {len(sent)} time(s), with a login card {len(cards_sent)} time(s), saying: {sent[:1]}")
            from rasmai.web.dashboard.overview import overview_payload
            dates = [overview_payload({"id": user}, None)["sessionDeletesAt"][:10] for user in (USER, works)]
            if dates != [(seen + timedelta(days=60)).isoformat()[:10], ""]:
                problems.append(f"the dashboard has to show an idle account its deletion date, and one that works none: {dates}")
            if accounts_to_warn():
                problems.append("an idle account already warned would be warned again")
            if purge_expired_accounts(seen + timedelta(days=59)) or not get_linked(USER, "Mythos"):
                problems.append("an idle account was deleted before its 60 days")
            if purge_expired_accounts(seen + timedelta(days=60)) != [USER] or get_linked(USER, "Mythos") or server_bests(USER, "Mythos"):
                problems.append("an account whose only link stopped working 60 days ago was not deleted with its scores")
            if not get_linked(works, "Mythos") or not server_bests(works, "Mythos"):
                problems.append("the sweep took a Mythos link that works")
    finally:
        core.bot.get_user, login.dm_login_card = kept
    return problems
