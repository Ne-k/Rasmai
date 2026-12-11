import base64
import logging
import requests
import threading
import time
from typing import Dict
from urllib.parse import urlparse

from rasmai.config import BROWSER_USER_AGENT, REQUESTS_PER_SECOND
from rasmai.scraping.tls import MAIMAI_HOSTS, learn_missing_intermediate, verify_for

logger = logging.getLogger(__name__)


class SessionRejected(ValueError):
    """maimai DX NET did not accept the saved sign-in; the player has to link again."""


class SignedOutMidRead(ValueError):
    """maimai DX NET signed a read out part way through, usually because the account was opened elsewhere, while the stored sign-in still works.
    The player is told to try again instead of relinking, and it is never reported as a bug."""


class RequestPacer:
    """Spaces the requests this process sends to maimai DX NET, across every thread.

    Each user has their own session, but all of them leave from one address; a
    crowd of analyses must not look like one abusive client."""

    def __init__(self, per_second: float):
        self.interval = 1.0 / per_second if per_second > 0 else 0.0
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        if not self.interval:
            return
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + self.interval
        if start > now:
            time.sleep(start - now)


PACER = RequestPacer(REQUESTS_PER_SECOND)


class PacedSession(requests.Session):
    """A requests session that waits for its turn before every call."""

    def request(self, method, url, *args, **kwargs):
        PACER.wait()
        kwargs.setdefault("verify", verify_for(url))
        try:
            return super().request(method, url, *args, **kwargs)
        except requests.exceptions.SSLError as error:
            # a maimai host that leaves out its intermediate certificate: fetch it once, if a trusted root vouches for it
            host = urlparse(str(url)).hostname
            if host in MAIMAI_HOSTS and "unable to get local issuer" in str(error) and learn_missing_intermediate(host):
                kwargs["verify"] = verify_for(url)
                return super().request(method, url, *args, **kwargs)
            raise


def cookie_jar_to_header(session: requests.Session, url: str) -> str:
    """The Cookie header a browser would send to `url` from this session: only the cookies set for that host, never the gateway's."""
    try:
        return requests.cookies.get_cookie_header(session.cookies, requests.Request("GET", url).prepare()) or ""
    except ValueError:      # not an address at all
        return ""


_IMAGE_MAGIC = ((b"\x89PNG", ".png"), (b"\xff\xd8", ".jpg"), (b"GIF8", ".gif"), (b"RIFF", ".webp"))


def _image_suffix(content: bytes) -> str:
    """The file suffix for a picture, from its first bytes; "" for anything that is not one, whatever the server calls it.

    :rtype: str
    """
    for magic, suffix in _IMAGE_MAGIC:
        if content.startswith(magic):
            return suffix
    return ""


def fetch_maimai_image(image_url: str, cookies: str = "", max_bytes: int = 4 * 1024 * 1024, timeout: float = 30) -> bytes:
    """One picture from maimai DX NET, or b"" when it cannot be had or is not one.

    The address comes off a page, so nothing about it is trusted: only https on a maimai host is asked, the
    request is built from the parsed host and path so the host that was checked is the host that is asked,
    redirects are refused, and an answer that is too big or does not start like a picture is dropped.

    :param image_url: The address the page named.
    :type image_url: str
    :param cookies: The cookie header to send, from ``cookie_jar_to_header`` for this address.
    :type cookies: str
    :param max_bytes: The largest answer kept.
    :type max_bytes: int
    :rtype: bytes
    """
    parts = urlparse(image_url or "")
    if parts.scheme != "https" or parts.hostname not in MAIMAI_HOSTS:
        return b""
    url = f"https://{parts.hostname}{parts.path}" + (f"?{parts.query}" if parts.query else "")
    headers = {"User-Agent": BROWSER_USER_AGENT, **({"Cookie": cookies} if cookies else {})}
    PACER.wait()
    try:
        response = requests.get(url, headers=headers, timeout=timeout, allow_redirects=False, stream=True, verify=verify_for(url))
        body = response.raw.read(max_bytes + 1, decode_content=True) if response.status_code == 200 else b""
        response.close()
    except Exception as error:
        logger.info(f"Picture fetch failed: {error}")
        return b""
    if len(body) > max_bytes or not _image_suffix(body):
        logger.info(f"Picture {url} answered {response.status_code} ({len(body)} bytes, not kept)"
                    f"{' with the session' if cookies else ' without a session'}")
        return b""
    return body


# icon files are named by their picture, so a cached one rarely goes stale; this saves a download per read
_PICTURES: Dict[str, str] = {}


def download_image_base64(image_url: str, cookies: str = "") -> str:
    if not image_url:
        return ""
    if image_url in _PICTURES:
        return _PICTURES[image_url]
    # an avatar is tens of kilobytes
    encoded = base64.b64encode(fetch_maimai_image(image_url, cookies, max_bytes=1024 * 1024)).decode('utf-8')
    if encoded:
        # shortcut: the whole cache is dropped when full; evict one at a time if that ever shows
        if len(_PICTURES) >= 512:
            _PICTURES.clear()
        _PICTURES[image_url] = encoded
    return encoded
