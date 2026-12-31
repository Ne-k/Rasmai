from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Tuple
import json

from rasmai.bot.state.cache import CachedAnalysis
from rasmai.engine.analysis import rank_for
from rasmai.engine.analysis.charts import loose_title, song_key, title_key
from rasmai.scraping.dxdata import DIFFICULTIES, cached as dxdata

# the game's own numbers, as a cabinet uploads them
LEVELS = {tier: number - 1 for number, tier in DIFFICULTIES.items()}
RANKS = ("D", "C", "B", "BB", "BBB", "A", "AA", "AAA", "S", "S+", "SS", "SS+", "SSS", "SSS+")
COMBO = {"FC": 1, "FC+": 2, "AP": 3, "AP+": 4}
# a sync play has a number of its own above these, and AquaNet keeps the higher one: sent, it would hide an FDX+ already there
SYNC = {"FS": 1, "FS+": 2, "FDX": 3, "FDX+": 4}


def build_music_list(analyzer: Any) -> Tuple[Dict[str, Any], Dict[str, int]]:
    """The player's bests as AquaNet's score list, and how many ``charts`` it holds and how many were ``skipped``.

    AquaNet merges this shape into the account, keeping the better of each score. Its other one, a whole game profile, replaces
    everything the account has, so this must never become that. A chart goes by the game's music id; Utage, and a song whose id
    is unknown or shared by title with another that its artist does not settle, is left out.
    """
    known = dxdata()
    artists = known.get("artists") or {}
    ids: Dict[str, List[str]] = defaultdict(list)
    for number, chart in (known.get("music") or {}).items():
        ids[chart].append(number)
    rows: List[Dict[str, int]] = []
    skipped = 0
    for song in analyzer.songs:
        percent = float(song.accuracy or 0)
        if not 0 < percent <= 101:
            continue
        ref = analyzer.chart_index.of(song)
        found = ids.get(f"{title_key(ref.title)}|{ref.chart_type}", []) if ref and ref.difficulty in LEVELS else []
        if len(found) > 1:
            found = [number for number in found if loose_title(artists.get(number, "")) == loose_title(ref.artist)]
        if len(found) != 1:
            skipped += 1
            continue
        rows.append({
            "musicId": int(found[0]), "level": LEVELS[ref.difficulty], "playCount": max(1, int(analyzer.play_counts.get(song_key(song), 0))),
            "achievement": round(percent * 10000), "comboStatus": COMBO.get(str(song.fc_status or "").upper(), 0),
            "syncStatus": SYNC.get(str(song.fs_status or "").upper(), 0), "deluxscoreMax": max(0, int(song.dx_score or 0)),
            "scoreRank": RANKS.index(rank_for(percent)), "extNum1": 0,
        })
    return {"userMusicList": [{"userMusicDetailList": rows}]}, {"charts": len(rows), "skipped": skipped}


def aquanet_file(cached: CachedAnalysis) -> Tuple[bytes, str, Dict[str, int]]:
    """The score list for a signed-in player as bytes, the file name to offer it under, and the counts."""
    document, counts = build_music_list(cached.analyzer)
    return json.dumps(document, separators=(",", ":")).encode("utf-8"), f"rasmai-aquanet-{datetime.now().strftime('%Y%m%d-%H%M')}.json", counts
