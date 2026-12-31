
from tools.checks import ROOT, check
from tools.checks.stubs import card_controls, card_text


@check("an expired maimai session is flagged until the player links again")
def _expired():
    import tempfile, pathlib
    from rasmai.storage.db import connection as store
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    try:
        from rasmai.storage.db import get_connected_account, mark_session_expired, upsert_connected_account
        problems = []
        upsert_connected_account("u1", "intl", "cookie://abc")
        if get_connected_account("u1")["sessionExpired"]:
            problems.append("a freshly linked account is already flagged")
        mark_session_expired("u1", "2026-09-13T10:00:00")
        if get_connected_account("u1")["sessionExpired"] != "2026-09-13T10:00:00":
            problems.append("the refusal was not recorded")
        mark_session_expired("u1", "2026-09-14T10:00:00")
        if get_connected_account("u1")["sessionExpired"] != "2026-09-13T10:00:00":
            problems.append("a later refusal moved the date; it should keep the first one")
        upsert_connected_account("u1", "intl", "cookie://new")
        if get_connected_account("u1")["sessionExpired"]:
            problems.append("linking again did not clear the flag, so the banner would never go away")
        # not every refusal is a dead cookie: maimai serves the same error page for passing faults,
        # so a read that lands afterwards has to clear the flag without making anyone link again
        from rasmai.storage.db import update_account_snapshot
        mark_session_expired("u1", "2026-09-13T10:00:00")
        update_account_snapshot("u1", {"name": "Nek"}, {"charts": []})
        if get_connected_account("u1")["sessionExpired"]:
            problems.append("a read that succeeded left the account flagged as expired")
        return problems
    finally:
        store.DATABASE_PATH = was
        store._database_ready = False


@check("after a command, someone whose maimai sign-in is refused is told privately to link again, with a link, once a day and not after every command, nor after /login or when the sign-in works")
def _relink_reminder():
    import asyncio, tempfile, pathlib, types
    from datetime import timedelta

    import discord
    from rasmai.bot import core
    from rasmai.storage.db import connection as store
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    try:
        from rasmai.storage.db import mark_session_expired, upsert_connected_account
        problems = []
        upsert_connected_account("111", "intl", "cookie://abc")
        upsert_connected_account("222", "intl", "cookie://def")
        mark_session_expired("111")
        core._relink_said.clear()

        def ran(user_id, name, fails=False):
            sent = []

            class Followup:
                async def send(self, text=None, **options):
                    if fails:
                        raise discord.HTTPException(types.SimpleNamespace(status=404, reason="nope"), "never answered")
                    sent.append((text if text is not None else card_text(options.get("view")), options))
            interaction = types.SimpleNamespace(user=types.SimpleNamespace(id=user_id), followup=Followup(), extras={})
            asyncio.run(core.on_app_command_completion(interaction, types.SimpleNamespace(qualified_name=name)))
            return sent
        from rasmai.storage import db
        kept_account, unpacked = db.get_connected_account, []

        def account(user_id, with_snapshot=True):
            unpacked.append(with_snapshot)
            return kept_account(user_id, with_snapshot)
        db.get_connected_account = account
        try:
            told = ran("111", "best50")
        finally:
            db.get_connected_account = kept_account
        if any(unpacked) or not unpacked:
            problems.append(f"the reminder read the account with its stored scores ({unpacked}), after every command")
        if len(told) != 1:
            problems.append(f"someone who needs to link again was told {told} after a command")
        else:
            text, options = told[0]
            buttons = [item for item in card_controls(options.get("view")) if getattr(item, "url", None)]
            if options.get("ephemeral") is not True or "needs to be relinked" not in text or "can't fetch anything new" not in text \
                    or not buttons or not buttons[0].url.endswith("/me/#relink"):
                problems.append(f"the reminder was {text!r} with {options}")
        if ran("111", "plates") or ran("111", "recent"):
            problems.append("a second command the same day was reminded again")
        core._relink_said["111"] -= timedelta(days=1)
        if len(ran("111", "plates")) != 1:
            problems.append("a day later there was no reminder")
        core._relink_said.clear()
        if ran("111", "login") or ran("222", "best50"):
            problems.append("the reminder came after /login, or for someone whose sign-in works")
        try:
            ran("111", "best50", fails=True)
        except Exception as error:
            problems.append(f"a command that never answered made the reminder fail: {error!r}")
        if "111" in core._relink_said:
            problems.append("a reminder that never arrived was counted as the day's")
        return problems
    finally:
        store.DATABASE_PATH = was
        store._database_ready = False


@check("a command that meets a refused login says so once: the relink message with its button, as the note on the last read or as the reply itself, and no reminder after it")
def _relink_once():
    import asyncio, tempfile, pathlib, types

    from rasmai.bot import core
    from rasmai.bot.builders.results import stored, view
    from rasmai.scraping.scraper import SessionRejected
    from rasmai.storage.db import connection as store
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    kept = stored._analysis_from_store
    problems = []
    try:
        from rasmai.storage.db import get_connected_account, mark_session_expired, upsert_connected_account
        upsert_connected_account("555", "intl", "cookie://abc")
        mark_session_expired("555")

        def interaction():
            sent = []

            class Followup:
                async def send(self, text=None, **options):
                    sent.append((text if text is not None else card_text(options.get("view")), options))
            return types.SimpleNamespace(user=types.SimpleNamespace(id=555), followup=Followup(), extras={}), sent

        async def from_store(user_id, account):
            return "the last read"
        stored._analysis_from_store = from_store
        core._relink_said.clear()
        # results from the last read: the note under them is the relink message
        first, sent = interaction()
        got = asyncio.run(stored._stale_analysis(first, "555", get_connected_account("555", False), SessionRejected("refused")))
        asyncio.run(core.on_app_command_completion(first, types.SimpleNamespace(qualified_name="analyze")))
        buttons = [item for item in card_controls(sent[0][1].get("view")) if getattr(item, "url", None)] if sent else []
        if got != "the last read" or len(sent) != 1 or "needs to be relinked" not in sent[0][0] or "last read" not in sent[0][0] or not buttons \
                or "refused" in sent[0][0]:
            problems.append(f"a command shown the last read sent {[text for text, _ in sent]}")
        # the same day again: one line saying how old the scores are, not the whole message
        again, sent = interaction()
        asyncio.run(stored._stale_analysis(again, "555", get_connected_account("555", False), SessionRejected("refused")))
        if len(sent) != 1 or "needs to be relinked" in sent[0][0] or "last read" not in sent[0][0] or "/login" not in sent[0][0]:
            problems.append(f"a second stale result the same day sent {[text for text, _ in sent]}")
        core._relink_said.clear()
        # another failure says what it was, with no relink message
        other, sent = interaction()
        asyncio.run(stored._stale_analysis(other, "555", get_connected_account("555", False), TimeoutError()))
        if len(sent) != 1 or "needs to be relinked" in sent[0][0] or "/refresh" not in sent[0][0] or other.extras:
            problems.append(f"a read that timed out sent {[text for text, _ in sent]}")
        # nothing stored to show: the reply is the relink message, and nothing follows
        bare, sent = interaction()
        reply = asyncio.run(view.failure_reply(bare, "Something went wrong while analyzing your account.", SessionRejected("refused")))
        asyncio.run(core.on_app_command_completion(bare, types.SimpleNamespace(qualified_name="analyze")))
        relinks = [item for item in card_controls(reply["view"]) if getattr(item, "url", None)]
        if reply["content"] is not None or "needs to be relinked" not in card_text(reply["view"]) or not relinks or sent:
            problems.append(f"a command with nothing to show replied {card_text(reply['view'])!r} and then sent {sent}")
        plain = asyncio.run(view.failure_reply(bare, "Couldn't look that up.", ValueError("bad page")))
        if plain["content"] is not None or not card_text(plain["view"]).startswith("### Couldn't look that up.") \
                or any(getattr(item, "url", None) for item in card_controls(plain["view"])):
            problems.append(f"another failure replied {card_text(plain['view'])!r}")
    finally:
        stored._analysis_from_store = kept
        store.DATABASE_PATH = was
        store._database_ready = False
    return problems


@check("the daily read is offered once ever, after /recent, to somebody whose maimai sign-in works and who has it off, and only their yes turns it on")
def _daily_read_offer():
    import asyncio, pathlib, tempfile, types

    from rasmai.bot import core
    from rasmai.bot.state.prefs import get_prefs, update_prefs
    from rasmai.bot.ui import cards
    from rasmai.bot.ui.daily_read import DailyReadOffer
    from rasmai.storage.db import connection as store
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    kept_edit, problems = cards.edit, []
    try:
        from rasmai.storage.db import link_server, upsert_connected_account
        for user_id in ("1", "2", "3"):
            upsert_connected_account(user_id, "intl", "cookie://x")
        update_prefs("2", history=True)
        link_server("4", "Mythos", "MYT", "sid=1")

        def ran(user_id, name):
            sent = []

            class Followup:
                async def send(self, text=None, **options):
                    sent.append(options)
            interaction = types.SimpleNamespace(user=types.SimpleNamespace(id=user_id), followup=Followup(), extras={})
            asyncio.run(core.on_app_command_completion(interaction, types.SimpleNamespace(qualified_name=name)))
            return sent
        if ran("1", "best50"):
            problems.append("the offer came after a command that is not /recent")
        offer = ran("1", "recent")
        if len(offer) != 1 or offer[0].get("ephemeral") is not True or not isinstance(offer[0].get("view"), DailyReadOffer) or offer[0].get("wait") is not True:
            problems.append(f"/recent offered the daily read {len(offer)} time(s), or not privately")
        if get_prefs("1")["history"]:
            problems.append("being offered the daily read switched it on")
        if ran("1", "recent") or ran("2", "recent") or ran("4", "recent"):
            problems.append("offered twice, or to somebody who has it on or has no maimai sign-in")

        async def edit(*args):
            return None
        cards.edit = edit

        class Response:
            async def defer(self):
                return None
        press = types.SimpleNamespace(response=Response())

        async def answer(user_id, pick):
            view = DailyReadOffer(int(user_id))
            await (view._accept if pick else view._decline)(press)
        asyncio.run(answer("3", False))
        if get_prefs("3")["history"]:
            problems.append("no thanks switched the daily read on")
        asyncio.run(answer("3", True))
        if not get_prefs("3")["history"]:
            problems.append("turn on left the daily read off")
    finally:
        cards.edit = kept_edit
        store.DATABASE_PATH = was
        store._database_ready = False
    return problems


@check("an account left expired for 60 days is deleted with everything stored for it, and no other")
def _expired_purge():
    import tempfile, pathlib
    from datetime import datetime
    from rasmai.storage.db import connection as store
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    try:
        from rasmai.storage.db import (expired_accounts_due, get_connected_account, get_database_connection,
                                       mark_session_expired, purge_expired_accounts, session_deletes_at,
                                       upsert_connected_account)
        now = datetime(2026, 10, 20, 12, 0, 0)
        problems = []
        for user_id in ("old", "edge", "young", "fine", "relinked"):
            upsert_connected_account(user_id, "intl", f"cookie://{user_id}")
        mark_session_expired("old", "2026-08-17T07:08:00")        # 64 days before `now`
        mark_session_expired("edge", "2026-08-21T12:00:00")       # exactly 60 days
        mark_session_expired("young", "2026-08-31T15:51:00")      # 50 days
        mark_session_expired("relinked", "2026-08-01T00:00:00")
        upsert_connected_account("relinked", "intl", "cookie://again")   # linked again: the flag is cleared
        connection = get_database_connection()
        try:
            with connection:
                for user_id in ("old", "young"):
                    connection.execute("INSERT INTO rating_history (user_id, recorded_at, rating, best50, new_total, "
                                       "old_total, charts, plays) VALUES (?, ?, 13000, 13000, 4000, 9000, 1, 1)",
                                       (user_id, "2026-09-10T00:00:00"))
        finally:
            connection.close()

        if session_deletes_at("2026-09-16T07:08:00") != "2026-11-15T07:08:00":
            problems.append(f"the deletion date is not 60 days on: {session_deletes_at('2026-09-16T07:08:00')}")
        if session_deletes_at(""):
            problems.append("an account that is not expired was given a deletion date")
        due = [row["userId"] for row in expired_accounts_due(now)]
        if due != ["old", "edge"]:
            problems.append(f"due for deletion {due}, expected ['old', 'edge'] oldest first")
        if get_connected_account("old") is None:
            problems.append("listing what is due deleted something; it has to read only")
        # "old" is also a developer: the application is other people's way in, and outlives a maimai sign-in left to lapse
        connection = get_database_connection()
        try:
            with connection:
                connection.execute("INSERT INTO oauth_apps (id, user_id, name, created_at) VALUES ('app-of-old', 'old', 'Old app', '2026-09-01T00:00:00')")
        finally:
            connection.close()
        gone = purge_expired_accounts(now)
        if sorted(gone) != ["edge", "old"]:
            problems.append(f"deleted {gone}, expected old and edge")
        from rasmai.storage.db import delete_connected_account
        connection = get_database_connection()
        try:
            kept_apps = [row[0] for row in connection.execute("SELECT id FROM oauth_apps WHERE user_id = 'old'")]
        finally:
            connection.close()
        from rasmai.storage.db import account_exists
        if not account_exists("old") or account_exists("edge"):
            problems.append("a developer whose sign-in was deleted no longer counts as an account, so they could never link maimai again")
        if kept_apps != ["app-of-old"]:
            problems.append(f"an expired sign-in's deletion took its developer's applications with it: {kept_apps}")
        delete_connected_account("old")
        connection = get_database_connection()
        try:
            if connection.execute("SELECT 1 FROM oauth_apps WHERE user_id = 'old'").fetchone():
                problems.append("deleting an account outright left its applications behind")
        finally:
            connection.close()
        for user_id in ("old", "edge"):
            if get_connected_account(user_id) is not None:
                problems.append(f"{user_id} was reported deleted but is still linked")
        for user_id in ("young", "fine", "relinked"):
            if get_connected_account(user_id) is None:
                problems.append(f"{user_id} was deleted, but it is not 60 days expired")
        connection = get_database_connection()
        try:
            left = {row["user_id"] for row in connection.execute("SELECT user_id FROM rating_history")}
        finally:
            connection.close()
        if left != {"young"}:
            problems.append(f"rating history left behind after the delete: {sorted(left)}")
        if purge_expired_accounts(now):
            problems.append("a second sweep deleted something again")
        if purge_expired_accounts(now, days=0) or expired_accounts_due(now, days=0):
            problems.append("an allowance of 0 days should keep expired accounts, not delete them")
        return problems
    finally:
        store.DATABASE_PATH = was
        store._database_ready = False


@check("nobody is deleted while a source of theirs still works: a lapsed maimai sign-in beside one is given up at the point its warning would have gone, scores kept; "
       "an account with no source left is counted from when the sweep first sees it, warned 14 and 2 days ahead, once each, deleted at 60 days and taken off the count once linked again; "
       "settings alone are left, and an allowance of 0 days deletes nobody")
def _idle_clock():
    import tempfile, pathlib
    from datetime import datetime, timedelta
    from rasmai.storage.db import connection as store
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    problems = []
    try:
        from rasmai.storage.db import (account_deletes_at, accounts_to_warn, change_user_settings, drop_session, expired_accounts_due, follow_kamaitachi,
                                       get_connected_account, get_database_connection, get_linked, get_user_settings, link_server, linked_session, mark_deletion_warned,
                                       mark_session_expired, note_idle_accounts, postpone_account_deletions, purge_expired_accounts, record_chart_scores,
                                       upsert_connected_account)
        now = datetime(2026, 10, 20, 12, 0, 0)

        def idle():
            connection = get_database_connection()
            try:
                return {row["user_id"]: row["since"] for row in connection.execute("SELECT user_id, since FROM idle_accounts")}
            finally:
                connection.close()

        for user_id in ("alone", "mythos", "missless", "follows", "early"):
            upsert_connected_account(user_id, "intl", f"cookie://{user_id}")
            record_chart_scores(user_id, [("song|dx|master", "2026-09-27T06:27:00+09:00", 99.0, 0, "", "", "play")])
        link_server("mythos", "Mythos", "MYT", "sid=1")
        link_server("missless", "Missless", "MIS", "sid=2")
        follow_kamaitachi("follows", "someone", "intl", "key")
        link_server("early", "Mythos", "MYT", "sid=3")
        for user_id in ("alone", "mythos", "missless", "follows"):
            mark_session_expired(user_id, "2026-08-17T07:08:00")      # 64 days before `now`
        mark_deletion_warned("alone", "2026-10-14T07:08:00")
        mark_session_expired("early", "2026-10-10T00:00:00")         # 10 days: its warning would not have gone yet
        link_server("only-mythos", "Mythos", "MYT", "sid=4")          # no maimai at all, and Mythos works
        link_server("dead", "Missless", "MIS", "sid=5")
        drop_session("dead", "Missless", "sid=5")                    # no maimai at all, and Missless stopped taking the sign-in
        change_user_settings("settings", lambda settings: settings.update(layout="list"))

        if [row["userId"] for row in expired_accounts_due(now)] != ["alone"] or account_deletes_at("mythos") or account_deletes_at("alone") != "2026-10-16T07:08:00":
            problems.append(f"an account another source still reads is due for deletion, or the one with none is not: {expired_accounts_due(now)}")
        if idle():
            problems.append("listing what is due noted somebody as idle; it has to read only")
        if sorted(note_idle_accounts(now)) != ["follows", "missless", "mythos"]:
            problems.append("a lapsed sign-in beside a working source was not given up, or one before its warning date was")
        for user_id in ("mythos", "missless", "follows"):
            account = get_connected_account(user_id, False) or {}
            if account.get("token") or account.get("sessionExpired") or account_deletes_at(user_id):
                problems.append(f"{user_id}: the dead sign-in is still stored, or the account still has a deletion date")
        if not (get_connected_account("early", False) or {}).get("token") or (get_connected_account("follows", False) or {}).get("kamaitachi") != "someone":
            problems.append("a sign-in lapsed for ten days was given up, or giving one up took the Kamaitachi profile")
        if idle() != {"dead": "2026-10-20T12:00:00"}:
            problems.append(f"the accounts counted as idle are {idle()}, expected only the one with no source left, from now")
        if purge_expired_accounts(now) != ["alone"] or accounts_to_warn(now):
            problems.append("the sweep deleted somebody a source still reads, kept the one with none, or warned about an account first seen idle today")
        connection = get_database_connection()
        try:
            kept = {row[0] for row in connection.execute("SELECT DISTINCT user_id FROM chart_scores")}
        finally:
            connection.close()
        if kept != {"mythos", "missless", "follows", "early"} or linked_session("mythos", "Mythos") != "sid=1":
            problems.append(f"giving up a sign-in took scores or a private server's link: {sorted(kept)}")

        # 46 days on, the first warning; downtime moves the date and does not send it again
        first = now + timedelta(days=46)
        note_idle_accounts(first)
        if [(row["userId"], row["lead"]) for row in accounts_to_warn(first)] != [("dead", 14)] or accounts_to_warn(first - timedelta(hours=1)):
            problems.append(f"the idle account was not warned 14 days ahead: {accounts_to_warn(first)}")
        mark_deletion_warned("dead", lead=14)
        postpone_account_deletions(["intl"], timedelta(hours=1))
        if accounts_to_warn(first + timedelta(hours=1)):
            problems.append("an hour of downtime sent the first warning again")
        postpone_account_deletions(["intl"], timedelta(hours=-1))
        # 58 days on: the last warning, for the idle account, and the date it names
        later = now + timedelta(days=58)
        note_idle_accounts(later)
        warned = accounts_to_warn(later)
        if [(row["userId"], row["idle"], row["deletesAt"]) for row in warned] != [("dead", True, "2026-12-19T12:00:00")] or idle() != {"dead": "2026-10-20T12:00:00"}:
            problems.append(f"the idle account was not warned two days ahead, or its count began again: {warned} {idle()}")
        mark_deletion_warned("dead")
        if accounts_to_warn(later):
            problems.append("an owner already warned would be messaged again")
        # while maimai DX NET is down the idle count waits as the others do
        if postpone_account_deletions(["intl"], timedelta(hours=1)) != 1 or idle() != {"dead": "2026-10-20T13:00:00"}:
            problems.append(f"an hour of downtime did not move the idle account's deadline: {idle()}")
        # linked again between the listing and the delete: kept, and off the count
        due = now + timedelta(days=60, hours=2)
        if [row["userId"] for row in expired_accounts_due(due)] != ["dead"]:
            problems.append(f"at 60 days the idle account is not due: {expired_accounts_due(due)}")
        link_server("dead", "Missless", "MIS", "sid=6")
        if purge_expired_accounts(due) or not get_linked("dead", "Missless"):
            problems.append("an account linked again after the listing was deleted")
        note_idle_accounts(due)
        if idle():
            problems.append("an account linked again stayed on the count")
        # the sign-in ends again: the count starts over, with a fresh warning, and runs out 60 days after that
        drop_session("dead", "Missless", "sid=6")
        note_idle_accounts(due)
        if idle() != {"dead": due.isoformat(timespec="seconds")} or purge_expired_accounts(due + timedelta(days=59)):
            problems.append(f"a second lapse did not start a new count: {idle()}")
        if [row["userId"] for row in accounts_to_warn(due + timedelta(days=59))] != ["dead"]:
            problems.append("a second lapse is not warned about again")
        if purge_expired_accounts(due + timedelta(days=400), days=0) or note_idle_accounts(due, days=0):
            problems.append("an allowance of 0 days should keep idle accounts, not delete them")
        if purge_expired_accounts(due + timedelta(days=61)) != ["dead"] or get_linked("dead", "Missless") or idle():
            problems.append("an account with no source for 60 days was not deleted, or left its rows behind")
        if not get_linked("only-mythos", "Mythos") or get_user_settings("settings").get("layout") != "list":
            problems.append("the sweep deleted a working Mythos link, or somebody with only settings stored")
        connection = get_database_connection()
        try:
            events = {row[0]: row[1] for row in connection.execute("SELECT what, SUM(n) FROM account_events GROUP BY what")}
        finally:
            connection.close()
        if events != {"lapsed": 3, "returned": 1, "expired": 2}:
            problems.append(f"the developer page's counts of what became of accounts are {events}")
        return problems
    finally:
        store.DATABASE_PATH = was
        store._database_ready = False


@check("while maimai DX NET is down nobody is warned or deleted, and the hours it was down are added to the deadline of that region's accounts only; scheduled maintenance holds the sweep without moving any deadline, and a failed postpone does not stop the hourly sweep")
def _deletion_waits_for_dxnet():
    import asyncio, tempfile, pathlib, sqlite3
    from datetime import datetime
    from rasmai.bot import core
    from rasmai.bot.tasks.presence import JST
    from rasmai.storage.db import connection as store
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    from rasmai import storage
    from rasmai.bot.tasks.presence import Maintenance
    kept = core._regions_down, core._warn_expiring_accounts, core._purge_expired_accounts, core.maintenance_at
    kept_postpone = storage.db.postpone_account_deletions
    problems = []
    try:
        from rasmai.storage.db import get_connected_account, mark_session_expired, upsert_connected_account
        for user_id, region in (("intl-due", "intl"), ("jp-due", "jp"), ("fine", "intl")):
            upsert_connected_account(user_id, region, f"cookie://{user_id}")
        mark_session_expired("intl-due", "2026-09-01T10:00:00")
        mark_session_expired("jp-due", "2026-09-01T10:00:00")
        ran = []

        async def warn():
            ran.append("warn")
        core._warn_expiring_accounts = warn
        core._purge_expired_accounts = lambda: ran.append("purge")
        # Japan's three hours of daily maintenance: nothing runs, and no deadline moves, even with a site that is not answering
        core.maintenance_at = lambda now=None, region="intl": Maintenance(region == "jp", datetime.now(JST))
        core._regions_down = lambda: ["intl", "jp"]
        asyncio.run(core._expired_account_sweep.coro())
        if ran or {get_connected_account(u)["sessionExpired"] for u in ("intl-due", "jp-due")} != {"2026-09-01T10:00:00"}:
            problems.append(f"during scheduled maintenance the sweep ran {ran} or moved a deadline")
        core.maintenance_at = lambda now=None, region="intl": Maintenance(False, datetime.now(JST))
        core._regions_down = lambda: ["intl"]
        asyncio.run(core._expired_account_sweep.coro())
        if ran:
            problems.append(f"with the site down the sweep still ran {ran}")
        if get_connected_account("intl-due")["sessionExpired"] != "2026-09-01T11:00:00":
            problems.append(f"the international deadline did not move an hour: {get_connected_account('intl-due')['sessionExpired']}")
        if get_connected_account("jp-due")["sessionExpired"] != "2026-09-01T10:00:00":
            problems.append("a region whose site is up had its deadline moved")
        if get_connected_account("fine")["sessionExpired"]:
            problems.append("an account that is not expired was given an expiry")
        def locked(*args):
            raise sqlite3.OperationalError("database is locked")
        storage.db.postpone_account_deletions = locked
        try:
            asyncio.run(core._expired_account_sweep.coro())
        except Exception as error:
            problems.append(f"a failed postpone escaped the sweep, which stops the hourly loop: {error!r}")
        storage.db.postpone_account_deletions = kept_postpone
        if ran:
            problems.append(f"a failed postpone went on to {ran}")
        core._regions_down = lambda: []
        asyncio.run(core._expired_account_sweep.coro())
        if ran != ["warn", "purge"]:
            problems.append(f"with the site back the sweep ran {ran}, not the warning then the deletion")
        return problems
    finally:
        core._regions_down, core._warn_expiring_accounts, core._purge_expired_accounts, core.maintenance_at = kept
        storage.db.postpone_account_deletions = kept_postpone
        store.DATABASE_PATH = was
        store._database_ready = False


@check("a play-count refresh drops every poster built for that level and nothing else")
def _forget():
    from rasmai.bot.state.cache import CachedAnalysis
    cached = CachedAnalysis(user_id="1", region="intl", analyzer=None, recommendations=[], value_charts=[])   # type: ignore[arg-type]
    cached.analyses = {("balanced", ""): 1, ("balanced", "13+"): 1, ("hard", ""): 1}
    cached.plans = {(None, False, "balanced", "", ""): 1, (None, False, "hard", "", ""): 1}
    cached.images = {"analyze:balanced:": 1, "analyze:balanced:level 13+": 1, "plan:None:False:balanced::": 1,
                     "new:master::balanced:": 1, "session:3:balanced:": 1, "analyze:hard:": 1, "profile:x": 1}
    cached.forget("balanced")
    problems = []
    stale = [k for k in list(cached.analyses) + list(cached.plans) + list(cached.images) if "balanced" in str(k)]
    if stale:
        problems.append(f"still cached after forgetting balanced: {stale}")
    if set(cached.images) != {"analyze:hard:", "profile:x"} or ("hard", "") not in cached.analyses:
        problems.append(f"forgetting balanced took other levels with it: {sorted(cached.images)}")
    return problems


@check("one full read per account, whichever side asked for it")
def _one_read():
    from rasmai.bot.state import reads
    problems = []
    reads.release("u1")
    if reads.claim("u1", reads.DISCORD) is not None:
        problems.append("a free account would not start a read")
    held = reads.claim("u1", reads.WEBSITE)
    if held != reads.DISCORD:
        problems.append(f"the website started a second read while Discord was reading: {held!r}")
    if reads.claim("u1", reads.DISCORD) != reads.DISCORD:
        problems.append("a second Discord read was allowed alongside the first")
    if reads.running("u1") != reads.DISCORD:
        problems.append("the slot does not say who holds it")
    reads.release("u1")
    if reads.running("u1") is not None:
        problems.append("the slot was not given back")
    if reads.claim("u1", reads.WEBSITE) is not None:
        problems.append("the account could not be read again after the slot was released")
    reads.release("u1")
    # one account reading must never block a different one
    reads.claim("u1", reads.DISCORD)
    if reads.claim("u2", reads.WEBSITE) is not None:
        problems.append("one account reading blocked a different account")
    reads.release("u1")
    reads.release("u2")
    return problems


@check("a light check that finds only plays it stored before keeps the stored read")
def _idle_check_changes_nothing():
    import asyncio, pathlib, tempfile, types
    import rasmai.bot.builders.results.stored as stored
    from rasmai.engine.analysis import ChartIndex
    from rasmai.storage.db import connection as store

    asked = []

    class Probe:
        events_read_at, songs, chart_index = None, [], ChartIndex()

        def _normalize_official_song_name(self, name):
            return name

        def fetch_official_check(self, token, region, with_areas=True):
            asked.append(with_areas)
            return types.SimpleNamespace(total_play_count=600, rating=13597), [
                {"songName": "Song", "musicType": "dx", "difficulty": "master", "achievement": 1005000,
                 "playedAt": "2026-10-02T13:05:00+09:00", "idx": "1"}]

    account = {"officialProfile": {"totalPlayCount": 600, "rating": 13597}}
    kept = stored.MaimaiRatingAnalyzer, stored.collect_judgements, store.DATABASE_PATH
    stored.MaimaiRatingAnalyzer, stored.collect_judgements = Probe, lambda *a, **k: 0
    store.DATABASE_PATH, store._database_ready = pathlib.Path(tempfile.mkdtemp()) / "idle.sqlite3", False
    problems = []

    async def twice():
        try:
            await stored._light_check("idle", account, "cookie://abc", "intl")
            problems.append("a play never stored before did not call for a full read")
        except stored.Changed:
            pass
        try:
            await stored._light_check("idle", account, "cookie://abc", "intl", with_areas=False)
        except stored.Changed as why:
            problems.append(f"an account with nothing new was sent to a full read: {why}")

    try:
        from rasmai.storage.db import get_connected_account, mark_session_expired, upsert_connected_account
        upsert_connected_account("idle", "intl", "cookie://abc")
        mark_session_expired("idle", "2026-09-13T10:00:00")
        asyncio.run(twice())
        if asked != [True, False]:
            problems.append(f"the map pages were not left out when asked: {asked}")
        # maimai shows its refusal page for passing faults too: a check that signs in has to stop the deletion clock
        if get_connected_account("idle", False)["sessionExpired"]:
            problems.append("a light check that signed in left the account flagged as expired, so a working account stays on course for deletion")
    finally:
        stored.MaimaiRatingAnalyzer, stored.collect_judgements, store.DATABASE_PATH = kept
        store._database_ready = False
    return problems


@check("a refused sign-in met while an analysis is held in memory keeps the memory copy and flags the account, so the reminder after the command fires")
def _memory_copy_refused():
    import asyncio, pathlib, tempfile, types
    import rasmai.bot.builders.results.stored as stored
    from rasmai.storage.db import connection as store

    async def refused(*args, **kwargs):
        raise stored.SessionRejected("refused")

    kept = stored._light_check, stored.downtime_note, store.DATABASE_PATH
    stored._light_check, stored.downtime_note = refused, lambda region="intl": ""
    store.DATABASE_PATH, store._database_ready = pathlib.Path(tempfile.mkdtemp()) / "memory.sqlite3", False
    problems = []
    try:
        from rasmai.storage.db import get_connected_account, upsert_connected_account
        upsert_connected_account("777", "intl", "cookie://abc")
        cached = types.SimpleNamespace(region="intl", analyzer=types.SimpleNamespace(events_read_at=None), checked=None)
        if asyncio.run(stored._still_current("777", cached)) is not True:
            problems.append("a refused sign-in threw away the memory copy instead of showing it")
        if not get_connected_account("777", False)["sessionExpired"]:
            problems.append("a refused sign-in was not recorded, so no reminder to relink follows the command")
    finally:
        stored._light_check, stored.downtime_note, store.DATABASE_PATH = kept
        store._database_ready = False
    return problems


@check("a play page met with a session maimai has closed signs in again rather than failing")
def _stale_session():
    from rasmai.bot.builders.history.lastplay import play_detail
    from rasmai.bot.state.cache import CachedAnalysis
    from rasmai.scraping.scraper import SessionRejected
    import rasmai.bot.builders.history.lastplay as lastplay

    class Analyzer:
        def __init__(self):
            self._official_session = object()      # a session from an earlier read, since closed
            self.recent_songs = []
            self.signed_in = 0
            self.reads = 0

        def fetch_official_player_profile(self, token, region):
            self.signed_in += 1
            self._official_session = object()

        def fetch_playlog_detail(self, idx, region):
            self.reads += 1
            if self.signed_in == 0:
                raise SessionRejected("maimai signed this session out")
            return {"notes": {}, "achievement": 99.0}

    analyzer = Analyzer()
    cached = CachedAnalysis(user_id="1", region="intl", analyzer=analyzer, recommendations=[], value_charts=[])   # type: ignore[arg-type]
    account = {"token": "cookie://x"}
    kept = lastplay.get_connected_account
    lastplay.get_connected_account = lambda user_id: account
    problems = []
    try:
        detail = play_detail(cached, "1,2")
        if not detail:
            problems.append("the retry returned nothing")
        if analyzer.signed_in != 1:
            problems.append(f"signed in {analyzer.signed_in} times, expected exactly one")
        if analyzer.reads != 2:
            problems.append(f"read the page {analyzer.reads} times, expected the failure and the retry")
        analyzer.reads = 0
        play_detail(cached, "1,2")
        if analyzer.reads:
            problems.append("the page was read again instead of being taken from the analysis")
        # a token maimai will not accept is a dead end, not an endless retry
        analyzer.signed_in = 0
        analyzer.fetch_official_player_profile = lambda token, region: (_ for _ in ()).throw(SessionRejected("dead"))
        try:
            play_detail(cached, "3,4")
            problems.append("a dead token should have raised")
        except SessionRejected:
            pass
        # a working sign-in followed by a refused page means the account was opened elsewhere, so the player is told to try again
        from rasmai.scraping.scraper import SignedOutMidRead
        analyzer.fetch_official_player_profile = lambda token, region: None
        analyzer.fetch_playlog_detail = lambda idx, region: (_ for _ in ()).throw(SessionRejected("signed out again"))
        try:
            play_detail(cached, "5,6")
            problems.append("a page refused after a working sign-in should have raised")
        except SignedOutMidRead as error:
            # the player sees this text through public_reason, which cuts at 160 characters
            if len(str(error)) > 160 or "try again" not in str(error).lower():
                problems.append(f"the try-again message is too long for public_reason or lost its try again: {error}")
        except SessionRejected:
            problems.append("a page refused after a working sign-in asked for a relink, though the sign-in worked")
        # Japan reports a session signed out mid-read as SignedOutMidRead, and the fresh sign-in is still tried for it
        japan = Analyzer()
        japan.fetch_playlog_detail = lambda idx, region: (
            {"notes": {}, "achievement": 99.0} if japan.signed_in else (_ for _ in ()).throw(SignedOutMidRead("signed out")))
        cached_jp = CachedAnalysis(user_id="1", region="jp", analyzer=japan, recommendations=[], value_charts=[])   # type: ignore[arg-type]
        if not play_detail(cached_jp, "7,8") or japan.signed_in != 1:
            problems.append(f"a Japan page signed out mid-read was not retried after a fresh sign-in (signed in {japan.signed_in} times)")
    except Exception as error:
        problems.append(f"{type(error).__name__}: {error}")
    finally:
        lastplay.get_connected_account = kept
    return problems


@check("a play button or command signed out mid-read says to try again and reports nothing, a refused sign-in gets the relink message, "
       "maimai or the network saying no is logged quietly, and anything else is logged as an error once")
def _play_button_signed_out():
    import asyncio, logging
    import rasmai.bot.builders.history.lastplay as lastplay
    import rasmai.bot.builders.results.view as view
    from rasmai.scraping.scraper import SessionRejected, SignedOutMidRead

    class Followup:
        def __init__(self):
            self.sent = []

        async def send(self, text=None, **kwargs):
            self.sent.append((text if text is not None else card_text(kwargs.get("view")), kwargs.get("view")))

    class Press:
        def __init__(self):
            self.followup, self.extras = Followup(), {}

    class Logged(logging.Handler):
        def __init__(self):
            super().__init__()
            self.records = []

        def emit(self, record):
            self.records.append(record)

    logged = Logged()
    lastplay.logger.addHandler(logged)
    view.logger.addHandler(logged)
    kept = lastplay.get_connected_account
    errors = lambda: [r for r in logged.records if r.levelno >= logging.ERROR]
    mid_read = SignedOutMidRead("maimai DX NET signed this read out part way through. Try again once you're done there.")
    problems = []
    try:
        lastplay.get_connected_account = lambda user_id, with_snapshot=True: {"token": "x", "sessionExpired": ""}
        press = Press()
        asyncio.run(lastplay.play_failed(press, 1, mid_read, "playlog detail failed"))
        if logged.records:
            problems.append("a play signed out mid-read was logged")
        if not press.followup.sent or "try again" not in press.followup.sent[0][0].lower():
            problems.append(f"a play signed out mid-read did not say to try again: {press.followup.sent}")
        press = Press()
        asyncio.run(lastplay.play_failed(press, 2, SessionRejected("refused"), "playlog detail failed"))
        if logged.records or not press.followup.sent or press.followup.sent[0][1] is None or "relink" not in press.followup.sent[0][0]:
            problems.append(f"a refused sign-in did not get the relink message and its button: {press.followup.sent}")
        reply = asyncio.run(view.failure_reply(None, "Something went wrong reading that play.", mid_read))
        if errors() or reply.get("content") is not None or "try again" not in card_text(reply.get("view")).lower():
            problems.append(f"a command signed out mid-read was reported, or did not say to try again: {reply}")
        press = Press()
        asyncio.run(lastplay.play_failed(press, 3, ValueError("Failed to fetch official page: HTTP 503"), "playlog detail failed"))
        if errors():
            problems.append("maimai answering with an error page should be logged quietly, not as an error")
        press = Press()
        asyncio.run(lastplay.play_failed(press, 4, RuntimeError("boom"), "playlog detail failed"))
        if len(errors()) != 1:
            problems.append("a failure that is not maimai or the network saying no should be logged as an error, once")
    except Exception as error:
        problems.append(f"{type(error).__name__}: {error}")
    finally:
        lastplay.get_connected_account = kept
        view.logger.removeHandler(logged)
        lastplay.logger.removeHandler(logged)
    return problems


@check("a judgement page read once opens from storage, without asking maimai again")
def _stored_judgements():
    import rasmai.web.dashboard.scores as scores
    from rasmai.bot.state.cache import CachedAnalysis

    stored = {"achievement": 98.5, "fast": 3, "late": 9, "combo": 400, "max_combo": 700, "sync": 0, "max_sync": 0,
              "notes": {"tap": {"critical": 10, "perfect": 5, "great": 1, "good": 0, "miss": 0}}}
    asked = []

    class Analyzer:
        recent_songs = []      # the play has scrolled off the fifty maimai still lists

    kept = scores.judgement_for
    scores.judgement_for = lambda user_id, idx: dict(stored) if idx == "kept" else None
    cached = CachedAnalysis(user_id="1", region="intl", analyzer=Analyzer(), recommendations=[], value_charts=[])   # type: ignore[arg-type]
    problems = []
    try:
        import rasmai.bot.builders.history as history
        held = history.play_detail
        history.play_detail = lambda c, idx: asked.append(idx) or dict(stored)
        try:
            page = scores.play_payload(cached, "kept")
            if page is None:
                problems.append("a stored page did not open once the site stopped listing the play")
            elif not page.get("lost"):
                problems.append("a stored page opened without what each note type cost")
            if asked:
                problems.append(f"maimai was asked for a page already stored: {asked}")
            if scores.play_payload(cached, "never") is not None:
                problems.append("a play with nothing stored and nothing listed should not open")
        finally:
            history.play_detail = held
    finally:
        scores.judgement_for = kept
    return problems


@check("a read fetches judgement pages only for plays not stored yet, and the background store reuses what it fetched")
def _judgements_fetched_once():
    import time
    from rasmai.bot.state.snapshots import collect_judgements
    from rasmai.engine.analysis import ChartIndex
    from rasmai.scraping.scraper.plays import PlaylogPages
    from rasmai.storage.db import judged_ids, judgement_pages, save_judgement

    page = {"achievement": 99.0, "fast": 2, "late": 4, "notes": {"tap": {"critical": 9, "perfect": 1, "great": 0, "good": 0, "miss": 0}}}
    user = f"speedcheck-{time.monotonic_ns()}"      # a rerun on the same database starts with nothing stored
    save_judgement(user, "old", "song|dx|master", "2026-01-01T00:00:00", page)

    class Analyzer(PlaylogPages):
        chart_index = ChartIndex()

        def __init__(self):
            self.stored_details = judgement_pages(user)
            self.fetched = []

        def fetch_playlog_detail(self, idx, region="intl"):
            self.fetched.append(idx)
            return dict(page)

        def _normalize_official_song_name(self, name):
            return name

    analyzer = Analyzer()
    recent = [{"idx": "old", "songName": "song"}, {"idx": "new", "songName": "song"}]
    problems = []
    analyzer.enrich_recent_play_judgements(recent)
    if analyzer.fetched != ["new"]:
        problems.append(f"the read fetched {analyzer.fetched}, expected only the play not stored")
    if any(record.get("judgement", {}).get("late") != 4 for record in recent):
        problems.append("a play did not get its judgement counts")
    collect_judgements(user, analyzer, recent)
    if analyzer.fetched != ["new"]:
        problems.append(f"the background store fetched again: {analyzer.fetched}")
    if judged_ids(user) != {"old", "new"}:
        problems.append(f"stored {sorted(judged_ids(user))}, expected both plays")
    return problems


@check("the one account can update either chart database by hand, and nobody else can")
def _manual_updates():
    import json as _json

    from rasmai.web.dashboard import admin, routes

    class Answer:
        def __init__(self):
            self.code, self.body = 0, {}

        def _send_json(self, code, body):
            self.code, self.body = code, body

    problems = []
    held_admin, held_route = admin.is_admin, routes.start_update
    asked = []
    routes.start_update = lambda source: asked.append(source) or {"ok": True, "running": True}
    try:
        routes.is_admin = lambda user_id: user_id == "1"
        answer = Answer()
        routes.handle_post(answer, "/internal/me/admin/update", {"id": "1"}, {"source": "simai"})
        if answer.code != 202 or asked != ["simai"]:
            problems.append(f"the one account could not start an update: {answer.code} {answer.body}, asked {asked}")

        asked.clear()
        answer = Answer()
        routes.handle_post(answer, "/internal/me/admin/update", {"id": "2"}, {"source": "simai"})
        if answer.code != 404 or asked:
            problems.append(f"someone else started an update: {answer.code} {answer.body}, asked {asked}")
        if answer.body.get("error") != "not_found":
            problems.append("a refused update says it was refused, which tells the caller the page is there")
    finally:
        routes.start_update = held_route
        routes.is_admin = held_admin

    # only the two databases there are, and one at a time
    if admin.start_update("nonsense").get("ok"):
        problems.append("a database nobody has was updated")
    for source in admin.SOURCES:
        admin._updates[source] = {"running": True}
        if admin.start_update(source).get("ok"):
            problems.append(f"a second {source} update started while the first was still running")
        admin._updates.pop(source, None)

    # and the site is allowed to ask for it
    proxy = (ROOT / "web" / "app" / "api" / "me" / "[...rest]" / "route.ts").read_text(encoding="utf-8")
    if "admin/update" not in proxy:
        problems.append("the site cannot reach the update route, so the buttons do nothing")
    if not _json.dumps(admin.update_state()).startswith("{"):
        problems.append("the developer page cannot be told how the last update went")
    return problems


@check("the skill curve rings the dots a recent play set, and only those")
def _curve_rings_recent_bests():
    import types

    from rasmai.bot.state.snapshots import moved_by_recent
    from rasmai.images import posters
    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    from rasmai.storage.models import SongInfo

    problems = []
    a = MaimaiRatingAnalyzer()
    song = lambda name, acc: SongInfo(name=name, chart_type="dx", difficulty_type="master", accuracy=acc,
                                      rating=300, level="13+", difficulty=13.7)
    beaten, short, idle = song("Beaten", 100.5123), song("Short", 100.4), song("Idle", 99.9)
    a.songs = [beaten, short, idle]
    play = lambda name, acc: {"songName": name, "musicType": "dx", "difficulty": "master",
                              "achievement": int(round(acc * 10000)), "playedAt": "2026-09-28T10:00:00"}
    # a new best, and a play that fell short of the best already held
    a.recent_songs = [play("Beaten", 100.5123), play("Beaten", 99.0), play("Short", 99.2)]
    moved = moved_by_recent(a)
    if moved != [beaten]:
        problems.append(f"ringed {[s.name for s in moved]}; only the chart whose best came from a recent play should be")
    profile = types.SimpleNamespace(consistency=0.5, expected_accuracy=lambda c: 100.0,
                                    comfort_constant=0, reach_constant=0)
    rings = posters._skill_chart_svg(profile, a.songs, moved=moved).count('class="rs-ch-recent"')
    if rings != 1:
        problems.append(f"the curve drew {rings} rings for one recent best")
    return problems


@check("a Discord command that finds the website reading waits and takes that read, not a second one")
def _discord_waits_for_site():
    import asyncio
    import types

    import rasmai.bot.builders.results.loading as loading
    from rasmai.bot.state import cache, reads
    from rasmai.bot.state.cache import CachedAnalysis

    said = []

    async def edit(**fields):
        said.append(fields.get("content") or "")

    interaction = types.SimpleNamespace(user=types.SimpleNamespace(id=9101), edit_original_response=edit)
    fresh_reads = []

    async def fresh(interaction, user_id, force):
        fresh_reads.append(user_id)

    kept = (loading.touch_account, loading._fresh_analysis, reads.WAIT_POLL, reads.WAIT_LIMIT)
    loading.touch_account = lambda user_id: None
    loading._fresh_analysis = fresh
    reads.WAIT_POLL = 0.01
    problems = []
    try:
        async def site_reads():
            await asyncio.sleep(0.05)
            cache.cache_put(CachedAnalysis(user_id="9101", region="intl", analyzer=None, recommendations=[], value_charts=[]))   # type: ignore[arg-type]
            reads.release("9101")

        async def both():
            reads.claim("9101", reads.WEBSITE)
            site = asyncio.ensure_future(site_reads())
            got = await loading.load_analysis(interaction)
            await site
            return got

        got = asyncio.run(both())
        if got is None or got is not cache._analysis_cache.get("9101"):
            problems.append(f"the command did not come back with the website's read: {got!r}; it said {said}")
        if fresh_reads:
            problems.append("the command read the scores again after the website had just read them")
        if len(said) != 1 or "continue" not in said[0]:
            problems.append(f"the command should say once that it will continue, it said {said}")
        if reads.running("9101") is not None:
            problems.append("the read slot was left held")

        # a read that never ends still lets the command go, with the old advice
        said.clear()
        reads.WAIT_LIMIT = 0.05
        cache._analysis_cache.pop("9101", None)
        reads.claim("9101", reads.WEBSITE)
        if asyncio.run(loading.load_analysis(interaction)) is not None or fresh_reads:
            problems.append("a wait that ran out still returned scores or read them")
        if not said or "run this again" not in said[-1]:
            problems.append(f"a wait that ran out did not tell the person to run it again: {said}")
    finally:
        loading.touch_account, loading._fresh_analysis, reads.WAIT_POLL, reads.WAIT_LIMIT = kept
        reads.release("9101")
        cache._analysis_cache.pop("9101", None)
    return problems


@check("a website read pressed while Discord reads waits in the queue and takes that read, not a second one")
def _site_queues_behind_discord():
    import time

    from rasmai.bot.state import cache, reads
    from rasmai.bot.state.cache import CachedAnalysis
    from rasmai.web.dashboard.refresh import RefreshJobs

    jobs = RefreshJobs()
    site_reads = []

    def read(user_id, account, job, tell):
        site_reads.append(user_id)
        with jobs._lock:
            job.update({"running": False, "stage": "done"})

    jobs._read = read
    kept = reads.WAIT_POLL
    reads.WAIT_POLL = 0.01
    problems = []

    def settle():
        for _ in range(200):
            if not jobs.status("9102").get("running"):
                break
            time.sleep(0.01)
        return jobs.status("9102")

    try:
        reads.claim("9102", reads.DISCORD)
        started = jobs.start("9102", {"token": "cookie://x", "region": "intl"})
        time.sleep(0.05)
        waiting = jobs.status("9102")
        for shown in (started, waiting):
            if not shown.get("running") or shown.get("stage") != "queued" or "Discord" not in shown.get("detail", ""):
                problems.append(f"the site was not told it is queued behind Discord: {shown}")
                break
        if jobs.start("9102", {"token": "cookie://x", "region": "intl"}).get("stage") != "queued":
            problems.append("pressing the button again while queued did not return the queued job")
        cache.cache_put(CachedAnalysis(user_id="9102", region="intl", analyzer=None, recommendations=[], value_charts=[]))   # type: ignore[arg-type]
        reads.release("9102")
        done = settle()
        if done.get("stage") != "done" or done.get("running"):
            problems.append(f"the queued job did not finish with the Discord read: {done}")
        if site_reads:
            problems.append("the site read the scores again right after Discord had read them")

        # the Discord read failed and kept nothing: the queued job reads for itself once the slot is free
        cache._analysis_cache.pop("9102", None)
        jobs._jobs.pop("9102", None)
        reads.claim("9102", reads.DISCORD)
        jobs.start("9102", {"token": "cookie://x", "region": "intl"})
        reads.release("9102")
        done = settle()
        if site_reads != ["9102"] or done.get("stage") != "done":
            problems.append(f"after a failed Discord read the queued job did not read once: {site_reads}, {done}")
        if reads.running("9102") is not None:
            problems.append("the read slot was left held")
    finally:
        reads.WAIT_POLL = kept
        reads.release("9102")
        cache._analysis_cache.pop("9102", None)
    return problems


def _export_analyzer():
    """A real account, analysed, from a debug export on this machine; None where there is none to build from."""
    import json

    from rasmai.scraping.scraper import MaimaiRatingAnalyzer
    from rasmai.storage.models import PlayerInfo, SongInfo
    from tools.checks import ROOT

    # where the bot writes its exports, and the two folders they have been kept in by hand
    exports = sorted((p for folder in ("debug", "debug/maimai-exports", "data") for p in (ROOT / folder).glob("*.json")), key=lambda p: p.stat().st_size)
    # the folders also hold caches and other checks' leftovers: an export is the one with a player and their songs
    data = next((d for d in (json.loads(p.read_text(encoding="utf-8")) for p in exports) if isinstance(d, dict) and d.get("songs") and d.get("player")), None)
    if data is None:
        return None
    a = MaimaiRatingAnalyzer()
    a.player = PlayerInfo(**{k: v for k, v in data["player"].items() if k in PlayerInfo.__dataclass_fields__})
    a.songs = [SongInfo(**{k: v for k, v in r.items() if k in SongInfo.__dataclass_fields__}) for r in data["songs"]]
    a.recent_songs = data.get("recentSongsData") or []
    a.found = a.generate_recommendations()
    return a


@check("a roll of 1 to 60 tiles, and /analyze's picks beside its road, keep to the 16:9 frame at the fewest tiles across that fit")
def _rolls_fit_the_frame():
    import dataclasses, re

    from rasmai.images import posters
    from rasmai.images.render import generate_poster_html

    from tools.checks import ROOT

    # fit_across and the /analyze board work the frame out from these, so each must still be what the stylesheet draws
    css = (ROOT / "rasmai/images/templates/rasmai.css").read_text(encoding="utf-8")
    problems = [f"rasmai.css no longer has {rule!r}, which the tile arithmetic assumes" for rule in (
        "body { width: 2400px; min-height: 1350px;", "padding: 32px 40px 24px;", "aspect-ratio: 5 / 4;",
        ".tracks { display: grid; grid-template-columns: repeat(var(--across, 5), minmax(0, 1fr)); gap: 14px; }",
        ".an-board { --gap: 16px; --lane: 26px; display: grid; gap: 0 24px;", "minmax(0, 1fr)) 10px; gap: var(--gap) 52px; }") if rule not in css]
    if (posters.fit_across(6), posters.fit_across(30), posters.fit_across(60)) != (6, 8, 12):
        problems.append(f"6, 30 and 60 tiles go {posters.fit_across(6)}, {posters.fit_across(30)} and {posters.fit_across(60)} across, not 6, 8 and 12")
    if "--across:8" not in posters._roll(["<div></div>"] * 30):
        problems.append("a roll of 30 tiles is not laid the way fit_across says")
    a = _export_analyzer()
    if a is None:
        return problems
    movers = [r for r in a.found[0] if r.category not in ("near", "try")]
    # the picks stand beside the road on one tile width, so each length of one is tried against each length of the other
    for picks in range(1, min(len(movers), 15) + 1):
        for steps in (0, 1, 4, 5, 9, 16):
            plan = dataclasses.replace(a.plan, steps=a.plan.steps[:steps]) if a.plan else None
            page = generate_poster_html(movers[:picks], "p", 14000, 0, 0, 0, plan=plan)
            left = re.search(r'an-split" style="--left:(\d+)px', page)
            if left and not 0 < int(left[1]) < 2296:
                problems.append(f"/analyze with {picks} picks and {steps} steps gives the picks {left[1]}px beside the road")
    if a.plan and a.plan.steps:
        step = a.plan.steps[0]
        fresh = dataclasses.replace(step, option=dataclasses.replace(step.option, current_rank="-", is_unplayed=True))
        page = generate_poster_html([], "p", 14000, 0, 0, 0, plan=dataclasses.replace(a.plan, steps=[fresh] * 20))
        if "first 16 of 20 steps" not in page:
            problems.append("a road longer than the 16 steps drawn does not say so")
        if 'class="mk mk-rank_low"' in page or 'class="an-to"' in page:
            problems.append("a chart never played shows a rank it has now")
    return problems[:8]


@check("/recent pages fit the 16:9 image at 11 tiles across or fewer and show every play once, in order; a reply page's image and menu hold the same plays")
def _recent_pages():
    import asyncio, html as markup, pathlib, re, tempfile

    from rasmai.bot.builders.history import recent
    from rasmai.bot.builders.results import embeds
    from rasmai.bot.state.cache import CachedAnalysis
    from rasmai.images.pages import recent_image_html, recent_pages, scores
    from rasmai.storage.db import connection as store

    css = (ROOT / "rasmai/images/templates/rasmai.css").read_text(encoding="utf-8")
    problems = [f"rasmai.css no longer has {rule!r}, which the /recent arithmetic assumes" for rule in (
        "gap: 0 14px; margin: 8px 0 3px; }", f".sc-mark {{ display: flex; align-items: baseline; gap: 16px; height: {scores._MARK - 11}px;",
        'aspect-ratio: var(--shape, 1.25); grid-template-rows: minmax(0, 1fr) auto auto auto;',
        'grid-template-areas: "top top top" "nm nm nm" "sc sc fig" "cs ft ft"; }') if rule not in css]

    def play(i):
        return {"title": f"song {i}", "difficulty": "master", "constant": 13.0, "chart_type": "dx", "achievement": 99.0, "level": "13", "rank": "SS",
                "fc": "FC", "fs": "FS", "time": "12:00", "chart_rating": 250, "dx_pct": 90.0, "max_dx": 1000, "pb": False, "in_b50": False}

    # the last three are the site's download, which puts every play on one page, up to the 55 that still fit at 11 across
    for sizes, most in ([[6] * 8 + [2], 24], [[50], 24], [[2] * 25, 24], [[14, 8], 24], [[3], 24], [[30, 1, 19], 24], [[25, 25], 24],
                        [[6] * 8 + [2], 50], [[1] * 50, 50], [[5] * 11, 55]):
        days = [(f"Mon {d:02d} Aug 2026", [play(sum(sizes[:d - 1]) + i) for i in range(size)]) for d, size in enumerate(sizes, 1)]
        split = recent_pages(days, most)
        titles = []
        for at, page in enumerate(split):
            html = recent_image_html(page, "p", 14000, "", lambda cover, css: f'<div class="{css}"></div>', 0, page=at, pages=len(split),
                                     total=sum(sizes), span=len(sizes))
            titles += re.findall(r'class="track-name"><b>song (\d+)</b>', html)
            across = int(re.search(r'class="tracks" style="--across:(\d+)"', html)[1])
            rows = html.count('class="tracks"')
            tall = rows * ((2320 - 14 * (across - 1)) / across / float(re.search(r"--shape:([\d.]+)", html)[1]) + scores._MARK)
            if across > 11 or tall > 1026:
                problems.append(f"{sizes}: page {at + 1} is {across} across with {tall:.0f}px of rows, past 11 across or the 1026px between banner and footer")
            if len(split) > 1 and f"{at + 1} / {len(split)}" not in html:
                problems.append(f"{sizes}: page {at + 1} of {len(split)} does not say which page it is")
            if sum(html.count(f">{label.split()[1].lstrip('0')} Aug") for label, _group, _whole in page) < len(page):
                problems.append(f"{sizes}: page {at + 1} does not name each of its days")
        if titles != [str(i) for i in range(sum(sizes))]:
            problems.append(f"{sizes}: the pages do not show every play once, in order: {titles}")
        if any(sum(len(group) for _label, group, _whole in page) > most for page in split) or scores._RECENT_PAGE > 25:
            problems.append(f"{sizes}: a page holds more plays than a Discord menu has choices")
    if len(recent_pages([("a", [play(i) for i in range(25)]), ("b", [play(i) for i in range(25)])])) != 3:
        problems.append("two days of 25 plays take more than three pages: a long day does not fill the room its first page has left")
    a = _export_analyzer()
    if a is None or not a.recent_songs:
        return problems
    drawn = []

    async def png(html):
        drawn.append(html)
        return b"png"

    async def run():
        cached = CachedAnalysis(user_id="1", region="intl", analyzer=a, recommendations=a.found[0], value_charts=a.found[1])
        _embed, _files, view = await recent.build_recent(cached, 1, 0)
        listed = []
        for page in range(view.pages):
            _embed, _files, view = await recent.build_recent(cached, 1, page)
            menu = view.menu
            # by title and not by count, so a page that drew another page's image is caught
            titles = [markup.unescape(title) for title in re.findall(r'class="track-name"><b>(.*?)</b>', drawn[-1])]
            labels = [option.label for option in menu.options]
            if len(titles) != len(labels) or [f"{option.value}. {title}"[:100] for option, title in zip(menu.options, titles)] != labels:
                problems.append(f"page {page + 1}: the image shows {titles} and the menu lists {labels}")
            if (view.pages > 1) != any(getattr(item, "label", "") == "Next" for item in card_controls(view)):
                problems.append(f"page {page + 1} of {view.pages}: the page buttons are missing, or shown for a single page")
            listed += [int(option.value) for option in menu.options]
        before = len(drawn)
        await recent.build_recent(cached, 1, 0)
        if len(drawn) != before:
            problems.append("a page already drawn is drawn again when it is turned back to")
        # the site's download asks with no owner, and gets every play in one image
        _embed, _files, view = await recent.build_recent(cached)
        held = drawn[-1].count('class="track sc-play"')
        if card_controls(view) or held != len(a.recent_songs):
            problems.append(f"the site's image holds {held} of the {len(a.recent_songs)} recent plays, or has buttons")
        if listed != list(range(1, len(a.recent_songs) + 1)):
            problems.append(f"the reply's pages do not list every play once, in order: {listed}")

    was, kept = store.DATABASE_PATH, embeds.try_render
    store.DATABASE_PATH, store._database_ready = pathlib.Path(tempfile.mkdtemp()) / "recent.sqlite3", False
    embeds.try_render = png
    try:
        asyncio.run(run())
    finally:
        store.DATABASE_PATH, store._database_ready = was, False
        embeds.try_render = kept
    return problems


@check("with its image drawn a reply's card keeps the links to its charts and leaves the figures to the image; without one it carries them")
def _embeds_lean_on_the_image():
    import asyncio, pathlib, re, sys, tempfile

    import discord
    from rasmai.bot.ui import cards, components

    from rasmai.bot.builders.charts import level, scores
    from rasmai.bot.builders.history import recent
    from rasmai.bot.builders.results import embeds
    from rasmai.bot.state.cache import CachedAnalysis
    from rasmai.bot.ui import formatting
    from rasmai.storage.db import connection as store

    a = _export_analyzer()
    if a is None:
        return []
    LONG = ("analyze", "dxscore, past the image's rows")
    # the five that can be asked for as text alone, then the lists, which have no image only when the render fails
    results = {
        "analyze": lambda c, t: embeds.build_analyze(c, text_only=t),
        "plan": lambda c, t: embeds.build_plan(c, None, False, 0, text_only=t),
        "session": lambda c, t: embeds.build_session(c, embeds.SESSION_DEFAULT, text_only=t),
        "new": lambda c, t: embeds.build_new(c, None, text_only=t),
        "profile": lambda c, t: embeds.build_profile(c, text_only=t),
    }
    lists = {
        "b50": lambda c, t: scores.build_b50(c, 1, 0),
        "dxscore": lambda c, t: scores.build_dxscore(c, 1, 0),
        "dxscore, past the image's rows": lambda c, t: scores.build_dxscore(c, 1, 10),
        "charts level": lambda c, t: level.build_level(c, 1, "13", "weakest", 0),
        "recent": lambda c, t: recent.build_recent(c, 1, 0),
    }
    pages = {}
    patched = [m for name, m in list(sys.modules.items()) if name.startswith("rasmai.bot.builders") and hasattr(m, "try_render")]
    kept = [m.try_render for m in patched]
    was = store.DATABASE_PATH

    def card(built):
        # the results are a bare card their buttons go under; the lists come as the layout they are sent in
        return built[0] if built[0] is not None else built[2]

    async def run():
        out = {}
        for name, build in {**results, **lists}.items():
            for bare in (False, True):
                async def drawn(html, name=name, bare=bare):
                    pages[name] = html or ""
                    return None if bare and name in lists else b"png"
                for module in patched:
                    module.try_render = drawn
                cached = CachedAnalysis(user_id="1", region="intl", analyzer=a, recommendations=a.found[0], value_charts=a.found[1])
                out[name, bare] = card(await build(cached, bare))
        # a render that fails is the other way to have no image: asked for with its picture, answered without
        async def failed(html):
            return None
        for module in patched:
            module.try_render = failed
        for name, build in results.items():
            cached = CachedAnalysis(user_id="1", region="intl", analyzer=a, recommendations=a.found[0], value_charts=a.found[1])
            out[name, "failed"] = card(await build(cached, False))
        # the bot's own lines are longer than these: its tier marks are custom emoji, and a link with no cover spells out a whole
        # title. Every link is stretched until eight lines cannot share a field, to see that none is then dropped
        async def png(html):
            return b"png"
        for module in patched:
            module.try_render = png
        real = formatting.chart_link
        formatting.chart_link = scores.chart_link = lambda *args, **kwargs: real(*args, **kwargs)[:-1] + "?" + "x" * 60 + ")"
        try:
            for name in LONG:
                cached = CachedAnalysis(user_id="1", region="intl", analyzer=a, recommendations=a.found[0], value_charts=a.found[1])
                out[name, "long"] = card(await {**results, **lists}[name](cached, False))
        finally:
            formatting.chart_link = scores.chart_link = real
        # the buttons and the favorites menu that go under a real reply are 14 or 15 components, which the picks give way to
        for below in (14, 15):
            cached = CachedAnalysis(user_id="1", region="intl", analyzer=a, recommendations=a.found[0], value_charts=a.found[1])
            out["analyze", below] = card(await embeds.build_analyze(cached, text_only=True, after=below))
        return out

    store.DATABASE_PATH, store._database_ready = pathlib.Path(tempfile.mkdtemp()) / "embeds.sqlite3", False
    try:
        made = asyncio.run(run())
    finally:
        store.DATABASE_PATH, store._database_ready = was, False
        for module, own in zip(patched, kept):
            module.try_render = own
    problems = []
    # the footer is left out: it is where a failed render says so
    said = lambda e: "\n".join(item.content for item in e.walk_children() if isinstance(item, discord.ui.TextDisplay) and not isinstance(item, cards.Footer))
    # a figure is a percentage or a score's move to its target; a link's address is long but says nothing
    figures = lambda e: said(e).count("%") + said(e).count("→")
    for name in {**results, **lists}:
        lean, full = made[name, False], made[name, True]
        if figures(lean) > figures(full) or (name in results and figures(lean) == figures(full)):
            problems.append(f"/{name}: the card beside its image repeats the figures the image shows ({figures(lean)} of the {figures(full)} it has with no image)")
        if "](http" in said(full) and "](http" not in said(lean):
            problems.append(f"/{name}: the card beside its image lost the links to its charts")
        if name in results and said(made[name, "failed"]) != said(full):
            problems.append(f"/{name}: when its image fails to render the card is not the one that carries every figure")
        for box in (lean, full):
            layout = box if isinstance(box, discord.ui.LayoutView) else discord.ui.LayoutView().add_item(box)
            empty = [item for item in layout.walk_children() if isinstance(item, discord.ui.TextDisplay) and not item.content.strip()]
            if empty or layout.total_children_count > cards.COMPONENTS_MAX or layout.content_length() > cards.TEXT_ROOM:
                problems.append(f"/{name}: Discord would refuse this card: {layout.content_length()} characters, "
                                f"{layout.total_children_count} components, {len(empty)} empty texts")
    for below in (14, 15):
        box = made["analyze", below]
        numbers = [int(n) for n in re.findall(r"` *(\d+)`", said(box))]
        total = sum(1 for _ in components.walk(box)) + 1 + below
        labels = [item.label for item in components.walk(box) if isinstance(item, components.Collapsible)]
        if said(box).count("](http") != said(made["analyze", True]).count("](http") or total > cards.COMPONENTS_MAX:
            problems.append(f"/analyze with {below} components under it dropped a pick or overfilled the message: {numbers}, {total} components")
        if not labels or not labels[-1].endswith("Style · Levels · Best-50"):
            problems.append(f"/analyze: the bar over the profile does not name what it holds: {labels}")
    # a run of links, or a field of them, ends where the next would not fit: the numbers go on without a gap
    for name in LONG:
        numbers = [int(n) for n in re.findall(r"` *(\d+)`", said(made[name, "long"]))]
        runs = [numbers[i] for i in range(1, len(numbers)) if numbers[i] not in (numbers[i - 1] + 1, 1)]
        if not numbers or runs:
            problems.append(f"/{name}: the links beside the image skip a number, so a chart on the image has no link: {numbers}")
    # a page past the image's rows says how many it holds: each has its line, none dropped at a field's cap
    late = said(made["dxscore, past the image's rows", "long"])
    span = re.search(r"(\d+)-(\d+) of", late)
    held = len(re.findall(r"^` *\d+`", late, re.M))
    if span and held != int(span[2]) - int(span[1]) + 1:
        problems.append(f"/dxscore: a page past the image's rows names {span[0][:-3]} and links {held} of them")
    # what the /analyze embed gave up is on its poster: how the player plays, and the best-50 cutoffs
    profile = (a.analysis_summary or {}).get("profile", {})
    if "**Style**" in said(made["analyze", False]) or "**Style**" not in said(made["analyze", True]):
        problems.append("/analyze: the Style, Levels and Best-50 fields are not left to the poster when there is one, or are missing when there is none")
    if str(profile.get("comfortConstant")) not in pages.get("analyze", "") or "cutoffs" not in pages.get("analyze", "").lower():
        problems.append("/analyze: the poster does not show the comfort level and best-50 cutoffs its card no longer does")
    return problems


@check("the profile's quick wins, stretch goals and new charts link each chart to its page")
def _profile_lists_link():
    from rasmai.bot.builders.results import embeds

    problems = []
    a = _export_analyzer()
    if a is None:
        return []      # no export on this machine to build from
    shown = [c for key in ("quickWins", "stretchGoals", "newChartsToTry") for c in (a.analysis_summary or {}).get(key) or []]
    if not shown:
        problems.append("the profile's lists came out empty for a real export")
    lines = [embeds._highlight(c) for c in shown]
    if any("](http" not in line for line in lines):
        problems.append(f"a chart on the profile is not linked to its page: {next(l for l in lines if '](http' not in l)[:80]}")
    if embeds._highlight("Oshama Scramble!") != "Oshama Scramble!":
        problems.append("an analysis made before the lists carried charts no longer shows its titles")
    return problems


@check("a deleted account cannot be read back out of the database file, its backup copy, debug exports or memory")
def _secure_erase():
    import json, sqlite3, tempfile, pathlib
    from rasmai.storage.db import connection as store
    folder = pathlib.Path(tempfile.mkdtemp())
    was, store.DATABASE_PATH = store.DATABASE_PATH, folder / "t.sqlite3"
    store._database_ready = False
    import rasmai.config as config
    kept_exports = config.DEBUG_EXPORT_DIR
    config.DEBUG_EXPORT_DIR = folder / "exports"
    problems = []
    try:
        from rasmai.storage.db import (delete_connected_account, get_connected_account, get_database_connection,
                                       set_user_settings, upsert_connected_account)
        marker = "ERASE-ME-7f3c9a"
        for user_id, name in (("gone", marker), ("stays", "KEEP-ME-18d2")):
            upsert_connected_account(user_id, "intl", f"cookie://{user_id}", official_profile={"name": name * 40})
            set_user_settings(user_id, {"layout": "both", "note": name * 40})
        # the one-off copy a database upgrade leaves beside the file
        source = sqlite3.connect(str(store.DATABASE_PATH))
        copy = sqlite3.connect(str(store.DATABASE_PATH) + ".before-pack")
        source.backup(copy)
        copy.close()
        source.close()
        config.DEBUG_EXPORT_DIR.mkdir(parents=True)
        for user_id in ("gone", "stays"):
            (config.DEBUG_EXPORT_DIR / f"maimai-export-2026-{user_id}.json").write_text(
                json.dumps({"userId": user_id, "player": "x"}, indent=2), encoding="utf-8")

        from rasmai.bot.state import cache, reads
        from rasmai.bot.state.cache import CachedAnalysis
        from rasmai.bot.state.forget import forget_user
        from rasmai.web.dashboard import admin
        cache._analysis_cache["gone"] = CachedAnalysis(user_id="gone", region="intl", analyzer=None,   # type: ignore[arg-type]
                                                       recommendations=[], value_charts=[])
        reads.claim("gone", reads.DISCORD)
        admin._PEOPLE["gone"] = {"name": "Gone"}

        # SQLite as Debian builds it zeroes deleted rows on its own, and as Windows' Python ships it does
        # not: start every connection with it off, so this passes only if the delete turns it on itself
        from rasmai.storage.db import accounts as account_store
        opened = account_store.get_database_connection

        def plain_connection():
            connection = opened()
            connection.execute("PRAGMA secure_delete = OFF")
            return connection

        account_store.get_database_connection = plain_connection
        try:
            delete_connected_account("gone")
        finally:
            account_store.get_database_connection = opened
        forget_user("gone")

        if get_connected_account("gone") is not None or get_connected_account("stays") is None:
            problems.append("the delete took the wrong account")
        get_database_connection().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        for path in (store.DATABASE_PATH, pathlib.Path(str(store.DATABASE_PATH) + "-wal"),
                     pathlib.Path(str(store.DATABASE_PATH) + ".before-pack")):
            if path.exists() and marker.encode() in path.read_bytes():
                problems.append(f"the deleted account's text can still be read out of {path.name}")
        if b"KEEP-ME-18d2" not in store.DATABASE_PATH.read_bytes() + pathlib.Path(str(store.DATABASE_PATH) + "-wal").read_bytes():
            problems.append("the account that stays lost its data")
        left = sorted(p.name for p in config.DEBUG_EXPORT_DIR.glob("*.json"))
        if left != ["maimai-export-2026-stays.json"]:
            problems.append(f"debug exports after the delete: {left}, expected only the other account's")
        if "gone" in cache._analysis_cache or reads.running("gone") or "gone" in admin._PEOPLE:
            problems.append("the running bot still holds the deleted account in memory")
    finally:
        config.DEBUG_EXPORT_DIR = kept_exports
        store.DATABASE_PATH = was
        store._database_ready = False
    return problems


@check("the 60 days start when the last source stops, not when maimai refused the sign-in long before, whether a server refused it, its owner removed it or Kamaitachi was unfollowed; "
       "a passing fault counts as lapsed and back, and removing the only source as left")
def _last_source_stopped():
    import pathlib
    import tempfile
    from datetime import datetime, timedelta
    from rasmai.storage.db import connection as store

    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    problems = []
    try:
        from rasmai.storage.db import (account_deletes_at, delete_connected_account, drop_session, follow_kamaitachi, get_database_connection, link_server,
                                       mark_deletion_warned, mark_session_expired, mark_session_working, remove_kamaitachi, unfollow_kamaitachi, unlink_server,
                                       upsert_connected_account)
        real = datetime.now()

        def counted():
            connection = get_database_connection()
            try:
                return {row[0]: row[1] for row in connection.execute("SELECT what, SUM(n) FROM account_events GROUP BY what")}
            finally:
                connection.close()

        stops = {"refused": lambda user: drop_session(user, "Mythos", "sid=1"), "removed": lambda user: unlink_server(user, "Mythos"),
                 "unfollowed": unfollow_kamaitachi, "forgotten": remove_kamaitachi}
        for user_id, stop in stops.items():
            upsert_connected_account(user_id, "intl", "cookie://x")
            if user_id in ("refused", "removed"):
                link_server(user_id, "Mythos", "MYT", "sid=1")
            else:
                follow_kamaitachi(user_id, "somebody", "intl")
            mark_session_expired(user_id, (real - timedelta(days=57)).isoformat(timespec="seconds"))
            mark_deletion_warned(user_id, lead=2)
            if account_deletes_at(user_id):
                problems.append(f"{user_id}: counted while a source still worked")
            stop(user_id)
            left = datetime.fromisoformat(account_deletes_at(user_id) or "2000-01-01") - real
            if not timedelta(days=59, hours=23) < left <= timedelta(days=60, minutes=1):
                problems.append(f"{user_id}: deleted {left} after its last source stopped")
            connection = get_database_connection()
            if connection.execute("SELECT deletion_warned FROM connected_accounts WHERE user_id = ?", (user_id,)).fetchone()[0]:
                problems.append(f"{user_id}: an older warning still counts for the new date")
            connection.close()
        # removing a server that had stopped already does not put the date off again
        mark_session_expired("late", "2026-01-01T00:00:00")
        upsert_connected_account("late", "intl", "cookie://x")
        link_server("late", "Mythos", "MYT", "")
        mark_session_expired("late", "2026-01-01T00:00:00")
        unlink_server("late", "Mythos")
        if account_deletes_at("late") != "2026-03-02T00:00:00":
            problems.append(f"removing a link that was dead already moved the date to {account_deletes_at('late')}")
        before = counted()
        upsert_connected_account("fault", "intl", "cookie://x")
        for _ in range(3):
            mark_session_expired("fault")
            mark_session_working("fault")
            mark_session_working("fault")
        delete_connected_account("fault", maimai_only=True)
        after = counted()
        if {what: after.get(what, 0) - before.get(what, 0) for what in ("lapsed", "returned", "left")} != {"lapsed": 3, "returned": 3, "left": 1}:
            problems.append(f"three passing faults and a removal went from {before} to {after}")
    finally:
        store.DATABASE_PATH = was
        store._database_ready = False
    return problems


@check("the owner is warned 14 and 2 days before the deletion, and the developer page stops listing what is gone")
def _deletion_warning():
    import tempfile, pathlib
    from datetime import datetime
    from rasmai.storage.db import connection as store
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    problems = []
    try:
        from rasmai.storage.db import (accounts_to_warn, get_database_connection, mark_deletion_warned,
                                       mark_session_expired, upsert_connected_account)
        now = datetime(2026, 10, 14, 12, 0, 0)
        for user_id in ("soon", "first", "later", "past", "fine"):
            upsert_connected_account(user_id, "intl", f"cookie://{user_id}")
        mark_session_expired("soon", "2026-08-16T13:00:00")     # deleted 15 Oct 13:00, a day and an hour away
        mark_session_expired("first", "2026-08-21T12:00:00")    # six days away
        mark_session_expired("later", "2026-09-20T12:00:00")    # 36 days away
        mark_session_expired("past", "2026-08-10T12:00:00")     # already due: warned only once the sweep has moved its date
        due = [(a["userId"], a["lead"]) for a in accounts_to_warn(now)]
        if due != [("soon", 2), ("first", 14)]:
            problems.append(f"warned {due}, expected the last warning for one and the first for the other")
        mark_deletion_warned("soon", "2026-10-14T12:00:00", lead=2)
        mark_deletion_warned("first", "2026-10-14T12:00:00", lead=14)
        if accounts_to_warn(now):
            problems.append("an owner already warned would be messaged again")
        upsert_connected_account("soon", "intl", "cookie://again")
        mark_session_expired("soon", "2026-10-20T00:00:00")
        row = get_database_connection().execute(
            "SELECT deletion_warned FROM connected_accounts WHERE user_id = 'soon'").fetchone()
        if row["deletion_warned"]:
            problems.append("linking again kept the old warning, so a later expiry would never be warned about")

        # the developer page, which measures from the real now: an account past its deletion date is not
        # something to fix, nor is its failing read
        from datetime import timedelta
        real = datetime.now()
        connection = get_database_connection()
        with connection:
            connection.execute("UPDATE connected_accounts SET session_expired = ? WHERE user_id = 'past'",
                               ((real - timedelta(days=70)).isoformat(timespec="seconds"),))
            connection.execute("UPDATE connected_accounts SET session_expired = ? WHERE user_id = 'later'",
                               ((real - timedelta(days=10)).isoformat(timespec="seconds"),))
            connection.execute("UPDATE connected_accounts SET created_at = ?, seen_at = ? WHERE user_id = 'fine'", ((real - timedelta(days=40)).isoformat(), real.isoformat()))
            connection.execute("UPDATE connected_accounts SET created_at = ?, seen_at = '' WHERE user_id = 'later'", ((real - timedelta(days=40)).isoformat(),))
            for user_id in ("past", "later"):
                connection.execute("INSERT OR REPLACE INTO quiet_reads (user_id, read_at, plays_added, error) "
                                   "VALUES (?, '2026-10-14T00:00:00', 0, 'session expired')", (user_id,))
            connection.execute("INSERT OR REPLACE INTO quiet_reads (user_id, read_at, plays_added, error) "
                               "VALUES ('deleted-long-ago', '2026-10-14T00:00:00', 0, 'session expired')")
        from rasmai.web.dashboard import admin
        kept_people = admin.people
        admin.people = lambda ids: {}
        try:
            payload = admin.admin_payload()
        finally:
            admin.people = kept_people
        if (payload["retention"]["settled"], payload["retention"]["active"]) != (2, 1):
            problems.append(f"of two accounts linked a month ago, one used since, the developer page says {payload['retention']}")
        listed = [e["userId"] for e in payload["expired"]]
        failing = [r["userId"] for r in payload["failingReads"]]
        if "past" in listed:
            problems.append("an account past its deletion date still needs attention on the developer page")
        if "later" not in listed:
            problems.append("an expired account not yet due fell off the developer page")
        if failing:
            problems.append(f"failing reads listed for accounts that are expired or gone: {failing}")
    finally:
        store.DATABASE_PATH = was
        store._database_ready = False
    return problems


@check("an owner not warned in time, with the bot off or Discord out of reach, is warned and gets two full days; linking again starts the count over; and a sweep that could not settle that deletes nobody")
def _overdue_unwarned():
    import asyncio
    import pathlib
    import tempfile
    from datetime import datetime, timedelta
    from rasmai.bot import core
    from rasmai.storage import db
    from rasmai.storage.db import connection as store
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    kept = core._regions_down, core._warn_expiring_accounts, core._purge_expired_accounts, core.maintenance_at, db.note_idle_accounts, core.bot.get_user
    problems, ran = [], []
    try:
        now = datetime(2026, 10, 14, 12, 0, 0)
        for user_id, refused in (("overdue", "2026-08-01T12:00:00"), ("told", "2026-08-01T12:00:00"), ("old-mark", "2026-08-01T12:00:00"), ("soon", "2026-08-16T13:00:00")):
            db.upsert_connected_account(user_id, "intl", f"cookie://{user_id}")
            db.mark_session_expired(user_id, refused)
        db.mark_deletion_warned("told", "2026-09-29T12:00:00", lead=2)
        # warned under the shorter allowance, before which warning it was got stored: that date has passed, so it does not count
        db.mark_deletion_warned("old-mark", "2026-08-29T12:00:00", lead=0)
        # one with no refused sign-in, whose count is kept in the other table
        db.link_server("idle", "Missless", "MIS", "sid=1")
        db.drop_session("idle", "Missless", "sid=1")
        db.note_idle_accounts(now - timedelta(days=73))
        db.note_idle_accounts(now, warn_days=())
        if sorted(row["userId"] for row in db.expired_accounts_due(now)) != ["idle", "old-mark", "overdue", "told"]:
            problems.append("with warnings switched off, an overdue account was given more time")
        db.note_idle_accounts(now)
        warned = {row["userId"]: row["deletesAt"] for row in db.accounts_to_warn(now)}
        if warned != {"overdue": "2026-10-16T12:00:00", "old-mark": "2026-10-16T12:00:00", "idle": "2026-10-16T12:00:00", "soon": "2026-10-16T12:00:00"}:
            problems.append(f"the warnings and the dates they name are wrong: {warned}")
        if db.account_deletes_at("overdue") != warned.get("overdue"):
            problems.append(f"the site shows another deletion date than the warning: {db.account_deletes_at('overdue')}")
        if db.purge_expired_accounts(now) != ["told"]:
            problems.append("only the account whose owner had been warned should have been deleted at once")

        # linked again while the warnings go out: the late note is not about the next count, and neither is the old idle one
        db.upsert_connected_account("quick", "intl", "cookie://quick")
        db.mark_deletion_warned("quick")
        db.mark_session_expired("quick", now.isoformat())
        db.link_server("brief", "Missless", "MIS", "sid=1")
        db.drop_session("brief", "Missless", "sid=1")
        db.note_idle_accounts(now - timedelta(days=59))
        db.mark_deletion_warned("brief")
        db.link_server("brief", "Missless", "MIS", "sid=2")
        db.drop_session("brief", "Missless", "sid=2")
        db.note_idle_accounts(now)
        for user_id in ("quick", "brief"):
            if db.account_deletes_at(user_id) != (now + timedelta(days=60)).isoformat() or user_id not in {row["userId"] for row in db.accounts_to_warn(now + timedelta(days=59))}:
                problems.append(f"{user_id}: linked again and lapsed again, the count or the warning of the last time still stands")
            db.delete_connected_account(user_id)
        for user_id in warned:
            db.mark_deletion_warned(user_id, now.isoformat())
        almost = now + timedelta(days=2, seconds=-1)
        db.note_idle_accounts(almost)
        if db.purge_expired_accounts(almost):
            problems.append("a warned account was deleted before its two days were up")
        db.note_idle_accounts(now + timedelta(days=2))
        if sorted(db.purge_expired_accounts(now + timedelta(days=2))) != ["idle", "old-mark", "overdue", "soon"]:
            problems.append("a warned account was given more time again, so it would never be deleted")

        # Discord out of reach is not a warning; a closed inbox is as much of one as can be given
        class Someone:
            def __init__(self, error):
                self.error, self.name = error, "t"

            async def send(self, **_options):
                raise self.error
        from types import SimpleNamespace
        answer = {"status": 503, "reason": "down"}
        errors = [ConnectionResetError(), core.discord.DiscordServerError(SimpleNamespace(**answer), "down"),
                  core.discord.Forbidden(SimpleNamespace(status=403, reason="closed"), "closed")]
        people = ("100000000000000001", "100000000000000002", "100000000000000003")
        for idle in (False, True):
            for user_id in people:
                if idle:
                    db.delete_connected_account(user_id)
                    db.link_server(user_id, "Missless", "MIS", "sid=1")
                    db.drop_session(user_id, "Missless", "sid=1")
                else:
                    db.upsert_connected_account(user_id, "intl", "cookie://x")
                    db.mark_session_expired(user_id, (datetime.now() - timedelta(days=70)).isoformat())
            if idle:
                db.note_idle_accounts(datetime.now() - timedelta(days=70))
            db.note_idle_accounts()
            core.bot.get_user = lambda user_id: Someone(errors[people.index(str(user_id))])
            asyncio.run(core._warn_expiring_accounts())
            left = {row["userId"] for row in db.accounts_to_warn()} & set(people)
            if left != set(people[:2]):
                problems.append(f"after a dropped connection, a Discord outage and a closed inbox, still to be warned (idle: {idle}): {sorted(left)}")
        for user_id in people:
            db.delete_connected_account(user_id)

        async def warn():
            ran.append("warn")

        def broken():
            raise RuntimeError("database is locked")
        core._regions_down, core._warn_expiring_accounts, core._purge_expired_accounts = lambda: [], warn, lambda: ran.append("purge")
        core.maintenance_at = lambda region: type("Idle", (), {"active": False})
        asyncio.run(core._expired_account_sweep.coro())
        db.note_idle_accounts = broken
        asyncio.run(core._expired_account_sweep.coro())
        if ran != ["warn", "purge"]:
            problems.append(f"a sweep that could not settle the counts went on to warn or delete: {ran}")
    finally:
        core._regions_down, core._warn_expiring_accounts, core._purge_expired_accounts, core.maintenance_at, db.note_idle_accounts, core.bot.get_user = kept
        store.DATABASE_PATH = was
        store._database_ready = False
    return problems


@check("maimaidx.jp's missing intermediate certificate is supplied, a forged one is refused, and a failed handshake is repaired once")
def _maimai_tls():
    import pathlib
    import tempfile
    from datetime import datetime, timedelta, timezone
    from unittest import mock

    import requests
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    from rasmai.scraping import tls
    from rasmai.scraping.scraper import session as scraper_session

    problems = []
    was = tls.BUNDLE_DIR
    tls.BUNDLE_DIR = pathlib.Path(tempfile.mkdtemp()) / "ca"
    try:
        shipped = tls._shipped()
        if not shipped:
            return ["no intermediate certificate is shipped for maimaidx.jp"]
        now = datetime.now(timezone.utc)
        for path in shipped:
            cert = x509.load_pem_x509_certificate(path.read_bytes())
            if not tls.signed_by_a_trusted_root(cert):
                problems.append(f"{path.name} is not a CA signed directly by a root Python trusts, or has expired: replace it")
            elif cert.not_valid_after_utc - now < timedelta(days=60):
                problems.append(f"{path.name} expires on {cert.not_valid_after_utc:%Y-%m-%d}: replace it")

        bundle = pathlib.Path(tls.verify_for("https://maimaidx.jp/maimai-mobile/"))
        text = bundle.read_text(encoding="ascii")
        if shipped[0].read_text(encoding="ascii").strip() not in text or tls.certifi.where() and "BEGIN CERTIFICATE" not in text:
            problems.append("the bundle for maimai hosts lacks the shipped intermediate or the normal roots")
        if tls.verify_for("https://example.com/") is not True or tls.verify_for("https://discord.com/") is not True:
            problems.append("a host that is not a maimai host did not get ordinary verification")

        # a certificate that names a real root as its issuer but was signed by something else, and one that is not a CA
        root = tls._roots()[0]
        key = ec.generate_private_key(ec.SECP256R1())

        def forged(ca: bool, days: int = 365):
            builder = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Forged CA")]))
                       .issuer_name(root.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
                       .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=days))
                       .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
            return builder.sign(key, hashes.SHA256())

        if tls.signed_by_a_trusted_root(forged(True)):
            problems.append("an intermediate that only claims a trusted root as its issuer was accepted")
        if tls.signed_by_a_trusted_root(forged(False)):
            problems.append("a certificate that is not a CA was accepted as an intermediate")

        # the session verifies against the bundle, and a missing-issuer failure on a maimai host is retried once
        calls = []

        def flaky(self, method, url, *args, **kwargs):
            calls.append(kwargs.get("verify"))
            if len(calls) == 1:
                raise requests.exceptions.SSLError("certificate verify failed: unable to get local issuer certificate")
            return "answered"

        with mock.patch.object(requests.Session, "request", flaky), \
                mock.patch.object(scraper_session.PACER, "wait", lambda: None), \
                mock.patch.object(scraper_session, "learn_missing_intermediate", return_value=True) as learn:
            got = scraper_session.PacedSession().get("https://maimaidx.jp/maimai-mobile/")
        if got != "answered" or len(calls) != 2 or learn.call_count != 1 or not str(calls[1]).endswith("bundle.pem"):
            problems.append(f"a missing intermediate was not repaired once and retried: {calls}, learned {learn.call_count}")
        calls.clear()
        with mock.patch.object(requests.Session, "request", flaky), \
                mock.patch.object(scraper_session.PACER, "wait", lambda: None), \
                mock.patch.object(scraper_session, "learn_missing_intermediate", return_value=True) as learn:
            try:
                scraper_session.PacedSession().get("https://example.com/")
                problems.append("a failed handshake on a host that is not a maimai host was retried")
            except requests.exceptions.SSLError:
                if learn.call_count:
                    problems.append("an intermediate was fetched for a host that is not a maimai host")
    finally:
        tls.BUNDLE_DIR = was
    return problems


@check("a Japan read signed out part way is a passing failure, and an International one still asks for /login")
def _japan_mid_read():
    import types

    from rasmai.scraping.scraper.analyzer import MaimaiRatingAnalyzer
    from rasmai.scraping.scraper.session import SessionRejected

    problems = []
    analyzer = MaimaiRatingAnalyzer()

    def bounced(location):
        return types.SimpleNamespace(get=lambda url, **kw: types.SimpleNamespace(status_code=302, headers={"Location": location}, text=""))

    try:
        analyzer._fetch_official_html(bounced("https://maimaidx.jp/maimai-mobile/error/"), "https://maimaidx.jp/maimai-mobile/record/", "")
        problems.append("a bounced Japan page did not raise")
    except SessionRejected:
        problems.append("a Japan read signed out part way was treated as a dead sign-in: it would stop the account's reads "
                        "and start its deletion clock while the stored SEGA ID still works")
    except ValueError:
        pass
    try:
        analyzer._fetch_official_html(bounced("https://maimaidx-eng.com/maimai-mobile/error/"), "https://maimaidx-eng.com/maimai-mobile/record/", "")
        problems.append("a bounced International page did not raise")
    except SessionRejected:
        pass
    except ValueError:
        problems.append("an International read signed out part way no longer asks for /login")
    return problems


@check("a reply whose waiting message was deleted while it was built goes out as a new message with its picture and buttons, and any other refusal is still an error")
def _deleted_reply():
    import asyncio
    import io
    import types
    import discord
    from rasmai.bot.builders.results.view import deliver

    problems = []
    answered = types.SimpleNamespace(status=404, reason="Not Found")

    def interaction(code):
        sent = []

        async def edit_original_response(**options):
            for file in options["attachments"]:
                file.fp.read()          # a refused upload still reads the file to its end
            raise discord.NotFound(answered, {"code": code, "message": "Unknown"})

        async def send(**options):
            sent.append({**options, "bytes": [file.fp.read() for file in options["files"]]})
            return "new message"

        return types.SimpleNamespace(edit_original_response=edit_original_response, followup=types.SimpleNamespace(send=send),
                                     user=types.SimpleNamespace(id=1), command=types.SimpleNamespace(qualified_name="b50"), sent=sent)

    from rasmai.bot.ui import cards
    view = cards.wrap(cards.card(0, "Best 50"))
    gone = interaction(10008)
    landed = asyncio.run(deliver(gone, True, files=[discord.File(io.BytesIO(b"png"), filename="rasmai.png")], view=view))
    if landed != "new message" or len(gone.sent) != 1:
        problems.append(f"a deleted reply was not sent again: {landed!r}, {len(gone.sent)} sent")
    elif gone.sent[0]["bytes"] != [b"png"] or gone.sent[0].get("view") is not view or gone.sent[0]["ephemeral"] is not True:
        problems.append("the new message lost its picture, card or privacy")
    other = interaction(10015)
    try:
        asyncio.run(deliver(other, False, files=[], view=None))
        problems.append("an unknown webhook was answered with a new message instead of reaching the error handling")
    except discord.NotFound:
        pass
    return problems


@check("each new-look image takes one of the background layouts the stylesheet draws, and over many images every layout comes up")
def _backdrops_vary():
    import re

    from rasmai.images import posters

    css = (ROOT / "rasmai/images/templates/rasmai.css").read_text(encoding="utf-8")
    problems = [f"rasmai.css has no body.{c}::before for the {c} layout" for c in posters.BACKDROPS if c and f"body.{c}::before" not in css]
    seen = set()
    for _ in range(200):
        page = posters._page("x", "p", "", "1", "", "", "", "", "narrow")
        classes = re.search(r'<body class="([^"]*)"', page)[1].split()
        if "narrow" not in classes:
            problems.append("the page lost the class it was asked for when a layout was added")
            break
        seen.add(next((c for c in classes if c in posters.BACKDROPS), ""))
    if seen != set(posters.BACKDROPS):
        problems.append(f"200 images drew only the layouts {sorted(seen)} of {list(posters.BACKDROPS)}")
    return problems


@check("an image takes the game's pictures only when they are cached and keeps Rasmai's own marks, plate and stars when they are not")
def _game_icons_in_images():
    import base64, pathlib, tempfile

    from rasmai.images import markup, posters
    from rasmai.images.pages import star_marks
    from rasmai.scraping.scraper import game_icons

    problems = []
    was_dir = game_icons.GAME_ICON_DIR
    game_icons.GAME_ICON_DIR = pathlib.Path(tempfile.mkdtemp())
    png = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + (200).to_bytes(4, "big") + (89).to_bytes(4, "big") + b"\0" * 16
    uri = base64.b64encode(png).decode()

    def drawn():
        body = (posters.rank_mark("SSS+") + posters.rank_mark("BBB") + posters.lamp_marks("AP+", "SYNC") + star_marks(3) + star_marks(0)
                + posters.tier_label("master") + posters.rating_plate(16200))
        head = posters.rating_plate(15100)
        return body + head, posters._page("x", "p", "", head, "", body, "", "")

    try:
        body, page = drawn()
        if markup.game_css(page) or uri in page or page.count("<style>") != 1 or posters.CSS not in page:
            problems.append("with nothing cached a page still carries rules for the game's pictures")
        for what, needle in (("the rank keeps its own mark", '<i class="mk mk-rank_sssp"></i>'), ("a rank below A keeps the one low mark", '<i class="mk mk-rank_low"></i>'),
                             ("a sync play stays a word", '<span class="lamp">SYNC</span>'), ("the stars stay the five drawn ones", 'class="dxstar"'),
                             ("the difficulty stays the lantern and its word", '<i class="mk mk-diff_master"></i>MASTER')):
            if needle not in body:
                problems.append(f"with nothing cached, this no longer holds: {what}")
        if "rplate game" in page or "mk-gdiff_" in page or "mk-dxstar_" in page or "mk-lamp_sync" in page:
            problems.append("with nothing cached a page asks for a picture that is not there, which would draw an empty mark")
        for key in ("rank-sssp", "rank-bbb", "sync-sync", "dxstar-3", "diff-master", "plate-rainbow", "plate-gold", "fc-fc"):
            (game_icons.GAME_ICON_DIR / f"{key}.png").write_bytes(png)
        body, page = drawn()
        rules = markup.game_css(body)
        for name in ("mk-rank_sssp", "mk-rank_bbb", "mk-lamp_sync", "mk-dxstar_3", "mk-gdiff_master"):
            if f".mk.{name} " not in rules or f'class="mk {name}"' not in body:
                problems.append(f"a cached picture is not drawn over {name}")
        if ".mk.mk-lamp_app " in rules or ".mk.mk-lamp_fc " in rules or "rp-gold" in rules:
            problems.append("a page carries a picture it does not show, or a rule for one that is not cached")
        if "aspect-ratio: 200 / 89" not in rules:
            problems.append("a rank's mark does not take the width its picture has")
        if 'class="rplate game rp-rainbow"' not in page or ".rplate.game.rp-rainbow " not in rules or rules not in page:
            problems.append("the rating plate does not sit on the game's plate for its band")
        if "rp-kiwami" in page or 'class="rplate" style' not in body:
            problems.append("a band the game has no plate for does not keep Rasmai's plate")
        if star_marks(0).count("<svg") != 5 or "<svg" in star_marks(3):
            problems.append("star_marks does not give the game's star for a count and five outlines for zero")
    finally:
        game_icons.GAME_ICON_DIR = was_dir
    return problems


@check("the Blitz worker draws the images one page at a time through its pipe; Chromium draws any page the worker fails on or dies over, and every image when the worker is missing or RASMAI_RENDERER is chromium")
def _blitz_renderer():
    import asyncio, pathlib, sys, tempfile

    from rasmai.images import render

    # a stand-in for blitz that speaks its pipe protocol: a byte count and the page in, a byte count and the "image" back
    worker = pathlib.Path(tempfile.mkdtemp()) / "worker.py"
    worker.write_text(
        "import sys\n"
        "src, out = sys.stdin.buffer, sys.stdout.buffer\n"
        "while len(head := src.read(4)) == 4:\n"
        "    html = src.read(int.from_bytes(head, 'little')).decode()\n"
        "    if 'DIE' in html: sys.exit(1)\n"
        "    reply = b'' if 'FAIL' in html else ('BLITZ %d' % len(html.encode())).encode()\n"
        "    out.write(len(reply).to_bytes(4, 'little') + reply); out.flush()\n", encoding="utf-8")
    spawn, chromium, kept = render.asyncio.create_subprocess_exec, render._render_with_chromium, dict(render._blitz)

    async def through_python(path, *args, **kwargs):
        return await spawn(sys.executable, str(worker), *args, **kwargs) if path == "blitz" else await spawn(path, *args, **kwargs)

    async def in_chromium(html):
        return b"CHROMIUM"

    def draw(*pages):
        async def run():
            return [await render.render_html_to_image(page) for page in pages]
        return asyncio.run(run())

    def use(path):
        render._stop_blitz()
        render._blitz.update(path=path, looked=True, loop=None, lock=None, proc=None)

    problems = []
    render.asyncio.create_subprocess_exec, render._render_with_chromium = through_python, in_chromium
    try:
        use("blitz")
        page = "<body>祭 best 50</body>"
        if draw(page) != [b"BLITZ %d" % len(page.encode())]:
            problems.append("a page is not drawn by the worker, or its size is sent in characters rather than bytes")

        async def failing_then_drawn():
            first = await render.render_html_to_image("FAIL")
            pid = render._blitz["proc"].pid
            second = await render.render_html_to_image("<p>next</p>")
            return first, second, pid == render._blitz["proc"].pid
        failed, after, same = asyncio.run(failing_then_drawn())
        if failed != b"CHROMIUM" or after != b"BLITZ 11" or not same:
            problems.append("a page the worker cannot draw does not go to Chromium with the worker kept for the next one")
        if draw("DIE", "<p>next</p>") != [b"CHROMIUM", b"BLITZ 11"]:
            problems.append("a worker that dies mid-page does not hand that page to Chromium and start afresh for the next")

        async def together():
            return await asyncio.gather(*(render.render_html_to_image("x" * n) for n in range(1, 9)))
        if asyncio.run(together()) != [b"BLITZ %d" % n for n in range(1, 9)]:
            problems.append("pages drawn at once come back mixed up: the worker's pipe is not kept to one page at a time")

        use(str(pathlib.Path(worker.parent) / "no-such-renderer"))
        if draw("<p>a</p>", "<p>b</p>") != [b"CHROMIUM", b"CHROMIUM"] or render._blitz["path"] is not None:
            problems.append("with no worker installed the images are not drawn by Chromium, or it is looked for again on every image")

        render._blitz.update(looked=False)
        was, render.RENDERER = render.RENDERER, "chromium"
        try:
            if render._blitz_path() is not None:
                problems.append("RASMAI_RENDERER=chromium does not turn the worker off")
            render._blitz.update(looked=False)
            render.RENDERER = ""
            if render._blitz_path() is not None:
                problems.append("with RASMAI_RENDERER unset a worker is still started, so a 'blitz' on PATH could be some other program")
        finally:
            render.RENDERER = was
    finally:
        render._stop_blitz()
        render.asyncio.create_subprocess_exec, render._render_with_chromium = spawn, chromium
        render._blitz.clear()
        render._blitz.update(kept)
    return problems


@check("a command whose read outlasts Discord's fifteen minutes tells the person by message to ask again, once, and is not reported as a bug; any other failure still is")
def _late_reply():
    import asyncio
    import logging
    import types
    from datetime import timedelta
    import discord
    from discord import app_commands
    from rasmai.bot import core
    from rasmai.bot.builders.results.view import failure_reply
    from rasmai.bot.ui.views import OwnerOnlyLayout

    problems = []
    seen = []

    class Grab(logging.Handler):
        def emit(self, record):
            seen.append(record)

    grab = Grab()
    logging.getLogger().addHandler(grab)
    answered = types.SimpleNamespace(status=401, reason="Unauthorized")

    def gone(code=50027):
        return discord.HTTPException(answered, {"code": code, "message": "Invalid Webhook Token"})

    def interaction(minutes=20, closed=False):
        sent = []

        class User:
            id = 4242

            async def send(self, text):
                if closed:
                    raise discord.Forbidden(types.SimpleNamespace(status=403, reason="Forbidden"), {"code": 50007, "message": "Cannot send messages to this user"})
                sent.append(text)

        return types.SimpleNamespace(user=User(), created_at=discord.utils.utcnow() - timedelta(minutes=minutes), command=types.SimpleNamespace(qualified_name="analyze", name="analyze"),
                                     extras={}, guild_id=None, channel_id=None, data={}, namespace=[], sent=sent)

    def errors():
        return [r for r in seen if r.levelno >= logging.ERROR]

    try:
        late = interaction()
        reply = asyncio.run(failure_reply(late, "Something went wrong while analyzing your account.", gone()))
        if errors() or len(late.sent) != 1 or "`/analyze`" not in late.sent[0] or "again" not in late.sent[0] or reply.get("content") is not None:
            problems.append(f"a late reply was reported as a bug or the person was not told once: {[r.getMessage() for r in errors()]} {late.sent} {reply}")
        asyncio.run(failure_reply(late, "x", gone(10015)))
        if len(late.sent) != 1:
            problems.append("the same late command was told twice")

        seen.clear()
        shut = interaction(closed=True)
        asyncio.run(failure_reply(shut, "x", gone()))
        if errors():
            problems.append("a person who takes no messages from the bot made a late reply an error")

        seen.clear()
        ordinary = interaction(minutes=1)
        reply = asyncio.run(failure_reply(ordinary, "Something went wrong.", ValueError("boom")))
        if not errors() or ordinary.sent or reply.get("content") is not None or "error ID" not in card_text(reply.get("view")):
            problems.append(f"an ordinary failure was not reported with an ID, or a message was sent: {reply} {ordinary.sent}")

        # the handler every command falls to: a late reply is a message, a command never acknowledged in time is still an error, a real bug still is
        seen.clear()
        late = interaction()
        error = app_commands.CommandInvokeError(types.SimpleNamespace(name="analyze"), gone())
        asyncio.run(core.on_app_command_error(late, error))
        if errors() or len(late.sent) != 1:
            problems.append(f"the global handler reported a late reply or stayed quiet: {[r.getMessage() for r in errors()]} {late.sent}")
        seen.clear()
        quick = interaction(minutes=0)
        unknown = discord.NotFound(types.SimpleNamespace(status=404, reason="Not Found"), {"code": 10062, "message": "Unknown interaction"})
        asyncio.run(core.on_app_command_error(quick, app_commands.CommandInvokeError(types.SimpleNamespace(name="analyze"), unknown)))
        if not errors() or quick.sent:
            problems.append("a command never acknowledged in time stopped being logged as an error, or was told 'ask again'")
        seen.clear()
        slow = interaction()
        asyncio.run(core.on_app_command_error(slow, app_commands.CommandInvokeError(types.SimpleNamespace(name="analyze"), unknown)))
        if errors() or len(slow.sent) != 1:
            problems.append("an unknown interaction after twenty minutes was treated as 'not acknowledged in time' instead of a late reply")

        # a button whose reply ran out of time
        seen.clear()
        button = interaction()

        async def press():
            view = OwnerOnlyLayout(4242, timeout=5)
            await view.on_error(button, gone(), discord.ui.Button())
        asyncio.run(press())
        if errors() or len(button.sent) != 1:
            problems.append(f"a button's late reply was reported as a broken button: {[r.getMessage() for r in errors()]} {button.sent}")
    finally:
        logging.getLogger().removeHandler(grab)
    return problems


@check("a command used where the app is only installed to the person's account answers in public unless the server turned off external apps")
def _external_apps():
    import types
    import discord
    from rasmai.bot.core import private_only
    problems = []

    def asked(guild, installed, allowed):
        return types.SimpleNamespace(guild=object() if guild else None, is_guild_integration=lambda: installed,
                                     permissions=discord.Permissions(use_external_apps=allowed))
    for guild, installed, allowed, private in ((False, False, False, False), (True, True, False, False),
                                               (True, False, True, False), (True, False, False, True)):
        if private_only(asked(guild, installed, allowed)) != private:
            problems.append(f"in a {'server' if guild else 'DM'}, {'added' if installed else 'not added'} to it, external apps "
                            f"{'allowed' if allowed else 'off'}: the reply was {'private' if not private else 'public'}")
    return problems


def _favorites_site(ticked, songs=None, drop=()):
    """A stand-in for DX NET's favorite songs page: it serves the list, takes a save as the whole list, and can lose songs on the first one."""
    import html, types
    songs = songs or [(1, "Link"), (1, "Rock & Roll <Live>"), (2, "Link"), (5, "Oshama Scramble!")] + [(6, f"Filler {n}") for n in range(40)]

    class Site:
        def __init__(self):
            self.ticked, self.posts, self.gets, self.page, self.drop = set(ticked), [], 0, None, list(drop)
            self.cookies = {"_t": "form-token"}

        def value(self, genre, title):
            return f"v{songs.index((genre, title))}"

        def get(self, url, **kwargs):
            self.gets += 1
            blocks = "".join(
                f'<div class="m_t_10" name=genre{genre}><div id="scroll_point_{genre}"></div>' + "".join(
                    f'<label><input type="checkbox" name="music[]" value="{self.value(g, title)}"{" checked" if self.value(g, title) in self.ticked else ""}>'
                    f'<div class="favorite_music_name f_14 break">{html.escape(title)}</div></label>' for g, title in songs if g == genre) + "</div>"
                for genre in sorted({g for g, _title in songs}))
            return types.SimpleNamespace(status_code=200, headers={}, text=self.page if self.page is not None else f"<html><form>{blocks}</form></html>")

        def post(self, url, data=None, **kwargs):
            self.posts.append((url, list(data)))
            self.ticked = {value for name, value in data if name == "music[]"} - set(self.drop)
            self.drop = []
            return types.SimpleNamespace(status_code=302, headers={"Location": url.removesuffix("set")})
    return Site()


@check("the favorites page is read with titles as written, ticks kept, and one title in two genres kept apart; adding sends every favorite "
       "already there plus the new one, removing sends all but the ones asked for, and a page that changed, a song not on it or a full list sends nothing")
def _favorites_save():
    from rasmai.scraping.scraper.favorites import FavoritePages, FavoritesPageChanged
    problems = []

    def pages(site):
        reader = FavoritePages()
        reader._official_session = site
        return reader
    site = _favorites_site({"v0", "v3"})
    listed = pages(site).read_favorites("intl")
    if [(s.title, s.genre, s.checked) for s in listed[:4]] != [("Link", 1, True), ("Rock & Roll <Live>", 1, False), ("Link", 2, False), ("Oshama Scramble!", 5, True)]:
        problems.append(f"the page was read as {[(s.title, s.genre, s.checked) for s in listed[:4]]}")
    done = pages(site).change_favorites("intl", lambda page: ([("Link", 2)], ()))
    url, sent = site.posts[0] if site.posts else ("", [])
    if (not url.endswith("/maimai-mobile/home/userOption/favorite/updateMusic/set")
            or sent != [("idx", "99"), ("music[]", "v0"), ("music[]", "v3"), ("music[]", "v2"), ("token", "form-token")]):
        problems.append(f"adding a song sent {url} {sent}, not the two favorites already there and then the new one")
    if done.added != [("Link", 2)] or done.lost:
        problems.append(f"an add that DX NET took was reported as {done}")
    done = pages(site).change_favorites("intl", lambda page: ((), [("Link", 2)]))
    if [value for name, value in site.posts[-1][1] if name == "music[]"] != ["v0", "v3"] or done.removed != [("Link", 2)]:
        problems.append(f"removing one song sent {site.posts[-1][1]} and reported {done.removed}")
    full = _favorites_site({f"v{n}" for n in range(4, 34)})
    done = pages(full).change_favorites("intl", lambda page: ([("Link", 1)], ()))
    if full.posts or done.free != 0:
        problems.append(f"adding to a full list sent {len(full.posts)} saves and said {done.free} slots were free")
    refused = {
        "no genre blocks": '<input type="checkbox" name="music[]" value="1"><div class="favorite_music_name">A</div>',
        "a checkbox with no title": '<div name="genre1"><input type="checkbox" name="music[]" value="1"><input type="checkbox" name="music[]" value="2">'
                                    '<div class="favorite_music_name">A</div></div>',
        "a genre it does not know": '<div name="genre7"><input type="checkbox" name="music[]" value="1"><div class="favorite_music_name">A</div></div>',
        "more than 30 ticked": None,
        "a song that is not on the page": None,
    }
    for what, page in refused.items():
        site = _favorites_site({f"v{n}" for n in range(4, 35)} if what.startswith("more") else {"v0"})
        site.page = page
        try:
            pages(site).change_favorites("intl", lambda page: ([("Not there" if what.startswith("a song") else "Link", 2)], ()))
            problems.append(f"a page with {what} was not refused")
        except FavoritesPageChanged:
            pass
        if site.posts:
            problems.append(f"a page with {what} still had a list sent to it")
    return problems


@check("a save that loses one of the player's own favorites sends the list from before back once, and says so; one that can't be read back "
       "gives the player the list from before to check against")
def _favorites_restore():
    from rasmai.scraping.scraper.favorites import FavoritePages, FavoritesUnconfirmed
    site = _favorites_site({"v0", "v3"}, drop=["v3"])
    reader = FavoritePages()
    reader._official_session = site
    done = reader.change_favorites("intl", lambda page: ([("Link", 2)], ()))
    sent = [[value for name, value in data if name == "music[]"] for _url, data in site.posts]
    problems = []
    if sent != [["v0", "v3", "v2"], ["v0", "v3"]]:
        problems.append(f"the saves sent were {sent}, not the change and then the list from before, once")
    if done.lost != [("Oshama Scramble!", 5)] or not done.restored or done.added or site.ticked != {"v0", "v3"}:
        problems.append(f"the lost favorite was reported as {done.lost}, restored={done.restored}, added={done.added}, and the list ended as {sorted(site.ticked)}")
    site = _favorites_site({"v0", "v3"})
    sent_once = site.post

    def signed_out(url, data=None, **kwargs):
        site.get = lambda *args, **kwargs: (_ for _ in ()).throw(ConnectionError("signed out"))
        return sent_once(url, data, **kwargs)
    site.post = signed_out
    reader._official_session = site
    try:
        reader.change_favorites("intl", lambda page: ([("Link", 2)], ()))
        problems.append("a save that could not be read back was reported as done")
    except FavoritesUnconfirmed as error:
        if error.before != ["Link", "Oshama Scramble!"]:
            problems.append(f"a save that could not be read back gave {error.before} as the list from before")
    return problems


@check("favorites are not read before the player agrees, and an agreement to older wording is asked again; only what Rasmai added is recorded, "
       "a favorite the player ticked is never unticked, one they unticked leaves the record, turning off and deleting the account leave no rows, "
       "and no log line names a song")
def _favorites_agreement():
    import asyncio, logging, pathlib, tempfile, threading, types
    from rasmai.bot.builders import favorites
    from rasmai.scraping.scraper.favorites import FavoritePages
    from rasmai.storage.db import connection as store
    site = _favorites_site({"v0"})
    signed_in = []

    class Pages(FavoritePages):
        def fetch_official_player_profile(self, token, region="intl"):
            signed_in.append(token)
            self._official_session = site

    class Press:
        def __init__(self):
            self.sent, self.edits, self.user = [], [], types.SimpleNamespace(id=1)
            self.response = self.followup = self

        async def defer(self, **kwargs):
            pass

        async def send(self, text=None, **kwargs):
            self.sent.append(text)

        async def edit_original_response(self, **kwargs):
            self.edits.append(kwargs)

    class Logged(logging.Handler):
        records = []

        def emit(self, record):
            self.records.append(record.getMessage())
    logged = Logged()
    root, level = logging.getLogger("rasmai"), logging.getLogger("rasmai").level
    root.addHandler(logged)
    root.setLevel(logging.INFO)
    root.propagate = False      # read here, and kept out of the sweep's own output
    from rasmai.bot.builders.charts import index as charts
    kept = favorites.FavoritePages, favorites.get_connected_account, favorites.try_render, charts.shared_index
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    problems = []

    def rows():
        connection = store.get_database_connection()
        try:
            return [tuple(row) for table in ("favorites_agreements", "favorites_added") for row in connection.execute(f"SELECT user_id FROM {table}")]
        finally:
            connection.close()

    def press(title, genre):
        pressed = Press()
        asyncio.run(favorites.toggle_button(1, title, genre, 4).callback(pressed))
        return pressed.sent
    try:
        from rasmai.storage.db import (delete_connected_account, favorites_added, favorites_agree, favorites_agreed, favorites_keep, favorites_turn_off,
                                       upsert_connected_account)
        favorites.FavoritePages = Pages
        favorites.get_connected_account = lambda user_id, with_snapshot=True: {"token": "cookie://x", "region": "intl", "latestSnapshot": None}
        charts.shared_index = lambda: {}

        async def undrawn(html):
            return None
        favorites.try_render = undrawn
        for wording in (None, "2026-01-01"):
            if wording:
                connection = store.get_database_connection()
                with connection:
                    connection.execute("INSERT INTO favorites_agreements VALUES ('1', ?, '2026-01-01T00:00:00')", (wording,))
                connection.close()
            command = Press()
            asyncio.run(favorites.open_favorites(command))
            sent = press("Link", 2)
            if signed_in or site.gets or site.posts or favorites_agreed("1"):
                problems.append(f"with {'an agreement to older wording' if wording else 'no agreement'}, DX NET was signed in to or read")
            if not command.edits or favorites.AGREEMENT not in card_text(command.edits[0].get("view")) or not isinstance(command.edits[0].get("view"), favorites.FavoritesAgreeView):
                problems.append(f"with {'an agreement to older wording' if wording else 'no agreement'}, /favorites did not ask for one")
            if sent != [favorites.OFF]:
                problems.append(f"a favorites button pressed without an agreement answered {sent}")
        if len(favorites.AGREEMENT) > 1900:
            problems.append(f"the agreement is {len(favorites.AGREEMENT)} characters, too long for one Discord message with its note")
        favorites_agree("1")
        sent = press("Link", 1)
        if site.posts or favorites_added("1") or "ticked yourself" not in (sent or [""])[0]:
            problems.append(f"a favorite the player ticked was sent a change, recorded, or not explained: {sent}")
        press("Link", 2)
        press("Rock & Roll <Live>", 1)
        if favorites_added("1") != [("Link", 2), ("Rock & Roll <Live>", 1)] or site.ticked != {"v0", "v1", "v2"}:
            problems.append(f"after adding two songs the record was {favorites_added('1')} and the list {sorted(site.ticked)}")
        site.ticked.discard("v1")       # the player unticks one of them on DX NET
        command = Press()
        asyncio.run(favorites.open_favorites(command))
        if favorites_added("1") != [("Link", 2)]:
            problems.append(f"a song the player unticked themselves stayed in the record: {favorites_added('1')}")
        shown = command.edits[-1] if command.edits else {}
        if "added by Rasmai" not in card_text(shown.get("view")) or "2 of 30" not in card_text(shown.get("view")):
            problems.append("the tracker did not show two favorites of 30 with the one Rasmai added marked")
        sent = press("Link", 2)
        if site.ticked != {"v0"} or favorites_added("1") or "Removed" not in (sent or [""])[0]:
            problems.append(f"pressing the button on a song Rasmai added did not take it back alone: {sorted(site.ticked)}, {favorites_added('1')}, {sent}")
        saves = len(site.posts)
        site.page = "<html>maintenance</html>"
        sent = press("Link", 2)
        if len(site.posts) != saves or "nothing was changed" not in (sent or [""])[0]:
            problems.append(f"a page that could not be read was sent a list, or answered with {sent}")
        site.page = None
        press("Link", 2)
        named = [line for line in logged.records if "Link" in line or "Rock" in line or "Oshama" in line]
        if named or not any("favorites" in line for line in logged.records):
            problems.append(f"the log named a song, or said nothing of the saves: {named}")
        favorites_turn_off("1")
        if rows():
            problems.append(f"turning favorites off left rows behind: {rows()}")
        favorites_keep("1", [("Link", 2)], [("Link", 2)])     # a save that finished after the player turned it off
        if rows():
            problems.append(f"a save that finished after favorites were turned off recorded {rows()}")
        favorites_agree("1")
        favorites_keep("1", [("Link", 2)], [("Link", 2)])
        declined = Press()

        linked = []

        async def decline():
            view = favorites.FavoritesAgreeView(1)
            linked.extend(str(item.url) for item in card_controls(view) if getattr(item, "label", None) == "Favorites privacy")
            await view.decline.callback(declined)
        asyncio.run(decline())
        if len(linked) != 1 or not linked[0].endswith("/privacy/favorites/"):
            problems.append(f"the agreement does not link the favorites privacy page: {linked}")
        if rows() or "Rasmai had added 1" not in card_text((declined.edits or [{}])[-1].get("view")):
            problems.append(f"saying no thanks left rows or didn't say a song Rasmai added stays: {rows()} {declined.edits}")
        upsert_connected_account("1", "intl", "cookie://x")
        favorites_agree("1")
        site.ticked.discard("v2")
        press("Link", 2)
        if len(rows()) != 2:
            problems.append(f"an agreement and one added song should be two rows, not {rows()}")
        delete_connected_account("1")
        if rows():
            problems.append(f"deleting the account left favorites rows behind: {rows()}")
        # the dashboard's turn-off waits for a save in flight, so the song that save added is forgotten with the rest
        favorites_agree("1")
        site.ticked.discard("v2")
        reading, go, forgotten = threading.Event(), threading.Event(), []

        def slow(page):
            reading.set()
            go.wait(10)
            return [("Link", 2)], ()
        saving = threading.Thread(target=favorites.save, args=("1", slow))
        leaving = threading.Thread(target=lambda: forgotten.append(favorites.forget("1")))
        saving.start()
        reading.wait(10)
        posts, refused = len(site.posts), False
        try:
            favorites.save("1", lambda page: ([("Link", 1)], ()))
        except ValueError as error:
            refused = "still saving" in str(error)
        if not refused or len(site.posts) != posts:
            problems.append("a second save while one was in flight was not refused, or sent a list")
        leaving.start()
        leaving.join(0.3)
        waited = leaving.is_alive()
        go.set()
        saving.join(10)
        leaving.join(10)
        if not waited or forgotten != [[("Link", 2)]] or rows():
            problems.append(f"turning off during a save did not wait for it and then forget its song: waited={waited} {forgotten} {rows()}")
    except Exception as error:
        problems.append(f"{type(error).__name__}: {error}")
    finally:
        favorites.FavoritePages, favorites.get_connected_account, favorites.try_render, charts.shared_index = kept
        root.removeHandler(logged)
        root.setLevel(level)
        root.propagate = True
        store.DATABASE_PATH = was
        store._database_ready = False
    return problems


@check("the favorites tracker is an image: titles are escaped, 30 favorites fit and none draws the empty board, the songs Rasmai added carry its "
       "tag, a menu removes just the added songs picked in it, the reply carries the picture with alt text and no embed, and a failed render answers with all 30 songs in text a card can hold, titles escaped")
def _favorites_tracker():
    import asyncio, re, types
    from rasmai.bot.builders import favorites
    from rasmai.bot.builders.charts import index as charts
    from rasmai.images.pages import favorites_image_html
    from rasmai.scraping.scraper.favorites import Favorite, FavoriteChange
    problems = []
    cover = lambda url, css: f'<div class="{css} no-cover"></div>'
    song = lambda title, added=False, best=None: {"title": title, "added": added, "cover": "", "best": best}
    html = favorites_image_html([song("<script>alert(1)</script> Rock & Roll", True)], "<b>me</b>", "", cover)
    if "<script>alert" in html or "&lt;script&gt;alert(1)&lt;/script&gt; Rock &amp; Roll" not in html or "<b>me</b>" in html:
        problems.append("a title or name with markup reached the favorites page unescaped")
    best = {"difficulty": "master", "type": "dx", "level": "13+", "accuracy": 100.5, "rank": "SSS+"}
    full = favorites_image_html([song(f"Sample song {n}", n % 5 == 0, best if n % 2 else None) for n in range(1, 31)], "me", "", cover)
    across = re.search(r'class="tracks" style="--across:(\d+)"', full)
    across = int(across.group(1)) if across else 0
    tiles = full.count('<div class="track"')
    # the rows of tiles, 4/5 as tall as wide across 2320px, keep to the 960px a board leaves them (posters.fit_across)
    if tiles != 30 or not across or -(-30 // across) * (0.8 * (2320 - 14 * (across - 1)) / across + 14) > 960:
        problems.append(f"30 favorites drew {tiles} tiles {across} across, more than the board holds")
    if full.count("added by Rasmai</span>") != 6:
        problems.append(f"the 6 songs Rasmai added carried its tag {full.count('added by Rasmai</span>')} times")
    if "No favorite songs on DX NET yet." not in favorites_image_html([], "me", "", cover):
        problems.append("no favorites did not draw the empty board")

    class Press:
        def __init__(self):
            self.edits, self.user = [], types.SimpleNamespace(id=1)
            self.response = self.followup = self

        async def defer(self, **kwargs):
            pass

        async def edit_original_response(self, **kwargs):
            self.edits.append(kwargs)

    page = [Favorite(f"*Sample* song {n} " + "x" * 80, 1 + n % 6, f"v{n}", True) for n in range(30)]
    chosen = []

    async def changed(user_id, choose):
        chosen.append(choose(page))
        return FavoriteChange(page=page)
    kept = (favorites.change, favorites.favorites_added, favorites.get_connected_account, favorites.try_render, charts.shared_index,
            favorites.favorites_agreed)
    try:
        favorites.change = changed
        favorites.favorites_added = lambda user_id: [page[0].song, page[3].song]
        favorites.favorites_agreed = lambda user_id: True
        favorites.get_connected_account = lambda user_id, with_snapshot=True: {"latestSnapshot": None}
        charts.shared_index = lambda: {}
        for shot in (b"png", None):
            async def drawn(html, shot=shot):
                return shot
            favorites.try_render = drawn
            pressed = Press()
            asyncio.run(favorites._show(pressed, 1))
            sent = pressed.edits[-1] if pressed.edits else {}
            files, text = sent.get("attachments"), card_text(sent.get("view"))
            if sent.get("content") is not None or sent.get("embed") is not None or sent.get("embeds"):
                problems.append(f"the tracker {'image' if shot else 'text'} still carried an embed: {sent}")
            if shot and (len(files or []) != 1 or "30 of 30, 2 added by Rasmai" not in (files[0].description or "")):
                problems.append(f"the tracker image was not one attachment with a plain description: {files}")
            if not shot and (files != [] or len(text) > 4000 or text.count("\\*Sample\\* song") != 30
                             or "*Sample* song" in text or "added by Rasmai" not in text):
                problems.append(f"a failed render did not answer with all 30 songs in escaped text a card can hold: {len(text)} characters, {text[:200]!r}")
        view = sent.get("view")
        labels = [option.label for option in getattr(getattr(view, "pick", None), "options", [])]
        if labels != [page[0].title[:100], page[3].title[:100]]:
            problems.append(f"the remove menu did not offer exactly the songs Rasmai added: {labels}")
        else:
            chosen.clear()
            view.pick._values = ["1"]
            asyncio.run(view.pick.callback(Press()))
            if chosen != [((), [page[3].song])]:
                problems.append(f"picking one song Rasmai added in the menu did not untick that song alone: {chosen}")
    except Exception as error:
        problems.append(f"{type(error).__name__}: {error}")
    finally:
        (favorites.change, favorites.favorites_added, favorites.get_connected_account, favorites.try_render, charts.shared_index,
         favorites.favorites_agreed) = kept
    return problems


@check("the dashboard's favorites route refuses someone who has not agreed, a bad action, missing, too many or over-long titles and a song it "
       "can't place, each without touching DX NET; a Japan account's own chart database places a song the shared one leaves out; toggle adds a song, takes back only one Rasmai added and leaves the player's own; add is "
       "all or none past 30; remove_added keeps every other tick; read sends no save; no answer carries a checkbox value; a second save in "
       "flight, a changed page, a lost sign-in and an unread save each get their own code, and no log line names a song")
def _favorites_route():
    import json, logging, pathlib, re, tempfile, threading, types
    from rasmai.bot.builders import favorites
    from rasmai.bot.builders.charts.details import FAVORITE_GENRES
    from rasmai.scraping.scraper import SessionRejected
    from rasmai.scraping.scraper.favorites import FavoritePages
    from rasmai.storage.db import connection as store
    from rasmai.web.dashboard import favorites as board, routes
    site = _favorites_site({"v1"})
    user = {"id": "123456789012345678", "name": "t"}
    signed_in, refuse = [], []

    class Pages(FavoritePages):
        def fetch_official_player_profile(self, token, region="intl"):
            if refuse:
                raise SessionRejected("refused")
            signed_in.append(token)
            self._official_session = site

    class Fake:
        def __init__(self):
            self.sent = []

        def _send_json(self, status, body):
            self.sent.append((status, body))

    class Logged(logging.Handler):
        records = []

        def emit(self, record):
            self.records.append(record.getMessage())
    genres = {number: name for name, number in FAVORITE_GENRES.items()}
    index = {n: types.SimpleNamespace(title=title, chart_type="std", difficulty="master", genre=genre) for n, (title, genre) in enumerate(
        [("Rock & Roll <Live>", genres[1]), ("Link", genres[2]), ("Oshama Scramble!", genres[5]), ("Party", "宴会場")]
        + [(f"Filler {n}", genres[6]) for n in range(39)])}
    # what a Japan account's analysis holds: every song above, and one the shared database leaves out
    own_index = {**index, "jp": types.SimpleNamespace(title="Filler 39", chart_type="dx", difficulty="master", genre=genres[6])}
    account, analysis = {"token": "cookie://x", "region": "intl", "latestSnapshot": None}, []
    logged = Logged()
    root, level = logging.getLogger("rasmai"), logging.getLogger("rasmai").level
    root.addHandler(logged)
    root.setLevel(logging.INFO)
    root.propagate = False      # read here, and kept out of the sweep's own output
    kept = favorites.FavoritePages, favorites.get_connected_account, board.shared_index, board.analysis_for_user
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    problems, answers = [], []

    def post(body):
        handler = Fake()
        routes.handle_post(handler, "/internal/me/favorites/change", user, body)
        answers.extend(handler.sent)
        return handler.sent[0] if handler.sent else (0, {})

    def sent():
        return [value for name, value in site.posts[-1][1] if name == "music[]"] if site.posts else []
    try:
        from rasmai.storage.db import favorites_added, favorites_agree, get_connected_account, upsert_connected_account
        favorites.FavoritePages, board.shared_index = Pages, lambda: index
        favorites.get_connected_account = lambda user_id, with_snapshot=True: account
        board.analysis_for_user = lambda user_id: analysis[0] if analysis else None
        if "/internal/me/favorites/change" not in routes.WRITES:
            problems.append("the route is not among the writes the dashboard answers")
        upsert_connected_account(user["id"], "intl", "cookie://x")
        status, answer = post({"action": "toggle", "titles": ["Link"]})
        if (status, answer.get("error")) != (409, "not_agreed"):
            problems.append(f"someone who has not agreed was answered {status} {answer}")
        favorites_agree(user["id"])
        for body in (None, [], {}, {"action": "wipe"}, {"action": ["read"]}, {"action": "toggle"}, {"action": "add", "titles": []},
                     {"action": "add", "titles": "Link"}, {"action": "add", "titles": [5]}, {"action": "add", "titles": [""]},
                     {"action": "toggle", "titles": ["Link", "Oshama Scramble!"]}, {"action": "add", "titles": [f"Filler {n}" for n in range(26)]},
                     {"action": "add", "titles": ["x" * 201]}, {"action": "add", "titles": ["Link", "Not In The Database"]},
                     {"action": "toggle", "titles": ["Party"]}, {"action": "toggle", "titles": ["Filler 39"]}):
            status, answer = post(body)
            if (status, answer.get("error")) != (400, "bad_request"):
                problems.append(f"{str(body)[:60]} was answered {status} {answer.get('error')}")
        if signed_in or site.gets or site.posts:
            problems.append(f"a refused request reached DX NET: {len(signed_in)} sign-ins, {site.gets} reads, {len(site.posts)} saves")
        status, answer = post({"action": "read"})
        if status != 200 or site.posts or answer.get("page") != [{"title": "Rock & Roll <Live>", "rasmai": False}] or (answer.get("count"), answer.get("limit")) != (1, 30):
            problems.append(f"a read sent a save, or answered {status} {answer}")
        analysis.append(types.SimpleNamespace(analyzer=types.SimpleNamespace(chart_index=own_index)))
        account["region"] = "jp"
        status, answer = post({"action": "toggle", "titles": ["Filler 39"]})
        if answer.get("added") != ["Filler 39"] or site.ticked != {"v1", "v43"} or not site.posts or not site.posts[-1][0].startswith("https://maimaidx.jp/"):
            problems.append(f"a song only a Japan account's own chart database knows was not placed and saved on the Japan site: {status} {answer}")
        status, answer = post({"action": "toggle", "titles": ["Filler 39"]})
        if answer.get("removed") != ["Filler 39"] or site.ticked != {"v1"}:
            problems.append(f"the Japan-only song was not taken back: {status} {answer}")
        analysis.clear()
        account["region"] = "intl"
        status, answer = post({"action": "toggle", "titles": ["Link"]})
        if answer.get("added") != ["Link"] or site.ticked != {"v1", "v2"} or favorites_added(user["id"]) != [("Link", 2)] or {"title": "Link", "rasmai": True} not in answer.get("page", []):
            problems.append(f"toggle did not add the song and mark it Rasmai's: {answer} {sorted(site.ticked)}")
        saves = len(site.posts)
        status, answer = post({"action": "toggle", "titles": ["Rock & Roll <Live>"]})
        if answer.get("own") != "Rock & Roll <Live>" or len(site.posts) != saves or site.ticked != {"v1", "v2"} or "ticked yourself" not in answer.get("message", ""):
            problems.append(f"toggle on a song the player ticked did not leave it alone and say so: {answer} {sorted(site.ticked)}")
        status, answer = post({"action": "toggle", "titles": ["Link"]})
        if answer.get("removed") != ["Link"] or site.ticked != {"v1"} or favorites_added(user["id"]) or "own" in answer:
            problems.append(f"toggle did not take back the song Rasmai added, alone: {answer} {sorted(site.ticked)}")
        status, answer = post({"action": "add", "titles": [f"Filler {n}" for n in range(25)]})
        if len(answer.get("added") or []) != 25 or answer.get("count") != 26:
            problems.append(f"adding 25 songs to one favorite answered {status} {answer.get('added')} {answer.get('count')}")
        saves = len(site.posts)
        status, answer = post({"action": "add", "titles": [f"Filler {n}" for n in range(25, 30)]})
        if status != 200 or answer.get("free") != 4 or answer.get("added") or len(site.posts) != saves or len(site.ticked) != 26:
            problems.append(f"adding five songs with four slots free was not refused whole: {status} {answer.get('free')} {answer.get('added')} {len(site.ticked)}")
        site.ticked.add("v3")       # the player ticks one more on DX NET
        status, answer = post({"action": "remove_added"})
        if sorted(sent()) != ["v1", "v3"] or len(answer.get("removed") or []) != 25 or favorites_added(user["id"]) or any(song["rasmai"] for song in answer.get("page", [])):
            problems.append(f"remove_added sent {sorted(sent())}, not every tick the player made, or answered {answer}")
        seen = json.dumps(answers, ensure_ascii=False)
        if re.search(r'"v\d+"', seen) or "form-token" in seen or "genre" in seen:
            problems.append("an answer carries a checkbox value, the form token or a genre")
        if any(set(song) != {"title", "rasmai"} for _status, body in answers for song in body.get("page", [])):
            problems.append("a song in an answer carries more than its title and whether Rasmai added it")
        reading, go = threading.Event(), threading.Event()

        def slow(page):
            reading.set()
            go.wait(10)
            return (), ()
        saving = threading.Thread(target=favorites.save, args=(user["id"], slow))
        saving.start()
        reading.wait(10)
        saves, reads = len(site.posts), site.gets
        status, answer = post({"action": "toggle", "titles": ["Link"]})
        go.set()
        saving.join(10)
        if (status, answer.get("error")) != (409, "try_again") or len(site.posts) != saves or site.gets != reads:
            problems.append(f"a second save while one was in flight was answered {status} {answer}, or reached DX NET")
        site.page = "<html>maintenance</html>"
        status, answer = post({"action": "toggle", "titles": ["Link"]})
        if (status, answer.get("error")) != (409, "page_changed") or len(site.posts) != saves:
            problems.append(f"a page that could not be read was answered {status} {answer}, or sent a save")
        site.page = None
        sent_once, read = site.post, site.get

        def signed_out(url, data=None, **kwargs):
            site.get = lambda *args, **kwargs: (_ for _ in ()).throw(ConnectionError("signed out"))
            return sent_once(url, data, **kwargs)
        site.post = signed_out
        status, answer = post({"action": "toggle", "titles": ["Link"]})
        site.post, site.get = sent_once, read
        if (status, answer.get("error")) != (409, "unconfirmed") or answer.get("before") != ["Rock & Roll <Live>", "Oshama Scramble!"]:
            problems.append(f"a save that could not be read back was answered {status} {answer}")
        refuse.append(True)
        status, answer = post({"action": "read"})
        if (status, answer.get("error")) != (409, "relink") or not (get_connected_account(user["id"], False) or {}).get("sessionExpired"):
            problems.append(f"a refused sign-in was answered {status} {answer}, or the account was not marked for relinking")
        refuse.clear()
        other = {"id": "323456789012345678", "name": "k"}
        upsert_connected_account(other["id"], "intl", "")
        favorites_agree(other["id"])
        reads, handler = site.gets, Fake()
        routes.handle_post(handler, "/internal/me/favorites/change", other, {"action": "read"})
        status, answer = handler.sent[0] if handler.sent else (0, {})
        if (status, answer.get("error")) != (409, "relink") or "`" in answer.get("message", "") or site.gets != reads:
            problems.append(f"an account with no maimai sign-in was answered {status} {answer}, or DX NET was read")
        named = [line for line in logged.records if any(word in line for word in ("Link", "Rock", "Oshama", "Filler"))]
        if named or not any("favorites failed" in line for line in logged.records) or not any("favorites for" in line for line in logged.records):
            problems.append(f"the log named a song, or said nothing of the saves and failures: {named}")
    except Exception as error:
        problems.append(f"{type(error).__name__}: {error}")
    finally:
        favorites.FavoritePages, favorites.get_connected_account, board.shared_index, board.analysis_for_user = kept
        root.removeHandler(logged)
        root.setLevel(level)
        root.propagate = True
        store.DATABASE_PATH = was
        store._database_ready = False
    return problems


class _Pressed:
    """A button press or command as the views and checks under test see it: who pressed, and what they were told."""

    def __init__(self, user_id=1):
        import types
        self.user, self.said, self.kept = types.SimpleNamespace(id=user_id, name="u"), [], []
        self.response = self.followup = self

    def is_done(self):
        return False

    async def defer(self, **options):
        pass

    async def send_message(self, text=None, **options):
        self.said.append(text)

    async def send(self, text=None, **options):
        self.said.append(text)


def _friends_site(friends=12, scores=()):
    """A stand-in for DX NET's friend pages: the list ten to a page, and a VS page holding `scores` as (title, difficulty, level, kind, mine, theirs, icons)."""
    import html, types
    from urllib.parse import parse_qs, urlparse

    class Site:
        def __init__(self):
            self.asked, self.cookies, self.page = [], {}, None

        def get(self, url, **kwargs):
            self.asked.append(url)
            query = parse_qs(urlparse(url).query)
            if "battleStart" in url:
                rows = "".join(
                    f'<div class="music_{tier}_score_back w_450 m_15 p_3 f_0"><img src="x/img/diff_{tier}.png" class="h_20 f_l">'
                    f'<img src="x/img/music_{kind}.png" class="music_kind_icon f_r"/><div class="music_lv_block f_r t_c f_14">{level}</div>'
                    f'<div class="music_name_block t_l f_13 break">{html.escape(title)}</div><table class="f_14 t_c"><tr>'
                    f'<td class="p_r {tier}_score_label w_120 f_b">\n{mine}\n</td><td rowspan="2" class="see_through_block f_0 f_b"><div class="f_14">+9.9999%</div></td>'
                    f'<td class="p_r {tier}_score_label w_120 f_b">\n{theirs}\n</td></tr><tr><td class="t_l f_0"><img src="x/img/music_icon_app.png?ver=1.55" class="h_30 f_l"/></td>'
                    '<td class="t_r f_0">' + "".join(f'<img src="x/img/music_icon_{icon}.png?ver=1.55" class="h_30 f_r"/>' for icon in icons) + "</td></tr></table></div>"
                    for title, tier, level, kind, mine, theirs, icons in scores
                    if ("level" not in query or level == "13+") and ("diff" not in query or query["diff"] == ["3"] and tier == "master"))
                text = f'<div class="friend_vs_block"></div>{rows}'
            else:
                start = 10 * int(query.get("idx", ["0"])[0])
                text = "".join(
                    '<div class="see_through_block p_r m_15 m_t_5 p_10 t_l f_0"><div class="basic_block p_10 f_0">'
                    + ('<img src="x/img/friend_favorite.png" class="friend_favorite_icon"/>' if n == 11 else "")
                    + f'<div class="name_block f_l f_16">ＦＲＩＥＮＤ{n}</div><div class="rating_block">{15000 + n}</div></div>'
                    f'<form action="x/friend/friendDetail/"><input type="hidden" name="idx" value="{900 + n}" /></form></div>'
                    for n in range(start, min(friends, start + 10)))
                text += f'<form action="x/maimai-mobile/friend/pages/" method="get"><input name="idx" value="1"><div class="d_ib m_5 p_t_10 v_t">/{-(-friends // 10)}</div></form>'
            return types.SimpleNamespace(status_code=200, headers={}, text=self.page if self.page is not None else text)
    return Site()


@check("a friend's scores are read off the last column of DX NET's friend pages, one page to a search, with the constant, rank and rating of each; a "
       "level that isn't one, an address that isn't a friend's or a page that changed is refused, and the reads are limited, private and not kept")
def _friends():
    import asyncio, pathlib, re, tempfile, types
    from rasmai.bot.builders import favorites, friends
    from rasmai.engine.analysis import calculate_rating
    from rasmai.scraping.scraper import SessionRejected
    from rasmai.scraping.scraper.friends import LEVELS, FriendPages, FriendsPageChanged
    from rasmai.bot.builders.charts import LEVEL_PATTERN
    from rasmai.storage.db import connection as store
    from rasmai.web.dashboard import friends as board, routes
    from rasmai.bot.ui.components import walk
    refs = {n: types.SimpleNamespace(title=title, constant=constant, cover="c.png") for n, (title, constant) in enumerate(
        [("Rock & Roll <Live>", 13.8), ("Link", 13.6), ("Oshama Scramble!", 13.7)])}
    by_title = {"Rock&Roll<Live>": refs[0], "Link": refs[1], "OshamaScramble!": refs[2]}
    index = types.SimpleNamespace(get=lambda key, level=None: by_title.get(key[0]))
    site = _friends_site(scores=[
        ("Rock & Roll <Live>", "master", "13+", "dx", "99.0000%", "100.5000%", ("sync", "app", "sssp")), ("Link", "master", "13+", "standard", "100.2000%", "100.1000%", ("fdxp", "back", "sss")),
        ("Oshama Scramble!", "expert", "13+", "standard", "― %", "97.0000%", ("back", "fc", "s")), ("Not Theirs", "master", "13+", "dx", "100.0000%", "― %", ("back", "back", "back")),
        ("Lower", "master", "12", "dx", "― %", "80.0000%", ("back", "back", "a"))])
    user, refuse, problems = {"id": "123456789012345678", "name": "t"}, [], []

    class Pages(FriendPages):
        def fetch_official_player_profile(self, token, region="intl"):
            if refuse:
                raise SessionRejected("refused")
            self._official_session = site

    def post(body):
        sent = []
        routes.handle_post(types.SimpleNamespace(_send_json=lambda status, answer: sent.append((status, answer))), "/internal/me/friends", user, body)
        return sent[0]
    if LEVELS != tuple(LEVEL_PATTERN):
        problems.append("the levels DX NET numbers are not the ones the commands offer")
    kept = friends.FriendPages, friends.shared_index, friends.search_titles, favorites.get_connected_account, favorites.mark_session_expired, board.get_connected_account, friends.try_render
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    expired = []
    try:
        from rasmai.storage.db import upsert_connected_account
        upsert_connected_account(user["id"], "intl", "cookie://x")
        friends.FriendPages, friends.shared_index, friends.search_titles = Pages, lambda: index, lambda query, limit: []
        favorites.get_connected_account = board.get_connected_account = lambda user_id, with_snapshot=True: {"token": "cookie://x", "region": "intl"}
        favorites.mark_session_expired = lambda user_id, token="": expired.append(user_id)
        found = post({})[1].get("friends") or []
        if len(found) != 12 or found[0] != {"idx": "911", "name": "ＦＲＩＥＮＤ11", "rating": 15011, "favorite": True} or len(site.asked) != 2:
            problems.append(f"twelve friends on two pages were read as {len(found)} in {len(site.asked)} reads, the first {found[:1]}")
        site.asked.clear()
        rows = post({"friend": "903", "level": "13+", "difficulty": ""})[1].get("scores") or []
        if sorted(row["title"] for row in rows) != ["Link", "Oshama Scramble!", "Rock & Roll <Live>"]:
            problems.append(f"level 13+ gave {[row['title'] for row in rows]}")
        first = next((row for row in rows if row["title"].startswith("Rock")), {})
        if (first.get("theirs"), first.get("mine"), first.get("fc"), first.get("fs"), first.get("chart_type"), first.get("rank"), first.get("rating")) != (
                100.5, 99.0, "AP+", "SYNC", "dx", "SSS+", calculate_rating(13.8, 100.5, True)):
            problems.append(f"the friend's score was read as {first}")
        if len(site.asked) != 1 or not site.asked[0].endswith("/friend/friendLevelVs/battleStart/?scoreType=2&level=20&idx=903"):
            problems.append(f"level 13+ asked DX NET for {site.asked}")
        for level, difficulty, titles in (("13.8", "", ["Rock & Roll <Live>"]), ("13+", "expert", ["Oshama Scramble!"]), ("", "", ["Rock & Roll <Live>", "Link", "Lower"])):
            got = [row["title"] for row in post({"friend": "903", "level": level, "difficulty": difficulty})[1].get("scores") or []]
            if got != titles:
                problems.append(f"level {level!r} and difficulty {difficulty!r} gave {got}")
        if not site.asked[-1].endswith("friendGenreVs/battleStart/?scoreType=2&genre=99&diff=3&idx=903"):
            problems.append(f"a search for nothing asked for {site.asked[-1]}, not Master")
        orders = {sort: [row["title"][:4] for row in friends.sort_rows(rows, sort)] for sort in friends.FRIEND_SORTS}
        if orders["behind"] != ["Rock", "Link", "Osha"] or orders["ahead"] != ["Link", "Rock", "Osha"] or orders["score"] != ["Rock", "Link", "Osha"]:
            problems.append(f"the orders came out as {orders}")
        reads = len(site.asked)
        friends.reads.clear()
        for body in ({"friend": "903&genre=1"}, {"friend": "../home"}, {"friend": 903}, {"friend": None}, {"friend": "9" * 31}, {"friend": "９０３"}, {"friend": "903", "level": "16"},
                     {"friend": "903", "level": ["13"]}, {"friend": "903", "level": "13", "difficulty": "utage"}, {"friend": "903", "difficulty": ["master"]}):
            status, answer = post(body)
            if (status, answer.get("error")) != (400, "bad_request"):
                problems.append(f"{body} was answered {status} {answer}")
        if len(site.asked) != reads:
            problems.append("a refused request reached DX NET")
        for page in ("<html></html>", '<div class="friend_vs_block"></div><div class="music_master_score_back"><div class="music_name_block">A</div></div>'):
            site.page = page
            try:
                friends.read_scores(user["id"], "903")
                problems.append("a page that changed was read as a friend with no scores")
            except FriendsPageChanged:
                pass
        site.page = None
        refuse.append(True)
        if post({})[1].get("error") != "relink" or expired != [user["id"]]:
            problems.append("a dead sign-in did not ask for a new link, or was not marked expired")
        refuse.clear()
        friends.reads.clear()
        answers = [post({})[0] for _ in range(friends.reads.limit + 1)]
        if answers != [200] * friends.reads.limit + [429]:
            problems.append(f"reads past the limit were answered {answers}")
        many = [{**first, "title": "<@1> " + "長い曲名" * 12, "theirs": 100.4999, "mine": 98.7654} for _ in range(25)]

        drawn, shot = [], []

        async def draw(page):
            drawn.append(page)
            return shot[0] if shot else None
        friends.try_render = draw
        friend = friends.Friend("903", "**<b>name</b>**", 15000, False)

        async def cards():
            shown = [(await friends.build_scores(1, friend, many, "Master 13+", page=page))[2] for page in (0, 2)]
            everyone = [friends.Friend(str(n), "Ｎ" * 8, 15000, False) for n in range(100)]
            return shown + [(await friends.build_scores(1, friend, [], "Master"))[2], friends.FriendsView(1, everyone, "", "", "")]
        for view in asyncio.run(cards()):
            size, text = sum(1 for _ in walk(view)), view.content_length()
            if size > 40 or text > 4000:
                problems.append(f"a friends card has {size} parts and {text} characters")
        first_page = "\n".join(str(getattr(item, "content", "")) for item in walk(asyncio.run(cards())[0]))
        if "\n12 · " not in first_page or "\n13 · " in first_page or "Charts 1-12 of 25" not in first_page or r"\*\*" not in first_page:
            problems.append("with no image, the first page of 25 scores is not twelve in words")
        shot.append(b"png")
        _, files, view = asyncio.run(friends.build_scores(1, friend, many, "Master 13+", page=2))
        words = "\n".join(str(getattr(item, "content", "")) for item in walk(view))
        if [file.filename for file in files] != ["rasmai-friend.png"] or "長い曲名" in words or "attachment://rasmai-friend.png" not in str(view.to_components()):
            problems.append("a drawn page of scores still lists them in words, or does not show its image")
        if drawn[0].count('fr-tile"') != 12 or drawn[-1].count('fr-tile"') != 1 or "25–25 of 25" not in drawn[-1]:
            problems.append("the image of a page does not hold that page's scores")
        if "<@1>" in drawn[-1] or "<b>name" in drawn[-1] or "you 98.7654 · they lead by 1.7345" not in drawn[-1]:
            problems.append("the image shows a name or title unescaped, or not who leads")
        connection = store.get_database_connection()
        try:
            dump = "\n".join(connection.iterdump())
        finally:
            connection.close()
        # the times it holds go down to the microsecond, so now and then one has these digits by chance
        if "ＦＲＩＥＮＤ" in dump or "903" in re.sub(r"\d{4}-\d\d-\d\d[T ][\d:.]+", "", dump):
            problems.append("a friend was written to the database")
        command = (ROOT / "rasmai" / "bot" / "commands" / "social.py").read_text(encoding="utf-8").split('name="friends"')[1].split("@bot.tree.command")[0]
        if "defer(ephemeral=True)" not in command:
            problems.append("a friend's scores are posted where the channel can read them")
    finally:
        friends.FriendPages, friends.shared_index, friends.search_titles, favorites.get_connected_account, favorites.mark_session_expired, board.get_connected_account, friends.try_render = kept
        store.DATABASE_PATH, store._database_ready = was, False
        friends.reads.clear()
    return problems


@check("a read that lands after its account was deleted leaves nothing stored or in memory, a kept account loses nothing, the daily read "
       "does not sign in to an account deleted after it was listed, and a light check of an account deleted under it stores nothing and says so")
def _read_after_delete():
    import asyncio, tempfile, pathlib, types
    from rasmai.engine.analysis import ChartIndex
    from rasmai.bot.state.cache import CachedAnalysis, cache_get, cache_put, forget_analysis
    from rasmai.bot.state.forget import swept_if_deleted
    from rasmai.bot.builders.results import stored
    from rasmai.bot.tasks import history_watch as watch
    from rasmai.storage.db import (connection as store, delete_connected_account, get_database_connection, quiet_read_done, quiet_read_status,
                                   upsert_connected_account)
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    kept = watch.quiet_reads_due, watch.maintenance_at, watch.HistoryWatch._read_one, watch.PAUSE_BETWEEN
    kept_check = stored.MaimaiRatingAnalyzer, stored.collect_judgements
    problems = []

    class Probe:
        """A light check during which the person presses Disconnect."""
        events_read_at, songs, chart_index = None, [], ChartIndex()

        def _normalize_official_song_name(self, name):
            return name

        def fetch_official_check(self, token, region, with_areas=True):
            delete_connected_account("checked")
            return types.SimpleNamespace(total_play_count=600, rating=13597), [
                {"songName": "Song", "musicType": "dx", "difficulty": "master", "achievement": 1005000, "playedAt": "2026-10-02T13:05:00+09:00", "idx": "1"}]

    async def light_check():
        try:
            await stored._light_check("checked", {"officialProfile": {"totalPlayCount": 600, "rating": 13597}}, "token", "intl")
        except stored.Deleted:
            return True
        except stored.Changed:
            return False
        return False
    try:
        for user_id in ("gone", "stays"):
            upsert_connected_account(user_id, "intl", f"cookie://{user_id}")
        delete_connected_account("gone")
        for user_id in ("gone", "stays"):       # what a read still running writes when it lands
            quiet_read_done(user_id, 1)
            cache_put(CachedAnalysis(user_id=user_id, region="intl", analyzer=None, recommendations=[], value_charts={}))   # type: ignore[arg-type]
        if not swept_if_deleted("gone") or quiet_read_status("gone") or cache_get("gone"):
            problems.append("what a read stored for a deleted account was kept")
        if swept_if_deleted("stays") or not quiet_read_status("stays") or not cache_get("stays"):
            problems.append("an account that still exists lost what its read stored")
        signed_in = []
        watch.quiet_reads_due = lambda every: [{"userId": "gone", "region": "intl", "token": "cookie://gone"}]
        watch.maintenance_at = lambda region="intl": types.SimpleNamespace(active=False)
        watch.HistoryWatch._read_one = lambda self, account: signed_in.append(account["userId"]) or {"added": 0, "bests": [], "rating": 0}
        watch.PAUSE_BETWEEN = 0
        asyncio.run(watch.HistoryWatch(types.SimpleNamespace(), types.SimpleNamespace(reachable=True)).run_due())
        if signed_in or quiet_read_status("gone"):
            problems.append(f"the daily read signed in to an account deleted after it was listed: {signed_in}")
        upsert_connected_account("checked", "intl", "cookie://checked")
        stored.MaimaiRatingAnalyzer, stored.collect_judgements = Probe, lambda *a, **k: 0
        told = asyncio.run(light_check())
        connection = get_database_connection()
        try:
            left = connection.execute("SELECT COUNT(*) FROM chart_scores WHERE user_id = 'checked'").fetchone()[0]
        finally:
            connection.close()
        if not told or left:
            problems.append(f"a light check of an account deleted under it kept {left} score(s), or did not say the account is gone")
    except Exception as error:
        problems.append(f"{type(error).__name__}: {error}")
    finally:
        watch.quiet_reads_due, watch.maintenance_at, watch.HistoryWatch._read_one, watch.PAUSE_BETWEEN = kept
        stored.MaimaiRatingAnalyzer, stored.collect_judgements = kept_check
        forget_analysis("stays")
        store.DATABASE_PATH = was
        store._database_ready = False
    return problems


@check("/refresh and the Refresh button share one 45 second wait a person, which an analysis held in memory does not lift")
def _refresh_waits():
    import asyncio
    import discord
    import rasmai.bot.commands  # noqa: F401
    from rasmai.bot import core
    from rasmai.bot.builders.results import view
    from rasmai.bot.state.cache import CachedAnalysis, cache_put, forget_analysis
    problems = []
    kept = view.load_analysis
    core.refreshes.clear()
    cache_put(CachedAnalysis(user_id="1", region="intl", analyzer=None, recommendations=[], value_charts={}))   # type: ignore[arg-type]
    try:
        checks = core.bot.tree.get_command("refresh").checks
        passed = 0
        for _ in range(3):
            try:
                passed += all(test(_Pressed(1)) for test in checks)
            except discord.app_commands.CommandOnCooldown:
                pass
        if passed != 1:
            problems.append(f"/refresh ran {passed} times in a row with an analysis in memory")
        reads = []

        async def load(interaction, force=False):
            reads.append(force)

        async def press():
            pressed = _Pressed(1)
            await view.ResultsView(1, "profile")._refresh(pressed)
            return pressed.said
        view.load_analysis = load
        said = asyncio.run(press())
        if reads or not said or "try again in" not in said[0]:
            problems.append(f"the Refresh button read again right after /refresh: {said}")
        if core.refresh_wait(2):
            problems.append("one person's refresh made another wait")
    except Exception as error:
        problems.append(f"{type(error).__name__}: {error}")
    finally:
        view.load_analysis = kept
        core.refreshes.clear()
        forget_analysis("1")
    return problems


@check("one person has two button presses running at most, the third is told to wait and nobody else is held up; a press after those ended "
       "goes through")
def _presses_at_once():
    import asyncio
    from rasmai.bot.ui import views
    from rasmai.storage.db import sources
    problems = []
    kept = sources._flags
    sources._flags = {"maintenance": False, "disabled": [], "deletions": True}      # no switch of the developer's is what is tested here

    async def presses():
        view = views.OwnerOnlyLayout(1, timeout=60)
        other = views.OwnerOnlyLayout(2, timeout=60)
        held = asyncio.Event()

        async def press(of, user_id):
            pressed = _Pressed(user_id)
            passed = await of.interaction_check(pressed)
            if passed:
                await held.wait()
            return passed, pressed.said
        running = [asyncio.ensure_future(press(view, 1)) for _ in range(views.PRESSES_AT_ONCE)]
        await asyncio.sleep(0)
        third = await asyncio.ensure_future(press(view, 1))
        if third[0] or not third[1]:
            problems.append(f"a press past the limit was let through, or refused without a word: {third}")
        someone = asyncio.ensure_future(press(other, 2))
        await asyncio.sleep(0)
        held.set()
        if not all(passed for passed, _said in await asyncio.gather(*running, someone)):
            problems.append("a press within the limit, or somebody else's, was refused")
        await asyncio.sleep(0)
        if views._pressing or not (await asyncio.ensure_future(press(view, 1)))[0]:
            problems.append(f"presses that ended still count: {views._pressing}")
    try:
        asyncio.run(presses())
    except Exception as error:
        problems.append(f"{type(error).__name__}: {error}")
    finally:
        sources._flags = kept
        views._pressing.clear()
    return problems


@check("the login card a command sends as a followup is the message the watcher and the timeout edit, not the reply deleted before it")
def _login_card_followup():
    import asyncio, types
    import discord
    from rasmai.bot.ui import login
    problems = []
    kept = login.build_login_session_payload, login.build_login_walkthrough_pages, login.watch_login
    watched = []

    class Card:
        async def edit(self, **options):
            pass

    class Deferred(_Pressed):
        def __init__(self):
            super().__init__()
            self.response = types.SimpleNamespace(is_done=lambda: True, type=discord.InteractionResponseType.deferred_channel_message)
            self.followup = self

        async def delete_original_response(self):
            pass

        async def send(self, **options):
            self.kept.append(options)
            return Card() if options.get("wait") else None

        async def original_response(self):
            raise AssertionError("the deleted reply was asked for")

        async def edit_original_response(self, **options):
            raise AssertionError("the deleted reply was edited")

    async def watch(user_id, view, edit, every=5.0):
        watched.append(edit)

    async def card():
        pressed = Deferred()
        view = await login.send_login_card(pressed, "intl", intro="not linked")
        await asyncio.sleep(0)
        view.stop()
        return pressed, view
    login.build_login_session_payload = lambda *a, **k: {"connectUrl": "https://rasmai.example/connect?x=1"}
    login.build_login_walkthrough_pages = lambda *a, **k: [["## card", "last"]]
    login.watch_login = watch
    try:
        pressed, view = asyncio.run(card())
        if not isinstance(view.message, Card) or not pressed.kept or not pressed.kept[0].get("ephemeral"):
            problems.append(f"the followup card was not kept as the view's message: {view.message!r}")
        if not watched or getattr(watched[0], "__self__", None) is not view.message:
            problems.append("the watcher edits something other than the followup card")
    except Exception as error:
        problems.append(f"{type(error).__name__}: {error}")
    finally:
        login.build_login_session_payload, login.build_login_walkthrough_pages, login.watch_login = kept
    return problems


@check("the routes and picks kept beside an analysis are capped like its images, whatever targets and ranges are typed")
def _plans_capped():
    from rasmai.bot.state.cache import IMAGES_PER_USER, CachedAnalysis
    cached = CachedAnalysis(user_id="1", region="intl", analyzer=None, recommendations=[], value_charts={})   # type: ignore[arg-type]
    for target in range(IMAGES_PER_USER * 3):
        cached.plans[(target, False, "balanced", "", "")] = target
        cached.analyses[("balanced", f"{target}")] = ([], {})
    problems = []
    if len(cached.plans) != IMAGES_PER_USER or len(cached.analyses) != IMAGES_PER_USER:
        problems.append(f"{len(cached.plans)} routes and {len(cached.analyses)} sets of picks were kept")
    if (IMAGES_PER_USER * 3 - 1, False, "balanced", "", "") not in cached.plans or (0, False, "balanced", "", "") in cached.plans:
        problems.append("the newest route was dropped, or the oldest kept")
    return problems


@check("a play-count refresh on the event loop and a route built in a worker thread can share one analysis without either raising")
def _forget_beside_plan_for():
    import sys, threading, types
    from rasmai.bot.state.cache import CachedAnalysis
    cached = CachedAnalysis(user_id="1", region="intl", analyzer=types.SimpleNamespace(challenge="balanced", plan="route", analysis_summary={}),   # type: ignore[arg-type]
                            recommendations=[], value_charts={})
    problems = []
    started, done = threading.Event(), threading.Event()

    def build():
        try:
            while not done.is_set():
                started.set()
                if cached.plan_for(None, False) != "route" or cached.analysis_for("balanced")[1] != {}:
                    problems.append("a route or picks came back as something else")
                    return
                for n in range(40):       # other keys, so the dicts keep changing size under forget
                    cached.plans[(n, False, "hard", "", "")] = n
                    cached.analyses[("hard", str(n))] = ([], {})
        except Exception as error:
            problems.append(f"plan_for: {type(error).__name__}: {error}")
    worker = threading.Thread(target=build)
    kept = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)       # threads swap every few instructions, so a walk over a live dict is caught in milliseconds
    worker.start()
    started.wait(5)
    try:
        for _ in range(200000):
            cached.forget("balanced")
            cached.forget("hard")
    except Exception as error:
        problems.append(f"forget: {type(error).__name__}: {error}")
    finally:
        done.set()
        worker.join()
        sys.setswitchinterval(kept)
    return problems


@check("/leaderboard prints names as text when there is no image, and asks Discord for a server's members once for a few minutes "
       "unless who is opted in changed")
def _leaderboard_names():
    import asyncio, types
    from rasmai.bot.builders import social
    problems = []
    kept = social.accounts_with_setting, social.try_render
    opted = [{"userId": str(100000000000000000 + n), "region": "intl", "officialProfile": {"rating": 15000 - n, "name": "**maimai**"}} for n in range(3)]
    asked = []

    class Guild:
        id, name = 987654321, "check"

        async def query_members(self, user_ids=None, limit=100):
            asked.append(list(user_ids))
            return [types.SimpleNamespace(id=user_ids[0], display_name="[Free Nitro](https://evil.example)")]

    async def no_image(html):
        return None
    social.accounts_with_setting, social.try_render = (lambda flag: list(opted)), no_image
    social._board_members.pop(Guild.id, None)
    try:
        _embed, _files, view = asyncio.run(social.build_leaderboard(Guild(), 1))
        board = card_text(view)
        if "\\[Free Nitro]" not in board or "\\*\\*maimai\\*\\*" not in board:
            problems.append(f"a name's markdown was printed live: {board}")
        asyncio.run(social.build_leaderboard(Guild(), 1))
        if len(asked) != 1:
            problems.append(f"a second board within minutes asked Discord again: {len(asked)} requests")
        opted.pop()
        asyncio.run(social.build_leaderboard(Guild(), 1))
        if len(asked) != 2:
            problems.append("someone opting out did not ask for the members again")
    except Exception as error:
        problems.append(f"{type(error).__name__}: {error}")
    finally:
        social.accounts_with_setting, social.try_render = kept
        social._board_members.pop(Guild.id, None)
    return problems


@check("a button under a reply is refused once its command is switched off or maintenance starts, the developer's is not, "
       "and other commands' buttons carry on")
def _switched_off_buttons():
    import asyncio, tempfile, pathlib
    import discord
    from rasmai.bot.commands import dev
    from rasmai.bot.ui import views
    from rasmai.config import ADMIN_USER_ID
    from rasmai.storage.db import connection as store, dev_flags_set, sources
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    sources._flags = None
    problems = []

    async def command(name, user_id=1):
        """The gate, then a view made while the command answers, in one task as the command tree runs them."""
        ran = _Pressed(user_id)
        ran.type, ran.data = discord.InteractionType.application_command, {"name": name}
        return views.OwnerOnlyLayout(user_id, timeout=60) if await dev.gate(ran) else None

    async def press(view, user_id=1):
        pressed = _Pressed(user_id)
        return await view.interaction_check(pressed), pressed.said

    async def redrawn(view):
        """A view made by a press, as a page turn makes one: it belongs to the same command."""
        await view.interaction_check(_Pressed(1))
        return views.OwnerOnlyLayout(1, timeout=60).command
    try:
        random, chart = asyncio.run(command("random")), asyncio.run(command("chart"))
        if (random.command, chart.command, asyncio.run(redrawn(random))) != ("random", "chart", "random"):
            problems.append(f"views do not know their command: {random.command!r}, {chart.command!r}")
        dev_flags_set(disabled=["random"])
        passed, said = asyncio.run(press(random))
        if passed or not said or "/random" not in said[0]:
            problems.append(f"a button of a switched-off command still ran: {said}")
        if not asyncio.run(press(chart))[0]:
            problems.append("switching /random off stopped /chart's buttons")
        dev_flags_set(maintenance=True, disabled=[])
        passed, said = asyncio.run(press(chart))
        if passed or said != [dev.MAINTENANCE_SAID]:
            problems.append(f"a button ran under maintenance: {said}")
        if ADMIN_USER_ID.isdecimal():
            mine = asyncio.run(command("chart", int(ADMIN_USER_ID)))
            if mine is None or not asyncio.run(press(mine, int(ADMIN_USER_ID)))[0]:
                problems.append("maintenance stopped the developer's own buttons")
    except Exception as error:
        problems.append(f"{type(error).__name__}: {error}")
    finally:
        views._pressing.clear()
        store.DATABASE_PATH = was
        store._database_ready = False
        sources._flags = None
    return problems


@check("a chart's page shows friends' scores on that chart alone, best first with the player among them, ten friends to a press and the rest on the next; the image "
       "and the words both hold them, and the button answers in private")
def _chart_friends():
    import asyncio, pathlib, tempfile, types
    from rasmai.bot.builders import favorites, friends
    from rasmai.bot.state import reads
    from rasmai.bot.ui.components import walk
    from rasmai.engine.analysis import ChartIndex, ChartRef
    from rasmai.scraping.scraper.friends import FriendPages
    from rasmai.storage.db import connection as store, upsert_connected_account
    from rasmai.web.dashboard import friends as board, routes
    ref = ChartRef("Rock & Roll <Live>", "dx", "master", 13.8, "13+", 700, "g", "a", "c.png", 26)
    index = ChartIndex()
    for chart in (ref, ChartRef("Link", "dx", "master", 13.6, "13+", 700, "g", "b", "d.png", 26)):
        index.add(chart)
    site = _friends_site(scores=[("Link", "master", "13+", "dx", "100.9000%", "100.8000%", ("back", "back", "sss")),
                                 ("Rock & Roll <Live>", "master", "13+", "standard", "98.0000%", "98.0000%", ("back", "back", "s")),
                                 ("Rock & Roll <Live>", "master", "13+", "dx", "99.0000%", "100.5000%", ("sync", "app", "sssp"))])
    problems, sent, drawn = [], [], []

    class Pages(FriendPages):
        def fetch_official_player_profile(self, token, region="intl"):
            self._official_session = site

    def post(body):
        routes.handle_post(types.SimpleNamespace(_send_json=lambda status, answer: sent.append((status, answer))), "/internal/me/friends", {"id": "123456789012345678", "name": "t"}, body)
        return sent[-1]

    async def undrawn(page):
        drawn.append(page)
        return None

    def words(view):
        return "\n".join(str(getattr(item, "content", "")) for item in walk(view))
    named = {"title": ref.title, "type": "dx", "difficulty": "master"}
    kept = friends.FriendPages, friends.shared_index, favorites.get_connected_account, board.get_connected_account, board.chart_ref, friends.try_render
    linked = lambda user_id, with_snapshot=True: {"token": "cookie://x", "region": "intl"}
    friends.chart_reads.clear()
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    try:
        upsert_connected_account("123456789012345678", "intl", "cookie://x")
        friends.FriendPages, friends.shared_index, friends.try_render = Pages, lambda: index, undrawn
        favorites.get_connected_account = board.get_connected_account = linked
        board.chart_ref = lambda title, chart_type, difficulty, cached=None: index.get((title, chart_type, difficulty))
        status, first = post({"chart": named})
        rows = first.get("rows") or []
        if status != 200 or len(rows) != 11 or [(row["you"], row["score"]) for row in (rows[0], rows[-1])] != [(False, 100.5), (True, 99.0)]:
            problems.append(f"the first press was answered {status} with {[(row['name'], row['score']) for row in rows]}")
        if (first.get("read"), first.get("friends")) != (10, 12) or len([url for url in site.asked if "battleStart" in url]) != 10:
            problems.append(f"the first press covered {first.get('read')} of {first.get('friends')} friends in {len(site.asked)} reads")
        rest = post({"chart": named, "skip": 10})[1]
        both = friends.merged(first, rest)
        if len(both["rows"]) != 13 or sum(row["you"] for row in both["rows"]) != 1 or both["read"] != 12:
            problems.append(f"two presses together hold {len(both['rows'])} rows, the player {sum(row['you'] for row in both['rows'])} times")
        for body in ({"chart": named, "skip": -1}, {"chart": named, "skip": True}, {"chart": named, "skip": "1"}, {"chart": {**named, "title": 5}}, {"chart": None}, {"chart": {**named, "title": "Nowhere"}}):
            if post(body)[0] != 400:
                problems.append(f"{body} was answered {sent[-1]}")
        friends.chart_reads.clear()
        if [post({"chart": named})[0] for _ in range(friends.chart_reads.limit + 1)] != [200] * friends.chart_reads.limit + [429]:
            problems.append("a chart's friends can be read past the limit")
        reads.claim("123456789012345678", reads.WEBSITE)
        friends.chart_reads.clear()
        asked = len(site.asked)
        status, answer = post({"chart": named})
        reads.release("123456789012345678")
        if status != 409 or answer.get("error") != "try_again" or len(site.asked) != asked:
            problems.append(f"a press during a full read of the same account was answered {status} {answer} after {len(site.asked) - asked} pages")
        long = {**both, "rows": [{**row, "name": "**<@1>**" + "Ｎ" * 8} for row in both["rows"] * 8], "without": ["Ｎ" * 8] * 60, "read": 60, "friends": 100}
        first_card = asyncio.run(friends.build_chart_friends(1, ref.title, ref, first))[2]
        crowded = asyncio.run(friends.build_chart_friends(1, ref.title, ref, long))[2]
        for view in (first_card, crowded):
            if sum(1 for _ in walk(view)) > 40 or view.content_length() > 4000:
                problems.append(f"the card has {sum(1 for _ in walk(view))} parts and {view.content_length()} characters")
        if "**99.0000** SS" not in words(first_card) or "1.5000 above you" not in words(first_card) or "**<@1>" in words(crowded):
            problems.append("without an image the card does not say the scores and gaps in words, or shows a name unescaped")
        if first_card.more is None or "2 more" not in first_card.more.label or asyncio.run(friends.build_chart_friends(1, ref.title, ref, both))[2].more is not None:
            problems.append("the button for the next friends is missing, or stays once all are read")
        if "Rock &amp; Roll &lt;Live&gt;" not in drawn[0] or drawn[0].count('class="you"') != 1 or "<@1>" in drawn[1]:
            problems.append("the image lost the player's own row, or shows a title or name unescaped")
        looked, friends.cache_get = friends.cache_get, lambda _user: types.SimpleNamespace(analyzer=types.SimpleNamespace(player=types.SimpleNamespace(avatar_base64="QVZBVEFS")))
        try:
            asyncio.run(friends.build_chart_friends(1, ref.title, ref, both))
        finally:
            friends.cache_get = looked
        if "QVZBVEFS" not in drawn[-1]:
            problems.append("the image leaves the player's avatar out")
        button = (ROOT / "rasmai/bot/builders/charts/views.py").read_text(encoding="utf-8").split("def _friends")[1].split("def ")[1]
        if "ephemeral=True" not in button:
            problems.append("friends' scores on a chart are posted where the channel can read them")
    finally:
        friends.FriendPages, friends.shared_index, favorites.get_connected_account, board.get_connected_account, board.chart_ref, friends.try_render = kept
        store.DATABASE_PATH, store._database_ready = was, False
        friends.chart_reads.clear()
    return problems


@check("/scores finds the player's own scores by level, constant, difficulty, rank, lamp and song, in every order it offers, and its cards fit Discord")
def _score_search():
    import asyncio, types
    from rasmai.bot.builders import results
    from rasmai.bot.builders.charts import search
    from rasmai.bot.state.cache import CachedAnalysis
    from rasmai.bot.ui.components import walk
    from rasmai.engine.analysis import ChartIndex, ChartRef
    from rasmai.storage.models import PlayerInfo, SongInfo
    index, songs = ChartIndex(), []
    for title, difficulty, level, constant, accuracy, fc, fs in (
            ("Alpha", "master", "13+", 13.8, 100.5, "AP", "FDX+"), ("Beta", "master", "13+", 13.6, 99.2, "FC", "NONE"), ("Gamma <b>", "expert", "13", 13.2, 97.1, "NONE", ""),
            ("Delta", "master", "12", 12.0, 100.6, "", "SYNC")):
        index.add(ChartRef(title, "dx", difficulty, constant, level, 700, "g", "a", "c.png", 26))
        songs.append(SongInfo(name=title, chart_type="dx", difficulty_type=difficulty, level=level, difficulty=constant, accuracy=accuracy, rating=int(constant * accuracy / 5),
                              fc_status=fc, fs_status=fs, dx_score=1500))
    analyzer = types.SimpleNamespace(songs=songs, chart_index=index, player=PlayerInfo(name="Ｔ", rating=15000), play_counts={("beta", "dx", "master"): 9}, jacket_path="x/")
    cached = CachedAnalysis(user_id="1", region="intl", analyzer=analyzer, recommendations=[], value_charts={})
    problems, drawn = [], []
    kept = results._image, search.search_titles

    async def undrawn(cached, key, build):
        drawn.append(build())
        return None
    try:
        results._image, search.search_titles = undrawn, lambda song, limit: []
        for asked, titles in (({}, ["Delta", "Alpha", "Beta", "Gamma <b>"]), ({"level": "13+"}, ["Alpha", "Beta"]), ({"level": "13.6"}, ["Beta"]), ({"level": "13.0-13.6"}, ["Beta", "Gamma <b>"]),
                              ({"difficulty": "expert"}, ["Gamma <b>"]), ({"rank": "SSS+"}, ["Delta", "Alpha"]), ({"lamp": "fc"}, ["Alpha", "Beta"]), ({"lamp": "nofc"}, ["Delta", "Gamma <b>"]),
                              ({"lamp": "ap"}, ["Alpha"]), ({"lamp": "fdx"}, ["Alpha"]), ({"song": "GAMMA"}, ["Gamma <b>"]), ({"level": "15"}, [])):
            found = [row["title"] for row in search.find_scores(cached, asked)]
            if sorted(found) != sorted(titles):
                problems.append(f"{asked} found {found}")
        firsts = {sort: search.find_scores(cached, {"sort": sort})[0]["title"] for sort in search.SCORE_SORTS}
        if any(firsts[sort] != title for sort, title in (("strongest", "Delta"), ("weakest", "Gamma <b>"), ("hardest", "Alpha"), ("easiest", "Delta"), ("plays", "Beta"))):
            problems.append(f"the orders start with {firsts}")
        if [search.valid_level(text) for text in ("13+", "13.8", "13.0-13.4", "99", "words")] != [True, True, True, False, False]:
            problems.append("a level that isn't one is taken, or one that is refused")
        analyzer.songs = [SongInfo(name=f"{'長い曲名' * 8} {n}", chart_type="dx", difficulty_type="master", level="13+", difficulty=13.7, accuracy=99.5, rating=280) for n in range(30)]
        for page in (0, 2):
            view = asyncio.run(search.build_search(CachedAnalysis(user_id="1", region="intl", analyzer=analyzer, recommendations=[], value_charts={}), 1, {}, page))[2]
            if sum(1 for _ in walk(view)) > 40 or view.content_length() > 4000:
                problems.append(f"page {page} has {sum(1 for _ in walk(view))} parts and {view.content_length()} characters")
        if drawn[0].count('fr-tile"') != 12 or drawn[1].count('fr-tile"') != 6:
            problems.append("the image of a page does not hold that page's scores")
    finally:
        results._image, search.search_titles = kept
    return problems


@check("a player who links another maimai account during a read keeps none of the old account's scores, the new sign-in is not marked refused, and the read starts again with it")
def _relinked_mid_read():
    import asyncio, pathlib, tempfile, types
    from datetime import datetime
    from rasmai.bot.builders.results import fresh, stored
    from rasmai.bot.state import cache
    from rasmai.bot.state.forget import Relinked, stop_if_relinked
    from rasmai.bot.tasks import history_watch as watch
    from rasmai.scraping.scraper import SessionRejected
    from rasmai.storage.db import connection as store, get_connected_account, mark_session_expired, quiet_read_status, upsert_connected_account
    from rasmai.web.dashboard import refresh
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    kept = refresh.MaimaiRatingAnalyzer, refresh.persist_progress, refresh.resolve_unknown, refresh.collect_judgements, refresh.cache_get
    kept_watch = watch.quiet_reads_due, watch.maintenance_at, watch.HistoryWatch._read_one, watch.PAUSE_BETWEEN
    kept_read = fresh._read_analysis
    problems, read, stored_under = [], [], []

    class Reader:
        """The first read is overtaken by a new link; with `refusing` it is refused as well."""
        refusing = False

        def fetch_official_maimai_snapshot(self, token, region, tell):
            read.append(token)
            if token == "cookie://old":
                upsert_connected_account("p", "intl", "cookie://new")
                if Reader.refusing:
                    raise SessionRejected("refused")
            self.token = token
            return {"player": types.SimpleNamespace(rating=1), "songs": []}

        def generate_recommendations(self):
            return [], {}

        def play_count_targets(self):
            return []
    try:
        refresh.MaimaiRatingAnalyzer, refresh.resolve_unknown, refresh.collect_judgements = Reader, lambda *a: False, lambda *a: 0
        refresh.persist_progress = lambda user_id, analyzer: stored_under.append(analyzer.token)
        for Reader.refusing in (False, True):
            upsert_connected_account("p", "intl", "cookie://old")
            read.clear(), stored_under.clear()
            job = {"running": True, "error": ""}
            refresh.RefreshJobs()._read("p", get_connected_account("p"), job, lambda *a, **k: None)
            if (read != ["cookie://old", "cookie://new"] or stored_under != ["cookie://new"] or job.get("stage") != "done"):
                problems.append(f"the site read {read} and stored {stored_under}: {job}")
            if stored_under[:1] == ["cookie://old"] or get_connected_account("p", False)["sessionExpired"]:
                problems.append("the old sign-in's scores were stored, or its refusal was put on the new one")
        # and one that lands while the read is being stored
        upsert_connected_account("p", "intl", "cookie://first")
        read.clear(), stored_under.clear()

        def storing(user_id, analyzer):
            stored_under.append(analyzer.token)
            if analyzer.token == "cookie://first":
                upsert_connected_account("p", "intl", "cookie://new")
        refresh.persist_progress = storing
        refresh.RefreshJobs()._read("p", get_connected_account("p"), {"running": True}, lambda *a, **k: None)
        held = cache.cache_get("p")
        if stored_under != ["cookie://first", "cookie://new"] or held is None or held.analyzer.token != "cookie://new":
            problems.append(f"a link made while the read was stored left {stored_under} stored and {held and held.analyzer.token} in memory")

        async def refused_check(*args, **options):
            raise SessionRejected("refused")
        kept_check, stored._light_check = stored._light_check, refused_check
        try:
            asyncio.run(stored._stored_analysis(None, "p", {"latestSnapshot": {"charts": 1, "recordedAt": datetime.now().isoformat()}}, "cookie://old", "intl"))
            problems.append("a refused check of the old sign-in fell back to stored scores")
        except Relinked:
            pass
        finally:
            stored._light_check = kept_check
        mark_session_expired("p", token="cookie://new")
        if not get_connected_account("p", False)["sessionExpired"]:
            problems.append("a refusal of the sign-in that is stored was not marked")
        upsert_connected_account("p", "intl", "cookie://new")
        for token, stops in (("cookie://old", True), ("cookie://new", False)):
            try:
                stop_if_relinked("p", token)
                stopped = False
            except Relinked:
                stopped = True
            if stopped != stops:
                problems.append(f"a read begun with {token} {'went on' if stops else 'was stopped'}")
        asked = []

        async def reading(interaction, user_id, force):
            asked.append(force)
            if len(asked) == 1:
                raise Relinked()
            return "read"
        fresh._read_analysis = reading
        if asyncio.run(fresh._fresh_analysis(None, "p")) != "read" or asked != [False, True]:
            problems.append(f"a command overtaken by a new link did not read again: {asked}")
        due = [{"userId": f"w{n}", "region": "intl", "token": "cookie://old"} for n in range(80)]
        for account in due:
            upsert_connected_account(account["userId"], "intl", "cookie://old")
        met = []

        def refused(self, account):
            met.append(account["userId"])
            upsert_connected_account(account["userId"], "intl", "cookie://new")
            raise SessionRejected("refused")
        watch.quiet_reads_due, watch.HistoryWatch._read_one, watch.PAUSE_BETWEEN = lambda every: due, refused, 0
        watch.maintenance_at = lambda region="intl": types.SimpleNamespace(active=False)
        asyncio.run(watch.HistoryWatch(types.SimpleNamespace(), types.SimpleNamespace(reachable=True)).run_due())
        if len(met) != 10:
            problems.append(f"with 80 players waiting one round of the daily read took {len(met)}, so a full list is never worked off")
        if quiet_read_status("w0") or get_connected_account("w0", False)["sessionExpired"]:
            problems.append("the daily read put the old sign-in's refusal on the account linked since")
    finally:
        refresh.MaimaiRatingAnalyzer, refresh.persist_progress, refresh.resolve_unknown, refresh.collect_judgements, refresh.cache_get = kept
        watch.quiet_reads_due, watch.maintenance_at, watch.HistoryWatch._read_one, watch.PAUSE_BETWEEN = kept_watch
        fresh._read_analysis = kept_read
        cache.forget_analysis("p")
        store.DATABASE_PATH, store._database_ready = was, False
    return problems


@check("/delete-account lists the sources the person has, asks again before anything goes, answers Discord before it deletes and deletes off the event loop, "
       "and removing one source shows the card again with what is left")
def _disconnect_answers_first():
    import asyncio, threading
    from rasmai.bot.ui import accounts, views
    from rasmai.web.dashboard import imports
    from tools.checks.stubs import card_controls, card_text
    order, threads = [], []
    both = {"account": {"token": "cookie://x", "region": "intl", "officialProfile": {"name": "*Nek*"}, "kamaitachi": "someone"},
            "linked": {"Mythos": {"player": "MYT", "linked": True}}}
    kept = views.delete_connected_account, views.forget_user, imports.remove_source, accounts.accounts_held
    views.delete_connected_account = lambda user_id: (order.append("deleted"), threads.append(threading.current_thread()))
    views.forget_user = lambda user_id: order.append("forgotten")
    imports.remove_source = lambda user_id, source: (order.append(f"removed {source}"), threads.append(threading.current_thread()))
    accounts.accounts_held = lambda user_id: {"account": {"kamaitachi": "someone"}, "linked": {}}

    class Pressed(_Pressed):
        async def defer(self, **options):
            order.append("answered")

        async def edit_original_response(self, **options):
            order.append("shown")

        async def edit_message(self, **options):
            order.append("asked")

    problems = []

    def labels(view):
        return [item.label for item in card_controls(view)]

    async def press():
        view = views.DeleteAccountView(1, both)
        if labels(view) != ["Remove", "Remove", "Remove", "Delete everything", "Keep it"] or "\\*Nek\\*" not in card_text(view) or "MYT" not in card_text(view):
            problems.append(f"the card does not list maimai DX NET, Kamaitachi and Mythos with a button each: {labels(view)} {card_text(view)}")
        await card_controls(view)[0].callback(Pressed())
        if order != ["asked"] or labels(view) != ["Yes, remove maimai DX NET", "Go back"] or "maimai DX NET" not in card_text(view):
            problems.append(f"the first press on Remove did {order} and showed {labels(view)}")
        await card_controls(view)[1].callback(Pressed())
        if order != ["asked", "asked"] or len(labels(view)) != 5:
            problems.append(f"going back did {order} and showed {labels(view)}")
        await card_controls(view)[0].callback(Pressed())
        await card_controls(view)[0].callback(Pressed())
        if order[2:] != ["asked", "answered", "removed maimai", "shown"] or labels(view) != ["Remove", "Delete everything", "Keep it"] or "Removed maimai DX NET" not in card_text(view):
            problems.append(f"removing one source did {order[2:]} and then showed {labels(view)}")
        del order[:]
        await card_controls(view)[1].callback(Pressed())
        if order != ["asked"] or labels(view) != ["Yes, delete everything", "Go back"]:
            problems.append(f"the first press on Delete everything did {order} and showed {labels(view)}")
        await card_controls(view)[0].callback(Pressed())
        if order != ["asked", "answered", "deleted", "forgotten", "shown"] or card_controls(view):
            problems.append(f"the button did {order}, and left {labels(view)} to press")
        # nothing linked, with settings or a site sign-in still stored: only everything can go
        if labels(views.DeleteAccountView(1, {"account": {}, "linked": {}})) != ["Delete everything", "Keep it"]:
            problems.append("somebody with no source left is offered one to remove, or no way to delete the rest")
    try:
        asyncio.run(press())
    finally:
        views.delete_connected_account, views.forget_user, imports.remove_source, accounts.accounts_held = kept
    if any(thread is threading.main_thread() for thread in threads):
        problems.append(f"a delete ran on the event loop's thread: {threads}")
    return problems


@check("a score list's symbol-only songs keep to their own lock, and an untitled song's play is read rather than dropped")
def _symbol_titles():
    from rasmai.engine.analysis import ChartIndex, ChartRef, title_key
    index = ChartIndex()
    charts = [ChartRef(title, "dx", "master", 13.0, "13", 700, "g", "a", f"{n}.png", 20) for n, title in enumerate(("∀", "+♂", "　", "Alpha"))]
    for chart in charts:
        index.add(chart)
    index.listed = frozenset({(title_key("∀"), "dx", "master"), ("alpha", "dx", "master")})
    seen = [index.playable(chart) for chart in charts]
    problems = [] if seen == [True, False, False, True] else [f"with only ∀ and Alpha on the player's list, playable says {seen}"]
    if index.unlisted_keys() != ["+♂|dx|master", "　|dx|master"]:
        problems.append(f"the songs missing from the list are kept as {index.unlisted_keys()}")
    return problems
