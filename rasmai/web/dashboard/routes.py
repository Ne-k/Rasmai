from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
import asyncio
import json
import logging
import mimetypes
import re

from rasmai.bot.builders.charts.index import search_titles
from rasmai.bot.builders.aquanet import aquanet_file
from rasmai.bot.builders.kamaitachi import kamaitachi_file
from rasmai.scraping.kamaitachi import KamaitachiError
from rasmai.scraping.private import ServerError
from rasmai.security import import_limiter, kamaitachi_limiter, public_reason, refresh_limiter, server_limiter
from rasmai.storage.db import (
    account_exists, consume_kamaitachi_state, delete_connected_account, delete_form_feedback, get_connected_account, get_linked, is_discord_id, is_web_id,
    LINKED, issue_kamaitachi_state, has_server, score_servers, unfollow_kamaitachi,
)
from rasmai.bot.state.prefs import save_settings
from rasmai.bot.state.cache import VIEWING, cache_get, forget_analysis
from rasmai.bot.state.forget import forget_user
from rasmai.web.dashboard.admin import (account_detail, accounts_payload, admin_payload, guilds_payload,
                                        is_admin, start_update)
from rasmai.web.dashboard.analysis import analysis_for_user
from rasmai.web.dashboard.areas import areas_payload
from rasmai.web.dashboard.auth import start_link
from rasmai.web.dashboard.lookup import chart_payload, patterns_payload, search_payload, video_payload
from rasmai.web.dashboard.overview import favorites_payload, overview_payload, server_payload
from rasmai.web.dashboard.picks import new_charts_payload, picks_payload, practice_payload
from rasmai.web.dashboard.refresh import refresh_jobs
from rasmai.engine.wrapped import open_year
from rasmai.web.dashboard.songs import sealed, songs_of, wrapped_songs
from rasmai.web.dashboard.scores import charts_payload, export_payload, play_payload, recent_payload, source_payload
from rasmai.web.dashboard.imports import choose_sources, import_payload, kamaitachi_account, remove_source
from rasmai.storage.db import FAVORITES_TERMS, VERDICTS, favorites_agree, set_beta_feedback
from rasmai.web.dashboard.beta import FEATURES, beta_state, set_beta
from rasmai.web.dashboard.public_profile import set_sharing
from rasmai.web.dashboard.control import control_act, control_payload
from rasmai.web.oauth import app_write, apps_payload

logger = logging.getLogger(__name__)


# reads that never look at the analysis, so never wait on one
ANSWERED_WITHOUT_ANALYSIS = ("/internal/me/refresh", "/internal/me/beta", "/internal/me/admin", "/internal/me/titles", "/internal/me/session",
                             "/internal/me/viewer", "/internal/me/track", "/internal/me/apps", "/internal/me/admin/control", "/internal/me/source")
# opened as a plain link: the browser cannot be told to come back, so these wait out the queue
DOWNLOADS = ("/internal/me/export", "/internal/me/kamaitachi", "/internal/me/aquanet", "/internal/me/image")
# what can be asked of one private server, with `server` in the query; every other read is about the account itself
PER_SERVER = ("/internal/me/server", "/internal/me/charts", "/internal/me/picks", "/internal/me/new", "/internal/me/practice", "/internal/me/recent",
              "/internal/me/search", "/internal/me/plates", "/internal/me/patterns", "/internal/me/video", "/internal/me/chart", "/internal/me/image",
              "/internal/me/wrapped")
READS_SNAPSHOT = ("/internal/me", "/internal/me/", "/internal/me/areas")
# every write handle_post answers; one missing here is refused as not found before its branch is reached,
# which is how beta feedback went unanswered while the site forwarded it
WRITES = ("/internal/me/refresh", "/internal/me/unlink", "/internal/me/import", "/internal/me/sharing",
          "/internal/me/beta", "/internal/me/beta/feedback", "/internal/me/admin/update", "/internal/me/admin/delete-feedback",
          "/internal/me/kamaitachi/connect", "/internal/me/kamaitachi/unfollow", "/internal/me/kamaitachi/sources", "/internal/me/settings",
          "/internal/me/apps", "/internal/me/apps/update", "/internal/me/apps/secret", "/internal/me/apps/review", "/internal/me/apps/delete", "/internal/me/apps/icon",
          "/internal/me/admin/control", "/internal/me/favorites", "/internal/me/favorites/change",
          "/internal/me/friends", "/internal/me/server", "/internal/me/wrapped/song")


def handle_get(handler: Any, path: str, query: Dict[str, List[str]], user: Dict[str, Any]) -> bool:
    """Dashboard reads for the signed-in person, as the web server authenticated them; True when answered.

    :param handler: The request being answered.
    :type handler: Any
    :param path: The request path.
    :type path: str
    :param query: The query string, parsed.
    :type query: Dict[str, List[str]]
    :param user: The signed-in person.
    :type user: Dict[str, Any]
    :rtype: bool
    """
    server = (query.get("server") or [""])[0] if path in PER_SERVER else ""
    if (server or path == "/internal/me/server") and not has_server(user["id"], server):
        handler._send_json(404, {"ok": False, "error": "no_server"})
        return True
    # for this request alone: the thread goes on to answer others on the same connection
    viewing = VIEWING.set(server)
    try:
        return _answer(handler, path, query, user, server)
    finally:
        VIEWING.reset(viewing)


def _year(query: Dict[str, List[str]]) -> Optional[int]:
    """The ``year`` asked for: 0 when none was, None for anything but four digits."""
    asked = (query.get("year") or [""])[0]
    return 0 if not asked else int(asked) if re.fullmatch(r"[1-9][0-9]{3}", asked) else None


def _answer(handler: Any, path: str, query: Dict[str, List[str]], user: Dict[str, Any], server: str) -> bool:
    # Whether the analysis is ready is settled before the account is read: while a crowd queues,
    # most asks are answered "come back", and reading and unpacking the account first was a
    # millisecond and a half of the interpreter per ask, which starved the thread taking connections.
    cached = None
    if path not in ANSWERED_WITHOUT_ANALYSIS:
        cached = analysis_for_user(user["id"], patient=path in DOWNLOADS)
    # the stored scores only for the two pages that show them: unpacking them was a millisecond and
    # a half of every other request, which only needs to know the account is there
    account = get_connected_account(user["id"], with_snapshot=path in READS_SNAPSHOT)

    if path in ("/internal/me", "/internal/me/"):
        handler._send_json(200, overview_payload(user, account))
        return True
    if path == "/internal/me/session":
        # asked on every page, for the band at the top: only whether maimai still takes the saved login, never the whole dashboard
        handler._send_json(200, {"sessionExpired": (account or {}).get("sessionExpired") or ""})
        return True
    if path == "/internal/me/refresh":
        handler._send_json(200, refresh_jobs.status(user["id"]))
        return True
    if path == "/internal/me/beta":
        # the switches and how far chart reading has got: light enough for the page to poll while it runs
        handler._send_json(200, beta_state(user["id"]))
        return True
    if path == "/internal/me/apps":
        # an app's developer need not have a maimai account of their own, so this is answered before the linked-account check
        handler._send_json(200, apps_payload(user["id"]))
        return True
    if path == "/internal/me/admin/control":
        # the controls on the dashboard's developer page: one account only, and anyone else is told the route does not exist
        if not is_admin(user["id"]):
            logger.warning("developer controls refused for %s", user["id"])
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
        handler._send_json(200, control_payload())
        return True
    if path == "/internal/me/admin":
        # one account only, and anyone else is told the route does not exist rather than that it is refused
        if not is_admin(user["id"]):
            logger.warning("developer page refused for %s", user["id"])
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
        who = (query.get("user") or [""])[0].strip()
        if who:
            if not (is_discord_id(who) or is_web_id(who)):
                handler._send_json(400, {"ok": False, "error": "bad_user"})
                return True
            detail = account_detail(who)
            handler._send_json(200 if detail else 404, detail or {"ok": False, "error": "not_found"})
            return True
        handler._send_json(200, {**admin_payload(), "accounts_list": accounts_payload(), "guilds_list": guilds_payload()})
        return True
    if account is None and not server:
        handler._send_json(404, {"ok": False, "error": "not_linked"})
        return True

    if path == "/internal/me/server":
        handler._send_json(200, server_payload(user, account, cached, server))
        return True
    if path == "/internal/me/source":
        handler._send_json(200, source_payload(user["id"], (query.get("server") or [""])[0]))
        return True
    if path == "/internal/me/charts":
        handler._send_json(200, {"charts": charts_payload(cached) if cached else []})
        return True
    if path == "/internal/me/picks":
        if cached is None:
            handler._send_json(404, {"ok": False, "error": "no_snapshot"})
            return True
        handler._send_json(200, picks_payload(cached, (query.get("challenge") or ["balanced"])[0][:12], (query.get("level") or [""])[0][:24]))
        return True
    if path == "/internal/me/new":
        if cached is None:
            handler._send_json(404, {"ok": False, "error": "no_snapshot"})
            return True
        handler._send_json(200, new_charts_payload(cached, (query.get("challenge") or ["balanced"])[0][:12],
                                                   (query.get("difficulty") or ["any"])[0], (query.get("level") or [""])[0][:4],
                                                   (query.get("focus") or [""])[0][:6]))
        return True
    if path == "/internal/me/practice":
        if cached is None:
            handler._send_json(404, {"ok": False, "error": "no_snapshot"})
            return True
        handler._send_json(200, practice_payload(cached, (query.get("trait") or [""])[0][:80]))
        return True
    if path == "/internal/me/recent":
        handler._send_json(200, {"plays": recent_payload(user["id"], cached, server=server or None)})
        return True
    if (path == "/internal/me/wrapped" or (path == "/internal/me/image" and query.get("kind") == ["wrapped"])) and not open_year(datetime.now().date()):
        handler._send_json(404, {"ok": False, "error": "not_found"})
        return True
    if path == "/internal/me/wrapped":
        from rasmai.bot.builders.history import wrapped_data
        year = _year(query)
        name = str(((account or {}).get("officialProfile") or {}).get("name") or "")
        data = wrapped_data(user["id"], cached, year or None, server, name) if year is not None else None
        if data is None:
            handler._send_json(*((400, {"ok": False, "error": "bad_year"}) if year is None else (404, {"ok": False, "error": "no_year"})))
            return True
        handler._send_json(200, {**data, "songs": songs_of(data) if data["year"] == open_year(datetime.now().date()) else {}})
        return True
    if path == "/internal/me/play":
        idx = (query.get("idx") or [""])[0][:64].strip()
        try:
            detail = play_payload(cached, idx) if cached and idx else None
        except Exception as error:      # the site refused the sign-in or the page; the rest of the tab stands
            from rasmai.errors import expected, report
            if expected(error):
                handler._send_json(502, {"ok": False, "error": "read_failed", "reason": public_reason(error)})
            else:
                error_id = report(error, "play detail failed", {"Page": path, "User": user.get("id")})
                handler._send_json(502, {"ok": False, "error": "read_failed", "reason": public_reason(error), "errorId": error_id})
            return True
        if detail is None:
            handler._send_json(404, {"ok": False, "error": "no_play"})
            return True
        handler._send_json(200, detail)
        return True
    if path == "/internal/me/areas":
        handler._send_json(200, areas_payload(user["id"], account, cached))
        return True
    if path == "/internal/me/search":
        handler._send_json(200, {"songs": search_payload(cached, (query.get("q") or [""])[0][:80])})
        return True
    if path == "/internal/me/plates":
        from rasmai.web.dashboard.plates import plates_payload
        plates = plates_payload(cached, (query.get("plate") or [""])[0][:16].strip(), (query.get("goal") or [""])[0][:4].strip(),
                                (query.get("order") or ["likely"])[0][:10])
        handler._send_json(200 if plates is not None else 404, plates if plates is not None else {"ok": False, "error": "no_plate"})
        return True
    if path == "/internal/me/titles":
        q = query.get("q")
        if q is None:
            handler._send_json(400, {"ok": False, "error": "query_required"})
        elif not q[0].strip():
            handler._send_json(400, {"ok": False, "error": "empty_query"})
        else:
            handler._send_json(200, {"titles": search_titles(q[0][:80], 100)})
        return True
    if path == "/internal/me/patterns":
        handler._send_json(200, patterns_payload(cached, (query.get("tag") or [""])[0][:60].strip(), (query.get("level") or [""])[0][:4].strip(),
                                                 (query.get("difficulty") or [""])[0][:10].strip().lower()))
        return True
    if path == "/internal/me/video":
        handler._send_json(200, video_payload(cached, (query.get("title") or [""])[0][:200].strip()))
        return True
    if path == "/internal/me/chart":
        title = (query.get("title") or [""])[0][:200].strip()
        cover = (query.get("cover") or [""])[0][:80].strip()
        if not title and not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", cover):
            handler._send_json(400, {"ok": False, "error": "no_title"})
            return True
        detail = chart_payload(cached, title, (query.get("type") or [""])[0][:8].lower(), (query.get("difficulty") or [""])[0][:12].lower(), cover=cover)
        if detail is None:
            # the player may hold scores on a song the database has not learned yet
            mine = [s for s in (cached.analyzer.songs if cached else []) if str(s.name).casefold() == title.casefold()] if title else []
            if mine:
                handler._send_json(404, {"ok": False, "error": "unknown_song", "title": mine[0].name, "charts": [
                    {"chart_type": s.chart_type or "std", "difficulty": str(s.difficulty_type).lower(), "level": s.level,
                     "constant": round(float(s.difficulty or 0), 2), "accuracy": round(float(s.accuracy or 0), 4), "rating": int(s.rating or 0)}
                    for s in mine]})
                return True
            handler._send_json(404, {"ok": False, "error": "no_song"})
            return True
        handler._send_json(200, detail)
        return True
    if path in ("/internal/me/viewer", "/internal/me/track"):
        # the chart viewer's chart text and song, from the server's AstroDX folder: the query names a chart, never a file
        from rasmai.scraping.astrodx import find
        from rasmai.web.dashboard.files import _send_file
        from rasmai.web.dashboard.lookup import chart_ref
        ref = chart_ref((query.get("title") or [""])[0][:200].strip(), (query.get("type") or [""])[0][:8].lower(),
                        (query.get("difficulty") or [""])[0][:12].lower())
        found = find(ref) if ref else None
        if path == "/internal/me/viewer":
            if found is None:
                handler._send_json(404, {"ok": False, "error": "no_chart"})
            else:
                handler._send_json(200, {"maidata": found.maidata, "slot": found.slot})
            return True
        if found is None or found.track is None or not found.track.is_file():
            handler._send_json(404, {"ok": False, "error": "no_track"})
            return True
        _send_file(handler, found.track, mimetypes.guess_type(found.track.name)[0] or "application/octet-stream", "private, max-age=86400")
        return True
    if path == "/internal/me/image":
        # the same picture the matching command attaches, drawn by the same builder
        from rasmai.web.dashboard.files import image_export
        kind = (query.get("kind") or [""])[0].strip()
        year = _year(query) if kind == "wrapped" else 0
        if year is None:
            handler._send_json(400, {"ok": False, "error": "bad_year"})
            return True
        if cached is None or (server and kind == "progress"):       # rating over time is kept for the official rating alone
            handler._send_json(404, {"ok": False, "error": "no_snapshot"})
            return True
        image_export(handler, cached, kind, year or None)
        return True

    if path == "/internal/me/export":
        if cached is None:
            handler._send_json(404, {"ok": False, "error": "no_snapshot"})
            return True
        body = json.dumps(export_payload(cached), ensure_ascii=False, indent=2).encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Disposition", f'attachment; filename="rasmai-scores-{datetime.now().strftime("%Y%m%d-%H%M")}.json"')
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return True
    if path in ("/internal/me/kamaitachi", "/internal/me/aquanet"):
        if cached is None:
            handler._send_json(404, {"ok": False, "error": "no_snapshot"})
            return True
        body, filename, _counts = (kamaitachi_file if path.endswith("kamaitachi") else aquanet_file)(cached)
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return True
    return False


def _read_server(user_id: str, server: Any) -> Tuple[int, Dict[str, Any]]:
    """Read one private server's scores again: from the server where it is linked, else through the Kamaitachi profile that brings them.

    :param user_id: The signed-in person's id.
    :type user_id: str
    :param server: The server's name, as the page sent it.
    :type server: Any
    :returns: The status and body to answer with; ``changed`` when a best went up, so the page knows to load its scores again.
    :rtype: Tuple[int, Dict[str, Any]]
    """
    from rasmai.bot.builders.results.servers import read_linked_server
    if not isinstance(server, str) or not has_server(user_id, server):
        return 404, {"ok": False, "error": "no_server"}
    linked = server in LINKED and (get_linked(user_id, server) or {}).get("linked")
    if not linked and not (get_connected_account(user_id, False) or {}).get("kamaitachi"):
        return 409, {"ok": False, "error": "relink"}
    if not (server_limiter if linked else kamaitachi_limiter).allow(user_id):
        return 429, {"ok": False, "error": "rate_limited"}
    try:
        if linked:
            return 200, {"ok": True, "changed": read_linked_server(user_id, server)["bests"] > 0}
        kamaitachi_account(user_id)
        return 200, {"ok": True, "changed": True}
    except (ServerError, KamaitachiError) as error:
        # only a linked server's own view says it has to be linked again
        return (409, {"ok": False, "error": "relink"}) if linked and error.kind == "relink" else (502, {"ok": False, "error": "unread"})
    except TimeoutError:
        return 502, {"ok": False, "error": "unread"}


def _wrapped_song(handler: Any, user: Dict[str, Any], asked: Dict[str, Any]) -> None:
    """One clip from the asker's own Wrapped, named by its place in it and never by a title, and sealed for the page that asked."""
    from rasmai.bot.builders.history import wrapped_data
    server, year = str(asked.get("server") or ""), _year({"year": [str(asked.get("year") or "")]})
    # only the year on show: older ones would let an import of made-up plays pick many more songs
    if not year or year != open_year(datetime.now().date()) or (server and not has_server(user["id"], server)):
        handler._send_json(404, {"ok": False, "error": "not_found"})
        return
    viewing = VIEWING.set(server)
    try:
        data = wrapped_data(user["id"], analysis_for_user(user["id"], patient=True), year, server)
    finally:
        VIEWING.reset(viewing)
    clip = wrapped_songs(data).get(str(asked.get("song"))) if data else None
    if clip is None:
        handler._send_json(404, {"ok": False, "error": "no_song"})
        return
    try:
        body = sealed(clip.read_bytes(), str(asked.get("key") or ""))
    except ValueError:
        handler._send_json(400, {"ok": False, "error": "bad_key"})
        return
    handler.send_response(200)
    handler.send_header("Content-Type", "application/octet-stream")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def handle_post(handler: Any, path: str, user: Dict[str, Any], payload: Optional[Dict[str, Any]] = None) -> bool:
    """Dashboard writes for the signed-in person: start a score read, import an export, or unlink; True when answered.

    :param handler: The request being answered.
    :type handler: Any
    :param path: The request path.
    :type path: str
    :param user: The signed-in person.
    :type user: Dict[str, Any]
    :rtype: bool
    """
    if path == "/internal/me/link-start":
        # for any signed-in account, a site-only one that has no maimai account yet included, so it is answered before the linked-account check
        start_link(handler, user, payload or {})
        return True
    if path not in WRITES:
        return False
    if path.startswith("/internal/me/apps"):
        handler._send_json(*app_write(path, user, payload or {}))
        return True
    if path == "/internal/me/wrapped/song":
        _wrapped_song(handler, user, payload or {})
        return True
    if path == "/internal/me/admin/control":
        # the buttons on the dashboard's developer page: refused the same way the page itself is
        if not is_admin(user["id"]):
            logger.warning("developer action refused for %s", user["id"])
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
        handler._send_json(*control_act(payload or {}))
        return True
    if path == "/internal/me/admin/update":
        # about the bot's own chart databases rather than about an account, so it is answered before
        # the linked-account check, and refused the same way the developer page itself is
        if not is_admin(user["id"]):
            logger.warning("chart database update refused for %s", user["id"])
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
        started = start_update(str((payload or {}).get("source") or ""))
        handler._send_json(202 if started.get("ok") else 409, started)
        return True
    if path == "/internal/me/admin/delete-feedback":
        # one answer to the feedback form taken out, for a fake or bogus one: answered before the linked-account check and refused
        # the same way the developer page itself is, so nobody else can tell it exists
        if not is_admin(user["id"]):
            logger.warning("feedback removal refused for %s", user["id"])
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
        removed = delete_form_feedback((payload or {}).get("id"))
        handler._send_json(200 if removed else 404, {"ok": removed} if removed else {"ok": False, "error": "no_such_answer"})
        return True
    if path == "/internal/me/unlink":
        # also for an account with no maimai linked: that is how a site-only person deletes their sign-ins and record of agreement.
        # With a source named only that one goes; a page left open from before each had its own button still asks for the maimai side
        body = payload if isinstance(payload, dict) else {}
        if "source" in body or body.get("maimaiOnly") is True:
            # a name that is no source is refused here, never taken for none, which would delete everything
            if not remove_source(user["id"], body["source"] if "source" in body else "maimai"):
                handler._send_json(400, {"ok": False, "error": "no_such_source"})
                return True
        else:
            delete_connected_account(user["id"])
            forget_user(user["id"])
        handler._send_json(200, {"ok": True})
        return True
    if path == "/internal/me/kamaitachi/connect":
        # before the linked-account check: with no maimai account linked, or one whose sign-in has expired, the profile is how the account gets its scores
        from rasmai.scraping.kamaitachi import authorize_url, link_ready
        if not link_ready():
            handler._send_json(503, {"ok": False, "error": "kamaitachi_unconfigured"})
            return True
        if not account_exists(user["id"]):
            # the link makes the account when there is none, so a session that outlived a deleted one must not bring it back
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
        handler._send_json(200, {"ok": True, "url": authorize_url(issue_kamaitachi_state(user["id"]))})
        return True
    if path == "/internal/me/server":
        # before the linked-account check: somebody with only a private server has scores to read too
        handler._send_json(*_read_server(user["id"], (payload or {}).get("server")))
        return True
    account = get_connected_account(user["id"])
    if account is None:
        handler._send_json(404, {"ok": False, "error": "not_linked"})
        return True
    if path == "/internal/me/beta":
        handler._send_json(200, set_beta(user["id"], (payload or {}).get("on") or {}))
        return True
    if path == "/internal/me/beta/feedback":
        # a verdict on a feature that exists, from the person whose session this is. Anything
        # else is refused rather than stored: the developer page reads this table by eye.
        body = payload or {}
        feature = str(body.get("feature") or "")
        if feature not in FEATURES:
            handler._send_json(400, {"ok": False, "error": "no_such_feature"})
            return True
        stored = set_beta_feedback(user["id"], feature, str(body.get("verdict") or ""), body.get("said") or "")
        if stored is None:
            handler._send_json(400, {"ok": False, "error": "no_such_verdict", "allowed": list(VERDICTS)})
            return True
        handler._send_json(200, beta_state(user["id"]))
        return True
    if path == "/internal/me/settings":
        prefs = save_settings(user["id"], payload)
        if prefs is None:
            handler._send_json(400, {"ok": False, "error": "no_such_setting"})
            return True
        handler._send_json(200, prefs)
        return True
    if path == "/internal/me/favorites":
        # only the agreement is recorded or forgotten here; DX NET is read and changed under /favorites/change, one button press at a time
        body = payload or {}
        if body.get("on") is True:
            # a page loaded before the wording changed must not agree to wording its reader never saw
            if body.get("termsVersion") != FAVORITES_TERMS:
                handler._send_json(409, {"ok": False, "error": "terms_changed"})
                return True
            if not account.get("token"):
                handler._send_json(409, {"ok": False, "error": "no_maimai"})
                return True
            favorites_agree(user["id"])
        elif body.get("on") is False:
            from rasmai.bot.builders.favorites import forget
            forget(user["id"])
        else:
            handler._send_json(400, {"ok": False, "error": "bad_request"})
            return True
        handler._send_json(200, favorites_payload(user["id"]))
        return True
    if path == "/internal/me/favorites/change":
        from rasmai.web.dashboard.favorites import favorites_change
        handler._send_json(*favorites_change(user["id"], payload))
        return True
    if path == "/internal/me/friends":
        from rasmai.web.dashboard.friends import friends_answer
        handler._send_json(*friends_answer(user["id"], payload))
        return True
    if path == "/internal/me/sharing":
        body = payload or {}
        state = set_sharing(user["id"], body.get("on"), body.get("sections"), bool(body.get("rotate")), account,
                            body.get("card"), body.get("embed"), body.get("colour"), body.get("visual"), body.get("cohort"))
        handler._send_json(200, state)
        return True
    if path == "/internal/me/refresh":
        running = refresh_jobs.status(user["id"])
        if not running.get("running") and not refresh_limiter.allow(user["id"]):
            handler._send_json(429, {"ok": False, "error": "refresh_cooldown",
                                     "message": "Three reads per quarter hour from the site; Discord commands still work."})
            return True
        handler._send_json(202, refresh_jobs.start(user["id"], account))
        return True
    if path == "/internal/me/import":
        from rasmai.bot.builders.charts import shared_index
        from rasmai.scraping.scraper import MaimaiRatingAnalyzer
        if not import_limiter.allow(user["id"]):
            handler._send_json(429, {"ok": False, "error": "rate_limited", "message": "Five imports per quarter hour."})
            return True
        cached = cache_get(user["id"])      # whatever is on hand: the import is forgotten and rebuilt after anyway
        try:
            result = import_payload(user["id"], payload or {}, cached.analyzer if cached else MaimaiRatingAnalyzer(),
                                    cached.analyzer.chart_index if cached else shared_index())
        except ValueError as error:
            handler._send_json(400, {"ok": False, "error": "bad_export", "message": str(error)})
            return True
        except Exception:      # a shape nobody exported: the file is refused, not the server
            logger.exception("import refused")
            handler._send_json(400, {"ok": False, "error": "bad_export", "message": "That file could not be read as a Rasmai export."})
            return True
        forget_analysis(user["id"])       # the recorded plays feed the model; the next look rebuilds with them
        handler._send_json(200, {"ok": True, **result})
        return True
    if path == "/internal/me/kamaitachi/sources":
        official = payload.get("official") if isinstance(payload, dict) else None
        if not isinstance(official, list) or not all(isinstance(name, str) for name in official):
            handler._send_json(400, {"ok": False, "error": "bad_request"})
            return True
        choose_sources(user["id"], official)
        handler._send_json(200, {"ok": True, "sources": score_servers(user["id"])})
        return True
    if path == "/internal/me/kamaitachi/unfollow":
        # only beside a maimai sign-in: with none, the profile is all the account has to read
        stopped = unfollow_kamaitachi(user["id"])
        handler._send_json(200 if stopped else 409, {"ok": True} if stopped else {"ok": False, "error": "only_link"})
        return True
    return False


def kamaitachi_callback(handler: Any, payload: Any, user: Optional[Dict[str, Any]] = None) -> None:
    """Finish a Kamaitachi link: the state says whose account it is, and the code is traded for the profile's key.

    A link started from Discord comes back to a browser that may never have signed in here, so no session is asked of
    it. One started on the site finishes only in the session that started it.

    :param handler: The request being answered.
    :type handler: Any
    :param payload: ``code`` and ``state`` as Kamaitachi handed them back.
    :type payload: Any
    :param user: Who is signed in on the site in the browser the link came back to, when anyone is.
    :type user: Optional[Dict[str, Any]]
    """
    from rasmai.scraping.kamaitachi import KamaitachiError, exchange_code, link_ready
    body = payload if isinstance(payload, dict) else {}
    if not link_ready():
        handler._send_json(503, {"ok": False, "error": "kamaitachi_unconfigured"})
        return
    signed_in = (user or {}).get("id")
    user_id = consume_kamaitachi_state(body.get("state"), signed_in)
    # a Discord id needs nothing stored to be someone; a site id names a person who may since have deleted the account
    if user_id is None or not (is_discord_id(user_id) or account_exists(user_id)):
        handler._send_json(400, {"ok": False, "error": "expired" if signed_in else "sign_in"})
        return
    if not kamaitachi_limiter.allow(user_id):
        handler._send_json(429, {"ok": False, "error": "rate_limited"})
        return
    try:
        username, key = exchange_code(body.get("code"))
        _cached, result = kamaitachi_account(user_id, username, key)
    except KamaitachiError as error:
        handler._send_json(502, {"ok": False, "error": "kamaitachi", "message": str(error)})
        return
    handler._send_json(200, {"ok": True, "username": username, **result})
    _tell_discord(user_id, username, result)


def _tell_discord(user_id: str, username: str, counts: Dict[str, int]) -> None:
    """Have the bot say the link landed when it started from a /login card; the link is already made, so nothing here may raise."""
    try:
        from rasmai.bot.core import bot
        from rasmai.bot.ui.login import kamaitachi_card_waiting, kamaitachi_linked
        if kamaitachi_card_waiting(user_id) and bot.is_ready():
            asyncio.run_coroutine_threadsafe(kamaitachi_linked(user_id, username, counts), bot.loop)
    except Exception:
        logger.exception("could not tell Discord that a Kamaitachi link landed")
