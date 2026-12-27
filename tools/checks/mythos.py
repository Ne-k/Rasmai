from pathlib import Path
import json
import re

from tools.checks import ROOT, check
from tools.checks.stubs import card_controls, card_text, stub_get


@check("Mythos is linked with its access code in Discord alone: the browser extension and the login links know nothing of it, and the card and the "
       "box both say which code to type")
def _own_sign_in():
    from rasmai.bot.ui.mythos import WHICH_CODE, AccessCode, MythosCard
    problems = []
    sources = [*(Path(ROOT) / "extension").glob("*.*"), Path(ROOT) / "web" / "app" / "api" / "link" / "[key]" / "route.ts", Path(ROOT) / "web" / "app" / "connect" / "page.tsx",
               Path(ROOT) / "rasmai" / "web" / "links.py", Path(ROOT) / "rasmai" / "web" / "web_server.py"]
    named = [path.name for path in sources if path.suffix != ".png" and re.search("mythos|solips", path.read_text(encoding="utf-8"), re.I)]
    if named or len(sources) < 7:
        problems.append(f"the extension or the login links still know Mythos: {named} of {len(sources)}")
    buttons = [item.label for item in card_controls(MythosCard(1))]
    if buttons != ["Your card", "Enter access code"]:
        problems.append(f"the Mythos card offers {buttons}")
    # an expired sign-in keeps its scores, so the way to remove them has to stay
    expired = [item.label for item in card_controls(MythosCard(1, {"linked": False, "player": "x"}))]
    if expired != ["Your card", "Enter access code", "Remove from Rasmai"]:
        problems.append(f"with the sign-in expired the Mythos card offers {expired}")
    box = AccessCode(MythosCard(1)).to_dict()["components"][0]
    if WHICH_CODE not in card_text(MythosCard(1)) or box.get("description") != WHICH_CODE or len(WHICH_CODE) > 100:
        problems.append("the card or the box does not say which access code to type")
    return problems


@check("the access code typed into the box reaches Mythos as its digits alone, a name from Mythos or Kamaitachi cannot carry a masked link, and what "
       "solips says in an error is not shown")
def _outside_words():
    import asyncio
    from types import SimpleNamespace

    from rasmai.bot.ui.mythos import AccessCode
    from rasmai.scraping import mythos as client
    from rasmai.storage.db.servers import server_name

    problems, typed = [], []

    async def link(_interaction, code):
        typed.append(code)

    async def submit():
        box = AccessCode(SimpleNamespace(link=link))
        box.code.component._value = "0000-0000 0000 0000-0000"
        await box.on_submit(None)
    asyncio.run(submit())
    if typed != ["0" * 20]:
        problems.append("the typed code did not reach the link as its digits")
    trick = "[a](b)[Nitro](https://x.test)"
    if any(mark in client._player({"userName": trick}) + server_name(trick) for mark in "[]"):
        problems.append("a name from outside kept the brackets of a masked link")
    kept = client.requests.get
    client.requests.get = lambda *args, **kwargs: SimpleNamespace(
        status_code=500, close=lambda: None, iter_content=lambda size: [json.dumps([{"error": {"json": {"message": trick}}}]).encode()])
    try:
        client._call("maimai.profile", cookie="sid=opaque")
        problems.append("an error from Mythos was taken as an answer")
    except client.MythosError as error:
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
    from rasmai.scraping import dxdata, mythos as client
    from rasmai.storage.db import best_recorded_scores, home_view, link_mythos, load_play_history, server_bests, third_party_servers
    from rasmai.web.dashboard import imports
    from tools.checks.kamaitachi import USER, _sample, _scratch

    problems = []
    play = lambda music, tier, score, when, combo=1, sync=1: {"info": {"musicId": music, "difficulty": tier, "score": score, "dxScore": 250, "comboStatus": combo,
                                                               "syncStatus": sync, "userPlayDate": when}}
    # numbered as solips.app's own page reads them: 4 is Master, and a combo or sync of 1 is none
    plays = [play(11001, 4, 1005000, "2026-12-23T03:16:48.000Z"), play(11001, 4, 990000, "2026-12-23T03:14:00.000Z", 4),
             play(11002, 3, 970000, "2026-12-22T03:14:00.000Z", 2, 5), play(99999, 4, 990000, "2026-12-22T03:10:00.000Z"),
             play(11001, 4, 9990000, "2026-12-22T03:14:00.000Z"), {"info": None}, {"info": {"musicId": 11001}}]
    kept = dxdata.cached, loading._fresh_analysis, dev.turned_away, client.refresh, results.send_login_card
    dxdata.cached = lambda: {"music": {"11001": "oshamascramble!|dx", "11002": "bringiton|dx"}}
    reads, said = [], []

    async def fresh(*_args):
        reads.append("maimai")

    async def welcome(*_args):
        return False

    async def login_card(*_args, **_kwargs):
        reads.append("login")
    loading._fresh_analysis, dev.turned_away, results.send_login_card = fresh, welcome, login_card
    client.refresh = lambda user_id: reads.append("mythos")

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
            link_mythos(USER, "NEK", "sid=opaque")
            counted, again = client.store_plays(USER, plays, "sid=opaque"), client.store_plays(USER, plays, "sid=opaque")
            if {**counted, "waiting": None} != {"seen": 4, "bests": 2, "unmatched": 1, "waiting": None} or again["bests"]:
                problems.append(f"the playlog was counted as {counted}, then {again}")
            bests = server_bests(USER, "Mythos")
            if bests.get("oshamascramble!|dx|master") != {"achievement": 100.5, "dx_score": 250, "fc": "AP", "fs": ""} or len(bests) != 2 or best_recorded_scores(USER):
                problems.append(f"the Mythos bests are wrong, or passed for official: {bests}")
            if [(bests.get("bringiton|dx|expert") or {}).get(mark) for mark in ("fc", "fs")] != ["FC", "FDX+"]:
                problems.append(f"a full combo in sync on Mythos lost its marks: {bests}")
            if (list(dxdata.DIFFICULTIES.items()), client.COMBO, client.SYNC) != (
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

            imports.remove_mythos(USER)
            asyncio.run(delete_account.callback(SimpleNamespace(user=SimpleNamespace(id=int(USER)), response=SimpleNamespace(send_message=Press()._say))))
            if not isinstance(said[-1][1].get("view"), DeleteAccountView):
                problems.append("with Mythos removed, /delete-account would not delete the settings still stored")
            if server_bests(USER, "Mythos") or load_play_history(USER, server="Mythos") or home_view(USER) is not None:
                problems.append("removing Mythos left scores behind")
            log = Path(f"{store.DATABASE_PATH}-wal")
            if log.exists() and log.stat().st_size:
                problems.append("removing Mythos left the sealed sign-in in the database's log")
    finally:
        dxdata.cached, loading._fresh_analysis, dev.turned_away, client.refresh, results.send_login_card = kept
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
    from rasmai.scraping import mythos as client
    from rasmai.storage.db import get_database_connection, link_mythos, record_chart_scores, upsert_connected_account
    from tools.checks.kamaitachi import TIME, USER, _sample, _scratch

    problems, reads, said = [], [], []
    kept = client.refresh

    def down(user_id):
        reads.append(user_id)
        raise client.MythosError("mythos", "Mythos is not answering.")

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
    client.refresh = down
    try:
        with _scratch(), _sample():
            forget_analysis(USER)
            link_mythos(USER, "NEK", "sid=opaque")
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
            servers._failed[USER] -= servers.MYTHOS_RETRY
            asyncio.run(ask(2))
            if len(reads) != 2:
                problems.append(f"Mythos was not asked again a minute later: {len(reads)}")
            asyncio.run(ask(1, force=True))
            if len(reads) != 3:
                problems.append("/refresh did not ask Mythos because of an earlier failure")

            # and somebody with nothing stored yet, so nothing in memory either, is not a way round the pause
            fresh, told = "100000000000000002", []
            link_mythos(fresh, "NEW", "sid=new")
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
            if fresh in servers._failed:
                problems.append("a deleted account is still remembered as one Mythos failed")
    finally:
        client.refresh = kept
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
    from rasmai.scraping import dxdata, mythos as client
    from rasmai.scraping.otoge.db import CachedOtogeDB
    from rasmai.engine.analysis import chart_index_for
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    from rasmai.storage.db import best_recorded_scores, link_mythos, server_bests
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
        link_mythos(USER, "NEK", "sid=opaque")
        counted = client.store_plays(USER, [play(1, 990000, 16), play(3, 1000000, 14), play(100018, 1000000, 12)], "sid=opaque")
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

    from rasmai.bot.ui import mythos as card_module
    from rasmai.scraping import mythos as client
    from rasmai.web.dashboard import imports

    problems = []
    CODE = "0" * 20
    SESSION = "sid=opaque"
    seen = {"linked": None, "unlinked": 0, "refreshed": 0}
    kept = (client.link, client.verify, client.refresh, card_module.link_mythos, imports.remove_mythos)
    client.link = lambda code: SESSION if code == CODE else (_ for _ in ()).throw(client.MythosError("no_such_player", "Mythos has no card with that access code."))
    client.verify = lambda cookie: "Ｎｅｋ"
    client.refresh = lambda user_id: seen.__setitem__("refreshed", seen["refreshed"] + threading.current_thread().name.startswith("mythos")) or {"seen": 3, "bests": 2, "unmatched": 0}
    card_module.mythos = client
    card_module.link_mythos = lambda user_id, player, session: seen.__setitem__("linked", (user_id, player, session))
    imports.remove_mythos = lambda user_id: seen.__setitem__("unlinked", seen["unlinked"] + 1)
    try:
        # a code Mythos does not know says so and links nothing
        view = card_module.MythosCard(100000000000000009)
        press = _Press()
        asyncio.run(view.link(press, "9" * 20))
        if seen["linked"] is not None:
            problems.append("a refused access code still linked an account")
        if "no card" not in card_text(view):
            problems.append("a refused access code did not say why")

        view = card_module.MythosCard(100000000000000009)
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
        client.link, client.verify, client.refresh, card_module.link_mythos, imports.remove_mythos = kept
    return problems


@check("a Mythos session that will not open is dropped rather than left reading as linked, and one account is read once at a time")
def _refresh_guard():
    import threading
    import time

    from rasmai.scraping import mythos as client
    from rasmai.storage import db

    problems = []
    USER = "100000000000000011"
    state = {"session": "", "dropped": 0, "reads": 0, "at_once": 0}
    kept = (db.mythos_session, db.drop_mythos_session, db.get_mythos_account, db.save_mythos_profile, client.fetch_linked)
    running = threading.Semaphore(0)

    def read(cookie, until=""):
        state["reads"] += 1
        state["at_once"] += 1
        running.release()
        time.sleep(0.3)
        state["at_once"] -= 1
        return {"player": "P", "newest": "", "plays": []}

    db.mythos_session = lambda user_id: state["session"]
    db.drop_mythos_session = lambda user_id, session: state.__setitem__("dropped", state["dropped"] + 1)
    db.get_mythos_account = lambda user_id: {"profile": {}}
    db.save_mythos_profile = lambda user_id, profile, session: None
    client.fetch_linked = read
    try:
        # a row whose session cannot be opened, as after a key change: dropped, so the account stops reading as linked
        client.refresh(USER)
        if state["dropped"] != 1 or state["reads"]:
            problems.append("a session that would not open was not dropped, or Mythos was read with nothing")

        # two reads of one account at once: the second is turned away rather than walking the same playlog again
        state["session"] = "sid=opaque"
        first = threading.Thread(target=client.refresh, args=(USER,))
        first.start()
        running.acquire(timeout=5)              # the first read is inside fetch_linked by now
        client.refresh(USER)
        first.join(timeout=10)
        if state["reads"] != 1:
            problems.append(f"one account was read {state['reads']} times at once")
        if state["dropped"] != 1:
            problems.append("a live session was dropped")

        # and the account is readable again once the first read is done
        client.refresh(USER)
        if state["reads"] != 2:
            problems.append("the account stayed locked after its read finished")
    finally:
        db.mythos_session, db.drop_mythos_session, db.get_mythos_account, db.save_mythos_profile, client.fetch_linked = kept
    return problems


@check("no Mythos play is skipped for good: a read cut short, one that could not be stored and one of songs not known yet are all read again, "
       "and a read that outlives its link writes nothing")
def _nothing_skipped():
    from datetime import datetime, timedelta, timezone

    from rasmai.scraping import dxdata, mythos as client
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
                db.link_mythos(USER, "NEK", "sid=a")
                dxdata.chart_by_music_id = known
                spoil()
                try:
                    client.refresh(USER)
                except RuntimeError:
                    pass
                client.READ_DEADLINE, dxdata.chart_by_music_id, dxdata.cached, db.record_chart_scores = kept[1], known, lambda: {"music": {"1": "x"}}, kept[4]
                client.refresh(USER)
                if stored() != 60:
                    problems.append(f"after a read where {name}, only {stored()} of 60 plays were ever stored")
                asked.clear()
                client.refresh(USER)
                if asked != [1]:
                    problems.append(f"with everything read the playlog was walked again: {asked}")

        with _scratch(), _sample():
            for name, act in (("unlinked", lambda: db.unlink_mythos(USER)), ("deleted", lambda: db.delete_connected_account(USER)),
                              ("linked again", lambda: db.link_mythos(USER, "OTHER", "sid=b"))):
                db.link_mythos(USER, "NEK", "sid=a")
                during.append(act)
                client.refresh(USER)
                account = db.get_mythos_account(USER)
                if db.server_bests(USER, "Mythos") or (account and (account["player"], account["profile"]) != ("OTHER", {})):
                    problems.append(f"an account {name} during a read got what the old sign-in had read")
            during.append(lambda: db.link_mythos(USER, "THIRD", "sid=c"))

            def refused(name, given=None, cookie=""):
                call("maimai.playlog", {"page": 1})
                raise client.MythosError("relink", "ended")
            client._call = refused
            try:
                client.refresh(USER)
            except client.MythosError:
                pass
            if db.mythos_session(USER) != "sid=c":
                problems.append("a read refused under the old sign-in dropped the new one")
    finally:
        client._call, client.READ_DEADLINE, dxdata.chart_by_music_id, dxdata.cached, db.record_chart_scores = kept
    return problems
