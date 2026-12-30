import copy
import functools
import itertools
import re
import threading
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from rasmai.engine.analysis.rating import parse_constant, version_major

DIFFICULTY_ORDER = ["basic", "advanced", "expert", "master", "remaster"]

# otoge-db level keys per (chart_type, difficulty_name)
_LEVEL_KEYS = {
    ("std", "basic"): ("lev_bas_i", "lev_bas", "lev_bas_notes"),
    ("std", "advanced"): ("lev_adv_i", "lev_adv", "lev_adv_notes"),
    ("std", "expert"): ("lev_exp_i", "lev_exp", "lev_exp_notes"),
    ("std", "master"): ("lev_mas_i", "lev_mas", "lev_mas_notes"),
    ("std", "remaster"): ("lev_remas_i", "lev_remas", "lev_remas_notes"),
    ("dx", "basic"): ("dx_lev_bas_i", "dx_lev_bas", "dx_lev_bas_notes"),
    ("dx", "advanced"): ("dx_lev_adv_i", "dx_lev_adv", "dx_lev_adv_notes"),
    ("dx", "expert"): ("dx_lev_exp_i", "dx_lev_exp", "dx_lev_exp_notes"),
    ("dx", "master"): ("dx_lev_mas_i", "dx_lev_mas", "dx_lev_mas_notes"),
    ("dx", "remaster"): ("dx_lev_remas_i", "dx_lev_remas", "dx_lev_remas_notes"),
}

@dataclass
class ChartRef:
    title: str
    chart_type: str          # "std" | "dx"
    difficulty: str          # "basic" ... "remaster"
    constant: float
    level: str
    notes: int
    genre: str
    artist: str
    cover: str
    version: int             # version major, e.g. 26
    intl: bool = True        # playable on the international version
    deleted: bool = False    # removed from the game
    bpm: float = 0.0
    designer: str = ""       # otoge-db credits standard charts only; dxrating fills the DX ones in
    intl_known: bool = False  # whether a source that lists regions per chart, rather than per song, said so
    listed_intl: bool = True  # what the chart database itself says, before the per-chart source overrides it
    regions: str = "jic"      # cabinets that have it, as initials: j Japan, i international, c China
    released: str = ""       # the day the chart arrived, ISO 8601
    locked: bool = False     # the song has to be unlocked before it can be picked at all
    # the version the chart itself arrived in, as a three-digit code ("185" MURASAKi PLUS). Not always
    # the song's: a DX chart added years later to an old song belongs to the version that added it
    edition: str = ""

    @property
    def key(self) -> Tuple[str, str, str]:
        return (self.title.casefold(), self.chart_type, self.difficulty)

def loose_title(title: str) -> str:
    """Key used to match a scraped title against the database.

    :param title: The song title.
    :type title: str
    :returns: The folded title, empty when it holds nothing but symbols.
    :rtype: str
    """
    folded = unicodedata.normalize("NFKC", str(title or "")).casefold()
    return re.sub(r"[^0-9a-z぀-ヿ一-鿿가-힯]+", "", folded)


def title_key(title: str) -> str:
    """`loose_title`, or the title itself where folding leaves nothing ("∀", "+♂", the untitled "　"), so those songs stay apart.

    :param title: The song title.
    :type title: str
    :rtype: str
    """
    return loose_title(title) or title


@functools.lru_cache(maxsize=16384)
def stored_title(title: str) -> str:
    """A title as scores are stored under it: maimai DX NET's, less its spaces and the symbols it writes in more than one way.

    :param title: The song title.
    :type title: str
    :rtype: str
    """
    normalized = unicodedata.normalize("NFKC", title or "").replace("\u3000", " ")
    cleaned = re.sub(r"[◆☆★♪♡♢•·−\s]", "", normalized).strip()
    # the song whose whole title is one ideographic space keeps that as its name, as the database does
    return cleaned or ("　" if title and not title.strip() else "")

def song_key(song: Any) -> Tuple[str, str, str]:
    """The key a player's score goes by: its title, or the song's own name where another song took that title (see :meth:`ChartIndex.own_name`)."""
    return (str(getattr(song, "stored", "") or getattr(song, "name", "")).casefold(), str(getattr(song, "chart_type", "")).lower() or "std",
            str(getattr(song, "difficulty_type", "")).lower())


_stamps = itertools.count(1)


class ChartIndex:
    """Chart lookup keyed by (title, chart type, difficulty), with a loose fallback.

    Every chart is indexed so a scraped score always finds its constant; `playable`
    says whether a chart may be *suggested* to this player (still in the game, and
    released in their region)."""

    def __init__(self, region: Optional[str] = None) -> None:
        # several songs can share a title (two "Link"s, or "Heartbeats" and "Heart Beats" once stored), so a key holds every chart that answers to it
        self._exact: Dict[Tuple[str, str, str], List[ChartRef]] = {}
        self._loose: Dict[Tuple[str, str, str], ChartRef] = {}
        self._flat: Optional[List[ChartRef]] = None      # every chart once, built on first use
        self.region = region
        self.stamp = next(_stamps)      # tells one index from the next, where an address would be reused
        self.current_version = 0       # the version the player is on, once their scores reveal it
        self.newest = 0                # the last version a private server has, when these are its scores; 0 for no limit
        # The player's own song list on maimai DX NET, as (loose title, type, difficulty), is the last word on what they can pick:
        # a chart it leaves out is still behind an area, a ticket or an event for them, and one it shows is in their game whatever
        # the databases' region flags say. `listed` is a fresh read's whole list; from the stored copy, `unlisted` is what an earlier
        # read found missing and `also_here` what it showed that the region flags rule out. The player's, set on their copy
        self.listed: Optional[FrozenSet[Tuple[str, str, str]]] = None
        self.unlisted: FrozenSet[Tuple[str, str, str]] = frozenset()
        self.also_here: FrozenSet[Tuple[str, str, str]] = frozenset()

    def playable(self, chart: ChartRef) -> bool:
        if chart.deleted or (self.newest and chart.version > self.newest):
            return False
        if self.listed is not None or self.unlisted or self.also_here:
            key = (title_key(chart.title), chart.chart_type, chart.difficulty)
            if self.listed is not None:
                return key in self.listed
            if key in self.unlisted:
                return False
            if key in self.also_here:
                return True
        return self.released_here(chart)

    def _list_diff(self, released: bool) -> List[str]:
        """Where the player's list and the region flags disagree, as "title|type|difficulty", to keep with the account.

        With ``released``, the charts the flags allow that the list leaves out: still locked for them. Without, the charts the
        flags rule out that the list shows: theirs to play. Worked out once the version the player is on is known, since
        that decides what the flags allow.

        :rtype: List[str]
        """
        if self.listed is None:
            return sorted("|".join(key) for key in (self.unlisted if released else self.also_here))
        return sorted({"|".join(key) for key in ((title_key(c.title), c.chart_type, c.difficulty) for c in self._charts()
                                                 if c.difficulty != "utage" and not c.deleted and self.released_here(c) == released)
                       if (key not in self.listed) == released})

    def unlisted_keys(self) -> List[str]:
        return self._list_diff(True)

    def also_here_keys(self) -> List[str]:
        return self._list_diff(False)

    def released_here(self, chart: ChartRef) -> bool:
        """Whether a chart is in the game where the player plays, whatever the player has unlocked."""
        if chart.deleted:
            return False
        if self.region != "intl":
            return True
        # otoge-db tracks the Japanese game, which gets a version months before everyone else, so its
        # region flag lags for charts of the version the player is on and is distrusted there. dxrating
        # lists regions per chart rather than per song, which is what keeps a Japan-only chart of the
        # current version out of the picks.
        if not chart.intl and (chart.intl_known or not self.current_version or chart.version != self.current_version):
            return False
        # Neither source is right on its own. dxrating said LOSTPHANTASIA was everywhere when the chart
        # database had it down as Japan only, and a player on the international version was offered it.
        # Where the database says a song never left Japan, that stands unless the chart is of the
        # version the player is on, which is the one place the database's own flag is known to lag.
        if not chart.listed_intl and (not self.current_version or chart.version != self.current_version):
            return False
        return True

    @staticmethod
    def _filed(key: Tuple[str, str, str]) -> Tuple[str, str, str]:
        return (stored_title(key[0]).casefold() or key[0], key[1], key[2])

    def add(self, chart: ChartRef) -> None:
        # the database holds a song again under its reading ("タナカ" for "田中"), and again in a later
        # source file with the artist reworded or a constant revised, so the same chart arrives more
        # than once. The jacket says whether it is the same song: two songs that merely share a title
        # ("Link", "trust") carry different ones and are both kept. A repeat replaces what is stored,
        # because the files are read oldest first and the last word is the current one.
        self._flat = None
        same = self._exact.setdefault(self._filed(chart.key), [])
        position = next((n for n, other in enumerate(same) if (other.cover == chart.cover if chart.cover else
                                                               (other.artist == chart.artist and other.constant == chart.constant))), len(same))
        replaced = same[position:position + 1]
        same[position:position + 1] = [chart]
        loose = (self.own_name(chart) or loose_title(chart.title), chart.chart_type, chart.difficulty)
        # a title made only of symbols ("∀", "+♂", the untitled "　") folds to nothing; nothing must not match everything
        if loose[0] and (loose not in self._loose or any(self._loose[loose] is other for other in replaced)):
            self._loose[loose] = chart

    def own_name(self, chart: ChartRef) -> str:
        """The title a score is stored under when another song took this one's title first, its artist added; "" for every other song.

        :param chart: A chart of this index.
        :type chart: ChartRef
        :rtype: str
        """
        same = self._exact.get(self._filed(chart.key)) or [chart]
        return "" if same[0] is chart else loose_title(f"{chart.title} {chart.artist}")

    def stored_as(self, key: Tuple[str, str, str], chart: Optional[ChartRef]) -> Tuple[str, str, str]:
        """The key a score on this chart is stored under, from the one its title gives, spaces or not."""
        return ((self.own_name(chart) if chart else "") or self._filed(key)[0], *key[1:])

    def shared(self) -> Dict[str, List[ChartRef]]:
        """The charts of every title more than one song has, by the key maimai DX NET's scores on them would all go under."""
        return {"|".join(key): charts for key, charts in self._exact.items() if len(charts) > 1}

    def with_max(self, key: Tuple[str, str, str], max_dx: int) -> Optional[ChartRef]:
        """The one chart of a title several songs share whose highest DX score this is, or None when it does not settle which."""
        same = self._exact.get(self._filed(key), ())
        fits = [chart for chart in same if chart.notes * 3 == max_dx] if max_dx and len(same) > 1 else []
        return fits[0] if len(fits) == 1 else None

    def namesakes(self, key: Tuple[str, str, str], level: str) -> List[ChartRef]:
        """The charts of different songs that this title and level both fit, or none when they name one chart."""
        same = [chart for chart in self._exact.get(self._filed(key), ()) if str(chart.level).strip() == str(level).strip()]
        return same if len(same) > 1 else []

    def get(self, key: Tuple[str, str, str], level: Optional[str] = None, artist: str = "", max_dx: int = 0) -> Optional[ChartRef]:
        """The chart for a key; when several songs share the title, the one with that highest DX score, or by `artist`, or else the one whose level agrees with `level` (the site's).

        :param key: The chart, as ``(title, chart type, difficulty)``; a title from :meth:`own_name` finds its song too.
        :type key: Tuple[str, str, str]
        :param level: A displayed level such as ``"13"`` or ``"13+"``.
        :type level: Optional[str]
        :param artist: Who the song is by, where the source says.
        :type artist: str
        :param max_dx: The most DX score the chart can give, three for every note, where the source says.
        :type max_dx: int
        :returns: The chart, or ``None`` when nothing matches.
        :rtype: Optional[ChartRef]
        """
        key = (str(key[0]).casefold(), key[1], key[2])     # the entries are folded; a caller need not remember to
        if not key[0].strip():
            # The untitled song: the database calls it one ideographic space, and maimai DX NET lists it with
            # an empty name. Unmatched, it counted as unknown, and every restart fetched the database again for it.
            key = ("　", key[1], key[2])
        charts = self._exact.get(self._filed(key))
        if charts:
            told = self.with_max(key, max_dx)
            if told is not None:
                return told
            if len(charts) > 1 and artist:
                by = loose_title(artist)
                for chart in charts:
                    if loose_title(chart.artist) == by:
                        return chart
            if len(charts) > 1 and level:
                wanted = str(level).strip()
                for chart in charts:
                    if str(chart.level).strip() == wanted:
                        return chart
            return next((chart for chart in charts if chart.key[0] == key[0]), charts[0])
        title, chart_type, difficulty = key
        loose = loose_title(title)
        return self._loose.get((loose, chart_type, difficulty)) if loose else None

    def of(self, song: Any) -> Optional[ChartRef]:
        """The chart a player's score is on. The most DX score it could have had tells songs that share a title apart. A score kept without
        that is told by its level, and by its artist only where the levels agree: maimai DX NET's are given an artist by title alone.

        :param song: A score, with its ``name``, ``chart_type``, ``difficulty_type``, ``level``, ``artist`` and ``max_dx``.
        :type song: Any
        :rtype: Optional[ChartRef]
        """
        key = (str(getattr(song, "name", "")).casefold(), str(getattr(song, "chart_type", "")).lower() or "std",
               str(getattr(song, "difficulty_type", "")).lower())
        level = str(getattr(song, "level", "") or "")
        artist, max_dx = getattr(song, "artist", ""), int(getattr(song, "max_dx", 0) or 0)
        return self.with_max(key, max_dx) or next((chart for chart in self.namesakes(key, level) if chart.artist == artist), None) or self.get(key, level)

    def __contains__(self, key: Tuple[str, str, str]) -> bool:
        return self.get(key) is not None

    def _charts(self) -> List[ChartRef]:
        if self._flat is None:
            self._flat = [chart for charts in self._exact.values() for chart in charts]
        return self._flat

    def __len__(self) -> int:
        return len(self._charts())

    def items(self):
        return ((chart.key, chart) for chart in self._charts())

    def values(self):
        return list(self._charts())

def build_chart_index(songs_data: Dict[str, Dict[str, Any]], region: Optional[str] = None, removed: bool = False) -> ChartIndex:
    """Flatten the otoge-db song table into one entry per chart.

    Region and removal flags are kept on each chart rather than used to drop it,
    so a score the player already has always matches; `ChartIndex.playable`
    keeps unavailable charts out of suggestions.

    :param songs_data: The otoge-db song table, keyed by title.
    :type songs_data: Dict[str, Dict[str, Any]]
    :param region: ``"intl"``, ``"jp"`` or ``"cn"``.
    :type region: Optional[str]
    :param removed: Whether to add the charts the official game dropped, which a private server may still have.
    :type removed: bool
    :returns: The index, holding every chart the database lists.
    :rtype: ChartIndex
    """
    index = ChartIndex(region)
    try:
        from rasmai.scraping import dxdata
        stored = dxdata.cached()
        known = stored.get("sheets") or {}
        editions = stored.get("editions") or {}
        dropped = stored.get("removed") or [] if removed else []
    except Exception:                    # the index has to build with or without the second source
        known, editions, dropped = {}, {}, []
    for record in songs_data.values():
        raw_title = str(record.get("title", ""))
        title = raw_title.strip() or ("　" if raw_title else "")     # the untitled song's title is one ideographic space
        if not title:
            continue
        deleted = bool(record.get("deleted"))
        intl = str(record.get("intl", "1")) != "0"
        genre = str(record.get("genre", ""))
        artist = str(record.get("artist", ""))
        cover = str(record.get("cover", ""))
        version = version_major(record.get("version"))
        edition = str(record.get("version") or "")[:3]
        folded = title_key(title)
        bpm_match = re.search(r"\d+(?:\.\d+)?", str(record.get("bpm", "") or ""))
        bpm = float(bpm_match.group(0)) if bpm_match else 0.0
        for (chart_type, difficulty), (const_key, level_key, notes_key) in _LEVEL_KEYS.items():
            constant = parse_constant(record.get(const_key))
            level = str(record.get(level_key, "") or "")
            if constant <= 0:
                constant = parse_constant(level)
            if constant <= 0:
                continue
            try:
                notes = int(str(record.get(notes_key, "") or 0) or 0)
            except ValueError:
                notes = 0
            designer = str(record.get(const_key.replace("_i", "_designer"), "") or "").strip()
            facts = known.get(f"{folded}|{chart_type}|{difficulty}") or {}
            # a chart the international file lacks, borrowed from Japan's: abroad only if dxrating says so
            borrowed = level_key in (record.get("jp_only") or ())
            here = intl and not borrowed
            if designer in ("", "-"):
                designer = str(facts.get("d", ""))
            if not notes and facts.get("n"):
                notes = sum(int(count) for count in facts["n"])
            chart = ChartRef(
                title=title,
                chart_type=chart_type,
                difficulty=difficulty,
                constant=constant,
                level=level,
                notes=notes,
                genre=genre,
                artist=artist,
                cover=cover,
                version=version,
                intl=(facts.get("i", 1) != 0) if facts else here,
                intl_known=bool(facts) or borrowed,     # the file leaving it out is a known answer, even in the current version
                listed_intl=intl,
                regions=str(facts.get("g", "jic")) if facts else ("jic" if here else "jc"),
                deleted=deleted,
                bpm=bpm,
                designer=designer if designer != "-" else "",
                released=str(facts.get("r", "")),
                locked=bool(facts.get("k")),
                # otoge-db keeps one version per song, which is the standard chart's when there is one
                edition=editions.get(f"{folded}|{chart_type}|{difficulty}") or edition,
            )
            index.add(chart)
    for lost in dropped:
        constant = parse_constant(lost["constant"]) or parse_constant(lost["level"])
        if constant <= 0 or index.get((lost["title"], lost["type"], lost["difficulty"])) is not None:
            continue
        index.add(ChartRef(title=lost["title"], chart_type=lost["type"], difficulty=lost["difficulty"], constant=constant, level=lost["level"],
                           notes=lost["notes"], genre=lost["genre"], artist=lost["artist"], cover=lost["cover"], version=version_major(lost["version"]),
                           intl=False, listed_intl=False, regions="", deleted=True, bpm=float(lost["bpm"] or 0), edition=lost["version"]))
    return index


# one built index per region, with and without the removed charts, as (songs_data, dxrating copy, index), rebuilt when either source is replaced
_built: Dict[Tuple[Optional[str], bool], Tuple[Any, Any, ChartIndex]] = {}
_built_lock = threading.Lock()


def chart_index_for(songs_data: Dict[str, Dict[str, Any]], region: Optional[str] = None, removed: bool = False) -> ChartIndex:
    """``build_chart_index``, built once and handed out as a copy per player.

    An index is about six megabytes, and every analysis used to build its own. The copy shares the
    charts and the tables, which nothing changes once built, and keeps what is the player's own:
    the version they are on, and a stamp of its own so nothing memoised against one player's
    index answers for another's.

    :param songs_data: The otoge-db song table, keyed by title.
    :type songs_data: Dict[str, Dict[str, Any]]
    :param region: ``"intl"``, ``"jp"`` or ``"cn"``.
    :type region: Optional[str]
    :param removed: As :func:`build_chart_index` takes it.
    :type removed: bool
    :rtype: ChartIndex
    """
    try:
        from rasmai.scraping import dxdata
        known = dxdata.cached()
    except Exception:
        known = None
    with _built_lock:
        held = _built.get((region, removed))
        if held is None or held[0] is not songs_data or held[1] is not known:
            index = build_chart_index(songs_data, region=region, removed=removed)
            index._charts()             # the flat list too, built once rather than once per copy
            held = _built[region, removed] = (songs_data, known, index)
    mine = copy.copy(held[2])
    mine.stamp = next(_stamps)
    return mine


def level_floor(level: Optional[str]) -> float:
    """The lowest constant a displayed level covers.

    :param level: A displayed level such as ``"13"`` or ``"13+"``.
    :type level: Optional[str]
    :returns: The lowest constant the level covers, or 0.0 when it is not a level.
    :rtype: float
    """
    span = level_range(level)
    return span[0] if span else 0.0

def constant_span(text: Optional[str]) -> Optional[Tuple[float, float]]:
    """The constants a typed filter covers: a level (``13+``), one constant (``13.2``) or a range (``13.0-13.4``).

    :param text: What the player typed.
    :type text: Optional[str]
    :returns: ``(lowest, highest)`` constant, or ``None`` when the text is none of those.
    :rtype: Optional[Tuple[float, float]]
    """
    raw = str(text or "").strip().replace("～", "-").replace("〜", "-").replace("–", "-").replace("to", "-")
    if not raw:
        return None
    span = level_range(raw)
    if span:
        return span
    match = re.fullmatch(r"(\d{1,2}(?:\.\d)?)\s*-\s*(\d{1,2}(?:\.\d)?)", raw)
    if match:
        low, high = sorted((float(match.group(1)), float(match.group(2))))
        return (low - 1e-6, high + 1e-6)
    match = re.fullmatch(r"\d{1,2}\.\d", raw)
    if match:
        constant = float(raw)
        return (constant - 0.05, constant + 0.05)
    return None


def describe_span(text: Optional[str]) -> str:
    """How a filter reads back to the player: ``level 13+``, ``constant 13.2`` or ``constants 13.0 to 13.4``.

    :param text: What the player typed.
    :type text: Optional[str]
    :rtype: str
    """
    raw = str(text or "").strip()
    if not raw or constant_span(raw) is None:
        return ""
    if level_range(raw):
        return f"level {raw}"
    if re.fullmatch(r"\d{1,2}\.\d", raw):
        return f"constant {raw}"
    low, high = constant_span(raw)
    return f"constants {low + 1e-6:.1f} to {high - 1e-6:.1f}"


def level_range(level: Optional[str]) -> Optional[Tuple[float, float]]:
    """The constants a displayed level spans: 13 is 13.0 to 13.5, 13+ is 13.6 to 13.9; None for anything that is not a level.

    Every chart in the database agrees on this split, so a 13.6 belongs to 13+ and never to 13. The
    game only splits a level in two from 7 upward, so a level 6 covers 6.0 to 6.9 on its own.

    :param level: A displayed level such as ``"13"`` or ``"13+"``.
    :type level: Optional[str]
    :returns: ``(lowest, highest)`` constant, or ``None`` when it is not a level.
    :rtype: Optional[Tuple[float, float]]
    """
    match = re.fullmatch(r"(\d{1,2})(\+?)", str(level or "").strip())
    if not match:
        return None
    base, plus = int(match.group(1)), bool(match.group(2))
    if not 1 <= base <= 15:
        return None
    if base < 7:
        return None if plus else (float(base), base + 0.9)
    return (base + 0.6, base + 0.9) if plus else (float(base), base + 0.5)
