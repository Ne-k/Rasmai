from tools.checks import check


def _scratch_database():
    import pathlib
    import tempfile

    from rasmai.storage.db import connection as store
    was = store.DATABASE_PATH
    store.DATABASE_PATH, store._database_ready = pathlib.Path(tempfile.mkdtemp()) / "storage.sqlite3", False
    return store, was


@check("an account's stored scores are packed, carry the recent plays once, and rows stored before either still read")
def _packed_snapshot():
    import json

    from rasmai.bot.state import snapshots
    from rasmai.storage.db import get_connected_account, upsert_connected_account

    problems = []
    store, was = _scratch_database()
    try:
        plays = [{"songName": "x", "idx": f"1,{n}", "achievement": 1000000 - n} for n in range(50)]
        snapshot = {"name": "k", "fields": list(snapshots.CHART_FIELDS),
                    "charts": [["song %d" % n, "std", "master", 99.5, 280, "13", 13.0, "", "", False, 2000] for n in range(800)],
                    "recentPlays": plays}
        upsert_connected_account("storage-check", "intl", "", {"name": "k"}, snapshot)
        c = store.get_database_connection()
        raw = c.execute("SELECT latest_snapshot FROM connected_accounts WHERE user_id = 'storage-check'").fetchone()[0]
        c.close()
        text = len(json.dumps(snapshot, ensure_ascii=False))
        if not isinstance(raw, bytes) or len(raw) * 3 > text:
            problems.append(f"the snapshot is stored as {type(raw).__name__} of {len(raw)} bytes against {text} of JSON; "
                            f"packed it is about a fifth, and it is most of what an account costs on disk")
        if (get_connected_account("storage-check") or {}).get("latestSnapshot") != snapshot:
            problems.append("a packed snapshot did not read back as it was stored")

        # a row written before packing, with the list under both keys, still reads
        c = store.get_database_connection()
        with c:
            c.execute("UPDATE connected_accounts SET latest_snapshot = ? WHERE user_id = 'storage-check'",
                      (json.dumps({**snapshot, "recent": plays}),))
        c.close()
        if (get_connected_account("storage-check") or {}).get("latestSnapshot", {}).get("recent") != plays:
            problems.append("a snapshot stored as text before packing no longer reads")

        # a quiet read's plays land where a rebuild reads them, once
        fresh = [{"songName": "y", "idx": "2,1", "achievement": 1005000}]
        snapshots.store_recent("storage-check", fresh)
        stored = (get_connected_account("storage-check") or {}).get("latestSnapshot") or {}
        if "recent" in stored:
            problems.append("the recent plays are still stored twice, 35 KB a player for nothing")
        rebuilt = snapshots.analyzer_from_snapshot("storage-check", get_connected_account("storage-check"))
        if rebuilt is None or rebuilt.recent_songs != fresh:
            problems.append("an analysis rebuilt after a quiet read came back with older plays than the read found")
        snapshots.store_recent("storage-check", [])
        if ((get_connected_account("storage-check") or {}).get("latestSnapshot") or {}).get("recentPlays") != fresh:
            problems.append("an empty read, which is a failed one, wiped the stored plays")
    finally:
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("a source's stored payload is packed, and a check that changes nothing leaves it alone")
def _packed_sources():
    from rasmai.storage.db import source_state_get, source_state_set

    problems = []
    store, was = _scratch_database()
    try:
        big = '{"rows":[' + ",".join('{"title":"曲%d","n":%d}' % (n, n) for n in range(3000)) + "]}"
        source_state_set("storage-check", etag="a", payload=big)
        source_state_set("storage-check", etag="b")      # nothing new at the source: only the tag and the time move
        state = source_state_get("storage-check") or {}
        if state.get("payload") != big or state.get("etag") != "b":
            problems.append("a stored payload did not come back as it went in, or lost it when only the tag changed")
        c = store.get_database_connection()
        raw = c.execute("SELECT payload FROM news_state WHERE source = 'storage-check'").fetchone()[0]
        c.close()
        if not isinstance(raw, bytes) or len(raw) * 3 > len(big.encode("utf-8")):
            problems.append(f"a {len(big)}-character payload is stored as {len(raw)} bytes; the chart tables were 3.9 MB as text")
        source_state_set("storage-check-small", payload="{}")
        if (source_state_get("storage-check-small") or {}).get("payload") != "{}":
            problems.append("a small payload did not come back as it went in")
    finally:
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("analyses share one song catalog and one chart index, and each keeps the version it is on")
def _shared_catalog():
    from rasmai.engine import analysis
    from rasmai.scraping.otoge.db import CachedOtogeDB

    problems = []
    one, two = CachedOtogeDB(), CachedOtogeDB()
    if one.songs_data and one.songs_data is not two.songs_data:
        problems.append("each analysis unpickles its own copy of the song catalog, five megabytes a time")
    songs = one.songs_data or {"t": {"title": "t", "lev_mas_i": "13.0", "lev_mas": "13"}}
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    first, second = MaimaiRatingAnalyzer(), MaimaiRatingAnalyzer()
    if first.otoge_db.songs_data and first.chart_index._exact is not second.chart_index._exact:
        problems.append("each analyzer builds its own chart index, six megabytes a time, 500 of them cached")
    a, b = analysis.chart_index_for(songs, "intl"), analysis.chart_index_for(songs, "intl")
    if a._exact is not b._exact:
        problems.append("each analysis builds its own chart index, six megabytes a time, 500 of them cached")
    a.current_version = 99
    if b.current_version == 99 or a.stamp == b.stamp:
        problems.append("one player's version, or the stamp memos are keyed by, reached another player's index")
    if len(analysis.chart_index_for(songs, "jp")) and analysis.chart_index_for(songs, "jp")._exact is a._exact:
        problems.append("the Japanese index is the international one")
    return problems


@check("a jacket refresh keeps the .webp and drops the .png nothing reads beside it")
def _jackets_kept_once():
    import pathlib
    import tempfile

    from rasmai.scraping.otoge.db import CachedOtogeDB

    problems = []
    root = pathlib.Path(tempfile.mkdtemp())
    source = root / "repo" / "maimai" / "jacket"
    source.mkdir(parents=True)
    for name in ("both.png", "both.webp", "only.png"):
        (source / name).write_bytes(b"x")
    (root / "jackets").mkdir()
    (root / "jackets" / "old.png").write_bytes(b"x")
    (root / "jackets" / "old.webp").write_bytes(b"x")
    db = CachedOtogeDB.__new__(CachedOtogeDB)
    db.repo_path, db.jacket_dir = root / "repo", root / "jackets"
    db._keep_jackets()
    kept = sorted(p.name for p in db.jacket_dir.iterdir())
    if kept != ["both.webp", "old.webp", "only.png"]:
        problems.append(f"after a refresh the jackets are {kept}; a .png beside its .webp is never opened, "
                        f"and those were 78 of the folder's 98 MB")
    return problems


@check("packing an old database packs every account and source, merges the two play lists, keeps a copy and shrinks the file")
def _pack_old_rows():
    import json
    import pathlib

    from rasmai.storage.db import get_connected_account, source_state_get
    from rasmai.storage.db.pack import pack

    problems = []
    store, was = _scratch_database()
    try:
        c = store.get_database_connection()
        old, fresh = [{"idx": "1,1"}], [{"idx": "2,2"}]
        rows = [["song %d" % n, "std", "master", 99.5, 280, "13", 13.0, "", "", False, 2000] for n in range(800)]
        with c:
            for n in range(40):
                c.execute("INSERT INTO connected_accounts (user_id, region, token, latest_snapshot, created_at, updated_at) "
                          "VALUES (?, 'intl', '', ?, '', '')",
                          (f"pack-{n}", json.dumps({"charts": rows, "recentPlays": old, "recent": fresh})))
            c.execute("INSERT INTO news_state (source, payload, checked_at) VALUES ('pack', ?, '')", ("x" * 50000,))
        c.close()
        done = pack()
        if done["accounts"] != 40 or done["sources"] != 1:
            problems.append(f"packed {done}, expected all 40 accounts and the one source")
        snapshot = (get_connected_account("pack-3") or {}).get("latestSnapshot") or {}
        if "recent" in snapshot or snapshot.get("recentPlays") != fresh:
            problems.append("the later of the two play lists was not the one kept")
        if (source_state_get("pack") or {}).get("payload") != "x" * 50000:
            problems.append("a packed source payload did not read back")
        if not done["after"] < done["before"] / 2:
            problems.append(f"the file went from {done['before']} to {done['after']} bytes; VACUUM is what gives the space back")
        if not pathlib.Path(str(store.DATABASE_PATH) + ".before-pack").exists():
            problems.append("no copy of the database was kept from before packing")
    finally:
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("an account's avatar is kept as bytes beside its profile, reads back as it was, and only a new one replaces it")
def _avatar_column():
    import base64
    import json

    from rasmai.storage.db import get_connected_account, update_account_snapshot, upsert_connected_account
    from rasmai.storage.db.pack import pack

    problems = []
    store, was = _scratch_database()
    try:
        png, other = bytes(range(256)) * 24, b"\x89PNG second picture"
        encoded = base64.b64encode(png).decode("ascii")
        given = {"name": "k", "rating": 15000, "avatar_base64": encoded}
        upsert_connected_account("avatar-check", "intl", "", given, {"charts": []})
        if given.get("avatar_base64") != encoded:
            problems.append("storing a profile took the avatar out of the caller's own dict")
        c = store.get_database_connection()
        row = c.execute("SELECT official_profile, avatar, json_extract(official_profile, '$.name') AS name "
                        "FROM connected_accounts WHERE user_id = 'avatar-check'").fetchone()
        c.close()
        if "avatar_base64" in json.loads(row["official_profile"]) or row["avatar"] != png:
            problems.append("the avatar is still base64 inside the profile's JSON, 8 KB an account, rather than bytes in its column")
        if row["name"] != "k":
            problems.append("the dashboard's SQL can no longer read the name out of the stored profile")
        if ((get_connected_account("avatar-check") or {}).get("officialProfile") or {}).get("avatar_base64") != encoded:
            problems.append("the avatar did not read back as the same base64 it was stored as")

        update_account_snapshot("avatar-check", None, {"charts": [1]})
        update_account_snapshot("avatar-check", {"name": "k", "rating": 15001}, None)
        update_account_snapshot("avatar-check", {"name": "k", "rating": 15002, "avatar_base64": ""}, None)
        upsert_connected_account("avatar-check", "intl", "", {"name": "k"})
        profile = (get_connected_account("avatar-check") or {}).get("officialProfile") or {}
        if profile.get("avatar_base64") != encoded:
            problems.append("a profile saved without a picture, or none saved at all, wiped the avatar already held")
        update_account_snapshot("avatar-check", {"name": "k", "avatar_base64": base64.b64encode(other).decode("ascii")}, None)
        profile = (get_connected_account("avatar-check") or {}).get("officialProfile") or {}
        if profile.get("avatar_base64") != base64.b64encode(other).decode("ascii"):
            problems.append("a new avatar did not replace the old one")

        lean = get_connected_account("avatar-check", with_snapshot=False) or {}
        if "latestSnapshot" in lean or not (lean.get("officialProfile") or {}).get("avatar_base64"):
            problems.append("with_snapshot=False still read the stored scores, or lost the profile with them")
        if (get_connected_account("avatar-check") or {}).get("latestSnapshot") != {"charts": [1]}:
            problems.append("the stored scores no longer read by default")

        # a row stored before the column existed: pack moves its avatar out, and it reads the same either side
        c = store.get_database_connection()
        with c:
            c.execute("UPDATE connected_accounts SET avatar = NULL, official_profile = ? WHERE user_id = 'avatar-check'",
                      (json.dumps({"name": "old", "avatar_base64": encoded}),))
        c.close()
        if ((get_connected_account("avatar-check") or {}).get("officialProfile") or {}).get("avatar_base64") != encoded:
            problems.append("a profile stored before the avatar column no longer reads its avatar")
        done = pack()
        c = store.get_database_connection()
        row = c.execute("SELECT official_profile, avatar FROM connected_accounts WHERE user_id = 'avatar-check'").fetchone()
        c.close()
        if done.get("avatars") != 1 or row["avatar"] != png or "avatar_base64" in json.loads(row["official_profile"]):
            problems.append(f"packing did not move the old row's avatar into its column ({done.get('avatars')} moved)")
        if ((get_connected_account("avatar-check") or {}).get("officialProfile") or {}).get("avatar_base64") != encoded:
            problems.append("a packed avatar did not read back as it was")
    finally:
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("unlinking an account leaves no row with that person's id in any table")
def _unlink_everything():
    from rasmai.storage.db import delete_connected_account, set_beta_feedback, upsert_connected_account

    problems = []
    store, was = _scratch_database()
    try:
        upsert_connected_account("gone", "intl", "", {"name": "k"}, {"charts": []})
        set_beta_feedback("gone", "probe", "better", "fine")
        c = store.get_database_connection()
        tables = [name for (name,) in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
                  if any(col[1] == "user_id" for col in c.execute(f"PRAGMA table_info({name})").fetchall())]
        with c:
            for table in tables:
                # one row in every table keyed by a person, whatever else it needs; SQLite takes text for any type
                columns = c.execute(f"PRAGMA table_info({table})").fetchall()
                values = {col[1]: "gone" if col[1] == "user_id" else "x" for col in columns
                          if col[1] == "user_id" or (col[3] and col[4] is None) or col[5]}
                c.execute(f"INSERT OR IGNORE INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                          tuple(values.values()))
        c.close()
        delete_connected_account("gone")
        c = store.get_database_connection()
        left = [t for t in tables if c.execute(f"SELECT COUNT(*) FROM {t} WHERE user_id = 'gone'").fetchone()[0]]
        c.close()
        if left:
            problems.append(f"after unlinking, rows for that person are still in {', '.join(left)}")
    finally:
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("a first score on a chart keeps what the model expected of it beforehand, once; a first link and a replay keep nothing; "
       "the rows are the player's alone, go into their export and leave with the account")
def _first_play_guesses():
    import json

    from rasmai.bot.state import snapshots
    from rasmai.bot.state.cache import CachedAnalysis
    from rasmai.engine.analysis import ChartIndex, ChartRef, calculate_rating
    from rasmai.engine.analysis.profile.model import SCORE_MODEL
    from rasmai.storage.db import (delete_connected_account, get_connected_account, load_first_play_guesses,
                                   upsert_connected_account)

    problems = []
    index = ChartIndex("intl")
    charts = []
    for tenth in range(110, 131):
        for n in range(2):
            constant, accuracy = tenth / 10.0, round(100.4 - (tenth - 110) * 0.12 - n * 0.3, 4)
            title = f"held {tenth} {n}"
            index.add(ChartRef(title=title, chart_type="dx", difficulty="master", constant=constant, level=str(int(constant)),
                               notes=700, genre="maimai", artist="a", cover="", version=25, intl=True))
            charts.append([title, "dx", "master", accuracy, calculate_rating(constant, accuracy), str(int(constant)), constant, "", "", False, 0])
    for title in ("New One", "New Two", "New Three", "New Four"):
        index.add(ChartRef(title=title, chart_type="dx", difficulty="master", constant=12.0, level="12", notes=700,
                           genre="maimai", artist="a", cover="", version=25, intl=True))
    real = snapshots.analyzer_from_snapshot

    def stored(user_id, account):
        analyzer = real(user_id, account)
        if analyzer is not None:
            analyzer._chart_index = index       # the check's own charts, not the song database on this machine
        return analyzer

    def row(title, when, achievement, source):
        return (f"{title.casefold()}|dx|master", when, achievement, 0, "", "", source)

    store, was = _scratch_database()
    snapshots.analyzer_from_snapshot = stored
    try:
        # the snapshot also holds a chart the history lacks, as after a store that failed
        held_only = ["New Three", "dx", "master", 99.0, calculate_rating(12.0, 99.0), "12", 12.0, "", "", False, 0]
        snapshot = {"fields": list(snapshots.CHART_FIELDS), "charts": charts + [held_only]}
        for user in ("first-u", "other-u"):
            upsert_connected_account(user, "intl", "token", {"name": "p", "rating": 12000, "updatedAt": "2026-11-01T09:00:00"}, snapshot)
        # the first link: every chart is new to the store, and nothing was guessed before it
        seeded = [row(chart[0], "2026-11-01T10:00:00+00:00", chart[3], "best") for chart in charts]
        snapshots.store_scores("first-u", seeded)
        snapshots.store_scores("other-u", seeded)
        if load_first_play_guesses("first-u"):
            problems.append("the first link stored guesses, for charts nobody had guessed at")

        account = get_connected_account("first-u")
        profile = stored("first-u", account).build_profile()
        want = profile.first_pass(12.0, "master", ("new one", "dx", "master"))
        # a sitting: two runs on a chart never scored, the best the site then shows for it, and a run on a chart already held
        snapshots.store_scores("first-u", [
            row("New One", "2026-11-02T12:05:00+09:00", 98.2, "play"), row("New One", "2026-11-02T12:00:00+09:00", 97.1234, "play"),
            row("New One", "2026-11-02T04:00:00+00:00", 98.2, "best"), row(charts[0][0], "2026-11-02T12:10:00+09:00", 100.1, "play"),
        ])
        kept = load_first_play_guesses("first-u")
        if len(kept) != 1:
            problems.append(f"one chart got its first score and {len(kept)} guesses were stored")
        else:
            guess = kept[0]
            if (guess["chart_key"], guess["achievement"], guess["source"], guess["played_at"]) != ("new one|dx|master", 97.1234, "play", "2026-11-02T12:00:00+09:00"):
                problems.append(f"the guess is filed against {guess['source']} {guess['achievement']} at {guess['played_at']}, not the first run")
            if (guess["expected"], guess["upper"], guess["lower"]) != (want[0], want[1].upper, want[1].lower):
                problems.append("the stored guess is not what the profile built before the new scores expected")
            if guess["model"] != SCORE_MODEL or guess["community"] is not None or guess["guessed_from"] != "2026-11-01T09:00:00":
                problems.append(f"the guess carries model {guess['model']!r}, community {guess['community']!r}, read at {guess['guessed_from']!r}")
            if set(guess) != {"chart_key", "played_at", "achievement", "source", "expected", "upper", "lower", "community",
                              "guessed_from", "recorded_at", "model"}:
                problems.append(f"a guess row holds {sorted(guess)}")
        # the chart again: it has a score now, so nothing new is guessed and the first guess stands
        snapshots.store_scores("first-u", [row("New One", "2026-11-03T12:00:00+09:00", 99.0, "play")])
        if load_first_play_guesses("first-u") != kept:
            problems.append("a replay of the chart changed or added to its first-play guess")
        # only the best was seen: it is kept, marked as not the first run itself
        snapshots.store_scores("first-u", [row("New Two", "2026-11-04T04:00:00+00:00", 96.5, "best")])
        kept = load_first_play_guesses("first-u")
        if [guess["source"] for guess in kept] != ["play", "best"]:
            problems.append(f"after a best with no run seen, the guesses read {[guess['source'] for guess in kept]}")
        # a chart the snapshot already scored: a guess from that snapshot would have seen the score
        snapshots.store_scores("first-u", [row("New Three", "2026-11-04T12:00:00+09:00", 99.0, "play")])
        if any(guess["chart_key"] == "new three|dx|master" for guess in load_first_play_guesses("first-u")):
            problems.append("a chart the stored snapshot already scored got a first-play guess")
        # a full recent list that starts after every stored play may have lost the first run off its end
        full = [row(charts[n % len(charts)][0], f"2026-11-05T{10 + n // 60:02d}:{n % 60:02d}:00+00:00", 99.5, "play") for n in range(49)]
        snapshots.store_scores("first-u", full + [row("New Four", "2026-11-05T09:59:00+00:00", 97.0, "play")])
        late = [guess for guess in load_first_play_guesses("first-u") if guess["chart_key"] == "new four|dx|master"]
        if [guess["source"] for guess in late] != ["best"]:
            problems.append(f"a first score at the end of a full recent list is filed as {[guess['source'] for guess in late]}, not as a best")
        if load_first_play_guesses("other-u"):
            problems.append("one player's first plays stored guesses under another's id")

        cached = CachedAnalysis(user_id="first-u", region="intl", analyzer=stored("first-u", get_connected_account("first-u")),
                                recommendations=[], value_charts={})
        cached.analyzer.build_profile()
        from rasmai.bot.builders.social import build_export
        from rasmai.web.dashboard.scores import export_payload
        kept = load_first_play_guesses("first-u")
        site = export_payload(cached).get("firstPlayGuesses")
        bot = json.loads(build_export(cached, "json").fp.read().decode("utf-8")).get("firstPlayGuesses")
        if site != kept or bot != kept:
            problems.append("the player's own export, from the site or from /export, does not carry their first-play guesses")

        delete_connected_account("first-u")
        c = store.get_database_connection()
        left = c.execute("SELECT user_id, COUNT(*) FROM first_play_guesses GROUP BY user_id").fetchall()
        c.close()
        if left:
            problems.append(f"after unlinking, first-play guesses are still stored for {len(left)} account(s)")
    finally:
        snapshots.analyzer_from_snapshot = real
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("a server that removes the bot has its settings forgotten")
def _guild_left():
    import asyncio
    import types

    from rasmai.bot.core import bot
    from rasmai.storage.db import get_guild_settings, set_guild_settings

    problems = []
    store, was = _scratch_database()
    try:
        set_guild_settings("1234", {"leaderboard": False})
        set_guild_settings("5678", {"leaderboard": False})
        handler = getattr(bot, "on_guild_remove", None)
        if handler is None:
            problems.append("the bot has no on_guild_remove, so a server that removed it keeps its settings for good")
        else:
            from rasmai.bot.commands import news as command
            from rasmai.storage.db import add_news_subscription, channel_sources
            hook = "https://discord.com/api/webhooks/1/left"
            add_news_subscription("1234", "91", "maimai", hook)
            add_news_subscription("5678", "92", "maimai", hook + "2")
            dropped = []

            async def drop(url):
                dropped.append(url)
            kept = command._drop_webhook
            command._drop_webhook = drop
            try:
                asyncio.run(handler(types.SimpleNamespace(id=1234, name="left")))
            finally:
                command._drop_webhook = kept
            if get_guild_settings("1234") or not get_guild_settings("5678"):
                problems.append("leaving a server did not clear its settings, or cleared another server's")
            if channel_sources("91") or channel_sources("92") != ["maimai"] or dropped != [hook]:
                problems.append(f"leaving a server left its news ({channel_sources('91')}) or its webhooks ({len(dropped)} deleted), or touched another server's")
    finally:
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("debug exports keep the newest forty and drop the rest")
def _exports_rotate():
    import pathlib
    import tempfile

    from rasmai.util import export_debug_payload

    problems = []
    folder = pathlib.Path(tempfile.mkdtemp())
    for n in range(45):
        (folder / f"maimai-export-20200101-000000-{n:06d}.json").write_text("{}", encoding="utf-8")
    (folder / "something-else.json").write_text("{}", encoding="utf-8")
    written = export_debug_payload({"x": 1}, folder)
    kept = sorted(p.name for p in folder.glob("maimai-export-*.json"))
    if len(kept) != 40 or written.name not in kept or "maimai-export-20200101-000000-000005.json" in kept:
        problems.append(f"{len(kept)} exports after writing one to a folder of 45; the newest forty should stay")
    if not (folder / "something-else.json").exists():
        problems.append("rotating the exports deleted a file that was not one")
    return problems


@check("fetching the chart database gives up on a git that hangs instead of holding the lock for good")
def _clone_timeout():
    import pathlib
    import subprocess
    import tempfile

    from rasmai.scraping.otoge import db as otoge

    problems = []
    seen = []

    def hang(args, **kwargs):
        seen.append(kwargs.get("timeout"))
        raise subprocess.TimeoutExpired(args, kwargs.get("timeout") or 0)

    def fine(args, **kwargs):
        seen.append(kwargs.get("timeout"))

    instance = otoge.CachedOtogeDB.__new__(otoge.CachedOtogeDB)
    instance.repo_path = pathlib.Path(tempfile.mkdtemp()) / "repo"
    real = otoge.subprocess.run
    try:
        otoge.subprocess.run = fine
        instance._clone_or_update_repo()
        otoge.subprocess.run = hang
        if instance._clone_or_update_repo() is not False:
            problems.append("a git that timed out did not count as a failed fetch")
    finally:
        otoge.subprocess.run = real
    if seen[:2] != [300, 120]:
        problems.append(f"the clone and sparse-checkout ran with timeouts {seen[:2]}; without one a stalled GitHub holds every analysis")
    return problems


@check("a play is measured against the bests stored before it in real time, whatever offset each stamp was written with")
def _play_order_by_moment():
    import pathlib
    import tempfile

    from rasmai.storage.db import connection as store
    from rasmai.storage.db import history, scores

    problems = []
    was = store.DATABASE_PATH
    try:
        store.DATABASE_PATH, store._database_ready = pathlib.Path(tempfile.mkdtemp()) / "o.sqlite3", False
        chart = "song|dx|master"
        # a read stamped 06:06 at -04:00 is 10:06 UTC; it already holds the 98.5 set by the 11:52 +09:00 play
        # (02:52 UTC, hours earlier), which on the clock faces alone sorts after it
        scores.record_chart_scores("u", [
            (chart, "2026-09-29T20:00:00+09:00", 97.0, 900, "", "", "play", 1000, 1),       # an earlier play: 97.0
            (chart, "2026-09-30T11:52:00+09:00", 98.5, 950, "", "", "play", 1000, 1),       # the play that set 98.5
            (chart, "2026-09-30T06:06:40-04:00", 98.5, 950, "", "", "best"),                # the read that afterwards saw it
            (chart, "2026-09-30T23:30:00+09:00", 98.5, 950, "", "", "play", 1000, 2),       # a later play that only ties it
        ])
        marked = {p["played_at"]: p["achievement"] > p["best_before"] + 0.00005 for p in history.load_play_history("u")}
        if marked.get("2026-09-30T11:52:00+09:00") is not True:
            problems.append("the play that set the best was not marked a new best: the read made after it was counted as older")
        if marked.get("2026-09-30T23:30:00+09:00") is not False:
            problems.append("a play that only tied a stored best was marked a new best")
        if marked.get("2026-09-29T20:00:00+09:00") is not True:
            problems.append("the first play on the chart was not a new best")
        ordered = [row["played_at"] for row in scores.load_chart_scores("u", [chart])]
        if ordered != ["2026-09-29T20:00:00+09:00", "2026-09-30T11:52:00+09:00", "2026-09-30T06:06:40-04:00", "2026-09-30T23:30:00+09:00"]:
            problems.append(f"a chart's scores are not in the order they happened: {ordered}")
        recorded = {p["played_at"]: p["best_before"] for p in scores.load_recorded_plays("u")}
        if recorded.get("2026-09-30T11:52:00+09:00") != 97.0:
            problems.append(f"the model's self-check saw best {recorded.get('2026-09-30T11:52:00+09:00')} before the play, not 97.0")
    finally:
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("each region reads its own chart file, a Japan-only song is still found for the international game, and both tables survive the cache")
def _region_tables():
    import json
    import pathlib
    import tempfile

    from rasmai.scraping.otoge.db import CachedOtogeDB
    from rasmai.scraping.otoge.loader import load_songs_from_repo

    def song(title, level, constant, intl="1"):
        return {"title": title, "artist": "A", "image_url": f"{title}.png", "version": "26014", "intl": intl,
                "dx_lev_mas": level, "dx_lev_mas_i": constant}

    problems = []
    root = pathlib.Path(tempfile.mkdtemp())
    data = root / "repo" / "maimai" / "data"
    data.mkdir(parents=True)
    # Japan has re-rated "Both" to 13 and has a song the international game has not got; the international file has one Japan lacks
    (data / "music-ex.json").write_text(json.dumps([song("Both", "13", "13.0"), song("JapanOnly", "12", "12.2", intl="0")]), encoding="utf-8")
    (data / "music-ex-intl.json").write_text(json.dumps([song("Both", "12+", "12.9"), song("IntlOnly", "11", "11.4")]), encoding="utf-8")
    db = CachedOtogeDB(str(root / "cache"))
    db.repo_path = root / "repo"
    if not load_songs_from_repo(db):
        return ["a checkout with both files read nothing"]
    shown = lambda table, title: (table[title.lower()]["dx_lev_mas"], table[title.lower()]["dx_lev_mas_i"]) if title.lower() in table else None
    if shown(db.songs_for("jp"), "Both") != ("13", "13.0"):
        problems.append(f"a Japan player's chart reads {shown(db.songs_for('jp'), 'Both')}, not what music-ex.json says")
    for region in ("intl", None, "cn"):
        if shown(db.songs_for(region), "Both") != ("12+", "12.9"):
            problems.append(f"an international player's ({region}) chart reads {shown(db.songs_for(region), 'Both')}, not what music-ex-intl.json says")
    if shown(db.songs_for("intl"), "JapanOnly") is None:
        problems.append("a song only music-ex.json has was left out of the international table, so a score on it would find no chart")
    if shown(db.songs_for("jp"), "IntlOnly") is not None:
        problems.append("a song only the international file has reached the Japan table")
    again = CachedOtogeDB(str(root / "cache"))
    if shown(again.songs_for("jp"), "Both") != ("13", "13.0") or shown(again.songs_for("intl"), "Both") != ("12+", "12.9"):
        problems.append("the two tables did not both come back from the cache")
    # a cache from before the international table: Japan's table stands in, and a fetch is wanted
    old = CachedOtogeDB(str(root / "old"))
    old.songs_data = db.songs_data
    (root / "old" / "jackets" / "x.png").parent.mkdir(exist_ok=True)
    (root / "old" / "jackets" / "x.png").write_bytes(b"x")
    old.last_update_file.write_text(__import__("datetime").datetime.now().isoformat())      # fresh and with jackets: only the missing table is a reason to fetch
    from rasmai.scraping.otoge import db as module
    was = module._intl_tried
    module._intl_tried = False
    try:
        if old.songs_for("intl") is not old.songs_data or not old._should_update():
            problems.append("a cache with no international table did not fall back to Japan's and ask for a fetch")
        module._intl_tried = True
        if old._should_update():
            problems.append("a cache with no international table asked for a fetch again after one was tried")
    finally:
        module._intl_tried = was
    return problems


@check("the daily read is due only for an account that turned it on, not for one that never saved a setting or saved a different one")
def _history_default_off():
    from datetime import timedelta

    from rasmai.bot.state.prefs import DEFAULTS
    from rasmai.storage.db import quiet_reads_due, set_user_settings, upsert_connected_account

    problems = []
    store, was = _scratch_database()
    try:
        for user_id in ("never-saved", "other-setting", "off", "on"):
            upsert_connected_account(user_id, "intl", f"cookie://{user_id}")
        set_user_settings("other-setting", {"layout": "both"})
        set_user_settings("off", {"history": False})
        set_user_settings("on", {"history": True})
        due = sorted(row["userId"] for row in quiet_reads_due(timedelta(0)))
        if DEFAULTS["history"] is not False:
            problems.append("the history setting's default changed; quiet_reads_due and the privacy page say it is off")
        if due != ["on"]:
            problems.append(f"the accounts due a daily read are {due}, expected only the one that turned it on")
    finally:
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("the daily read is turned off for everyone at the first start after the change, and one turned on later is kept at the next")
def _history_reset_once():
    from datetime import timedelta

    from rasmai.storage.db import get_user_settings, quiet_reads_due, set_user_settings, upsert_connected_account

    problems = []
    store, was = _scratch_database()
    try:
        upsert_connected_account("on", "intl", "cookie://on")
        set_user_settings("on", {"history": True, "notify": True, "layout": "image", "beta": {"x": True}})
        connection = store.get_database_connection()
        with connection:
            connection.execute("INSERT INTO user_settings (user_id, settings, updated_at) VALUES ('broken', 'not json', '')")
        # as a database from before the change opens
        connection.execute("PRAGMA user_version = 0")
        store._database_ready = False
        if quiet_reads_due(timedelta(0)) or get_user_settings("on") != {"notify": True, "layout": "image", "beta": {"x": True}}:
            problems.append(f"after the reset the stored settings are {get_user_settings('on')}")
        set_user_settings("on", {"history": True})
        store._database_ready = False
        if [row["userId"] for row in quiet_reads_due(timedelta(0))] != ["on"]:
            problems.append("a daily read turned on after the reset was turned off again at the next start")
    finally:
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("the copy kept from before packing holds no login codes and no sign-ins sealed for an app, while the live database keeps its own")
def _pack_copy_short_lived():
    import pathlib
    import sqlite3
    import time

    from rasmai.security import encrypt_token
    from rasmai.storage.db import issue_login_code, oauth_app_add, oauth_code_add, peek_login_code, upsert_connected_account
    from rasmai.storage.db.pack import pack

    problems = []
    store, was = _scratch_database()
    try:
        upsert_connected_account("pack-copy", "intl", "cookie://x", {"name": "k"})
        oauth_app_add("a" * 24, "pack-copy", "dev", "app", 5)
        sealed = encrypt_token("B" * 64, "oauth:" + "a" * 24)
        oauth_code_add("h" * 64, "a" * 24, "https://x.test/cb", "maimai:clal", "c" * 43, sealed, 0, int(time.time()) + 600)
        code = issue_login_code("pack-copy", "intl")
        pack()
        copy_path = pathlib.Path(str(store.DATABASE_PATH) + ".before-pack")
        copy = sqlite3.connect(str(copy_path))
        left = {table: copy.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("connected_accounts", "oauth_tickets", "oauth_codes", "oauth_tokens", "login_codes")}
        copy.close()
        if left != {"connected_accounts": 1, "oauth_tickets": 0, "oauth_codes": 0, "oauth_tokens": 0, "login_codes": 0}:
            problems.append(f"the copy from before packing holds {left}; nothing ever purges it, so what lives minutes must not be in it")
        if sealed.encode() in copy_path.read_bytes():
            problems.append("a sign-in sealed for an app can still be read out of the copy's file")
        if not peek_login_code(code):
            problems.append("emptying the copy took the live database's login code with it")
    finally:
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("a checkpoint a reader stopped from emptying the log after a delete is noted, and tried again by the sweep")
def _checkpoint_retried():
    from rasmai.storage.db import accounts, purge_expired_accounts

    class Busy:
        def execute(self, sql):
            return self

        def fetchone(self):
            return (1, 5, 0)

    problems = []
    store, was = _scratch_database()
    owed = accounts._log_owed
    try:
        accounts._empty_log(Busy())
        if not accounts._log_owed:
            problems.append("a checkpoint that answered busy was taken for done, so the deleted rows stay in the log")
        purge_expired_accounts(days=0)
        if accounts._log_owed:
            problems.append("the sweep did not try the checkpoint again")
    finally:
        accounts._log_owed = owed
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("a rate limiter flooded with new keys stays inside its bound, forgets the ones seen longest ago, and does not slow down")
def _limiter_flood():
    import time

    from rasmai.security import RateLimiter

    problems = []
    limiter = RateLimiter(2, 60, max_keys=10)
    if [limiter.allow("a") for _ in range(3)] != [True, True, False]:
        problems.append("the limit itself no longer holds")
    for number in range(9):
        limiter.allow(f"k{number}")
    limiter.allow("a")
    for number in range(9, 12):
        limiter.allow(f"k{number}")
    if len(limiter._events) > 10 or "k0" in limiter._events or limiter.allow("a"):
        problems.append(f"after a flood the table is {list(limiter._events)}; the client seen a moment ago should still be held to its limit")
    big = RateLimiter(120, 60)
    for number in range(30000):
        big.allow(f"k{number}")
    started = time.perf_counter()
    for number in range(2000):
        big.allow(f"x{number}")
    each = (time.perf_counter() - started) / 2000
    if len(big._events) > big.max_keys or each > 0.0002:
        problems.append(f"with {len(big._events)} keys held one call takes {each * 1e6:.0f} microseconds; it was reading the whole table each time")
    return problems


@check("a start with the sealing key read from secret.key beside the database says so in the log, and says nothing once MAIMAI_TOKEN_KEY is set")
def _key_beside_database_warns():
    import logging
    import os
    from unittest import mock

    from rasmai import security

    class Seen(logging.Handler):
        def __init__(self):
            super().__init__()
            self.lines = []

        def emit(self, record):
            self.lines.append(record.getMessage())

    def warned(environment):
        seen = Seen()
        security.logger.addHandler(seen)
        security._token_keys = None
        try:
            # the secret is stood in for, so nothing here reads or writes a key file
            with mock.patch.dict(os.environ, environment), mock.patch.object(security, "get_master_secret", lambda: "a-stand-in"), \
                    mock.patch.object(security, "_stretch", lambda secret: secret):
                security._aead_keys()
        finally:
            security.logger.removeHandler(seen)
        return [line for line in seen.lines if "MAIMAI_TOKEN_KEY" in line]

    problems = []
    kept = security._token_keys
    try:
        if len(warned({"MAIMAI_TOKEN_KEY": "", "MAIMAI_TOTP_SECRET": ""})) != 1:
            problems.append("no warning when the key for every stored sign-in comes from the file beside the database")
        if warned({"MAIMAI_TOKEN_KEY": "kept-elsewhere", "MAIMAI_TOTP_SECRET": ""}) or warned({"MAIMAI_TOKEN_KEY": "", "MAIMAI_TOTP_SECRET": "from-the-environment"}):
            problems.append("the warning is logged although the key does not come from the file beside the database")
    finally:
        security._token_keys = kept
    return problems


@check("settings saved at the same moment all survive, every challenge level /settings offers is kept, and a deleted account leaves the anonymous statistics too")
def _settings_together():
    import pathlib, tempfile
    from concurrent.futures import ThreadPoolExecutor
    from rasmai.bot.state import cohort, forget
    from rasmai.bot.commands.choices import CHALLENGE_CHOICES
    from rasmai.bot.state.prefs import get_prefs, update_prefs
    from rasmai.storage.db import change_user_settings, connection as store, get_user_settings
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    problems, dropped, kept = [], [], cohort.drop
    try:
        get_user_settings("u")
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda n: change_user_settings("u", lambda settings: settings.update({f"k{n}": n})), range(40)))
        if len(get_user_settings("u")) != 40:
            problems.append(f"of 40 settings saved at once {len(get_user_settings('u'))} were kept")
        for choice in CHALLENGE_CHOICES:
            if update_prefs("u", challenge=choice.value)["challenge"] != choice.value or get_prefs("u")["challenge"] != choice.value:
                problems.append(f"/settings offers {choice.value} and saves {get_prefs('u')['challenge']}")
        if get_user_settings("u").get("k7") != 7:
            problems.append("saving a preference wiped a setting that is not one")
        cohort.drop = dropped.append
        forget.forget_user("u")
        if dropped != ["u"]:
            problems.append("a deleted account stays in the anonymous statistics until the next build")
    finally:
        cohort.drop = kept
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("a stored play carries its track number to the warm-up reading, and a play count already held outlives a failed page")
def _track_and_counts():
    import pathlib, tempfile, types
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    from rasmai.storage.db import connection as store, load_recorded_plays, record_chart_scores
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    problems = []
    try:
        record_chart_scores("u", [("a|dx|master", "2026-10-02T13:05:00+09:00", 99.0, 1, "", "", "play", 3, 2, None)])
        plays = load_recorded_plays("u")
        if [(play.get("key"), play.get("track")) for play in plays] != [("a|dx|master", 2)]:
            problems.append(f"a play on track 2 was loaded as {plays}")
        reader = MaimaiRatingAnalyzer.__new__(MaimaiRatingAnalyzer)
        reader.songs = [types.SimpleNamespace(stored="", name="A", chart_type="dx", difficulty_type=difficulty) for difficulty in ("master", "expert")]
        reader.play_counts, reader._official_session = {("a", "dx", "master"): 12}, object()

        def broken(*args):
            raise ValueError("HTTP 500")
        reader._fetch_official_html = broken
        fetched = reader.fetch_official_play_counts([("1", "A", "dx")])
        if ("a", "dx", "master") in fetched or ("a", "dx", "expert") not in fetched:
            problems.append(f"a failed page replaced a known count: {fetched}")
    finally:
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("a file is swapped in whole: a write that fails leaves the old copy and nothing beside it")
def _whole_files():
    import os, pathlib, tempfile
    from unittest import mock
    from rasmai.util import write_whole
    path = pathlib.Path(tempfile.mkdtemp()) / "a.bin"
    write_whole(path, b"old")
    try:
        with mock.patch.object(os, "replace", side_effect=OSError("disk")):
            write_whole(path, b"new")
    except OSError:
        pass
    if path.read_bytes() != b"old" or len(list(path.parent.iterdir())) != 1:
        return [f"after a failed write the folder holds {[(p.name, p.read_bytes()) for p in path.parent.iterdir()]}"]


@check("the website's container is given only what the website reads, never the bot's whole .env")
def _site_environment():
    import re
    from tools.checks import ROOT
    web = (ROOT / "docker-compose.yml").read_text(encoding="utf-8").split("\n  web:\n")[1]
    given = set(re.findall(r"^      ([A-Z_]+): ", web, re.M))
    read = set()
    for folder in ("lib", "app"):
        for path in (ROOT / "web" / folder).rglob("*.ts*"):
            read |= set(re.findall(r"process\.env\.([A-Z_]+)", path.read_text(encoding="utf-8")))
    read -= {"NODE_ENV", "SWC_NATIVE_BINDING_CACHE", "MAIMAI_TOTP_SECRET"}     # the last is only read where no session secret is set, and compose asks for one
    problems = [f"docker-compose.yml does not give the site {name}, which it reads" for name in sorted(read - given)]
    problems += [f"docker-compose.yml gives the site {name}, which it never reads" for name in sorted(given - read)]
    if "env_file" in web:
        problems.append("the site's container still gets the bot's whole .env")
    return problems
