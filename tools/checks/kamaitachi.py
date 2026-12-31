from contextlib import contextmanager
from types import SimpleNamespace
import asyncio
import glob
import json

from tools.checks import ROOT, check
from tools.checks.stubs import card_controls, card_text, stub_get

USER = "100000000000000001"

# a few songs with the title the chart database holds and the name maimai DX NET stores for them,
# which has the spaces and symbols taken out
SONGS = {
    "Oshama Scramble!": {"title": "Oshama Scramble!", "artist": "Wanko", "dx_lev_mas_i": "13.0", "dx_lev_mas": "13",
                         "dx_lev_mas_notes": "100", "lev_mas_i": "12.0", "lev_mas": "12", "lev_mas_notes": "90"},
    "Bring it on": {"title": "Bring it on", "artist": "Somebody", "dx_lev_exp_i": "10.0", "dx_lev_exp": "10",
                    "dx_lev_exp_notes": "100", "dx_lev_mas_i": "12.5", "dx_lev_mas": "12+", "dx_lev_mas_notes": "100"},
}
TIME = "2026-09-27T06:27:00+09:00"


@contextmanager
def _scratch():
    import pathlib
    import tempfile

    from rasmai.storage.db import connection as store
    was = store.DATABASE_PATH
    store.DATABASE_PATH, store._database_ready = pathlib.Path(tempfile.mkdtemp()) / "kamaitachi.sqlite3", False
    try:
        yield store
    finally:
        store.DATABASE_PATH, store._database_ready = was, False


def _index():
    from rasmai.engine.analysis import build_chart_index
    from rasmai.scraping import dxdata
    kept = dxdata.cached
    dxdata.cached = lambda: {}          # the second source is whatever is stored on this machine; the sample stands alone
    try:
        return build_chart_index(SONGS, region="intl")
    finally:
        dxdata.cached = kept


def _analyzer(index, songs, recent=()):
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    from rasmai.storage.models import SongInfo
    a = MaimaiRatingAnalyzer()
    a._chart_index = index
    a.songs = [SongInfo(name=n, chart_type=t, difficulty_type=d, accuracy=acc, fc_status=fc, level=level)
               for n, t, d, acc, fc, level in songs]
    a.recent_songs = list(recent)
    return a


def _play(percent, fc, notes, when=TIME, title="Oshama Scramble!", kind="dx", tier="master"):
    return {"songName": title, "musicType": kind, "difficulty": tier, "achievement": int(round(percent * 10000)),
            "dxScore": 1, "maxDxScore": 300, "fc": fc, "fs": "", "track": 1, "playedAt": when,
            "judgement": {"fast": 4, "late": 2, "notes": {"tap": dict(zip(("critical", "perfect", "great", "good", "miss"), notes))}}}


def _fixture():
    songs = [("OshamaScramble!", "dx", "master", 100.9, "AP", "13"),         # a timed play says the same, so no untimed copy
             ("Bringiton", "dx", "expert", 98.5, "FC+", "10"),
             ("Bringiton", "dx", "master", 101.0, "FC", "12+"),               # 101% cannot be anything but an all perfect plus
             ("OshamaScramble!", "std", "master", 79.0, "", "12"),
             ("OshamaScramble!", "dx", "utage", 90.0, "", "13"),
             ("Nothing Like It", "dx", "master", 90.0, "", "13")]
    recent = [_play(100.9, "AP", (100, 0, 0, 0, 0)),
              _play(99.5, "AP", (0, 97, 3, 0, 0), "2026-09-27T07:00:00+09:00"),          # an all perfect with greats: one step down
              _play(101.0, "AP+", (0, 99, 1, 0, 0), "2026-09-28T07:00:00+09:00")]       # 101% with a great: nobody played that
    history = [{"key": "oshamascramble!|dx|master", "played_at": "2026-09-20T10:00:00+09:00", "achievement": 98.0, "fc": "FC", "judgement": None},
               {"key": "oshamascramble!|dx|master", "played_at": TIME, "achievement": 100.9, "fc": "AP", "judgement": None}]
    return _analyzer(_index(), songs, recent), history


def _fixed_document():
    from rasmai.bot.builders.kamaitachi import build_document
    a, history = _fixture()
    return build_document(a, history)


def _violations(document):
    """Everything wrong with a document, by Tachi's own rules."""
    from rasmai.bot.builders.kamaitachi import DIFFICULTY, LAMPS, SERVICE, broken_rule
    problems = []
    meta = document.get("meta") or {}
    if meta.get("game") != "maimaidx" or meta.get("playtype") != "Single" or not 2 <= len(str(meta.get("service"))) <= 15 or meta.get("service") != SERVICE:
        problems.append(f"the header is wrong: {meta}")
    allowed = set(DIFFICULTY.values()) | {"DX " + name for name in DIFFICULTY.values()}
    for score in document.get("scores") or []:
        percent, lamp = score.get("percent"), score.get("lamp")
        why = broken_rule(percent, lamp, score.get("judgements")) if isinstance(percent, float) and lamp in LAMPS else "unreadable percent or lamp"
        if why:
            problems.append(f"{score.get('identifier')} {percent} {lamp}: {why}")
        if score.get("matchType") != "songTitle" or score.get("difficulty") not in allowed or not str(score.get("identifier") or "").strip():
            problems.append(f"a score cannot be matched: {score}")
        if "timeAchieved" in score and (not isinstance(score["timeAchieved"], int) or score["timeAchieved"] < 10 ** 12):
            problems.append(f"the time is not unix milliseconds: {score}")
        if "judgements" in score and (sorted(score["judgements"]) != sorted(("pcrit", "perfect", "great", "good", "miss"))
                                      or set(score["optional"]) != {"fast", "slow"}):
            problems.append(f"the judgements are not what Tachi reads: {score}")
    return problems


@check("every score in a Kamaitachi file passes Tachi's own rules, for the sample and for every real export on this machine")
def _passes_validators():
    from rasmai.bot.builders.kamaitachi import build_document
    from rasmai.scraping.otoge import CachedOtogeDB
    from rasmai.storage.models import SongInfo

    problems = []
    document, _counts = _fixed_document()
    problems += [f"sample: {p}" for p in _violations(document)]
    titles = {score["identifier"] for score in document["scores"]}
    if titles != {"Oshama Scramble!", "Bring it on"}:
        problems.append(f"a score went out under the stored name instead of the chart database's title: {titles}")
    shapes = {(s["identifier"], s["difficulty"]) for s in document["scores"]}
    if ("Oshama Scramble!", "Master") not in shapes or ("Bring it on", "DX Expert") not in shapes:
        problems.append(f"standard and DX charts are not told apart: {shapes}")

    # the debug exports are the player's own and are not in the repository, so this part runs where they are
    files = sorted(glob.glob(str(ROOT / "debug" / "*.json")) + glob.glob(str(ROOT / "data" / "maimai-export-*.json")))[::10]
    database = CachedOtogeDB()
    if files and database.songs_data:
        from rasmai.engine.analysis import build_chart_index
        index = build_chart_index(database.songs_for("intl"), region="intl")
        allowed = SongInfo.__dataclass_fields__
        for path in files:
            data = json.loads(open(path, encoding="utf-8").read())
            if "player" not in data or "songs" not in data:
                continue
            a = _analyzer(index, [])
            a.songs = [SongInfo(**{k: v for k, v in row.items() if k in allowed}) for row in data["songs"]]
            a.recent_songs = data.get("recentSongsData") or []
            real, counts = build_document(a, [])
            name = path.replace("\\", "/").rsplit("/", 1)[-1]
            problems += [f"{name}: {p}" for p in _violations(real)]
            if not real["scores"] or counts["charts"] + counts["plays"] != len(real["scores"]):
                problems.append(f"{name}: the counts do not add up to the scores in the file: {counts}")
    return problems


@check("a Kamaitachi lamp is read from the fc mark, and a clear needs 80%")
def _lamps():
    from rasmai.bot.builders.kamaitachi import tachi_lamp
    table = [("AP+", 101.0, "ALL PERFECT+"), ("AP", 100.7, "ALL PERFECT"), ("FC+", 99.0, "FULL COMBO+"), ("FC", 98.0, "FULL COMBO"),
             ("ap+", 101.0, "ALL PERFECT+"), ("", 80.0, "CLEAR"), ("", 79.9999, "FAILED"), ("NONE", 90.0, "CLEAR"),
             (None, 50.0, "FAILED"), ("FDX+", 99.0, "CLEAR"), ("SYNC", 70.0, "FAILED")]
    return [f"{fc!r} at {percent} read as {tachi_lamp(fc, percent)}, not {want}" for fc, percent, want in table if tachi_lamp(fc, percent) != want]


@check("a score that would break a rule is mended where one reading is honest and left out where none is")
def _mending():
    from rasmai.bot.builders.kamaitachi import mend
    nothing = {"great": 0, "good": 0, "miss": 0}
    table = [(101.0, "FULL COMBO", None, "ALL PERFECT+"), (101.0, "ALL PERFECT+", nothing, "ALL PERFECT+"),
             (100.0, "ALL PERFECT+", None, "FULL COMBO+"), (100.7, "ALL PERFECT+", None, "ALL PERFECT"),
             (79.0, "FULL COMBO", None, "FULL COMBO"), (95.0, "FULL COMBO", None, "FULL COMBO"),
             (95.0, "ALL PERFECT", {"great": 0, "good": 0, "miss": 2}, "CLEAR"),
             (95.0, "FULL COMBO+", {"great": 1, "good": 1, "miss": 0}, "FULL COMBO"),
             (70.0, "CLEAR", None, "FAILED"), (101.0, "ALL PERFECT+", {"great": 1, "good": 0, "miss": 0}, None),
             (0.0, "CLEAR", None, None), (101.5, "ALL PERFECT+", None, None), (float("nan"), "CLEAR", None, None)]
    return [f"{p} {lamp} {j} became {mend(p, lamp, j)}, not {want}" for p, lamp, j, want in table if mend(p, lamp, j) != want]


@check("the sample file keeps timed plays, leaves out Utage and unknown charts and counts them, and never writes a contradiction")
def _sample_file():
    from rasmai.bot.builders.kamaitachi import kamaitachi_file

    problems = []
    document, counts = _fixed_document()
    want = {"charts": 3, "plays": 3, "skipped": 3, "utage": 1, "unmatched": 1, "invalid": 1, "repaired": 2}
    if counts != want:
        problems.append(f"the counts are {counts}, expected {want}")
    scores = document["scores"]
    timed = [s for s in scores if "timeAchieved" in s]
    if len(timed) != 3 or len(scores) - len(timed) != 3:
        problems.append(f"three plays and three untimed bests were expected: {len(timed)} timed of {len(scores)}")
    # the play that matches the stored best carries it, so the best is not sent again untimed
    same = [s for s in scores if s["identifier"] == "Oshama Scramble!" and s["difficulty"] == "DX Master" and s["percent"] == 100.9]
    if len(same) != 1 or "timeAchieved" not in same[0] or "judgements" not in same[0]:
        problems.append(f"the best that a timed play already says was sent twice or lost its time: {same}")
    greats = [s for s in scores if s["percent"] == 99.5]
    if len(greats) != 1 or greats[0]["lamp"] != "FULL COMBO+":
        problems.append(f"an all perfect with greats was not moved down a step: {greats}")
    if any(s["percent"] == 101.0 and "timeAchieved" in s for s in scores):
        problems.append("a 101% play with a great in it was written")
    if [s for s in scores if s["percent"] == 101.0 and s["lamp"] != "ALL PERFECT+"]:
        problems.append("101% was written without an all perfect plus")
    if any(s["identifier"] == "Nothing Like It" for s in scores):
        problems.append("a chart the database does not know was written")
    if any("utage" in s["difficulty"].lower() for s in scores):
        problems.append("an Utage chart was written")
    a, history = _fixture()
    body, name, _ = kamaitachi_file(SimpleNamespace(analyzer=a, user_id=USER))
    if not (name.startswith("rasmai-kamaitachi-") and name.endswith(".json") and len(name) == len("rasmai-kamaitachi-20260101-0000.json")):
        problems.append(f"the file name is {name}")
    if not json.loads(body).get("scores"):
        problems.append("the file holds no scores")
    return problems


@check("an AquaNet file is the score list that merges, never the profile that replaces an account; each chart goes by the game's id, and Utage, unknown and undecidable songs are left out")
def _aquanet_file():
    from rasmai.bot.builders import aquanet
    a, _history = _fixture()
    a.play_counts = {("oshamascramble!", "dx", "master"): 7, ("bringiton", "dx", "expert"): -1}
    a.songs[0].fs_status, a.songs[1].fs_status, a.songs[0].dx_score = "FDX+", "SYNC", 2400
    kept, problems = aquanet.dxdata, []
    table = {"music": {"25": "oshamascramble|std", "10025": "oshamascramble|dx", "10111": "bringiton|dx", "10222": "bringiton|dx"},
             "artists": {"10111": "somebody else", "10222": "nobody known"}}
    aquanet.dxdata = lambda: table
    try:
        body, name, counts = aquanet.aquanet_file(SimpleNamespace(analyzer=a, user_id=USER))
        document = json.loads(body)
        rows = document["userMusicList"][0]["userMusicDetailList"]
        if set(document) != {"userMusicList"}:
            problems.append(f"the file carries more than scores, which AquaNet would replace an account with: {sorted(document)}")
        want = [{"musicId": 10025, "level": 3, "playCount": 7, "achievement": 1009000, "comboStatus": 3, "syncStatus": 4, "deluxscoreMax": 2400, "scoreRank": 13, "extNum1": 0},
                {"musicId": 25, "level": 3, "playCount": 1, "achievement": 790000, "comboStatus": 0, "syncStatus": 0, "deluxscoreMax": 0, "scoreRank": 4, "extNum1": 0}]
        if rows != want or counts != {"charts": 2, "skipped": 4}:
            problems.append(f"the scores are {rows}, {counts}")
        # two songs share the title: the artist decides
        table["artists"]["10222"] = a.chart_index.of(a.songs[1]).artist
        rows = aquanet.build_music_list(a)[0]["userMusicList"][0]["userMusicDetailList"]
        shared = {(row["musicId"], row["level"], row["syncStatus"], row["playCount"]) for row in rows if row["musicId"] in (10111, 10222)}
        if table["artists"]["10222"] and shared != {(10222, 2, 0, 1), (10222, 3, 0, 1)}:
            problems.append(f"of two songs with one title, the artist's was not picked: {shared}")
        if not name.startswith("rasmai-aquanet-"):
            problems.append(f"the file name is {name}")
    finally:
        aquanet.dxdata = kept
    return problems


class _Answer:
    def __init__(self, status=200, body=None, raw=None, location=None):
        self.status_code = status
        self._raw = raw if raw is not None else json.dumps(body).encode("utf-8")
        self.headers = {"Location": location} if location else {}
        self.closed = False

    def iter_content(self, size):
        for start in range(0, len(self._raw), size):
            yield self._raw[start:start + size]

    def close(self):
        self.closed = True


def _tachi(pbs, service="site-importer (DIRECT-MANUAL)"):
    """A scores/all answer shaped like the live API's (v3: a chart is keyed by chartID and carries its song), from
    (title, alt titles, difficulty, level, percent, lamp, time) tuples, with a service of its own as an eighth where one is given."""
    songs, charts, rows = [], [], []
    for number, (title, alts, difficulty, level, percent, lamp, when, *made) in enumerate(pbs):
        song = {"id": f"S{number}", "title": title, "altTitles": alts, "artist": "x"}
        songs.append(song)
        charts.append({"game": "maimaidx", "chartID": f"C{number}", "song": song, "difficulty": difficulty, "level": level, "levelNum": 12.0})
        rows.append({"chartID": f"C{number}", "songID": f"S{number}", "userID": 1, "timeAchieved": when, "isPrimary": True,
                     "timeAdded": 1790500000000, "service": made[0] if made else service, "importType": "ir/direct-manual",
                     "scoreData": {"percent": percent, "lamp": lamp, "grade": "SSS", "judgements": {"pcrit": 90, "perfect": 8, "great": 2, "good": 0, "miss": 0},
                                   "optional": {"fast": 1, "slow": 1}}})
    return {"success": True, "description": "Returned scores.", "body": {"scores": rows, "songs": songs, "charts": charts}}


@contextmanager
def _sample():
    """The sample chart database for everything that looks a chart up, and a clean read limiter, for as long as a check runs."""
    from rasmai.bot.builders import charts as charts_package
    from rasmai.scraping import scraper
    from rasmai.security import kamaitachi_limiter
    index = _index()
    kept = scraper.MaimaiRatingAnalyzer, charts_package.shared_index

    def sample():
        made = kept[0]()
        made._chart_index = index
        return made
    scraper.MaimaiRatingAnalyzer, charts_package.shared_index = sample, lambda: index
    kamaitachi_limiter._events.clear()
    try:
        yield index
    finally:
        scraper.MaimaiRatingAnalyzer, charts_package.shared_index = kept
        kamaitachi_limiter._events.clear()


@contextmanager
def _network(*answers):
    """requests.get answering from a list, remembering every address asked; nothing leaves the machine."""
    from rasmai.scraping import kamaitachi
    asked = []
    queue = list(answers)

    def get(url, **kwargs):
        asked.append((url, kwargs))
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    with stub_get(kamaitachi, get):
        yield asked


class _Handler:
    def __init__(self):
        self.sent = []

    def _send_json(self, status, body):
        self.sent.append((status, body))


@contextmanager
def _configured():
    """A client id and secret for the check, whatever this machine's .env holds; nothing here sends them anywhere."""
    from rasmai.scraping import kamaitachi
    kept = kamaitachi.KAMAITACHI_CLIENT_ID, kamaitachi.KAMAITACHI_CLIENT_SECRET
    kamaitachi.KAMAITACHI_CLIENT_ID, kamaitachi.KAMAITACHI_CLIENT_SECRET = "CIcheck", "check-secret"
    try:
        yield
    finally:
        kamaitachi.KAMAITACHI_CLIENT_ID, kamaitachi.KAMAITACHI_CLIENT_SECRET = kept


@contextmanager
def _posting(answer):
    """requests.post answering with `answer`, remembering what was sent."""
    from unittest.mock import patch

    from rasmai.scraping import kamaitachi
    sent = []

    def post(url, **kwargs):
        sent.append((url, kwargs))
        if isinstance(answer, Exception):
            raise answer
        return answer

    with patch.object(kamaitachi.requests, "post", post):
        yield sent


class _Posted:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def _connect(user, username="someone", key="check-key", state=None, signed_in=...):
    """Finish a link the way the site's callback does, with Kamaitachi's side of the code exchange stood in for.

    The browser it comes back to is signed in as `user` unless `signed_in` names someone else, or is None for nobody.
    """
    from rasmai.scraping import kamaitachi
    from rasmai.storage.db import issue_kamaitachi_state
    from rasmai.web.dashboard import routes
    handler = _Handler()
    kept = kamaitachi.exchange_code
    kamaitachi.exchange_code = lambda code: (username, key)
    try:
        with _configured():
            routes.kamaitachi_callback(handler, {"code": "c0de", "state": issue_kamaitachi_state(user) if state is None else state},
                                       None if signed_in is None else {"id": user if signed_in is ... else signed_in})
    finally:
        kamaitachi.exchange_code = kept
    return handler.sent[0]


@check("a Kamaitachi profile is read with a checked username, one host, no redirects and a size limit")
def _client():
    import requests
    from rasmai.scraping import kamaitachi
    from rasmai.scraping.kamaitachi import KamaitachiError, fetch_scores

    problems = []

    def kind(*answers, name="someone"):
        with _network(*answers) as asked:
            try:
                fetch_scores(name)
            except KamaitachiError as error:
                return error.kind, str(error), asked
            return "fine", "", asked

    with _network(_Answer(body=_tachi([]))) as asked:
        for bad in ("", "a", "has space", "../x", "x" * 31, "a/b", "a?b", "名前です", None, 5):
            try:
                fetch_scores(bad)
                problems.append(f"{bad!r} was accepted as a username")
            except KamaitachiError:
                pass
        if asked:
            problems.append(f"a refused username still made a request: {asked}")
    result, _, asked = kind(_Answer(body=_tachi([("a", [], "Master", "12", 99.0, "CLEAR", None)])), name="Some_One-9")
    if result != "fine":
        problems.append(f"a good answer was refused: {result}")
    if not asked or not all(url == "https://kamai.tachi.ac/api/v1/users/Some_One-9/games/maimaidx/scores/all" for url, _ in asked):
        problems.append(f"the request did not go to the fixed host with the name in place: {asked}")
    for url, kwargs in asked:
        if kwargs.get("allow_redirects") is not False or not kwargs.get("timeout") or "User-Agent" not in kwargs.get("headers", {}):
            problems.append(f"the request is missing redirects off, a timeout or an agent: {kwargs}")
    if kind(_Answer(404, {"success": False, "description": "The user nobody does not exist."}))[0] != "no_such_user":
        problems.append("an unknown user was not reported as such")
    said = kind(_Answer(404, {"success": False, "description": "The user someone has not played maimaidx"}))
    if said[0] != "kamaitachi" or "no maimai DX scores" not in said[1]:
        problems.append(f"a profile without maimai DX was not told clearly: {said[:2]}")
    other = kind(_Answer(404, {"success": False, "description": "Endpoint not found"}))
    if other[0] != "kamaitachi" or len(other[2]) != 1:
        problems.append(f"a missing route should be one request and then a plain error: {other}")
    if kind(_Answer(302, {}, location="https://evil.example/"))[0] != "kamaitachi":
        problems.append("a redirect was followed or ignored")
    if kind(_Answer(200, raw=b"<html>not json"))[0] != "kamaitachi":
        problems.append("something that is not JSON was accepted")
    if kind(_Answer(200, {"success": False, "description": "no"}))[0] != "kamaitachi":
        problems.append("success: false was accepted")
    if kind(_Answer(500, {"success": False, "description": "boom"}))[0] != "kamaitachi":
        problems.append("a server error was accepted")
    if kind(requests.ConnectionError("down"))[0] != "kamaitachi":
        problems.append("a connection error was not reported")
    kept = kamaitachi.MAX_BYTES
    kamaitachi.MAX_BYTES = 100
    try:
        if kind(_Answer(200, {"success": True, "body": {"pbs": ["x" * 500]}}))[0] != "kamaitachi":
            problems.append("an answer past the size limit was read")
    finally:
        kamaitachi.MAX_BYTES = kept
    return problems


@check("personal bests from Kamaitachi are matched by title or other name, kept only when they beat what is stored, and counted")
def _import():
    from rasmai.scraping.kamaitachi import score_rows
    from rasmai.storage.db import best_recorded_scores, load_chart_scores, record_chart_scores
    from rasmai.web.dashboard.imports import record_pbs

    problems = []
    index = _index()
    a = _analyzer(index, [])
    body = _tachi([
        ("Oshama Scramble!", [], "DX Master", "13", 100.9, "ALL PERFECT", 1790458048000),
        ("Bring it on!!", ["bring it on"], "DX Expert", "10", 98.0, "FULL COMBO", None),       # by another name, and no time
        ("Never Heard Of It", [], "DX Master", "13", 99.0, "CLEAR", None),
        ("Oshama Scramble!", [], "Master", "12", 79.0, "FAILED", 1790458048000),
        ("Oshama Scramble!", [], "WORLD'S END", "?", 90.0, "CLEAR", None),
    ])["body"]
    body["scores"].append({"chartID": "nope", "scoreData": "broken"})
    body["scores"].append("not even a dict")
    rows = score_rows(body)
    if len(rows) != 4:
        problems.append(f"{len(rows)} readable bests, expected 4 (a world's end chart and two broken rows are unreadable)")
    first = rows[0] if rows else {}
    if (first.get("type"), first.get("tier"), first.get("fc"), first.get("percent")) != ("dx", "master", "AP", 100.9):
        problems.append(f"the first best was read wrong: {first}")
    with _scratch():
        record_chart_scores(USER, [("bringiton|dx|expert", "2026-09-01T10:00:00+09:00", 99.9, 2800, "FC", "", "best")])
        result = record_pbs(USER, rows, len(body["scores"]), a, index)
        # the Oshama dx play and the std master play are new, the Bring it on best is worse than the stored 99.9, the unknown title found nothing
        want = {"bests": 0, "plays": 2, "unmatched": 4, "seen": 7}
        if result != want:
            problems.append(f"the import counted {result}, expected {want}")
        kept = best_recorded_scores(USER)
        if kept.get("bringiton|dx|expert") != 99.9:
            problems.append(f"a worse score replaced the stored one: {kept}")
        if kept.get("oshamascramble!|dx|master") != 100.9 or kept.get("oshamascramble!|std|master") != 79.0:
            problems.append(f"the scores were not stored under the names maimai DX NET gives: {sorted(kept)}")
        again = record_pbs(USER, rows, len(body["scores"]), a, index)
        if again["bests"] or again["plays"]:
            problems.append(f"importing the same profile twice added something: {again}")
        stored = load_chart_scores(USER, ["oshamascramble!|dx|master"])
        if len(stored) != 1 or stored[0]["fc"] != "AP" or stored[0]["source"] != "play" or stored[0]["dx_score"] != 3 * 90 + 2 * 8 + 2:
            problems.append(f"the play was stored with the wrong lamp, kind or dx score: {stored}")
        fresh = record_pbs("100000000000000002", rows[1:2], 1, a, index)
        if fresh["bests"] != 1 or fresh["plays"] != 0:
            problems.append(f"a best with no time should be stored as a best: {fresh}")
    return problems


@check("exporting for Kamaitachi and importing the file back gives the same bests")
def _round_trip():
    from rasmai.scraping.kamaitachi import score_rows
    from rasmai.storage.db import best_recorded_scores
    from rasmai.web.dashboard.imports import record_pbs

    problems = []
    a, history = _fixture()
    document, _ = _fixed_document()
    # what Kamaitachi would hold: one best per chart, the highest percent, with the lamp that goes with it
    best = {}
    for score in document["scores"]:
        key = (score["identifier"], score["difficulty"])
        if key not in best or score["percent"] > best[key]["percent"]:
            best[key] = score
    pbs = [(title, [], difficulty, "13", s["percent"], s["lamp"], s.get("timeAchieved")) for (title, difficulty), s in best.items()]
    body = _tachi(pbs)["body"]
    with _scratch():
        result = record_pbs(USER, score_rows(body), len(body["scores"]), a, a.chart_index)
        kept = best_recorded_scores(USER)
    want = {"oshamascramble!|dx|master": 100.9, "oshamascramble!|std|master": 79.0, "bringiton|dx|expert": 98.5, "bringiton|dx|master": 101.0}
    if kept != want:
        problems.append(f"the bests that came back are {kept}, not {want}")
    if result["unmatched"] or result["seen"] != len(pbs):
        problems.append(f"something did not match on the way back: {result}")
    return problems


@check("a keyed read goes to users/me with the key, a refused key asks to connect again, and the code exchange sends the "
       "client's secret and callback without following a redirect")
def _keyed_client():
    import requests
    from rasmai.scraping import kamaitachi
    from rasmai.scraping.kamaitachi import KamaitachiError, exchange_code, fetch_scores

    problems = []
    with _network(_Answer(body=_tachi([]))) as asked:
        fetch_scores("ignored", "the-key")
    url, kwargs = asked[0]
    if url != "https://kamai.tachi.ac/api/v1/users/me/games/maimaidx/scores/all" or kwargs["headers"].get("Authorization") != "Bearer the-key":
        problems.append(f"a keyed read did not go to users/me with the key: {url} {kwargs['headers'].get('Authorization')}")
    with _network(_Answer(body=_tachi([]))) as asked:
        fetch_scores("someone")
    if "Authorization" in asked[0][1]["headers"]:
        problems.append("a read by name sent a key")
    for status in (401, 403):
        with _network(_Answer(status, {"success": False, "description": "Invalid token."})):
            try:
                fetch_scores("", "revoked")
                problems.append(f"a {status} was taken as a read")
            except KamaitachiError as error:
                if error.kind != "relink" or "/login region:Kamaitachi" not in str(error):
                    problems.append(f"a {status} on a keyed read did not ask to connect again: {error.kind} {error}")

    me = _Answer(body={"success": True, "body": {"id": 7, "username": "Some_One"}})
    with _configured(), _network(me) as asked, _posting(_Posted(200, {"success": True, "body": {"userID": 7, "token": "new-key"}})) as posted:
        got = exchange_code("the-code")
    sent = posted[0][1] if posted else {}
    if got != ("Some_One", "new-key"):
        problems.append(f"the exchange gave {got}")
    if not posted or posted[0][0] != "https://kamai.tachi.ac/api/v1/oauth/token" or sent.get("allow_redirects") is not False or not sent.get("timeout") \
            or sent.get("json") != {"client_id": "CIcheck", "client_secret": "check-secret", "grant_type": "authorization_code",
                                    "redirect_uri": kamaitachi.CALLBACK, "code": "the-code"}:
        problems.append("the code was not traded with the client's own details at the fixed address")
    if not kamaitachi.CALLBACK.endswith("/auth/kamaitachi/callback/"):
        problems.append(f"the registered address is {kamaitachi.CALLBACK}, not the site's callback with its trailing slash")
    if not asked or asked[0][0] != "https://kamai.tachi.ac/api/v1/users/me" or asked[0][1]["headers"].get("Authorization") != "Bearer new-key":
        problems.append("users/me was not asked with the new key")
    for answer in (_Posted(400, {"success": False, "description": "Invalid code."}), _Posted(200, {"success": True, "body": {}}),
                   _Posted(200, ["not", "a", "dict"]), requests.ConnectionError("down")):
        with _configured(), _network(me), _posting(answer):
            try:
                exchange_code("the-code")
                problems.append(f"{answer!r} gave a key")
            except KamaitachiError as error:
                if error.kind != "kamaitachi":
                    problems.append(f"{answer!r} raised {error.kind}")
    with _posting(_Posted(200, {"success": True, "body": {"token": "k"}})) as posted:
        for bad in ("", None, "x" * 513, 5):
            try:
                exchange_code(bad)
                problems.append(f"{bad!r} was sent as a code")
            except KamaitachiError:
                pass
        if posted:
            problems.append("a refused code still reached Kamaitachi")
    with _configured():
        url = kamaitachi.authorize_url("st4te")
    if url != "https://kamai.tachi.ac/oauth/request-auth?clientID=CIcheck&context=st4te":
        problems.append(f"the approval link is {url}")
    return problems


@check("connecting Kamaitachi hands out a single-use link that expires, the callback refuses a state it did not issue, stores the key "
       "sealed, and limits how often a profile is read")
def _routes():
    from datetime import datetime, timedelta

    from rasmai.bot.builders import charts as charts_package
    from rasmai.scraping import kamaitachi
    from rasmai.security import kamaitachi_limiter
    from rasmai.storage.db import issue_kamaitachi_state, kamaitachi_key, upsert_connected_account
    from rasmai.web.dashboard import routes

    problems = []
    if "/internal/me/kamaitachi" not in routes.DOWNLOADS or "/internal/me/kamaitachi/connect" not in routes.WRITES:
        problems.append("the download or the connect link is not in the route tables")

    def connect_link(user):
        handler = _Handler()
        routes.handle_post(handler, "/internal/me/kamaitachi/connect", {"id": user}, None)
        return handler.sent[0]

    index = _index()
    kept = charts_package.shared_index, kamaitachi.KAMAITACHI_CLIENT_ID
    charts_package.shared_index = lambda: index
    kamaitachi_limiter._events.clear()
    profile = _tachi([("Oshama Scramble!", [], "DX Master", "13", 100.9, "ALL PERFECT", None)])
    try:
        with _scratch() as store:
            upsert_connected_account(USER, "intl", "cookie://" + "a" * 64, {"name": "Someone", "rating": 12000})
            kamaitachi.KAMAITACHI_CLIENT_ID = ""
            if connect_link(USER) != (503, {"ok": False, "error": "kamaitachi_unconfigured"}):
                problems.append("an instance with no client handed out a link")
            kamaitachi.KAMAITACHI_CLIENT_ID = kept[1]
            with _configured():
                status, body = connect_link(USER)
            state = body.get("url", "").partition("&context=")[2]
            if status != 200 or not body.get("url", "").startswith("https://kamai.tachi.ac/oauth/request-auth?clientID=CIcheck&context=") or len(state) < 20:
                problems.append(f"the connect link answered {status} {body}")
            with _network(_Answer(body=profile)) as asked:
                for bad in ("", "not-issued-by-us-0000000000", ["x"], 5):
                    if _connect(USER, state=bad) != (400, {"ok": False, "error": "expired"}):
                        problems.append(f"the state {bad!r} was accepted")
                if _connect(USER, state=state, signed_in=None) != (400, {"ok": False, "error": "sign_in"}):
                    problems.append("a link opened with nobody signed in was not sent to sign in")
                if _connect(USER, state=state, signed_in="100000000000000009") != (400, {"ok": False, "error": "expired"}):
                    problems.append("a link opened by someone else signed in was taken")
                if asked:
                    problems.append("a refused state still read Kamaitachi")
                status, body = _connect(USER, state=state)      # those refusals left it for its owner
                if (status, body) != (200, {"ok": True, "username": "someone", "bests": 1, "plays": 0, "unmatched": 0, "seen": 1}):
                    problems.append(f"a good link answered {status} {body}")
                if _connect(USER, state=state) != (400, {"ok": False, "error": "expired"}):
                    problems.append("a state was used twice")
            if not asked or asked[0][1]["headers"].get("Authorization") != "Bearer check-key":
                problems.append("the profile was not read with the key just given")
            connection = store.get_database_connection()
            sealed = connection.execute("SELECT kamaitachi_key FROM connected_accounts WHERE user_id = ?", (USER,)).fetchone()[0]
            old = issue_kamaitachi_state(USER)
            connection.execute("UPDATE kamaitachi_states SET created_at = ?", ((datetime.now() - timedelta(minutes=11)).isoformat(),))
            connection.commit()
            connection.close()
            if "check-key" in sealed or kamaitachi_key(USER) != "check-key":
                problems.append("the key is stored in the clear, or does not open again")
            if _connect(USER, state=old) != (400, {"ok": False, "error": "expired"}):
                problems.append("a state older than ten minutes was accepted")
            with _network(_Answer(500, {"success": False})):
                status, body = _connect(USER)
            if status != 502 or body.get("error") != "kamaitachi" or not body.get("message"):
                problems.append(f"a Kamaitachi failure was not a 502 with a message: {status} {body}")
            with _network(_Answer(body=_tachi([]))):
                status, body = _connect(USER)
            if status != 502 or "no maimai DX scores" not in body.get("message", ""):
                problems.append(f"a profile with no scores was not told clearly: {status} {body}")
            kamaitachi_limiter._events.clear()
            for _ in range(5):
                kamaitachi_limiter.allow(USER)
            with _network(_Answer(body=profile)) as asked:
                status, body = _connect(USER)
                if status != 429 or asked:
                    problems.append(f"the sixth read in a quarter hour was not limited: {status} {body}")
                if _connect("100000000000000009")[0] == 429:
                    problems.append("one person's reads used up another's")
    finally:
        charts_package.shared_index, kamaitachi.KAMAITACHI_CLIENT_ID = kept
        kamaitachi_limiter._events.clear()
    return problems


@check("a connected Kamaitachi profile can be all an account has, with its bests the stored scores and the rating and nothing reading maimai DX NET, "
       "or be followed beside a working maimai sign-in, which it never replaces; an expired sign-in is given up for it with every stored score kept")
def _link():
    from datetime import timedelta

    from rasmai.bot.builders import charts as charts_package
    from rasmai.bot.state.snapshots import CHART_FIELDS, analyzer_from_snapshot, snapshot_charts
    from rasmai.scraping import scraper
    from rasmai.scraping.kamaitachi import REGION, KamaitachiError
    from rasmai.security import kamaitachi_limiter
    from rasmai.storage.db import (best_recorded_scores, get_connected_account, kamaitachi_key, mark_session_expired, quiet_reads_due, set_user_settings,
                                   upsert_connected_account)
    from rasmai.storage.db import record_chart_scores as store_scores
    from rasmai.storage.db.cohort import cohort_accounts
    from rasmai.web.dashboard import imports, routes

    problems = []
    if "/internal/me/kamaitachi/unfollow" not in routes.WRITES:
        problems.append("the way to stop following is not in the route table")
    index = _index()
    kept, kept_index = scraper.MaimaiRatingAnalyzer, charts_package.shared_index
    # the builder makes its own scraper, which here must stand on the sample chart database rather than the machine's; a
    # followed profile with no analysis held matches against the shared index, which is empty where no chart database is cached
    def sample():
        made = kept()
        made._chart_index = index
        return made
    scraper.MaimaiRatingAnalyzer, charts_package.shared_index = sample, lambda: index
    kamaitachi_limiter._events.clear()

    def post(user, payload, what):
        handler = _Handler()
        with _configured():
            routes.handle_post(handler, f"/internal/me/kamaitachi/{what}", {"id": user}, payload)
        return handler.sent[0]
    profile = _tachi([
        ("Oshama Scramble!", [], "DX Master", "13", 100.5, "FULL COMBO", 1790458048000),
        ("Oshama Scramble!", [], "DX Master", "13", 99.0, "CLEAR", None),              # the same chart, worse: the better one is the best
        ("Bring it on!!", ["bring it on"], "DX Expert", "10", 98.0, "FULL COMBO", None),
        ("Never Heard Of It", [], "DX Master", "13", 99.0, "CLEAR", None),
    ])
    try:
        with _scratch() as store:
            other, gone = "100000000000000002", "100000000000000005"
            connection = store.get_database_connection()
            with connection:
                # signed in on the site with nothing linked yet; `gone` is a session whose account was deleted, so it has no row at all
                connection.executemany("INSERT INTO people (user_id, created_at, terms_version, terms_accepted_at) VALUES (?, ?, ?, ?)",
                                       [(who, "2026-11-01T00:00:00", "2026-10-27", "2026-11-01T00:00:00") for who in (USER, other)])
            connection.close()
            if post(gone, None, "connect") != (404, {"ok": False, "error": "not_found"}) or get_connected_account(gone) is not None:
                problems.append("a session that outlived its account was handed a link that would make the account again")
            # somebody with no maimai account, which is who this is for
            with _network(_Answer(body=profile)):
                status, body = _connect(USER)
            if status != 200 or not body.get("ok") or body.get("seen") != 4 or body.get("unmatched") != 1:
                problems.append(f"linking a profile answered {status} {body}")
            account = get_connected_account(USER) or {}
            charts = {(c["name"], c["chart_type"], c["difficulty_type"]): c for c in snapshot_charts(account.get("latestSnapshot"))}
            rating = int((account.get("officialProfile") or {}).get("rating") or 0)
            if account.get("region") != REGION or account.get("token") or account.get("kamaitachi") != "someone" or kamaitachi_key(USER) != "check-key" \
                    or (account.get("officialProfile") or {}).get("name") != "someone":
                problems.append(f"the account is not kept under kamaitachi, with no sign-in, following the profile: {account.get('region')!r}, "
                                f"token {bool(account.get('token'))}, follows {account.get('kamaitachi')!r}")
            best = charts.get(("OshamaScramble!", "dx", "master")) or {}
            if len(charts) != 2 or best.get("accuracy") != 100.5 or best.get("fc_status") != "FC" or not best.get("rating"):
                problems.append(f"the stored scores are not the profile's bests, one a chart: {sorted(charts)}, {best}")
            if not rating or rating != sum(int(c["rating"]) for c in charts.values()):
                problems.append(f"the rating {rating} is not the best 50 of what the profile holds")
            # rebuilt from the store it is analysed as the international game, and nothing signs in to maimai for it
            rebuilt = analyzer_from_snapshot(USER, account)
            if rebuilt is None or rebuilt.region != "intl" or len(rebuilt.songs) != 2:
                problems.append("the stored copy does not rebuild as an analysis of the international game")
            set_user_settings(USER, {"history": True})
            if any(row["userId"] == USER for row in quiet_reads_due(timedelta(0))):
                problems.append("the daily maimai read would try to sign in for an account that has no sign-in")
            # reading it again keeps the account and adds nothing twice
            with _network(_Answer(body=profile)):
                _cached, again = imports.kamaitachi_account(USER)       # no name given: the profile it follows
            if again["bests"] or again["plays"] or (get_connected_account(USER) or {}).get("region") != REGION:
                problems.append(f"reading the profile again added {again} or changed the account")
            with _network(_Answer(401, {"success": False, "description": "Invalid token."})):
                try:
                    imports.kamaitachi_account(USER)
                    problems.append("a revoked key was taken as a read")
                except KamaitachiError as error:
                    if error.kind != "relink" or kamaitachi_key(USER) or not (get_connected_account(USER) or {}).get("kamaitachi"):
                        problems.append("a revoked key was kept, or cost the followed profile, so the dashboard still shows it connected")
            with _network(_Answer(body=profile)):
                _connect(USER)
            # a profile that is gone leaves what is stored, and one with nothing to match links nobody
            with _network(_Answer(404, {"success": False, "description": "The user someone does not exist."})):
                if _connect(USER)[0] != 502 or not snapshot_charts((get_connected_account(USER) or {}).get("latestSnapshot")):
                    problems.append("a profile that no longer exists was not refused, or cost the stored scores")
            with _network(_Answer(body=_tachi([("Never Heard Of It", [], "DX Master", "13", 99.0, "CLEAR", None)]))):
                status, body = _connect(other)
            if status != 502 or get_connected_account(other) is not None:
                problems.append(f"a profile with no chart Rasmai knows linked an account: {status} {body}")
            if post(USER, None, "unfollow") != (409, {"ok": False, "error": "only_link"}) or (get_connected_account(USER) or {}).get("kamaitachi") != "someone":
                problems.append("an account with nothing but the profile was allowed to stop following it")
            # beside a working maimai sign-in the profile is followed, not swapped in: the sign-in stays and the bests join the history
            linked = "100000000000000003"
            upsert_connected_account(linked, "intl", "cookie://" + "a" * 64, {"name": "Real", "rating": 12000})
            with _network(_Answer(body=profile)):
                status, body = _connect(linked)
            held = get_connected_account(linked) or {}
            if status != 200 or held.get("region") != "intl" or not held.get("token") or held.get("kamaitachi") != "someone" \
                    or (held.get("officialProfile") or {}).get("name") != "Real" or best_recorded_scores(linked).get("oshamascramble!|dx|master") != 100.5:
                problems.append(f"following a profile beside a maimai sign-in answered {status} {body}, or cost the sign-in, or kept no scores")
            with _network(_Answer(body=profile)) as asked:
                imports.merge_followed(linked)          # what a refresh does after reading maimai
            if len(asked) != 1 or asked[0][1]["headers"].get("Authorization") != "Bearer check-key" or not (get_connected_account(linked) or {}).get("token"):
                problems.append("a refresh did not read the followed profile once, or it cost the sign-in")
            with _network(_Answer(500, {"success": False})):
                imports.merge_followed(linked)          # Kamaitachi down: the refresh that called this goes on
            if post(linked, None, "unfollow") != (200, {"ok": True}) or (get_connected_account(linked) or {}).get("kamaitachi") or kamaitachi_key(linked):
                problems.append("a maimai account could not stop following its profile")
            # a sign-in that expired is given up for the profile: no deletion clock, the region and every stored score kept, each chart at its better score
            expired = "100000000000000004"
            stored = {"fields": list(CHART_FIELDS), "recordedAt": "2026-11-01T10:00:00", "charts": [
                ["OshamaScramble!", "dx", "master", 99.0, 280, "13", 13.0, "", "", False, 0],       # the profile has it better
                ["Bringiton", "dx", "master", 97.0, 240, "12+", 12.5, "FC", "", False, 0],          # only maimai had this one
            ]}
            upsert_connected_account(expired, "jp", "segaid://x", {"name": "ＥＸＰ", "rating": 14000}, stored)
            mark_session_expired(expired)
            with _network(_Answer(body=profile)):
                status, body = _connect(expired)
            held = get_connected_account(expired) or {}
            kept_charts = {(c["name"], c["difficulty_type"]): c["accuracy"] for c in snapshot_charts(held.get("latestSnapshot"))}
            if status != 200 or held.get("token") or held.get("sessionExpired") or held.get("region") != "jp" or held.get("kamaitachi") != "someone":
                problems.append(f"an expired account did not switch to its profile cleanly: {status} {body}, token {bool(held.get('token'))}, "
                                f"expired {held.get('sessionExpired')!r}, region {held.get('region')!r}")
            if kept_charts != {("OshamaScramble!", "master"): 100.5, ("Bringiton", "master"): 97.0, ("Bringiton", "expert"): 98.0}:
                problems.append(f"switching over did not keep the better score of each chart, or lost one maimai had: {kept_charts}")
            if (held.get("officialProfile") or {}).get("name") != "ＥＸＰ":
                problems.append("switching over renamed the player after the profile")
            # the one score maimai DX NET showed for the account with a sign-in; the rest of what it holds is the profile's
            store_scores(linked, [("bringiton|dx|expert", "2026-09-01T10:00:00+09:00", 99.9, 2800, "FC", "", "best")])
            counted = {row[0]: row[2] for row in cohort_accounts()}
            if USER in counted or expired in counted or counted.get(linked) != {"bringiton|dx|expert": 99.9}:
                problems.append(f"an account with no sign-in is counted in the cohort, or one with a sign-in is not counted by what maimai showed alone: {counted}")
    finally:
        scraper.MaimaiRatingAnalyzer, charts_package.shared_index = kept, kept_index
        kamaitachi_limiter._events.clear()
    return problems


@check("the Kamaitachi /login card warns its link is personal, turns into Connected or a direct message when the link lands, and raises "
       "nothing when neither works; an account shows whether it has a key, never the key")
def _card():
    import asyncio, re
    from datetime import datetime, timedelta

    import discord

    from rasmai.bot.ui import login
    from rasmai.bot.ui.formatting import build_kamaitachi_card
    from rasmai.storage.db import follow_kamaitachi, get_connected_account
    from rasmai.web.dashboard import routes

    problems = []
    card = build_kamaitachi_card(datetime.now())
    # the warning's bold name over its line, as an embed field had it
    if not re.search(r"to yourself\*\*\n[^\n]*signed in to the site as you", card_text(card)):
        problems.append("the card no longer says to keep the link private")
    gone = discord.HTTPException(SimpleNamespace(status=404, reason="Not Found"), "gone")
    counts = {"bests": 2, "plays": 1, "unmatched": 0, "seen": 9}

    class Card:
        def __init__(self, editable, messages):
            self.edits, self.sent, self.user = [], [], SimpleNamespace(send=self.send)
            self.editable, self.messages = editable, messages

        async def edit_original_response(self, **kwargs):
            if not self.editable:
                raise gone
            self.edits.append(kwargs)

        async def send(self, **kwargs):
            if not self.messages:
                raise gone
            self.sent.append(kwargs)

    def land(editable, messages, age=timedelta(0)):
        made = Card(editable, messages)
        login._kamaitachi_cards[USER] = (made, datetime.now() - age)
        asyncio.run(login.kamaitachi_linked(USER, "some_one", counts))
        return made
    try:
        made = land(True, True)
        said = card_text(made.edits[0].get("view")) if made.edits else ""
        if made.sent or "Connected" not in said or "some\\_one" not in said or "**9**" not in said or "**3**" not in said \
                or card_controls(made.edits[0].get("view")):
            problems.append(f"a landed link did not turn the card into Connected: {said!r}")
        made = land(False, True)
        if len(made.sent) != 1:
            problems.append("a dismissed card was not followed by a direct message")
        land(False, False)
        if USER in login._kamaitachi_cards:
            problems.append("a card was kept after its link landed")
        made = land(True, True, timedelta(minutes=11))
        if made.edits or made.sent:
            problems.append("a card older than its link answered for a later one")
        login._kamaitachi_cards.clear()
        routes._tell_discord(USER, "someone", counts)
        with _scratch():
            follow_kamaitachi(USER, "someone", "kamaitachi")
            named = get_connected_account(USER)
            follow_kamaitachi(USER, "someone", "kamaitachi", "check-key")
            keyed = get_connected_account(USER)
        if named.get("kamaitachiKeyed") is not False or keyed.get("kamaitachiKeyed") is not True or "check-key" in repr(keyed):
            problems.append("an account does not say whether its profile has a key, or says the key")
    finally:
        login._kamaitachi_cards.clear()
    return problems


MIXED = [("Oshama Scramble!", [], "DX Master", "13", 99.0, "CLEAR", 1790458048000),                       # from maimai DX NET
         ("Oshama Scramble!", [], "DX Master", "13", 100.5, "FULL COMBO", 1790458148000, "MYT"),
         ("Bring it on!!", ["bring it on"], "DX Expert", "10", 98.0, "FULL COMBO", None, "MYT"),
         ("Bring it on!!", ["bring it on"], "DX Master", "12+", 97.0, "CLEAR", None, "Homebrew (BATCH-MANUAL)")]     # a tool nobody knows


def _stored(user):
    """Every score row the account holds, as it stands."""
    from rasmai.storage.db import get_database_connection
    connection = get_database_connection()
    try:
        return {tuple(row) for row in connection.execute("SELECT chart_key, played_at, achievement, source, imported, server, third_party "
                                                         "FROM chart_scores WHERE user_id = ?", (user,))}
    finally:
        connection.close()


@check("a private server score stays out of the bests, the history, the count and the cohort of a player signed in to maimai, moves only what an "
       "unplayed chart is predicted at, and never stops a later official best from being recorded")
def _kept_apart():
    from rasmai.bot.state.snapshots import record_scores
    from rasmai.storage.db import (best_recorded_scores, count_play_history, home_server, load_chart_scores, load_play_history, record_chart_scores,
                                   score_servers, scores_elsewhere, server_bests, upsert_connected_account)
    from rasmai.storage.db.cohort import cohort_accounts

    problems = []
    dx, expert = "oshamascramble!|dx|master", "bringiton|dx|expert"
    with _scratch(), _sample() as index:
        upsert_connected_account(USER, "intl", "cookie://" + "a" * 64, {"name": "Real", "rating": 12000})
        record_chart_scores(USER, [(dx, "2026-09-01T10:00:00+09:00", 98.5, 1, "", "", "play")])
        with _network(_Answer(body=_tachi(MIXED))):
            _connect(USER)
        if best_recorded_scores(USER) != {dx: 99.0}:
            problems.append(f"the official bests are {best_recorded_scores(USER)}, not the one maimai DX NET knows")
        if {row["achievement"] for row in load_play_history(USER)} != {98.5, 99.0} or count_play_history(USER) != 2 \
                or {row["achievement"] for row in load_chart_scores(USER, [dx])} != {98.5, 99.0}:
            problems.append("a private server play is in the official history")
        if {chart: best["achievement"] for chart, best in server_bests(USER, "Mythos").items()} != {dx: 100.5, expert: 98.0}:
            problems.append(f"the Mythos scores were not all kept: {server_bests(USER, 'Mythos')}")
        if [(row["server"], row["official"]) for row in score_servers(USER)] != [("Mythos", False), ("DX NET importer", True), ("Homebrew", False)]:
            problems.append(f"the sources were sorted wrong for somebody signed in: {score_servers(USER)}")
        if home_server(USER) or [(row["server"], row["best"]) for row in scores_elsewhere(USER, "Mythos", [dx])] != [("", 99.0)]:
            problems.append("official is not the home of a signed-in player, or is missing from what a Mythos view sees elsewhere")
        if {row[0]: row[2] for row in cohort_accounts()}.get(USER) != {dx: 98.5}:
            problems.append("the cohort counts a score maimai DX NET never showed")

        a = _analyzer(index, [("OshamaScramble!", "dx", "master", 99.0, "", "13")])
        key = ("bring it on", "dx", "expert")
        alone = a.build_profile().first_pass(10.0, "expert", key)
        a.user_id = USER
        helped = a.build_profile()
        if a.play_profile.elsewhere.get(key) != 98.0 or helped.first_pass(10.0, "expert", key) != helped.chart_expectation(key, 10.0, 98.0) \
                or helped.first_pass(10.0, "expert", key) == alone:
            problems.append(f"a chart played on Mythos is still predicted as a first run: {alone} {helped.first_pass(10.0, 'expert', key)}")
        if [song.accuracy for song in a.songs] != [99.0]:
            problems.append("a private server score reached the songs the best 50 is made of")

        # better than the official best, worse than Mythos: before servers were told apart this one was dropped
        a.songs[0].accuracy = 99.7
        record_scores(USER, a)
        if best_recorded_scores(USER).get(dx) != 99.7:
            problems.append("an official best under the Mythos one was not recorded")
    return problems


@check("the model learns from every server with each chart counted once at its best, while the scores, the best 50 and the hardest S stay the "
       "official ones, and an old play is never predicted from a score made elsewhere")
def _learnt_from_both():
    from rasmai.engine import analysis, insights

    problems = []
    index = _index()
    dx, expert, easy = ("oshama scramble!", "dx", "master"), ("bring it on!!", "dx", "expert"), ("bring it on!!", "dx", "master")
    official = [("Oshama Scramble!", "dx", "master", 96.0, "", "13"), ("Bring it on!!", "dx", "expert", 98.5, "", "10")]

    def built(elsewhere, songs=official):
        a = _analyzer(index, songs)
        a._elsewhere = lambda: elsewhere
        a.generate_recommendations()
        return a

    alone = built({})
    # the better score on one chart, a worse one on another, and a chart only played there, under both spellings of its title
    both = built({dx: 100.5, ("oshamascramble!", "dx", "master"): 100.5, expert: 90.0, easy: 99.0, ("bringiton", "dx", "master"): 99.0})
    constant = index.get(dx).constant
    if both.play_profile.sample_size != 3:
        problems.append(f"three charts across two servers were counted as {both.play_profile.sample_size}")
    if [song.accuracy for song in both.songs] != [96.0, 98.5] or both.best50.total != alone.best50.total:
        problems.append("a score from another server reached the official scores or the best 50")
    if (both.play_profile.hardest_s, both.play_profile.played_ceiling) != (alone.play_profile.hardest_s, alone.play_profile.played_ceiling):
        problems.append(f"the hardest S or the hardest chart played moved: {both.play_profile.hardest_s} {both.play_profile.played_ceiling}")
    if both.play_profile.chart_expectation(dx, constant, 96.0) != both.play_profile.chart_expectation(dx, constant, 100.5) \
            or both.play_profile.chart_expectation(dx, constant, 96.0)[0] <= alone.play_profile.chart_expectation(dx, constant, 96.0)[0]:
        problems.append("a chart played better on another server is still predicted from the official score alone")
    if both.play_profile.best_anywhere(expert, 98.5) != 98.5:
        problems.append("a worse score from another server replaced the official one")
    before, after = ([(pick.current_accuracy, pick.target_accuracy, pick.feasibility) for pick in a.recommendations
                      if pick.song == "Oshama Scramble!" and not pick.is_unplayed] for a in (alone, both))
    if len(before) != 1 or len(after) != 1 or after[0][0] != 96.0 or after[0][1] <= before[0][1] or after[0][2] <= before[0][2]:
        problems.append(f"the pick does not start at the official score and aim higher for what was reached elsewhere: {before} {after}")
    if not built({dx: 100.5, expert: 98.0, easy: 99.0}, []).play_profile.sample_size:
        problems.append("somebody with scores only on another server is still a blank page on the official one")

    # a chart only played there, and its play, under the spelling both are stored in: one chart to the traits, not two
    from rasmai.engine.insights import traits
    a = _analyzer(index, official[:1])
    a.recorded_plays = [{"key": "bringiton|dx|expert", "played_at": TIME, "achievement": 97.0, "best_before": 0.0}]
    with _scratch():
        from rasmai.storage.db import record_chart_scores
        a.user_id = USER
        record_chart_scores(USER, [("bringiton|dx|expert", TIME, 97.0, 1, "", "", "play")], imported=True, server="Mythos", third_party=True)
        read, found = traits._trait_observations, []
        traits._trait_observations = lambda *args: found.append(read(*args)) or found[-1]
        try:
            a.build_profile()
        finally:
            traits._trait_observations = read
    if {row["key"][0] for row in found[-1]} != {"oshama scramble!", "bringiton"}:
        problems.append(f"a chart and its play are two charts to the traits: {sorted({row['key'][0] for row in found[-1]})}")

    seen, real = [], insights.calibrate
    insights.calibrate = lambda profile, *rest: seen.append(dict(profile.elsewhere)) or real(profile, *rest)
    try:
        analysis.build_play_profile(both.songs, [], index, 0, elsewhere={dx: 100.5},
                                    recorded_plays=[{"key": "|".join(dx), "played_at": TIME, "achievement": 95.0, "best_before": 94.0}])
    finally:
        insights.calibrate = real
    if seen != [{}]:
        problems.append("the calibration can see a score made on another server after the play it predicts")
    return problems


@check("the traits on a shared profile come from official scores alone, and stay the dashboard's own for a player with no others")
def _shared_traits():
    from types import SimpleNamespace
    from rasmai.storage.db import load_recorded_plays, record_chart_scores
    from rasmai.web.dashboard import analysis as live, public_profile

    problems = []
    trait = {"label": "from everywhere", "offset": 1.0, "count": 9, "dimension": "pattern"}
    dx = "oshamascramble!|dx|master"
    built, asked, real = public_profile.build_play_profile, live.analysis_for_user, []
    with _scratch(), _sample() as index:
        a = _analyzer(index, [("OshamaScramble!", "dx", "master", 99.0, "", "13")])
        a.build_profile().trait_axes = [trait]
        cached = SimpleNamespace(analyzer=a, extras={})
        live.analysis_for_user = lambda user: cached
        public_profile.build_play_profile = lambda *args, **kwargs: real.append(kwargs) or built(*args, **kwargs)
        try:
            record_chart_scores(USER, [(dx, "2026-09-01T10:00:00+09:00", 98.5, 1, "", "", "play")])
            if [row["label"] for row in public_profile._traits_on_show(USER, {})[1]] != ["from everywhere"] or real:
                problems.append("a player with only official scores is not shown the dashboard's traits")
            record_chart_scores(USER, [(dx, "2026-09-02T10:00:00+09:00", 100.5, 1, "", "", "play")], imported=True, server="Mythos", third_party=True)
            shown = [public_profile._traits_on_show(USER, {})[1] for _ in range(2)]
            if any(row["label"] == "from everywhere" for rows in shown for row in rows):
                problems.append("a shared profile shows traits read from private server scores")
            if len(real) != 1 or real[0].get("elsewhere") or [play["achievement"] for play in real[0]["recorded_plays"]] != [98.5]:
                problems.append(f"the shared traits were not built once from the official plays: {real}")
            if len(load_recorded_plays(USER)) != 2:
                problems.append("the player's own analysis lost the private server plays")
        finally:
            public_profile.build_play_profile, live.analysis_for_user = built, asked
    return problems


@check("a player's own word on a source wins and can be taken back, old imports are given their server without touching what maimai DX NET said, "
       "and an account with only private server scores keeps a best 50 that never passes for official")
def _sorting():
    from rasmai.bot.builders.kamaitachi import kamaitachi_file
    from rasmai.bot.state.snapshots import analyzer_from_snapshot
    from rasmai.storage.db import (best_recorded_scores, get_connected_account, home_server, record_chart_scores, score_servers, server_bests, server_flags,
                                   server_name, upsert_connected_account)
    from rasmai.storage.db.servers import THIRD_PARTY
    from rasmai.web.dashboard import imports, routes

    def post(user, payload):
        handler = _Handler()
        routes.handle_post(handler, "/internal/me/kamaitachi/sources", {"id": user}, payload)
        return handler.sent[0]

    problems = []
    for service, kind, want in (("MYT", "api/myt-maimaidx", "Mythos"), ("missless-mai2-export (BATCH-MANUAL)", "", "Missless"), ("Rizu (DIRECT-MANUAL)", "", "Rizu"),
                                ("site-importer (DIRECT-MANUAL)", "", "DX NET importer"), ("Rasmai (BATCH-MANUAL)", "", "Rasmai"), (None, "", "Unknown"),
                                ({"a": 1}, "", "Unknown"), ("a\u202eb\nc" + "x" * 80, "", "abc" + "x" * 37)):
        if server_name(service, kind) != want:
            problems.append(f"the service {service!r} was read as {server_name(service, kind)!r}, not {want!r}")

    # an export keeps 15 characters of the name, and has to come back as the same server
    problems += [f"an export of {name} would come back as {server_name(name[:15])}" for name in THIRD_PARTY if server_name(name[:15]) != name]

    dx, std, master = "oshamascramble!|dx|master", "oshamascramble!|std|master", "bringiton|dx|master"
    with _scratch(), _sample():
        upsert_connected_account(USER, "intl", "cookie://" + "a" * 64, {"name": "Real", "rating": 12000})
        # as they were stored before a row had a server: the Mythos score as if it were official, beside a maimai DX NET one that happens to match another
        record_chart_scores(USER, [(dx, "2026-09-27T06:29:08+09:00", 100.5, 1, "FC", "", "play")], imported=True)
        record_chart_scores(USER, [(master, "2026-09-02T10:00:00+09:00", 97.0, 1, "", "", "best"), (std, "2026-09-02T10:00:00+09:00", 95.0, 1, "", "", "best")])
        with _network(_Answer(body=_tachi(MIXED))):
            _connect(USER)
            before = _stored(USER)
            if best_recorded_scores(USER) != {dx: 99.0, master: 97.0, std: 95.0}:
                problems.append(f"an old merged score was not moved to its server: {best_recorded_scores(USER)}")
            if any(row[5] or row[6] for row in before if not row[4]):
                problems.append("a score maimai DX NET showed was given a server")
            imports.choose_sources(USER, ["Mythos", "DX NET importer"])
            if best_recorded_scores(USER).get(dx) != 100.5 or server_bests(USER, "Mythos"):
                problems.append("a source picked as official is still kept apart")
            if post(USER, {"official": "Mythos"}) != (400, {"ok": False, "error": "bad_request"}):
                problems.append("the site's route took something that is not a list of sources")
            status, body = post(USER, {"official": ["DX NET importer", "never heard of it"]})
            if status != 200 or {row["server"]: row["official"] for row in body["sources"]} != {"Mythos": False, "DX NET importer": True, "Homebrew": False}:
                problems.append(f"sorting the sources from the site answered {status} {body}")
            if _stored(USER) != before:
                problems.append(f"picking a source and taking it back left something changed: {_stored(USER) ^ before}")
            imports.choose_sources(USER, [])
            if _stored(USER) != before or {row["server"]: (row["official"], row["fixed"]) for row in score_servers(USER)}["DX NET importer"] != (True, True):
                problems.append("scores read from maimai DX NET could be marked as a private server's")
            imports.kamaitachi_account(USER)
            if _stored(USER) != before:
                problems.append("reading the profile again changed what is stored")

        # nothing but Kamaitachi: a source that says nothing of itself is taken as official, or their scores would vanish
        plain, only = "100000000000000002", "100000000000000003"
        with _network(_Answer(body=_tachi(MIXED))):
            _connect(plain)
        account = get_connected_account(plain) or {}
        got = {(song.name, song.difficulty_type): song.accuracy for song in analyzer_from_snapshot(plain, account).songs}
        if got != {("OshamaScramble!", "master"): 99.0, ("Bringiton", "master"): 97.0} \
                or server_flags(plain, ["Homebrew", "Unknown", "Unnamed server"]) != {"Homebrew": False, "Unknown": False, "Unnamed server": True}:
            problems.append(f"the best 50 of a Kamaitachi-only account is made of {got}")
        with _network(_Answer(body=_tachi(MIXED))):
            imports.choose_sources(plain, ["Mythos"])       # their call, and the snapshot follows it both ways
            mythos = {song.accuracy for song in analyzer_from_snapshot(plain, get_connected_account(plain)).songs}
            imports.choose_sources(plain, ["DX NET importer", "Homebrew"])
            back = {(song.name, song.difficulty_type): song.accuracy for song in analyzer_from_snapshot(plain, get_connected_account(plain)).songs}
        if mythos != {100.5, 98.0} or back != got:
            problems.append(f"the stored best 50 did not follow the player's choice there and back: {mythos} {back}")

        with _network(_Answer(body=_tachi(MIXED[1:3]))):
            _connect(only)
        account = get_connected_account(only) or {}
        rebuilt = analyzer_from_snapshot(only, account)
        if home_server(only) != "Mythos" or rebuilt is None or rebuilt.server != "Mythos" or len(rebuilt.songs) != 2 or best_recorded_scores(only):
            problems.append("an account with only Mythos scores lost its best 50, or had it taken for official")
        profile = account.get("officialProfile") or {}
        if profile.get("server") != "Mythos" or "Mythos" not in str(profile.get("name")) or not profile.get("rating"):
            problems.append(f"nothing says whose scores that best 50 is made of: {profile}")
        cached = imports.settle(only)
        if b'"service":"Mythos"' not in kamaitachi_file(cached)[0]:
            problems.append("exporting Mythos scores would hand them to Kamaitachi as Rasmai's official ones")
    return problems


async def _linked_from_the_card(user_id):
    from rasmai.bot.ui import private as card
    from rasmai.scraping import mythos, private

    async def nothing(*_args, **_kwargs):
        return None
    press = SimpleNamespace(user=SimpleNamespace(id=int(user_id), name="someone"), edit_original_response=nothing,
                            response=SimpleNamespace(defer=nothing, is_done=lambda: True))
    kept = mythos.link, mythos.verify, private.refresh
    mythos.link, mythos.verify, private.refresh = lambda code: "sid=opaque", lambda session: "NEK", lambda user, server: {"seen": 0}
    try:
        await card.ServerCard(int(user_id), "Mythos").link(press, "0" * 20)
    finally:
        mythos.link, mythos.verify, private.refresh = kept


@check("a private server score never turns into an official one: not an old one left in the stored copy, not through a removed Mythos, a first sign-in, "
       "an import of an export or a rating point, and a lapsed maimai sign-in stays lapsed")
def _never_official():
    from datetime import datetime, timedelta

    from rasmai.bot.state.snapshots import analyzer_from_snapshot, record_scores
    from rasmai.storage.db import (best_recorded_scores, get_connected_account, get_database_connection, get_linked, home_server, home_view, link_server,
                                   load_play_history,                                   load_rating_history, mark_session_expired, mark_session_working, note_idle_accounts, purge_expired_accounts, record_chart_scores, score_servers,
                                   server_bests, set_user_settings, update_account_snapshot, upsert_connected_account)
    from rasmai.bot.builders.results import servers
    from rasmai.web.dashboard import imports
    from rasmai.web.dashboard.public_profile import public_payload, set_sharing

    problems = []
    dx, expert = "oshamascramble!|dx|master", "bringiton|dx|expert"
    token = "cookie://" + "a" * 64
    rebuilt = lambda user: analyzer_from_snapshot(user, get_connected_account(user) or {})
    mythos = lambda percent, millis: ("Oshama Scramble!", [], "DX Master", "13", percent, "CLEAR", millis, "MYT")
    official = ("Bring it on!!", ["bring it on"], "DX Expert", "10", 98.0, "CLEAR", None)

    def read(user, pbs):
        with _network(_Answer(body=_tachi(pbs))):
            _connect(user)

    with _scratch(), _sample():
        # stored before servers were told apart: Mythos 100.1234 sits in the copy as if official, and Mythos has improved since
        read(USER, [official, mythos(100.1234, 1790458048000)])
        connection = get_database_connection()
        with connection:
            connection.execute("UPDATE chart_scores SET server = '', third_party = 0 WHERE user_id = ?", (USER,))
        connection.close()
        account = get_connected_account(USER)
        old = analyzer_from_snapshot(USER, account)
        old.songs = list(old.songs) + _analyzer(None, [("OshamaScramble!", "dx", "master", 100.1234, "", "13")]).songs
        from rasmai.bot.state.snapshots import compact_snapshot
        update_account_snapshot(USER, None, compact_snapshot(old))
        read(USER, [official, mythos(100.1234, 1790458048000), mythos(100.5, 1790458148000)])
        if best_recorded_scores(USER) != {expert: 98.0} or [song.accuracy for song in rebuilt(USER).songs] != [98.0]:
            problems.append(f"an older Mythos score in the stored copy became an official one: {best_recorded_scores(USER)}")
        if any(not row[4] for row in _stored(USER)):
            problems.append("a score from Kamaitachi was stored as if maimai DX NET had shown it")

        # the same by hand: counted official, bettered, and taken back
        with _network(_Answer(body=_tachi([official, mythos(100.1234, 1790458048000)]))):
            imports.choose_sources(USER, ["Mythos", "DX NET importer"])
        read(USER, [official, mythos(100.1234, 1790458048000), mythos(100.7, 1790459148000)])
        with _network(_Answer(body=_tachi([official, mythos(100.7, 1790459148000)]))):
            imports.choose_sources(USER, ["DX NET importer"])
        if best_recorded_scores(USER) != {expert: 98.0} or [song.accuracy for song in rebuilt(USER).songs] != [98.0]:
            problems.append("a score passed while Mythos counted as official stayed official after it no longer did")

        # two scores of one chart that Kamaitachi was given in the same second
        record_chart_scores(USER, [(expert, TIME, 100.8, 1, "", "", "best")], imported=True, server="Mythos", third_party=True)
        record_chart_scores(USER, [(expert, TIME, 97.0, 1, "", "", "best")], imported=True, server="DX NET importer")
        if best_recorded_scores(USER) != {expert: 98.0}:
            problems.append("a Mythos score took the server of another score from the same second")

        # nothing but Mythos: no rating history, no public page, and none of it carried under a first maimai sign-in
        only = "100000000000000004"
        read(only, [mythos(100.5, 1790458148000)])
        shared = set_sharing(only, True, account=get_connected_account(only))
        slug = str(shared.get("url") or "").rsplit("/", 1)[-1]
        if load_rating_history(only) or not slug or public_payload(slug) is not None:
            problems.append("a Mythos rating reached the rating history or a public profile")
        record_chart_scores(only, [(expert, TIME, 90.0, 1, "", "", "play")], imported=True)
        if home_server(only) != "Mythos":
            problems.append("one score from a file left a Mythos-only account with nothing to show")
        upsert_connected_account(only, "intl", token, {"name": "Real", "rating": 12000})
        if (get_connected_account(only) or {}).get("latestSnapshot"):
            problems.append("a first maimai sign-in kept the Mythos scores under the official name")
        if load_play_history(only) != load_play_history(only, server="") or home_view(only):
            problems.append("Mythos plays stood in for official ones until the first maimai read")
        try:
            imports.import_payload(only, {"server": "Mythos", "charts": [], "fields": [], "recordedAt": TIME}, _analyzer(None, []), _index())
            problems.append("an export of Mythos scores was merged into the official ones")
        except ValueError:
            pass

        # an unknown source, official until the first maimai sign-in: sorted before that read, whose lower score is then kept
        plain = "100000000000000005"
        read(plain, [("Oshama Scramble!", [], "DX Master", "13", 100.5, "CLEAR", 1790458148000, None)])
        upsert_connected_account(plain, "intl", token, {"name": "Real", "rating": 12000})
        if (get_connected_account(plain) or {}).get("latestSnapshot"):
            problems.append("a first maimai sign-in kept Kamaitachi's scores under the official name")
        record_scores(plain, _analyzer(None, [("OshamaScramble!", "dx", "master", 99.0, "", "13")]))
        if best_recorded_scores(plain) != {dx: 99.0}:
            problems.append(f"the first maimai read after Kamaitachi lost an official best: {best_recorded_scores(plain)}")

        # Mythos beside a maimai sign-in that has lapsed: removing it is no proof that the sign-in works, and lapsing does not take it
        lapsed = "100000000000000006"
        upsert_connected_account(lapsed, "intl", token, {"name": "Real", "rating": 12000})
        record_chart_scores(lapsed, [(expert, TIME, 90.0, 1, "", "", "play")])
        long_ago = (datetime.now() - timedelta(days=400)).isoformat()
        for gone in ("removed", "purged"):
            link_server(lapsed, "Mythos", "NEK", "sid=opaque")
            record_chart_scores(lapsed, [(dx, TIME, 100.5, 1, "", "", "play")], imported=True, server="Mythos", third_party=True)
            mark_session_working(lapsed)        # removing the server started the count over from today
            mark_session_expired(lapsed, long_ago)
            if gone == "removed":
                imports.remove_server(lapsed, "Mythos")
                account = get_connected_account(lapsed)
                if not account["sessionExpired"] or account["officialProfile"]["rating"] != 12000 or server_bests(lapsed, "Mythos"):
                    problems.append("removing Mythos marked a lapsed maimai sign-in as working, or changed its rating")
            elif note_idle_accounts() != [lapsed] or purge_expired_accounts():
                problems.append("a lapsed maimai sign-in beside a working Mythos link was counted towards deletion, or was not given up")
            else:
                account = get_connected_account(lapsed) or {}
                if account.get("token") or account.get("sessionExpired") or expert not in best_recorded_scores(lapsed):
                    problems.append("giving up a lapsed maimai sign-in left it stored, or took the official scores with it")
                if not get_linked(lapsed, "Mythos") or set(server_bests(lapsed, "Mythos")) != {dx} or home_view(lapsed) != "":
                    problems.append("giving up a lapsed maimai sign-in took a working Mythos link with it, or stopped showing the official scores")

        # a sign-in is marked lapsed on a passing fault too: sorting sources or reading a followed profile again never gives it up
        connection = get_database_connection()
        with connection:
            connection.execute("UPDATE connected_accounts SET session_expired = ? WHERE user_id = ?", (TIME, plain))
        connection.close()
        with _network(_Answer(body=_tachi([official])), _Answer(body=_tachi([official]))):
            imports.choose_sources(plain, [])
            imports.kamaitachi_account(plain)
        account = get_connected_account(plain)
        if not account["token"] or not account["sessionExpired"]:
            problems.append("sorting sources threw away a lapsed maimai sign-in")

        # Mythos counted official, then linked: its scores leave the best 50 at once, and with nothing left the plain name is back
        picked = "100000000000000007"
        with _network(_Answer(body=_tachi([official, mythos(100.5, 1790458148000)]))):
            _connect(picked)
        with _network(_Answer(body=_tachi([official, mythos(100.5, 1790458148000)]))):
            imports.choose_sources(picked, ["Mythos"])
        before = sorted(song.accuracy for song in rebuilt(picked).songs)
        asyncio.run(_linked_from_the_card(picked))
        if before != [98.0, 100.5] or [song.accuracy for song in rebuilt(picked).songs] != [98.0]:
            problems.append("Mythos scores stayed in the official best 50 after Mythos was linked")
        read("100000000000000008", [mythos(100.5, 1790458148000)])
        imports.remove_server("100000000000000008", "Mythos")
        profile = get_connected_account("100000000000000008")["officialProfile"]
        if "Mythos" in profile["name"] or not profile["name"]:
            problems.append(f"an account with no scores left is still called {profile['name']!r}")

        # following Kamaitachi with nothing official left, and Mythos plays arriving after the page was last worked out
        bare = "100000000000000009"
        read(bare, [official])
        slug = str(set_sharing(bare, True, {"recent": True}, account=get_connected_account(bare)).get("url") or "").rsplit("/", 1)[-1]
        connection = get_database_connection()
        with connection:
            connection.execute("DELETE FROM chart_scores WHERE user_id = ?", (bare,))
        connection.close()
        record_chart_scores(bare, [(dx, TIME, 100.5, 1, "", "", "play")], imported=True, server="Mythos", third_party=True)
        if any("shama" in str(play) for play in (public_payload(slug) or {}).get("recent", ["shama"])):
            problems.append("a public profile listed Mythos plays as recent official ones")

        # Kamaitachi scores from before servers were told apart, then Mythos linked: the official ones still answer for the player,
        # and Kamaitachi being down at that moment is put right by /refresh
        for down in (False, True):
            early = "10000000000000001" + str(int(down))
            read(early, [official])
            connection = get_database_connection()
            with connection:
                connection.execute("UPDATE chart_scores SET server = '' WHERE user_id = ?", (early,))
            connection.close()
            with _network(_Answer(503) if down else _Answer(body=_tachi([official]))):
                asyncio.run(_linked_from_the_card(early))
            record_chart_scores(early, [(dx, TIME, 100.5, 1, "", "", "play")], imported=True, server="Mythos", third_party=True)
            if down:
                kept = servers.private.refresh
                servers.private.refresh = lambda user, server: {"seen": 0}
                try:
                    with _network(_Answer(body=_tachi([official]))):
                        asyncio.run(servers.server_analysis(None, early, "Mythos", force=True))
                finally:
                    servers.private.refresh = kept
            if home_view(early) or [song.accuracy for song in rebuilt(early).songs] != [98.0]:
                problems.append(f"linking Mythos hid an older Kamaitachi player's official scores (Kamaitachi down: {down})")

        # saving the picker keeps only what was changed, so an unknown server is still sorted again by the first maimai sign-in
        unsure = "100000000000000012"
        read(unsure, [("Oshama Scramble!", [], "DX Master", "13", 100.5, "CLEAR", 1790458148000, "Homebrew (BATCH-MANUAL)"), official])
        with _network(_Answer(body=_tachi([official]))):
            imports.choose_sources(unsure, [row["server"] for row in score_servers(unsure) if row["official"]])
        upsert_connected_account(unsure, "intl", token, {"name": "Real", "rating": 12000})
        if {row["server"]: row["official"] for row in score_servers(unsure)}.get("Homebrew") is not False:
            problems.append("saving the source picker unchanged froze Rasmai's own guess")

        # linked here, Mythos counts as a private server even for somebody who had picked it as official, so its scores always have a view
        if not imports.remove_source(lapsed, "maimai") or get_connected_account(lapsed) or not get_linked(lapsed, "Mythos") or set(server_bests(lapsed, "Mythos")) != {dx}:
            problems.append("removing maimai DX NET alone left its row, or took the Mythos link or its scores")
        set_user_settings(lapsed, {"sources": {"Mythos": True}})
        imports.choose_sources(lapsed, ["Mythos"])
        read(lapsed, [mythos(100.9, 1790458348000)])
        if home_view(lapsed) != "Mythos" or [(row["official"], row["fixed"]) for row in score_servers(lapsed)] != [(False, True)]:
            problems.append("a linked Mythos profile was taken for official, and nothing shows it")
    return problems


LINK = "Clean Tears feat. Youna", "Circle of friends(un:c)"


@contextmanager
def _two_links():
    """The sample database with the two songs called "Link", which share a level on Master and not on Expert."""
    added = {f"Link {n}": {"title": "Link", "artist": artist, "cover": f"{n}.png", "lev_exp_i": expert, "lev_exp": level, "lev_exp_notes": str(100 + 50 * n),
                           "lev_mas_i": "12.5", "lev_mas": "12", "lev_mas_notes": str(200 + 50 * n)}
             for n, (artist, expert, level) in enumerate(zip(LINK, ("12.6", "10.7"), ("12+", "10+")))}
    added.update({title: {"title": title, "artist": artist, "cover": f"{artist}.png", "lev_exp_i": expert, "lev_exp": "13", "lev_exp_notes": "100"}
                  for title, artist, expert in (("Heartbeats", "RAMM", "13.2"), ("Heart Beats", "emon", "13.4"))})
    SONGS.update(added)
    try:
        with _scratch(), _sample() as index:
            yield index
    finally:
        for name in added:
            del SONGS[name]


@check("the owner of a source nobody can place is shown its charts, latest first, with when each was played and their official best beside it, and nobody else's")
def _source_charts():
    from rasmai.storage.db import record_chart_scores, upsert_connected_account
    from rasmai.web.dashboard import routes

    def asked(user, server):
        handler = _Handler()
        routes.handle_get(handler, "/internal/me/source", {"server": [server]}, {"id": user})
        return handler.sent[0]

    problems = []
    other = "100000000000000002"
    with _scratch(), _sample():
        for user in (USER, other):
            upsert_connected_account(user, "intl", "cookie://" + "a" * 64, {"name": "Real", "rating": 12000})
        dx, std, expert = "oshamascramble!|dx|master", "oshamascramble!|std|master", "bringiton|dx|expert"
        # the same evening, one written with the arcade's offset and one with another
        record_chart_scores(USER, [(dx, "2026-09-27T20:00:12+09:00", 98.0, 1, "", "", "play"), (dx, "2026-09-28T20:00:00+09:00", 97.0, 1, "", "", "play"),
                                   (expert, "2026-09-27T12:00:00+00:00", 96.0, 1, "FC", "", "play"), (std, TIME, 95.0, 1, "", "", "best")],
                            imported=True, server="Unknown", third_party=True)
        record_chart_scores(USER, [(dx, TIME, 99.0, 1, "", "", "play")])
        record_chart_scores(USER, [(expert, TIME, 100.0, 1, "", "", "best")], imported=True)          # a file's word is not an official score
        record_chart_scores(other, [(dx, TIME, 90.0, 1, "", "", "play")], imported=True, server="Unknown", third_party=True)
        status, body = asked(USER, "Unknown")[:2]
        got = [(row["title"], row["type"], row["achievement"], row["playedAt"], row["official"]) for row in body["charts"]]
        want = [("Bring it on", "dx", 96.0, "2026-09-27T12:00:00+00:00", None), ("Oshama Scramble!", "dx", 98.0, "2026-09-27T20:00:12+09:00", 99.0),
                ("Oshama Scramble!", "std", 95.0, "", None)]
        if status != 200 or got != want or body["total"] != 3:
            problems.append(f"the charts of an unknown source are {status} {got}")
        for name in ("", "Nowhere", "' OR 1=1 --"):
            if asked(USER, name)[1] != {"charts": [], "total": 0}:
                problems.append(f"a source called {name!r} has charts")
    return problems


@check("two songs that share a title keep a score each, rated at their own level, whether Kamaitachi or Mythos sent them, and scores merged "
       "before they were told apart are moved to the right one")
def _same_title():
    from types import SimpleNamespace

    from rasmai.bot.builders.charts.song import _elsewhere_text
    from rasmai.bot.builders.charts.song_history import _history_points
    from rasmai.bot.state.snapshots import analyzer_from_server, analyzer_from_snapshot
    from rasmai.engine.analysis import calculate_rating
    from rasmai.scraping import dxdata, private
    from rasmai.storage.db import get_connected_account, link_server, record_chart_scores, server_bests
    from rasmai.web.dashboard import imports

    problems = []
    rows = [("Link", [], "Expert", "12+", 99.0, "CLEAR", 1790458048000), ("Link", [], "Expert", "10+", 100.5, "CLEAR", 1790458148000),
            ("Link", [], "Master", "12", 97.0, "CLEAR", 1790458248000), ("Link", [], "Master", "12", 98.0, "CLEAR", 1790458348000)]
    body = _tachi(rows)
    for number, chart in enumerate(body["body"]["charts"]):
        chart["song"]["artist"] = LINK[number % 2]
    want = {("expert", 99.0, 12.6), ("expert", 100.5, 10.7), ("master", 97.0, 12.5), ("master", 98.0, 12.5)}
    with _two_links() as index:
        second = index.get(("link", "std", "expert"), "10+")
        first = index.get(("link", "std", "expert"))
        own = index.own_name(second)
        if index.own_name(first) or not own or index.get((own, "std", "expert")) is not second or index.get(("Link", "std", "master"), "12", LINK[1]).artist != LINK[1]:
            problems.append("the second Link has no name of its own, or is not found by it or by its artist")
        # as every version before this stored them: both under one title, the better one of the second song
        record_chart_scores(USER, [("link|std|expert", "2026-09-27T06:29:08+09:00", 100.5, 1, "", "", "play")], imported=True)
        with _network(_Answer(body=body)):
            _connect(USER)
        for again in (False, True):
            if again:
                with _network(_Answer(body=body)):
                    imports.kamaitachi_account(USER)
            held = {key: best["achievement"] for key, best in server_bests(USER).items()}
            if held != {"link|std|expert": 99.0, f"{own}|std|expert": 100.5, "link|std|master": 97.0, f"{own}|std|master": 98.0}:
                problems.append(f"the Links were stored as {held}")
        cached = imports.settle(USER)
        if {(song.difficulty_type, song.accuracy, song.difficulty) for song in cached.analyzer.songs} != want:
            problems.append(f"the Links were rated as {[(song.difficulty_type, song.accuracy, song.difficulty) for song in cached.analyzer.songs]}")
        total = calculate_rating(12.6, 99.0) + calculate_rating(10.7, 100.5) + calculate_rating(12.5, 97.0) + calculate_rating(12.5, 98.0)
        rebuilt = analyzer_from_snapshot(USER, get_connected_account(USER))
        rebuilt.generate_recommendations()
        if cached.analyzer.best50.total != total or rebuilt.best50.total != total:
            problems.append(f"the best 50 with both Links is {cached.analyzer.best50.total}, or {rebuilt.best50.total} after a restart, not {total}")
        if [point["achievement"] for point in _history_points(cached, first)] != [99.0] or \
                100.5 not in [point["achievement"] for point in _history_points(cached, second)]:
            problems.append("a Link's history page does not show its own scores")

        # somebody who only ever played the second one must not be given the first
        alone = "100000000000000003"
        for _ in range(2):
            with _network(_Answer(body={**body, "body": {**body["body"], "scores": body["body"]["scores"][3:]}})):
                _connect(alone)
        if [song.accuracy for song in imports.settle(alone).analyzer.songs] != [98.0]:
            problems.append("a score on the second Link was counted for the first as well")

        # Mythos names a song by its number alone
        kept = dxdata.cached
        table = dxdata.distil({"songs": [{"title": "Link", "artist": artist, "sheets": [{"type": "std", "difficulty": "expert", "internalId": number}]}
                                         for artist, number in zip(LINK, (131, 383))]
                               + [{"title": "Bring it on", "artist": "Somebody", "sheets": [{"type": "dx", "difficulty": "expert", "internalId": 11000}]}]})
        if table["artists"] != {"131": LINK[0], "383": LINK[1]}:
            problems.append(f"the artists kept for songs that share a title are {table['artists']}")
        dxdata.cached = lambda: table
        other = "100000000000000002"
        try:
            link_server(other, "Mythos", "x", "cookie")
            private.store_plays(other, "Mythos", [{"info": {"musicId": number, "difficulty": 3, "score": score, "userPlayDate": f"2026-09-27T0{n}:00:00+00:00"}}
                                       for n, (number, score) in enumerate(((131, 990000), (383, 1005000)))], "cookie")
        finally:
            dxdata.cached = kept
        view = analyzer_from_server(other, "Mythos")
        if view is None or {(song.accuracy, song.difficulty) for song in view.songs} != {(99.0, 12.6), (100.5, 10.7)}:
            problems.append(f"the Links played on Mythos were rated as {view and [(song.accuracy, song.difficulty) for song in view.songs]}")
        a = _analyzer(index, [])
        a.user_id = other
        texts = [_elsewhere_text(SimpleNamespace(user_id=other, analyzer=a), chart) for chart in (first, second)]
        if "99.0000" not in texts[0] or "100.5" in texts[0] or "100.5000" not in texts[1]:
            problems.append(f"the chart pages of the Links show each other's Mythos score: {texts}")
    return problems


@check("maimai DX NET's scores and plays on two songs that share a title and a level are told apart by the highest DX score, counted, listed and "
       "stored each as its own, and those stored under one title before are moved to the song they are on")
def _same_title_official():
    from rasmai.bot.builders.charts.page import last_play
    from rasmai.bot.builders.charts.scores import best50_entries
    from rasmai.bot.builders.charts.song_history import _history_points
    from rasmai.bot.builders.history import recent_plays
    from rasmai.bot.state.cache import CachedAnalysis
    from rasmai.bot.state.snapshots import analyzer_from_snapshot, compact_snapshot, record_plays, record_scores
    from rasmai.engine.analysis import calculate_rating
    from rasmai.storage.db import best_recorded_scores, get_connected_account, get_database_connection, load_judgements, save_judgement, upsert_connected_account
    from rasmai.web.dashboard.scores import recent_payload

    problems = []

    def block(percent, score, most):
        return ('<div><img class="music_kind_icon" src="music_standard.png"><div class="music_master_score_back"><div class="music_lv_block">12</div>'
                f'<div class="music_name_block">Link</div><div class="music_score_block">{percent:.4f}%</div>'
                f'<div class="music_score_block">{score:,} / {most:,}</div></div></div>')

    def play(percent, most, when):
        return {**_play(percent, "", (1, 0, 0, 0, 0), when, "Link", "std"), "level": "12", "maxDxScore": most, "idx": when}

    with _two_links() as index:
        first, second = index.namesakes(("link", "std", "master"), "12")
        own = f"{index.own_name(second)}|std|master"
        plays = [play(98.0, 750, "2026-09-27T06:20:00+09:00"), play(97.0, 600, "2026-09-27T06:10:00+09:00")]
        a = _analyzer(index, [], plays)
        a.songs = a._parse_official_score_page(block(97.0, 500, 600) + block(98.0, 700, 750), 3)
        a.generate_recommendations()
        upsert_connected_account(USER, "intl", "cookie://" + "a" * 64, {"name": "x", "rating": 1}, compact_snapshot(a))
        # as every version before this stored them: one title for both, the second song's first best, one of its plays and that play's page
        connection = get_database_connection()
        with connection:
            connection.executemany("INSERT INTO chart_scores (user_id, chart_key, played_at, achievement, source, max_dx, server, third_party, imported) VALUES (?, 'link|std|master', ?, ?, ?, ?, ?, ?, ?)",
                                   [(USER, "2026-09-01T10:00:00+09:00", 98.0, "best", 0, "", 0, 0), (USER, plays[0]["playedAt"], 98.0, "play", 750, "", 0, 0),
                                    (USER, "2026-08-01T10:00:00+09:00", 95.0, "play", 600, "", 0, 0), (USER, "2026-08-02T10:00:00+09:00", 99.0, "best", 0, "Mythos", 1, 1)])
        connection.close()
        save_judgement(USER, "page", "link|std|master", plays[0]["playedAt"], {"achievement": 98.0, "notes": {"tap": {}, "hold": {"miss": 1}}})
        first.notes, held = second.notes, first.notes
        if index.with_max(("link", "std", "master"), 3 * second.notes) is not None:
            problems.append("a highest DX score both Links can have was taken to say which one it is")
        first.notes = held
        for new in (1, 0):
            if record_plays(USER, a, plays) != new:
                problems.append(f"a play stored before under the shared title was counted as new, or a new one was not: expected {new}")
            record_scores(USER, a)
            if best_recorded_scores(USER) != {"link|std|master": 97.0, own: 98.0}:
                problems.append(f"the Links from maimai DX NET were stored as {best_recorded_scores(USER)}")
        if [page["chart_key"] for page in load_judgements(USER)] != [own]:
            problems.append("a play that moved to its own song left its judgement page behind")
        connection = get_database_connection()
        if connection.execute("SELECT chart_key FROM chart_scores WHERE server = 'Mythos'").fetchall()[0][0] != "link|std|master":
            problems.append("a Mythos score was moved by what maimai DX NET shows")
        connection.close()
        for number, song in enumerate(a.songs):
            song.official_idx = str(number)
        wanted = [[idx for idx, *_ in a.play_count_targets(recommendations=[SimpleNamespace(song="Link", chart_type="std", difficulty_type="master", level="12", artist=artist)])]
                  for artist in LINK]
        if wanted != [["0"], ["1"]]:
            problems.append(f"the play counts of the Links picked would be read from the pages {wanted}")
        total = calculate_rating(12.5, 97.0) + calculate_rating(12.5, 98.0)
        again = analyzer_from_snapshot(USER, get_connected_account(USER))
        again._chart_index = index
        again.generate_recommendations()
        for when, one in (("read", a), ("rebuilt", again)):
            cached = CachedAnalysis(user_id=USER, region="intl", analyzer=one, recommendations=[], value_charts={})
            drawn = {(row["accuracy"], row["cover"], row["max_dx"]) for pool in best50_entries(cached) for row in pool}
            if one.best50.total != total or drawn != {(97.0, first.cover, 600), (98.0, second.cover, 750)}:
                problems.append(f"{when}, the best 50 with both Links is {one.best50.total}, not {total}, and draws {drawn}")
            lists = [[(row["achievement"], row["cover"], row["in_b50"]) for row in rows[:2]] for rows in (recent_plays(cached), recent_payload(USER, cached))]
            if lists != [[(98.0, second.cover, True), (97.0, first.cover, True)]] * 2:
                problems.append(f"{when}, the recent lists mix the Links up: {lists}")
            newest = [last_play(cached, chart)["achievement"] for chart in (first, second)]
            if newest != [97.0, 98.0]:
                problems.append(f"{when}, the pages of the Links say they were last played at {newest}")
            pages = [sorted({point["achievement"] for point in _history_points(cached, chart)}) for chart in (first, second)]
            if pages != [[95.0, 97.0], [98.0]]:
                problems.append(f"{when}, the history pages of the Links show {pages}")
    return problems


@check("Mythos once removed stays removed when Kamaitachi has its scores too, until it is linked again, and nothing else Kamaitachi holds is left out")
def _mythos_stays_removed():
    from rasmai.bot.state.snapshots import analyzer_from_snapshot
    from rasmai.storage.db import (choose_official, get_connected_account, get_database_connection, get_user_settings, link_server, score_servers, server_bests,
                                   set_user_settings, upsert_connected_account)
    from rasmai.storage.db.identities import _merge
    from rasmai.web.dashboard import imports

    problems = []
    at = 1790458020000
    with _scratch(), _sample() as index:
        entries = imports.score_rows(_tachi([("Bring it on", [], "DX Expert", "10", 98.0, "CLEAR", at + 1000, "MYT"), ("Bring it on", [], "DX Master", "12+", 97.0, "CLEAR", at + 2000, "Unknown"),
                                             ("Bring it on", [], "DX Expert", "10", 96.0, "CLEAR", at, "site-importer (DIRECT-MANUAL)"),
                                             ("Oshama Scramble!", [], "Master", "12", 95.0, "CLEAR", at + 9 * 10 ** 9, "missless")])["body"])

        def held():
            imports.record_pbs(USER, entries, len(entries), _analyzer(index, []), index)
            return {row["server"]: row["charts"] for row in score_servers(USER)}

        rest = {"DX NET importer": 1, "Missless": 1}
        upsert_connected_account(USER, "kamaitachi", "", {"name": "x", "rating": 1})
        set_user_settings(USER, {"history": False})
        if held() != {"Mythos": 2, **rest}:
            problems.append(f"before anything was removed the profile gave {held()}")
        choose_official(USER, ["Mythos", "DX NET importer"])           # a choice that would put its scores in the best 50 of one side with the others
        for again in (False, True):
            imports.remove_server(USER, "Mythos")
            for _ in range(2):
                if held() != rest or [best["achievement"] for best in server_bests(USER).values()] != [96.0]:
                    problems.append(f"after Mythos was removed a read of Kamaitachi left {held()} and {server_bests(USER)}")
            if get_user_settings(USER).get("history") is not False:
                problems.append("removing Mythos lost the player's other settings")
            if not again:
                link_server(USER, "Mythos", "NEK", "sid=opaque")
                if held() != {"Mythos": 2, **rest}:
                    problems.append(f"with Mythos linked again a read of Kamaitachi left {held()}")

    shown = lambda user: sorted(song.accuracy for song in analyzer_from_snapshot(user, get_connected_account(user) or {}).songs)
    with _scratch(), _sample():
        # stored before servers were told apart, Mythos linked while Kamaitachi was down, and removed: only the next read says that score was Mythos's
        early, site = "100000000000000002", "100000000000000003"
        for user in (early, site):
            with _network(_Answer(body=_tachi(MIXED[:2]))):
                _connect(user)
                if user == early:
                    imports.choose_sources(user, ["Mythos"])
        connection = get_database_connection()
        with connection:
            connection.execute("UPDATE chart_scores SET server = '', third_party = 0 WHERE user_id = ?", (early,))
        connection.close()
        before = shown(early)
        with _network(_Answer(503)):
            asyncio.run(_linked_from_the_card(early))
            imports.remove_server(early, "Mythos")
        with _network(_Answer(body=_tachi(MIXED[:2]))):
            imports.kamaitachi_account(early)
        if before != [100.5] or shown(early) != [99.0] or [row["server"] for row in score_servers(early)] != ["DX NET importer"]:
            problems.append(f"a removed Mythos score came back once its server was known: {before} {shown(early)} {score_servers(early)}")

        # and an account joined to one that removed Mythos does not bring its own Mythos scores along
        if [row["server"] for row in score_servers(site)] != ["DX NET importer", "Mythos"]:
            problems.append(f"the account to join was not set up as meant: {score_servers(site)}")
        link_server(USER, "Mythos", "NEK", "sid=opaque")
        imports.remove_server(USER, "Mythos")
        connection = get_database_connection()
        with connection:
            _merge(connection, site, USER, None)
        connection.close()
        imports.accounts_joined(USER)
        if [row["server"] for row in score_servers(USER)] != ["DX NET importer"] or shown(USER) != [99.0]:
            problems.append(f"joining an account brought removed Mythos scores back: {score_servers(USER)} {shown(USER)}")

        # an unnamed score taken for official, and then a better one from Mythos seconds later says where both were made
        unnamed = "100000000000000004"
        first = ("Oshama Scramble!", [], "DX Master", "13", 96.5, "CLEAR", at, "Unknown")
        with _network(_Answer(body=_tachi([first]))):
            _connect(unnamed)
        before = shown(unnamed)
        with _network(_Answer(body=_tachi([first, ("Oshama Scramble!", [], "DX Master", "13", 99.0, "CLEAR", at + 5000, "MYT"), MIXED[3]]))):
            imports.kamaitachi_account(unnamed)
        if before != [96.5] or shown(unnamed) != [97.0] or "Unknown" in {row["server"] for row in score_servers(unnamed)}:
            problems.append(f"a score stayed official after it was known to be from Mythos: {before} {shown(unnamed)} {score_servers(unnamed)}")
    return problems


@check("a score Kamaitachi names no source for goes with the scores played around it, or with the only source that could have sent it, and stays "
       "unknown when there is more than one")
def _placed():
    from rasmai.scraping.kamaitachi import score_rows

    problems = []
    hour, minute, second = 3600 * 1000, 60 * 1000, 1000
    maimai, myt, aqua, rasmai = "site-importer (DIRECT-MANUAL)", "MYT", "AquaDX-Manual (BATCH-MANUAL)", "Rasmai (BATCH-MANUAL)"
    at = 1790458020000          # on the minute, as maimai DX NET gives every time
    for name, others, when, want in (
            ("played between two official scores", [(at, maimai), (at + hour, maimai), (at + 9 * hour + second, myt)], at + minute, "DX NET importer"),
            ("played nearer to a Mythos score", [(at, maimai), (at + hour + second, myt)], at + hour - minute, "Mythos"),
            ("played before every other score", [(at + second, myt), (at + 9 * hour, maimai)], at - hour, "Mythos"),
            ("played two hours after the last one", [(at, myt), (at - 9 * hour, maimai)], at + 2 * hour, "Mythos"),
            ("timed to the minute, far from any", [(at + second, myt), (at - 9 * hour, maimai)], at + 3 * hour, "DX NET importer"),
            ("timed to the minute, far from any, with none timed that way", [(at + second, myt)], at + 3 * hour, "Unknown"),
            ("timed to the second amid official ones", [(at, maimai), (at + hour, maimai), (at + 99 * hour + second, myt)], at + second, "Mythos"),
            ("timed to the second, with two servers", [(at + second, myt), (at + 99 * hour + second, aqua)], at + 80 * hour + second, "AquaDX"),
            ("timed to the second, with nothing else timed so", [(at, maimai), (None, myt)], at + second, "Unnamed server"),
            ("timed to the second beside an official one that is too", [(at + second, rasmai)], at + 2 * second, "Unnamed server"),
            ("with no time, where only maimai's have none", [(None, maimai), (at, maimai), (at, myt)], None, "DX NET importer"),
            ("with no time, where both official tools leave it out", [(None, maimai), (None, rasmai), (at, myt)], None, "DX NET importer"),
            ("with no time, where two kinds have none", [(None, maimai), (None, aqua)], None, "Unknown"),
            ("on its own", [], at, "Unknown")):
        rows = score_rows(_tachi([("Bring it on", [], "DX Expert", "10", 98.0, "CLEAR", moment, service) for moment, service in others]
                                 + [("Bring it on", [], "DX Master", "12+", 97.0, "CLEAR", when, "Unknown")])["body"])
        if rows[-1]["server"] != want or [row["server"] for row in rows[:-1]].count("Unknown"):
            problems.append(f"a score {name} was given to {rows[-1]['server']}, not {want}")
    rows = score_rows(_tachi([("Bring it on", [], "DX Expert", "10", 98.0, "CLEAR", at + 0.5, maimai), ("Bring it on", [], "DX Master", "12+", 97.0, "CLEAR", 10 ** 400, "Unknown"),
                              ("Bring it on", [], "DX Master", "12+", 10 ** 400, "CLEAR", at, maimai)])["body"])
    if [(row["percent"], row["time"]) for row in rows] != [(98.0, at + 0.5), (97.0, None)]:
        problems.append(f"a time or percent no play can have was kept: {len(rows)} rows")
    return problems


@check("a private server's best 50 is split by the version it runs and is offered no newer chart, and a chart the database revises is "
       "found with its new constant under every spelling")
def _server_versions():
    from dataclasses import replace

    from rasmai.bot.state.snapshots import analyzer_from_server
    from rasmai.storage.db import record_chart_scores

    problems = []
    with _scratch(), _sample() as index:
        chart = index.get(("bring it on", "dx", "expert"))
        for constant in (10.0, 10.4):
            index.add(replace(chart, title="Over and over", cover="o.png", constant=constant))
        if {index.get((spelling, "dx", "expert")).constant for spelling in ("overandover", "over-and-over")} != {10.4}:
            problems.append("a revised chart keeps its old constant under the spelling maimai DX NET uses")
        index.add(replace(chart, title="Next", version=26))
        index.add(replace(chart, title="Now", version=25))
        for server, version, offered in (("Mythos", 25, False), ("Missless", 26, True), ("Homebrew", 25, True), ("", 25, True)):
            user = f"10000000000000001{len(server)}"
            a = _analyzer(index, [("Now", "dx", "expert", 99.0, "", "10")])
            if server:
                record_chart_scores(user, [("now|dx|expert", TIME, 99.0, 1, "", "", "play")], imported=True, server=server, third_party=True)
                a = analyzer_from_server(user, server)
            a.build_profile()
            got = a.current_version, a.chart_index.playable(a.chart_index.get(("next", "dx", "expert"))), a.songs[0].is_new
            if got != (version, offered, version == 25):
                problems.append(f"{server or 'official'} is taken to run {got[0]}, offers a newer chart: {got[1]}, counts its own as new: {got[2]}")
    return problems


@check("two songs that share a title are shown, exported and settled each with its own score, and a score whose server is known keeps it when a "
       "later read names none")
def _same_title_after():
    from rasmai.bot.builders.charts import song_for_chart, songs_by_loose_key
    from rasmai.bot.state import cohort
    from rasmai.bot.state.snapshots import compact_snapshot, rate_from_best50
    from rasmai.engine.analysis.pools import build_best50
    from rasmai.scraping import dxdata, private
    from rasmai.storage.db import best_recorded_scores, follow_kamaitachi, home_server, link_server, record_chart_scores, server_bests, upsert_connected_account
    from rasmai.web.dashboard import imports
    from rasmai.web.dashboard.scores import charts_payload, recent_payload

    problems = []
    people = iter(range(100000000000000010, 100000000000000099))
    at, when = 1790458048000, "2026-09-27T06:27:28+09:00"

    def link(song, percent, moment=at, tier="Expert", service="site-importer (DIRECT-MANUAL)"):
        body = _tachi([("Link", [], tier, "", percent, "CLEAR", moment, service)])["body"]
        body["charts"][0]["song"]["artist"] = LINK[song]
        return imports.score_rows(body)

    def merge(user, *entries):
        return imports.record_pbs(user, [entry for rows in entries for entry in rows], len(entries), _analyzer(index, []), index)

    with _two_links() as index:
        first, second = index.get(("link", "std", "expert")), index.get(("link", "std", "expert"), "10+")
        own = f"{index.own_name(second)}|std|expert"

        if {key[0] for key in cohort._resolver()[1]} & {"link", "heartbeats", "heart beats"}:
            problems.append("other players' scores on two songs stored under one title are counted as one song's")

        # a maimai sign-in given up: its rows keep both songs under one title, and only the stored copy knows whose the score is
        for held in ([("Link", "std", "expert", 100.5, "", "10+")], [("Link", "std", "expert", 99.0, "", "12+"), ("Link", "std", "expert", 100.5, "", "10+")]):
            user = str(next(people))
            a = _analyzer(index, held)
            rate_from_best50(a)
            upsert_connected_account(user, "kamaitachi", "", {"name": "x", "rating": 1}, compact_snapshot(a))
            record_chart_scores(user, [("link|std|expert", when, 100.5, 1, "", "", "play")])
            shown = {(song.level, song.accuracy) for song in imports.settle(user).analyzer.songs}
            if shown != {(level, percent) for *_, percent, _, level in held}:
                problems.append(f"a player with {held} from maimai was shown {shown}")

        user = str(next(people))
        upsert_connected_account(user, "kamaitachi", "", {"name": "x", "rating": 1})
        merge(user, link(0, 99.0), link(1, 100.5, at + 60000), link(0, 97.0, at + 120000, "Master"), link(1, 98.0, at + 180000, "Master"))
        cached = imports.settle(user)
        loose = songs_by_loose_key(cached)
        pages = [getattr(song_for_chart(loose, chart), "accuracy", None) for chart in
                 (first, second, *index.namesakes(("link", "std", "master"), "12"), index.get(("heartbeats", "std", "expert")))]
        if pages != [99.0, 100.5, 97.0, 98.0, None]:
            problems.append(f"the song pages of the Links show {pages}")
        listed = {(row["accuracy"], row["artist"], row["inBest50"]) for row in charts_payload(cached)}
        if not {(99.0, LINK[0], True), (100.5, LINK[1], True)} <= listed:
            problems.append(f"the chart list has the Links as {listed}")
        recent = {(play["achievement"], play["constant"], play["in_b50"]) for play in recent_payload(user, cached)}
        if not {(99.0, 12.6, True), (100.5, 10.7, True)} <= recent:
            problems.append(f"the recent list has the Links as {recent}")
        two = [SimpleNamespace(name="Link", stored=stored, chart_type="std", difficulty_type="expert", rating=rating)
               for stored, rating in (("", 300), (index.own_name(second), 100))]
        full = build_best50([*two, *(SimpleNamespace(name=f"song {n}", chart_type="std", difficulty_type="expert", rating=200) for n in range(34))])
        if [full.holds(song) for song in two] != [True, False]:
            problems.append("a Link outside the best 50 is said to be in it because the other one is")
        other = str(next(people))
        upsert_connected_account(other, "kamaitachi", "", {"name": "x", "rating": 1})
        imports.import_payload(other, compact_snapshot(cached.analyzer), _analyzer(index, []), index)
        held = {key: best for key, best in best_recorded_scores(other).items() if key.endswith("expert")}
        if held != {"link|std|expert": 99.0, own: 100.5}:
            problems.append(f"an export with both Links came back as {held}")

        # a first Link made on Mythos is not moved because the second has the same percent on maimai
        user = str(next(people))
        record_chart_scores(user, [("link|std|expert", when, 101.0, 1, "AP+", "", "play")], imported=True, server="Mythos", third_party=True)
        merge(user, link(1, 101.0, at + 60000))
        if [best["achievement"] for best in server_bests(user, "Mythos").values()] != [101.0] or "link|std|expert" not in server_bests(user, "Mythos"):
            problems.append("a Mythos score on the first Link was moved to the second one")

        # placed by the only server there was, then read again once there are two
        user = str(next(people))
        follow_kamaitachi(user, "someone", "kamaitachi")
        plays = [("Bring it on", [], "DX Expert", "10", 98.0, "CLEAR", at, "MYT"), ("Bring it on", [], "DX Master", "12+", 97.0, "CLEAR", at + 10 ** 9, "Unknown"),
                 ("Oshama Scramble!", [], "Master", "12", 97.0, "CLEAR", at + 9 * 10 ** 9, "missless")]
        for much in (2, 3):
            merge(user, imports.score_rows(_tachi(plays[:much])["body"]))
            if home_server(user) != "Mythos" or server_bests(user, "") or len(server_bests(user, "Mythos")) != 2:
                problems.append(f"after a read of {much} scores the one placed on Mythos did not stay there")

        # Mythos sends a number, and dxrating's titles for these two fold to the same letters
        user = str(next(people))
        kept, table = dxdata.cached, dxdata.distil({"songs": [{"title": title, "artist": artist, "sheets": [{"type": "std", "difficulty": "expert", "internalId": number}]}
                                                              for title, artist, number in (("Heartbeats", "RAMM", 231), ("Heart Beats", "emon", 331))]})
        dxdata.cached = lambda: json.loads(json.dumps(table))
        try:
            link_server(user, "Mythos", "x", "cookie")
            private.store_plays(user, "Mythos", [{"info": {"musicId": 331, "difficulty": 3, "score": 1000000, "userPlayDate": "2026-09-27T01:00:00+00:00"}}], "cookie")
        finally:
            dxdata.cached = kept
        if [index.get(tuple(key.split("|"))).constant for key in server_bests(user, "Mythos")] != [13.4]:
            problems.append(f"a Mythos play of Heart Beats was stored as {list(server_bests(user, 'Mythos'))}")
    return problems


@check("each source is removed by itself, with its sign-in and the scores that came from it and nothing of the others; a name that is no source removes nothing, "
       "and maimai DX NET removed in the middle of a read of it leaves nothing of that read behind")
def _remove_one_source():
    from rasmai.bot.state.forget import swept_if_deleted
    from rasmai.storage.db import (account_exists, change_user_settings, create_person, follow_kamaitachi, get_connected_account, get_database_connection,
                                   get_user_settings, kamaitachi_key, link_server, linked_session, record_chart_scores, record_rating_point, set_share_slug,
                                   update_account_snapshot, upsert_connected_account)
    from rasmai.web.dashboard import imports

    problems = []
    dx, expert = "oshamascramble!|dx|master", "bringiton|dx|expert"
    official = ("Bring it on", [], "DX Expert", "10", 98.0, "CLEAR", None)
    token = "cookie://" + "a" * 64

    def make(user):
        upsert_connected_account(user, "intl", token, {"name": "Real", "rating": 12000})
        follow_kamaitachi(user, "someone", "intl", "check-key")
        link_server(user, "Mythos", "MYT", "sid=myt")
        link_server(user, "Missless", "MIS", "sid=mis")
        record_chart_scores(user, [(dx, TIME, 99.0, 1, "", "", "play")])
        record_chart_scores(user, [(expert, TIME, 98.0, 1, "", "", "best")], imported=True, server="DX NET importer", third_party=False)
        record_chart_scores(user, [(dx, TIME.replace(":27:", ":28:"), 97.0, 1, "", "", "best")], imported=True, server="Rizu", third_party=True)
        record_chart_scores(user, [(dx, TIME.replace(":27:", ":29:"), 96.0, 1, "", "", "play")], imported=True, server="Mythos", third_party=True)
        record_chart_scores(user, [(dx, TIME.replace(":27:", ":30:"), 95.0, 1, "", "", "play")], imported=True, server="Missless", third_party=True)
        record_rating_point(user, 15000, 15000, 1, 1, 10, 500)
        change_user_settings(user, lambda settings: settings.update(sources={"Rizu": True}, layout="list"))
        set_share_slug(user, f"slug-of-{user}")

    def held(user):
        connection = get_database_connection()
        try:
            servers = {row[0] for row in connection.execute("SELECT DISTINCT server FROM chart_scores WHERE user_id = ?", (user,))}
            points = connection.execute("SELECT COUNT(*) FROM rating_history WHERE user_id = ?", (user,)).fetchone()[0]
        finally:
            connection.close()
        account = get_connected_account(user) or {}
        return {"servers": servers, "points": points, "token": bool(account.get("token")), "kamaitachi": account.get("kamaitachi", ""), "key": bool(kamaitachi_key(user)),
                "region": account.get("region"), "slug": account.get("shareSlug"), "Mythos": linked_session(user, "Mythos"), "Missless": linked_session(user, "Missless"),
                "settings": get_user_settings(user)}

    everything = {"", "DX NET importer", "Rizu", "Mythos", "Missless"}
    with _scratch(), _sample():
        user = "100000000000000031"
        make(user)
        # the profile is read again once the sign-in is gone, and a read that fails still leaves the account settled
        with _network(_Answer(status=500, body={})):
            removed = imports.remove_source(user, "maimai")
        now = held(user)
        if not removed or now["servers"] != everything - {""} or now["token"] or now["points"] > 1 or (now["kamaitachi"], now["key"], now["region"]) != ("someone", True, "kamaitachi"):
            problems.append(f"removing maimai DX NET left its sign-in or scores, or took Kamaitachi's: {now}")
        if now["slug"] != f"slug-of-{user}" or now["settings"].get("sources") != {"Rizu": True} or (now["Mythos"], now["Missless"]) != ("sid=myt", "sid=mis"):
            problems.append(f"removing maimai DX NET took the profile link, the settings or a private server: {now}")
        profile = (get_connected_account(user) or {}).get("officialProfile") or {}
        if profile.get("name") != "someone" or profile.get("rating") == 12000:
            problems.append(f"the maimai profile outlived its sign-in: {profile}")

        # a read of maimai still running when it was removed: what it stores afterwards goes again, and the stored copy is not the read's
        record_chart_scores(user, [(expert, TIME, 100.0, 1, "", "", "play")])
        update_account_snapshot(user, {"name": "Real", "rating": 15000}, {"charts": [], "recordedAt": TIME, "rating": 15000})
        swept = swept_if_deleted(user)
        now, profile = held(user), (get_connected_account(user) or {}).get("officialProfile") or {}
        if not swept or "" in now["servers"] or profile.get("rating") == 15000 or now["kamaitachi"] != "someone" or now["Mythos"] != "sid=myt":
            problems.append(f"a read that outlived the removal left its scores or its profile, or cost the account its other sources: {swept} {now} {profile}")
        # a profile's own account, never read from maimai under this row, is not swept by that
        connection = get_database_connection()
        with connection:
            connection.execute("UPDATE connected_accounts SET region = 'intl' WHERE user_id = ?", (user,))
        connection.close()
        if swept_if_deleted(user) or held(user)["servers"] != everything - {""}:
            problems.append("an account whose dead sign-in was given up, scores kept, was swept as deleted")

        user = "100000000000000032"
        make(user)
        removed, now = imports.remove_source(user, "Kamaitachi"), held(user)
        if not removed or now["servers"] != {"", "Mythos", "Missless"} or now["kamaitachi"] or now["key"] or not now["token"] or now["points"] != 1:
            problems.append(f"removing Kamaitachi left its key or scores, or took something else: {now}")
        if "sources" in now["settings"] or now["settings"].get("layout") != "list" or now["slug"] != f"slug-of-{user}":
            problems.append(f"removing Kamaitachi left its servers to sort, or took the settings: {now}")

        for server, other in (("Mythos", "Missless"), ("Missless", "Mythos")):
            user = f"1000000000000000{33 + (server == 'Missless')}"
            make(user)
            removed, now = imports.remove_source(user, server), held(user)
            if not removed or now["servers"] != everything - {server} or now[server] or not now[other] or not now["token"] or not now["key"]:
                problems.append(f"removing {server} left it, or took something else: {now}")

        user = "100000000000000035"
        make(user)
        before = held(user)
        refused = [imports.remove_source(user, name) for name in ("everything", "", "mythos", "kamaitachi", None, ["maimai"])]
        if any(refused) or held(user) != before or not account_exists(user):
            problems.append(f"a name that is no source removed something: {refused}")

        # the profile was all there was: nothing is left to show, so the row goes with it
        user = "100000000000000036"
        with _network(_Answer(body=_tachi([official]))):
            _connect(user)
        imports.remove_source(user, "Kamaitachi")
        if get_connected_account(user) or held(user)["servers"]:
            problems.append("an account with nothing but a Kamaitachi profile was left behind when the profile was removed")
        # a sign-in given up keeps the scores read with it, and removing the profile beside them keeps the row they show on
        user = "100000000000000037"
        make(user)
        connection = get_database_connection()
        with connection:
            connection.execute("UPDATE connected_accounts SET token = '' WHERE user_id = ?", (user,))
        connection.close()
        imports.remove_source(user, "Kamaitachi")
        if not get_connected_account(user) or "" not in held(user)["servers"]:
            problems.append("removing Kamaitachi deleted the scores an earlier maimai sign-in had read")

        # somebody who signs in on the site keeps that sign-in when their only source goes
        web = create_person([{"provider": "google", "subject": "remover", "email": "", "verified": False}], "2026-10-02")["userId"]
        upsert_connected_account(web, "intl", token)
        imports.remove_source(web, "maimai")
        if get_connected_account(web) or not account_exists(web):
            problems.append("removing the only source deleted the site sign-in, or left the source")
    return problems
