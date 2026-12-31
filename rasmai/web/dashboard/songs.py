from pathlib import Path
from typing import Any, Dict, Optional
import base64
import hashlib
import os
import re

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from rasmai.engine.analysis.charts import title_key

# the short part of each song the game plays on its song list, one MP3 a song; the whole songs are never put on the server
SONGS_DIR = Path("songs")
TYPE = re.compile(r"^\s*\[(DX|ST|SD|STD)\]\s*", re.I)


def clip_name(title: str, chart_type: str) -> str:
    """The file a song's clip is kept in. It is a hash, so nothing in a title reaches a path."""
    return hashlib.sha256(f"{title_key(title)}|{chart_type}".encode("utf-8")).hexdigest()[:24] + ".mp3"


def _clip(chart: Dict[str, Any]) -> Optional[Path]:
    # a DX and a standard chart share their song, so either one's clip will do
    kinds = ("dx", "std") if chart["type"] == "dx" else ("std", "dx")
    return next((path for path in (SONGS_DIR / clip_name(chart["title"], kind) for kind in kinds) if path.is_file()), None)


def wrapped_songs(data: Dict[str, Any]) -> Dict[str, Path]:
    """The clips one player's Wrapped may play, by what each song is to that year; a song with no clip is left out.

    :param data: The year, as ``wrapped_data`` gives it.
    :rtype: Dict[str, Path]
    """
    if not data["enough"]:
        return {}
    charts = {"top": data["top"][:1], "second": data["top"][1:2], "best": data["best"][:1], "jump": [data["jump"]] if data["jump"] else []}
    clips = {name: _clip(held[0]["chart"]) for name, held in charts.items() if held}
    return {name: path for name, path in clips.items() if path}


def songs_of(data: Dict[str, Any]) -> Dict[str, str]:
    """Which clip each part of the year plays, by the first part that has it: one song that is two of them is fetched once and plays on."""
    first: Dict[Path, str] = {}
    return {name: first.setdefault(path, name) for name, path in wrapped_songs(data).items()}


def sealed(clip: bytes, asker: str) -> bytes:
    """A clip only the page that asked can open: a key both sides work out (ECDH on P-256) and neither sends, used once.

    What crosses the network is this side's public key (65 bytes), the nonce (12) and the AES-GCM text, so a saved answer is not a song.

    :param clip: The MP3.
    :param asker: The page's public key, an uncompressed point in base64.
    :raises ValueError: When that is not a point on the curve.
    :rtype: bytes
    """
    theirs = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), base64.b64decode(asker, validate=True))
    mine = ec.generate_private_key(ec.SECP256R1())
    nonce = os.urandom(12)
    return (mine.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint) + nonce
            + AESGCM(mine.exchange(ec.ECDH(), theirs)).encrypt(nonce, clip, None))
