from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, Optional, Any, Tuple
from urllib.parse import urlencode, urlparse, parse_qs
import gzip
import hmac
import json
import queue
import re
import sys
import threading
import logging

from rasmai.config import (
    DEBUG_EXPORT_JSON,
    INTERNAL_API_SECRET,
    MAIMAI_BASE_URLS,
    MYTHOS_REGION,
    WEBSERVER_HOST,
    WEBSERVER_PORT,
    get_public_base_url,
    region_supported,
    unsupported_region_text,
)
from rasmai.storage.db import (
    add_form_feedback,
    consume_login_code,
    get_database_connection,
    get_connected_account,
    is_discord_id,
    is_web_id,
    link_mythos,
    login_code_expiry,
    login_code_name,
    login_code_used,
    login_code_verified,
    mark_login_code_verified,
    peek_login_code,
    upsert_connected_account,
)
from rasmai.bot.state.cache import forget_analysis
from rasmai.web import dashboard, oauth
from rasmai.errors import report
from rasmai.web.grants import issue_grant
from rasmai.web.links import build_login_link_payload
from rasmai.scraping import mythos
from rasmai.scraping.scraper import MaimaiRatingAnalyzer
from rasmai.scraping.scraper.session import SessionRejected
from rasmai.security import (decode_opaque_user_id, login_attempt_allowed, normalize_login_token,
                             public_limiter, public_reason, sega_id_token)
from rasmai.util import _json_safe, export_debug_payload

logger = logging.getLogger(__name__)


class _QueueingServer(ThreadingHTTPServer):
    """The stdlib server, listening with a queue long enough for a page opening at once.

    The stdlib default backlog is five: the sixth connection arriving before the first is
    accepted is refused outright, not queued. A dashboard asks for six things as it opens, so
    two people opening theirs together was enough to turn requests into 503s. Measured with
    a load test of the dashboard: 89% of requests refused at 50 clients, every one of them in 0ms.

    A thousand people opening theirs at once is six thousand connections, and the thread taking
    them shares the interpreter with the builds, so it falls behind in bursts: at 128, 42% were
    refused. Linux holds up to net.core.somaxconn of these (4096 by default); Windows holds 200
    whatever is asked, so a local run understates this.
    """

    request_queue_size = 1024

    # A fixed set of threads answering, rather than one started per connection. Starting one waits
    # for it to get the interpreter, which the builds keep busy, so under a crowd the thread taking
    # connections spent its time starting threads and the queue above overflowed regardless of its
    # length: a load test had 40% refused at a thousand people, a read that needs no analysis among them.
    # Connections past these wait their turn, accepted, instead of being refused.
    workers = 64

    def server_activate(self) -> None:
        super().server_activate()
        self._accepted: "queue.SimpleQueue" = queue.SimpleQueue()
        for _ in range(self.workers):
            threading.Thread(target=self._answer, name="internal-api", daemon=True).start()

    def process_request(self, request, client_address) -> None:
        self._accepted.put((request, client_address))

    def _answer(self) -> None:
        while True:
            taken = self._accepted.get()
            if taken is None:
                return
            self.process_request_thread(*taken)

    def handle_error(self, request, client_address) -> None:
        # the other end hung up before its answer went out, a page closed or a proxy that gave up:
        # nobody is left to answer, and the traceback the stdlib prints for it is noise
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        # logged rather than printed, so it is reported like every other error and is not only in the container's output
        logger.exception("internal api: a request failed before it was answered")

    def server_close(self) -> None:
        super().server_close()
        for _ in range(self.workers if hasattr(self, "_accepted") else 0):     # none when the bind itself failed
            self._accepted.put(None)


# what the extension's approval window is told when linking with it is refused. The request is not spent by a refusal, so
# the way on is the same window; "expired" is a word the window has its own sentence for
OWN_REFUSED = {
    "expired": "expired",
    "upstream": "maimai didn't accept your sign-in. Sign in on the maimai site again, then press Approve again.",
    "verify": "Pass the check on your Rasmai link page first.",
}


class InternalApiServer:
    """The bot's side of the website: JSON only, for the Next.js server to call.

    The public site (pages, Discord sign-in, sessions, the Turnstile check, headers and
    rate limits) is the Next.js app in `web/`. It talks to this server over the local
    network with a shared secret and tells it who the signed-in person is."""

    def __init__(self, host: str = WEBSERVER_HOST, port: int = WEBSERVER_PORT):
        self.host = host
        self.port = port
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if not INTERNAL_API_SECRET and self.host not in ("127.0.0.1", "localhost", "::1"):
            # the API takes the caller's word for who they are, so with no secret anything that can reach
            # the port is any user; the bot itself carries on without the website
            logger.error("The internal API was NOT started: RASMAI_INTERNAL_SECRET is empty and %s is not a "
                         "loopback address. Set RASMAI_INTERNAL_SECRET to start it.", self.host)
            return

        class Handler(BaseHTTPRequestHandler):
            timeout = 20

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
                status = args[1] if len(args) > 1 else ""
                path = urlparse(self.path).path
                # the dashboard polls these every couple of seconds; at info they bury everything else. One that was refused or failed is still said
                said = logger.debug if str(status) == "200" and path in ("/internal/me/refresh", "/internal/me/beta", "/internal/status", "/internal/statuspage", "/internal/servers",
                                                "/health", "/api/health") else logger.info
                said(f"internal api: {self.command} {path} -> {status}")

            # ---- plumbing

            def _authorized(self) -> bool:
                if not INTERNAL_API_SECRET:
                    return True
                # bytes, because compare_digest raises on a str that is not ASCII, and a header can be anything
                return hmac.compare_digest(self.headers.get("X-Rasmai-Internal", "").encode("utf-8"),
                                           INTERNAL_API_SECRET.encode("utf-8"))

            def _user(self) -> Optional[Dict[str, Any]]:
                """The signed-in person, as the web server authenticated them: a Discord id, or the id of an account made on the site.

                :rtype: Optional[Dict[str, Any]]
                """
                raw = self.headers.get("X-Rasmai-User", "")
                if not raw:
                    return None
                try:
                    user = json.loads(raw)
                except json.JSONDecodeError:
                    return None
                if not isinstance(user, dict) or not (is_discord_id(user.get("id")) or is_web_id(user.get("id"))):
                    return None
                return {"id": str(user["id"]), "name": str(user.get("name", "")), "handle": str(user.get("handle", "")),
                        "avatar": str(user.get("avatar", ""))}

            def _client_key(self) -> str:
                """The visitor's address as the web server saw it, for per-client limits.

                :rtype: str
                """
                return self.headers.get("X-Rasmai-Client", "") or self.client_address[0]

            def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
                body = json.dumps(_json_safe(payload), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                if payload.get("retryAfter"):
                    # said in the header too, where a client that drops bodies can still read it
                    self.send_header("Retry-After", str(payload["retryAfter"]))
                if len(body) > 1024 and "gzip" in self.headers.get("Accept-Encoding", ""):
                    body = gzip.compress(body, compresslevel=6)
                    self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _parse_payload(self, limit: int = 65536) -> Dict[str, Any]:
                content_type = self.headers.get("Content-Type", "")
                length = int(self.headers.get("Content-Length", "0"))
                if length > limit:
                    raise ValueError("request body too large")
                raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else ""
                if "application/json" in content_type:
                    payload = json.loads(raw_body or "{}")
                    # every handler reads the body as an object, so a list or a bare value is answered 400
                    if not isinstance(payload, dict):
                        raise ValueError("the body must be a JSON object")
                    return payload
                parsed = parse_qs(raw_body)
                return {key: values[0] for key, values in parsed.items() if values}

            # ---- routes

            def do_GET(self) -> None:  # noqa: N802
                route = urlparse(self.path)
                query = parse_qs(route.query)
                if route.path in ("/health", "/api/health"):
                    # a bot whose database has gone is not healthy, however well it answers: the container's
                    # health check reads this, so a stale bind mount shows up in docker ps instead of in every command
                    try:
                        get_database_connection().close()
                    except Exception as error:
                        logger.error("the health check could not open the database: %s", error)
                        self._send_json(503, {"ok": False, "error": "database"})
                        return
                    self._send_json(200, {"ok": True, "time": datetime.now().isoformat()})
                    return
                if not self._authorized():
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if route.path.startswith("/internal/jacket/"):
                    dashboard.jacket(self, route.path[len("/internal/jacket/"):])
                    return
                if route.path.startswith("/internal/area-image/"):
                    dashboard.area_image(self, route.path[len("/internal/area-image/"):])
                    return
                if route.path.startswith("/internal/game-icon/"):
                    dashboard.game_icon(self, route.path[len("/internal/game-icon/"):])
                    return
                if route.path.startswith("/internal/nameplate/"):
                    dashboard.nameplate(self, route.path[len("/internal/nameplate/"):])
                    return
                if route.path.startswith("/internal/me"):
                    user = self._user()
                    if user is None:
                        self._send_json(401, {"ok": False, "error": "signed_out"})
                        return
                    try:
                        handled = dashboard.handle_get(self, route.path, query, user)
                    except dashboard.StillBuilding as wait:
                        self._send_json(503, {"ok": False, "error": "building", "retryAfter": wait.seconds,
                                          "position": wait.position, "eta": wait.eta})
                        return
                    except Exception as error:
                        # answered and reported, as a POST is: unanswered, the site saw the connection drop and told the
                        # person the bot was unreachable, every time, while nothing here said why
                        error_id = report(error, f"dashboard read {route.path} failed",
                                          {"Page": route.path, "Query": ", ".join(sorted(query)), "User": user.get("id")})
                        self._send_json(500, {"ok": False, "error": "server", "errorId": error_id})
                        return
                    if not handled:
                        self._send_json(404, {"ok": False, "error": "not_found"})
                    return
                if route.path == "/internal/status":
                    self._status(query)
                    return
                if route.path == "/internal/statuspage":
                    from rasmai.web.statuspage import status_payload
                    self._send_json(200, status_payload())
                    return
                if route.path == "/internal/statuspage/history":
                    from rasmai.storage.db.status import status_history
                    self._send_json(200, status_history())
                    return
                if route.path.startswith("/internal/public/"):
                    # no sign-in: the slug is the whole credential, and the payload carries only
                    # what its owner opted into. A profile switched off answers as if it never existed.
                    slug = route.path[len("/internal/public/"):]
                    if not public_limiter.allow(self._client_key()):
                        self._send_json(429, {"ok": False, "error": "rate_limited"})
                        return
                    try:
                        shared = dashboard.public_payload(slug)
                    except Exception:
                        # a shared link is opened by people with no way to report a fault: answer, log, move on
                        logger.exception("building a public profile failed")
                        self._send_json(502, {"ok": False, "error": "unavailable"})
                        return
                    if shared is None:
                        # an address answering to nothing is a typo or somebody working through
                        # addresses, and that is what the strict limit is for. Counting every read
                        # against it instead shut the page, its picture and the link preview out
                        # after ten views between them.
                        # counted under its own name: counted with the sign-ins, ten dead links shut the
                        # person who opened them out of linking their own account
                        if not login_attempt_allowed(f"profile:{self._client_key()}"):
                            self._send_json(429, {"ok": False, "error": "rate_limited"})
                            return
                        self._send_json(404, {"ok": False, "error": "not_found"})
                        return
                    self._send_json(200, shared)
                    return
                if route.path == "/internal/servers":
                    self._send_json(200, dashboard.servers_payload())
                    return
                if route.path == "/internal/notice":
                    self._send_json(200, dashboard.notice_payload())
                    return
                if route.path == "/internal/holiday":
                    self._send_json(200, dashboard.holiday_payload())
                    return
                if route.path == "/internal/connect-info":
                    self._connect_info(query)
                    return
                if route.path.startswith("/internal/oauth/icon/"):
                    oauth.icon(self, route.path[len("/internal/oauth/icon/"):])
                    return
                if route.path.startswith("/internal/oauth/"):
                    self._send_json(*(oauth.handle_get(route.path, {key: values[0] for key, values in query.items()})
                                      or (404, {"ok": False, "error": "not_found"})))
                    return
                if route.path == "/internal/grant":
                    granted = issue_grant((query.get("origin") or [""])[0])
                    if granted is None:
                        self._send_json(404, {"ok": False, "error": "That site is not a verified bot."})
                    else:
                        self._send_json(200, {"ok": True, "grant": granted[0], "name": granted[1], "exp": granted[2]})
                    return
                self._send_json(404, {"ok": False, "error": "not_found"})

            def _status(self, query: Dict[str, Any]) -> None:
                opaque = (query.get("user") or [""])[0].strip()
                code = (query.get("code") or [""])[0].strip()
                user_id = decode_opaque_user_id(opaque) if opaque else None
                if not user_id:
                    self._send_json(200, {"connected": False})
                    return
                account = get_connected_account(user_id)
                # linked *by this link* is its code being spent: the account's own dates move with every score read. With no
                # code nothing is said: the user id in a link never changes, so it alone would name the player for good
                connected = bool(account) and login_code_used(code, user_id)
                profile = (account or {}).get("officialProfile") or {}
                self._send_json(200, {
                    "connected": connected,
                    "player": profile.get("name", "") if connected else "",
                    "region": (account or {}).get("region", "") if connected else "",
                })

            def _connect_info(self, query: Dict[str, Any]) -> None:
                code = (query.get("code") or [""])[0].strip()
                opaque = (query.get("user") or [""])[0].strip()
                user_id = decode_opaque_user_id(opaque) if opaque else None
                if not user_id:
                    self._send_json(400, {"ok": False, "kind": "invalid_user"})
                    return
                record = peek_login_code(code)
                if not record or record[0] != user_id:
                    self._send_json(400, {"ok": False, "kind": "expired"})
                    return
                region = record[1] if record[1] in MAIMAI_BASE_URLS or record[1] == MYTHOS_REGION else "intl"
                if region != MYTHOS_REGION and not region_supported(region):
                    # a code issued for a region nobody can sign in from yet: no gateway link to follow
                    self._send_json(400, {"ok": False, "kind": "region", "region": region,
                                          "error": unsupported_region_text(region)})
                    return
                login_info = build_login_link_payload(opaque, code, region)
                try:
                    expires_at = login_code_expiry(datetime.fromisoformat(record[2]))
                except ValueError:
                    expires_at = login_code_expiry()
                self._send_json(200, {
                    "ok": True,
                    "method": login_info["method"],        # "cookie" (International), "segaid" (Japan) or "mythos"
                    "loginLink": login_info["loginLink"],
                    "expiresAt": expires_at.isoformat(),
                    "expiresDisplay": expires_at.strftime("%H:%M"),
                    "region": region,
                    "verified": login_code_verified(code),   # the web server passed the human check for this code
                    # whose Rasmai account the code links, as it was named when it was made: a link sent on to someone
                    # else still says whose it is, before they send their sign-in to it
                    "login_code_name": login_code_name(code),
                    "grant": (issue_grant(get_public_base_url()) or ("",))[0],     # shows the extension this site is a verified bot
                })

            def do_POST(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                if not self._authorized():
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                try:
                    # an export of a big account is a few hundred KB and an app's picture up to 256 KB as base64; nothing else comes near 64 KB
                    payload = self._parse_payload(limit={"/internal/me/import": 4 * 1024 * 1024, "/internal/me/apps/icon": 512 * 1024}.get(path, 65536))
                except Exception as error:
                    self._send_json(400, {"ok": False, "error": f"invalid_request: {error}"})
                    return
                try:
                    if path.startswith("/internal/auth/"):
                        if not dashboard.handle_auth(self, path, payload):
                            self._send_json(404, {"ok": False, "error": "not_found"})
                        return
                    if path.startswith("/internal/me"):
                        user = self._user()
                        if user is None:
                            self._send_json(401, {"ok": False, "error": "signed_out"})
                            return
                        if dashboard.handle_post(self, path, user, payload):
                            return
                        self._send_json(404, {"ok": False, "error": "not_found"})
                        return
                    if path.startswith("/internal/oauth/"):
                        status, answer = oauth.handle_post(path, payload) or (404, {"ok": False, "error": "not_found"})
                        if "login" in answer:
                            status, answer = self._link_own(answer["login"], payload)
                        self._send_json(status, answer)
                        return
                    if path.startswith("/internal/kamaitachi/"):
                        if path == "/internal/kamaitachi/callback":
                            dashboard.kamaitachi_callback(self, payload, self._user())
                        else:
                            self._send_json(404, {"ok": False, "error": "not_found"})
                        return
                    if path == "/internal/verify":
                        self._verify(payload)
                        return
                    if path == "/internal/feedback":
                        self._feedback(payload)
                        return
                    if path == "/internal/login":
                        self._send_json(*self._login(payload))
                        return
                    self._send_json(404, {"ok": False, "error": "not_found"})
                except dashboard.StillBuilding as wait:
                    self._send_json(503, {"ok": False, "error": "building", "retryAfter": wait.seconds,
                                          "position": wait.position, "eta": wait.eta})
                except Exception as error:
                    error_id = report(error, f"internal api {self.path.split('?')[0]} failed", {"Page": self.path.split("?")[0]})
                    self._send_json(502, {"ok": False, "kind": "unknown", "error": public_reason(error), "errorId": error_id})

            def _feedback(self, payload: Dict[str, Any]) -> None:
                """One response to the site's feedback form. The web server has already passed the human check and the rate limit.

                :param payload: The request body: a rating from 1 to 5 and optional answers.
                :type payload: Dict[str, Any]
                """
                try:
                    rating = int(payload.get("rating"))
                except (TypeError, ValueError, OverflowError):      # Infinity parses as JSON here, and is no whole number
                    rating = 0
                if not 1 <= rating <= 5:
                    self._send_json(400, {"ok": False, "error": "invalid_rating"})
                    return
                # an answer that is not text is not from the form, and is kept as nothing rather than as its repr
                words = {key: payload[key] if isinstance(payload.get(key), str) else "" for key in ("liked", "annoyed", "wish", "contact")}
                if add_form_feedback(rating, **words) is None:
                    self._send_json(503, {"ok": False, "error": "full"})
                    return
                self._send_json(200, {"ok": True})

            def _verify(self, payload: Dict[str, Any]) -> None:
                """The web server verified a Turnstile token for this code; remember it on the code.

                :param payload: The request body.
                :type payload: Dict[str, Any]
                """
                opaque_user = str(payload.get("user", "")).strip()
                code = str(payload.get("code", "")).strip()
                user_id = decode_opaque_user_id(opaque_user) if opaque_user else None
                record = peek_login_code(code)
                if not user_id or not record or record[0] != user_id:
                    self._send_json(401, {"ok": False, "kind": "expired", "error": "invalid or expired login code"})
                    return
                mark_login_code_verified(code)
                self._send_json(200, {"ok": True, "verified": True})

            def _link_own(self, key: Dict[str, str], payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
                """A request of this site's own, approved in the extension: the account is linked with the sign-in that came with
                the approval, under the login code the player's link page holds, exactly as a pasted sign-in is.

                :param key: The login code and user the request was started under.
                :type key: Dict[str, str]
                :param payload: The approval as it was sent: ``clal``, and ``requireVerified`` when the site runs its human check.
                :type payload: Dict[str, Any]
                :returns: The approval window's answer: where to send the player, or why the account was not linked.
                :rtype: Tuple[int, Dict[str, Any]]
                """
                status, linked = self._login({**key, "token": payload.get("clal", ""), "requireVerified": payload.get("requireVerified")})
                if not linked.get("ok"):
                    return status, {"ok": False, "error": OWN_REFUSED.get(linked.get("kind"), linked.get("error") or "The sign-in didn't work.")}
                player = linked.get("player") or {}
                landed = urlencode({"player": player.get("name", ""), "region": linked.get("region", "intl"), "rating": player.get("rating", "")})
                return 200, {"ok": True, "redirect": f"{get_public_base_url()}/connected/?{landed}"}

            def _login_mythos(self, user_id: str, code: str, session: str) -> Tuple[int, Dict[str, Any]]:
                """A Mythos sign-in: the session the helper read from the player's own browser on solips.app.

                The access code behind it never reaches Rasmai, and this session is the whole of what is kept, sealed
                against the account id: signing out on solips.app ends Rasmai's reads with it.

                :param user_id: The Discord user the login code belongs to.
                :type user_id: str
                :param code: The login code, spent once the session is proved.
                :type code: str
                :param session: The Cookie header the helper handed over.
                :type session: str
                :returns: The HTTP status and the answer.
                :rtype: Tuple[int, Dict[str, Any]]
                """
                if not session:
                    # a helper from before Mythos sends the maimai sign-in to any link
                    return 400, {"ok": False, "kind": "no_login", "error": "Update the Aime sign-in helper extension, then try again."}
                if not mythos.valid_session(session):
                    return 400, {"ok": False, "kind": "no_login", "error": "That's not a valid Mythos sign-in."}
                try:
                    player = mythos.verify(session)
                except mythos.MythosError as error:
                    # the code is still unspent here, so the same link works once they have signed in on solips.app again
                    logger.info("A Mythos sign-in was refused while linking (%s)", error.kind)
                    return (401 if error.kind == "relink" else 502), {
                        "ok": False, "kind": "upstream" if error.kind == "relink" else "mythos", "error": str(error)}
                if not consume_login_code(code):
                    return 401, {"ok": False, "kind": "expired", "error": "invalid or expired login code"}
                link_mythos(user_id, player, session)

                def first_read() -> None:
                    # linking only proves the session; the playlog is the one place Mythos gives a score, so read it now
                    from rasmai.web.dashboard.imports import mythos_linked
                    try:
                        mythos_linked(user_id)
                        mythos.refresh(user_id)
                    except Exception:
                        logger.exception("Could not read Mythos scores after linking")

                threading.Thread(target=first_read, name="mythos-first-read", daemon=True).start()
                return 200, {"ok": True, "connected": True, "region": MYTHOS_REGION, "player": {"name": player, "rating": ""}}

            def _login(self, payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
                """A login code plus what proves the account: for International, the gateway's sign-in cookie the
                person copied from their browser; for Japan, the SEGA ID, password and Aime card typed on the
                connect page.

                :param payload: The request body.
                :type payload: Dict[str, Any]
                :returns: The HTTP status and the answer.
                :rtype: Tuple[int, Dict[str, Any]]
                """
                opaque_user = str(payload.get("user", "")).strip()
                code = str(payload.get("code", "")).strip()
                token = str(payload.get("token", "")).strip().removeprefix("clal=").strip()
                session = str(payload.get("session", "")).strip()
                sega_id = str(payload.get("segaId", "")).strip()
                password = str(payload.get("password", ""))
                require_verified = bool(payload.get("requireVerified"))

                def fail(status: int, kind: str, message: str) -> Tuple[int, Dict[str, Any]]:
                    return status, {"ok": False, "kind": kind, "error": message}

                if not login_attempt_allowed(self._client_key()):
                    return fail(429, "rate_limited", "too many sign-in attempts")
                if not opaque_user or not code or not (token or session or (sega_id and password)):
                    return fail(400, "no_login", "missing required form fields")
                user_id = decode_opaque_user_id(opaque_user)
                if not user_id:
                    return fail(401, "invalid_user", "invalid user identifier")
                record = peek_login_code(code)
                if not record or record[0] != user_id:
                    return fail(401, "expired", "invalid or expired login code")
                if require_verified and not login_code_verified(code):
                    return fail(403, "verify", "complete the check on the connect page first")
                region = record[1] if record[1] in MAIMAI_BASE_URLS or record[1] == MYTHOS_REGION else "intl"
                if region != MYTHOS_REGION and not region_supported(region):
                    # before the maintenance check: a server coming back would not make this one work
                    return fail(400, "region", unsupported_region_text(region))
                if region == MYTHOS_REGION:
                    return self._login_mythos(user_id, code, session)
                # the session can only be proved against the score site, and the Aime gateway being up says
                # nothing about that one. Refusing here leaves the login code unspent, so the same link works later.
                if region == "jp":
                    try:
                        aime = int(str(payload.get("aime") or "1").strip())
                    except ValueError:
                        aime = 0
                    if not sega_id or not password:
                        return fail(400, "no_login", "enter the SEGA ID and password you use on maimaidx.jp")
                    if len(sega_id) > 256 or len(password) > 256 or not 1 <= aime <= 20:
                        return fail(400, "no_login", "the SEGA ID, password or Aime card number is not valid")
                    final_token = sega_id_token(sega_id, password, aime - 1)
                else:
                    if not re.fullmatch(r"[A-Za-z0-9]{64}", token):
                        return fail(400, "no_login", "session token has an unexpected format")
                    final_token = normalize_login_token(token)
                down = dashboard.servers_down_note(region)
                if down:
                    return fail(503, "maintenance", down)
                try:
                    official_profile = MaimaiRatingAnalyzer().fetch_official_player_profile(final_token, region)
                except SessionRejected as error:
                    # the sign-in itself was turned down: for Japan, a wrong SEGA ID, password or card
                    logger.info("A sign-in was refused while linking (%s): %s", region, public_reason(error))
                    # the login code is still unspent here, so the way on is the same link, not a new /login
                    return fail(401, "credentials" if region == "jp" else "upstream", public_reason(error) if region == "jp" else
                         "maimai didn't accept that value - it has probably expired. Sign in to the gateway again with auto login "
                         "ticked, copy the value again and paste it. Your login link still works.")
                except Exception as error:
                    reason = public_reason(error)
                    # a 5xx from the score site is the site, not the session: name it as such and keep the link alive
                    server_side = bool(re.search(r"HTTP 5\d\d", str(error)))
                    if server_side:
                        logger.info("maimai DX NET could not confirm a session right now: %s", reason)
                        return fail(503, "maintenance", "maimai DX NET answered with an error; it is probably down")
                    logger.exception("Failed to validate connected token")
                    return fail(502, "upstream", reason)
                # the session works: spend the code now, so nothing above can burn the link on its way to failing
                if not consume_login_code(code):
                    return fail(401, "expired", "invalid or expired login code")
                upsert_connected_account(user_id, region, final_token, official_profile=_json_safe(official_profile))
                # the link may be to another maimai account than before: what is held in memory is the old player's, and
                # would be served as this one's until the read below lands
                forget_analysis(user_id)
                from rasmai.bot.builders.results import stored
                stored._fresh_areas.pop(str(user_id), None)
                with dashboard.analysis._pending_guard:
                    dashboard.analysis._finished.pop(str(user_id), None)
                # linking only proves the session works; the scores still have to be read. Start that
                # here so the dashboard and the first command find them ready instead of scraping on demand.
                try:
                    account = get_connected_account(user_id)
                    if account is not None:
                        dashboard.refresh_jobs.start(user_id, account)
                except Exception:
                    logger.exception("Could not start the first score read after linking")
                if DEBUG_EXPORT_JSON:
                    export_debug_payload({
                        "connectedAt": datetime.now().isoformat(), "source": "api/login",
                        "userId": user_id, "region": region, "officialProfile": official_profile,
                    })
                return 200, {
                    "ok": True, "connected": True, "region": region,
                    "player": {"name": getattr(official_profile, "name", ""), "rating": getattr(official_profile, "rating", "")},
                }

        self.httpd = _QueueingServer((self.host, self.port), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        logger.info(f"Internal API for the website listening on http://{self.host}:{self.port}")
        # a restart empties every analysis: rebuild the recently active ones before they ask, behind anyone who does
        threading.Thread(target=dashboard.warm_recent, name="warm-analyses", daemon=True).start()

    def stop(self) -> None:
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
