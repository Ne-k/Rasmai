from datetime import datetime
from typing import FrozenSet, List, Dict, Optional, Set, Tuple, Any
import logging

from rasmai.engine.analysis import ChartIndex, PlayProfile, ScoredCandidate
from rasmai.engine import analysis
from rasmai.engine import insights
from rasmai.config import get_maimai_base_url
from rasmai.storage.models import PlayerInfo, Recommendation, SongInfo
from rasmai.scraping.otoge import CachedOtogeDB
from rasmai.scraping.scraper.session import SessionRejected, download_image_base64
from rasmai.scraping.scraper.areas import AreaPages
from rasmai.scraping.scraper.nameplates import cache_nameplate
from rasmai.scraping.scraper.profile import ProfilePages
from rasmai.scraping.scraper.pages import ScorePages
from rasmai.scraping.scraper.plays import PlaylogPages

logger = logging.getLogger(__name__)


class MaimaiRatingAnalyzer(ScorePages, AreaPages, PlaylogPages, ProfilePages):
    def __init__(self):
        self.player = PlayerInfo()
        self.songs: List[SongInfo] = []
        self.recommendations: List[Recommendation] = []
        # the weekly refresh runs from the bot's own upkeep, never inside the request that happens to come first
        self.otoge_db = CachedOtogeDB()
        self.jacket_path = str(self.otoge_db.jacket_dir) + "/"
        self._chart_index: Optional[ChartIndex] = None
        # the charts this player's song list on maimai DX NET showed, from a fresh read; None when there is none, or when the
        # list showed no unplayed song, so a missing chart cannot be told apart from one the list never shows
        self.listed_charts: Optional[Set[Tuple[str, str, str]]] = None
        self.stored_unlisted: FrozenSet[Tuple[str, str, str]] = frozenset()     # what an earlier read found locked, from the stored copy
        self.stored_also_here: FrozenSet[Tuple[str, str, str]] = frozenset()    # and what it showed that the region flags rule out
        self.recent_songs: List[Dict[str, Any]] = []
        self.play_profile: Optional[PlayProfile] = None
        self.best50 = None
        self.current_version: int = 0
        self.analysis_summary: Dict[str, Any] = {}
        self.plan: Optional[analysis.Plan] = None
        self.play_counts: Dict[Tuple[str, str, str], int] = {}
        self.recorded_plays: List[Dict[str, Any]] = []     # stored plays with the best held before each, for calibration
        self.judgements: List[Dict[str, Any]] = []        # stored judgement pages, for the note-type traits
        # judgement pages already read, by play id: a read reuses them and adds the ones it fetches, so the background store skips a second fetch
        self.stored_details: Dict[str, Dict[str, Any]] = {}
        self.events_data: Dict[str, Any] = {"areaEvents": [], "eventAreaEvents": []}   # the map pages, as last read
        self.events_read_at: Optional[datetime] = None
        self.plan_stretch: bool = False
        self.region: str = "intl"
        self.user_id: str = ""      # whose account this is, so a per-player beta can be looked up
        self.challenge: str = "balanced"

    @property
    def chart_index(self) -> ChartIndex:
        if self._chart_index is None:
            self._chart_index = analysis.chart_index_for(self.otoge_db.songs_for(getattr(self, "region", None)), region=getattr(self, "region", None))
        index = self._chart_index
        # a fresh read's whole list, or else what the last one found missing; kept in step however late either is set,
        # and rebuilt only when one of them is replaced, since this is read in every loop over the charts
        source = (id(self.listed_charts), id(self.stored_unlisted), id(self.stored_also_here))
        if getattr(index, "_listed_from", None) != source:
            index.listed = frozenset(self.listed_charts) if self.listed_charts is not None else None
            index.unlisted = self.stored_unlisted if self.listed_charts is None else frozenset()
            index.also_here = self.stored_also_here if self.listed_charts is None else frozenset()
            index._listed_from = source
        return index

    def fetch_official_maimai_snapshot(self, token: str, region: str = "intl", on_progress=None) -> Dict[str, Any]:
        """Everything the analysis needs from maimai DX NET, reporting each stage to `on_progress`.

        :param token: The saved maimai session.
        :type token: str
        :param region: ``"intl"``, ``"jp"`` or ``"cn"``.
        :type region: str
        :param on_progress: Called as each stage finishes.
        :rtype: Dict[str, Any]
        """
        tell = on_progress or (lambda *args, **kwargs: None)
        self.region = region
        self._chart_index = None
        tell("login", 0, 1)
        player = self.fetch_official_player_profile(token, region)
        tell("login", 1, 1, detail=f"Signed in as {player.name}")
        session = getattr(self, "_official_session", None)
        if session is None:
            raise ValueError("Official session was not preserved after login")

        base_url = get_maimai_base_url(region)
        referer = f"{base_url}/maimai-mobile/"
        player_data_html = self._fetch_official_html(session, f"{base_url}/maimai-mobile/playerData/", referer)
        player, _ = self._parse_official_player_info(player_data_html, region)
        player.region = region
        if getattr(self, "_official_cookie_header", ""):
            player.avatar_base64 = download_image_base64(player.icon_url, self._official_cookie_header)
        player.nameplate_url = player.nameplate_url or self._read_nameplate(session, region)
        # cached now, while the session is at hand, in case the picture wants it
        cache_nameplate(player.nameplate_url, getattr(self, "_official_cookie_header", ""))

        all_songs_data: Dict[int, List[SongInfo]] = {}
        difficulties = [0, 1, 2, 3, 4, 10]
        listed: Set[Tuple[str, str, str]] = set()
        unplayed = 0
        tell("scores", 0, len(difficulties))
        for number, difficulty in enumerate(difficulties, 1):
            songs_html = self._fetch_official_html(session, f"{base_url}/maimai-mobile/record/musicGenre/search/?genre=99&diff={difficulty}", referer)
            tell("scores", number, len(difficulties))
            all_songs_data[difficulty] = self._parse_official_score_page(songs_html, difficulty)
            shown, empty = self._listed_official_charts(songs_html, difficulty)
            listed |= shown
            unplayed += empty
        if region == "intl":
            try:
                hidden_html = self._fetch_official_html(session, f"{base_url}/maimai-mobile/home/ratingTargetMusic/", referer)
                hidden_songs = self._parse_hidden_official_songs(hidden_html, all_songs_data)
                for hidden_song in hidden_songs:
                    all_songs_data.setdefault(hidden_song["difficultyNumber"], []).append(hidden_song["song"])
                    song = hidden_song["song"]
                    listed.add((analysis.loose_title(song.name), (song.chart_type or "std").lower(), (song.difficulty_type or "").lower()))
            except Exception as error:
                logger.warning(f"Failed to fetch hidden songs data: {error}")

        # a song this player cannot pick yet is missing from their list, which databases of the whole game cannot know;
        # trusted only when the list shows unplayed songs too, or every chart they never played would read as locked.
        # Set once, complete: the index copies it the first time it is read
        self.listed_charts = listed if unplayed else None

        tell("recent", 0, 1)
        recent_html = self._fetch_official_html(session, f"{base_url}/maimai-mobile/record/", referer)
        recent_songs_data = self._parse_official_recent_songs(recent_html, region)
        self.enrich_recent_play_judgements(recent_songs_data, region)
        tell("recent", 1, 1, detail=f"{len(recent_songs_data)} recent plays")
        tell("extras", 0, 1)

        # the photo album is a nicety: a page the site will not show must not cost the whole read
        try:
            album_html = self._fetch_official_html(session, f"{base_url}/maimai-mobile/playerData/photo/", referer)
            album_data = self._parse_official_albums(album_html, region)
        except SessionRejected:
            raise
        except Exception as error:
            logger.warning(f"Photo album not read: {error}")
            album_data = []

        events_data: Dict[str, Any] = {"areaEvents": [], "eventAreaEvents": []}
        try:
            events_data = self.fetch_official_areas(region)
        except Exception as error:
            logger.warning(f"Failed to fetch official event data: {error}")

        tell("extras", 1, 1)
        flattened_songs: List[SongInfo] = []
        for difficulty in [0, 1, 2, 3, 4, 10]:
            flattened_songs.extend(all_songs_data.get(difficulty, []))

        snapshot = {
            "player": player,
            "allSongsData": all_songs_data,
            "recentSongsData": recent_songs_data,
            "albumData": album_data,
            "eventsData": events_data,
            "songs": flattened_songs,
            "cookies": getattr(self, "_official_cookie_header", ""),
            "region": region,
        }
        return snapshot

    def _read_taste(self, candidates: List[ScoredCandidate], chart_index: ChartIndex) -> Dict[Tuple[str, str, str], float]:
        """What the pattern-fit reading makes of these picks; empty for anyone who has not switched it on.

        :rtype: Dict[Tuple[str, str, str], float]
        """
        if not self.user_id:
            return {}
        try:
            from rasmai.web.dashboard.beta import wants
            from rasmai.engine.analysis.picks.model import SHORTLIST_READ
            from rasmai.engine.insights import pattern_fit
            from rasmai.engine.insights.tags import chart_traits
        except Exception:
            return {}
        if not wants(self.user_id, "patterns"):
            return {}

        rows = []
        for candidate in candidates[:SHORTLIST_READ]:
            key = (candidate.title.casefold(), candidate.chart_type, candidate.difficulty_type)
            chart = chart_index.get(key)
            try:
                traits = chart_traits(chart) if chart else []
            except Exception:
                traits = []
            rows.append({"key": key, "ref": chart, "title": candidate.title, "artist": candidate.artist,
                         "genre": candidate.genre, "level": candidate.level,
                         "difficulty": candidate.difficulty_type, "chart_type": candidate.chart_type,
                         "is_new": candidate.is_new, "traits": traits})

        try:
            return dict(pattern_fit.taste(self.play_profile, rows))
        except Exception as error:
            logger.exception(f"pattern fit could not weigh the shortlist: {error}")      # all local: a failure here is a bug
            return {}

    @staticmethod
    def _community() -> Dict[Tuple[str, str, str], float]:
        """How each chart plays for the people who have played it, for the first-run guesses; empty when the cohort cannot be read.

        :rtype: Dict[Tuple[str, str, str], float]
        """
        try:
            from rasmai.bot.state import cohort
            return cohort.offsets()
        except Exception:
            logger.exception("the cohort could not be read; first-run guesses go without the community's reading")
            return {}

    def build_profile(self) -> PlayProfile:
        """Measure how the player plays from the scores held, without ranking anything: the first half of an analysis.

        :rtype: PlayProfile
        """
        chart_index = self.chart_index
        self.current_version = analysis.detect_current_version(self.songs, chart_index)
        chart_index.current_version = self.current_version
        analysis.enrich_songs(self.songs, chart_index, self.current_version)

        self.play_profile = analysis.build_play_profile(
            self.songs, self.recent_songs, chart_index, self.current_version,
            play_counts=self.play_counts, recorded_plays=self.recorded_plays, judgements=self.judgements,
        )
        self.play_profile.community = self._community()
        return self.play_profile

    def generate_recommendations(self) -> Tuple[List[Recommendation], Dict]:
        """Rank what the player should play next.

        :rtype: Tuple[List[Recommendation], Dict]
        """
        self.build_profile()
        chart_index = self.chart_index
        self.best50 = analysis.build_best50(self.songs)
        # needs the pools, so it is filled once they exist rather than inside the profile build
        self.play_profile.habits = insights.play_habits(
            self.songs, self.recent_songs, chart_index, self.play_counts, self.best50,
            recorded_plays=self.recorded_plays, profile=self.play_profile)

        print(
            f"Analyzing {len(self.songs)} charts "
            f"(version {self.current_version}, best-50 {self.best50.total})..."
        )

        candidates = analysis.generate_recommendations(
            self.songs,
            self.play_profile,
            self.best50,
            chart_index,
            self.current_version,
        )
        # the shortlist decides which charts are worth reading, so the reading runs after a first
        # ranking and the list is ordered again with what it said
        taste = self._read_taste(candidates, chart_index)
        if taste:
            self.play_profile.taste = taste
            candidates = analysis.generate_recommendations(
                self.songs,
                self.play_profile,
                self.best50,
                chart_index,
                self.current_version,
            )
        self.analysis_summary = analysis.summarise(candidates, self.play_profile, self.best50)

        start_rating = int(getattr(self.player, "rating", 0) or 0) or self.best50.total
        self.plan = analysis.build_plan(
            self.songs, self.play_profile, self.best50, chart_index,
            self.current_version, start_rating=start_rating, stretch=self.plan_stretch,
        )

        recommendations = [self._candidate_to_recommendation(c) for c in candidates]
        print(f"Generated {len(recommendations)} behaviour-weighted recommendations")

        value_charts = {
            candidate.title: {
                "difficulty": candidate.constant,
                "reason": candidate.reason,
                "gain": candidate.rating_gain,
                "value_score": candidate.score,
            }
            for candidate in candidates
            if candidate.rating_gain > 0
        }

        self.recommendations = recommendations
        return recommendations, value_charts

    def _candidate_to_recommendation(self, candidate: ScoredCandidate) -> Recommendation:
        cover_url = candidate.cover
        if cover_url:
            cover_url = cover_url.split("/")[-1].split("?")[0]
        max_gain = analysis.calculate_rating(candidate.constant, 100.5) - candidate.current_rating
        accuracy_gap = max(0.01, candidate.target_accuracy - candidate.current_accuracy)
        effort = accuracy_gap * 20 + max(0.0, candidate.constant - 13.5) * 1.5
        if candidate.fc_status.upper() in ("FC", "FC+", "AP", "AP+"):
            effort *= 0.7
        estimated = any(
            getattr(s, "constant_estimated", False) and str(s.name).casefold() == candidate.title.casefold()
            and (s.chart_type or "std") == candidate.chart_type and str(s.difficulty_type).lower() == candidate.difficulty_type
            for s in self.songs
        )
        return Recommendation(
            estimated=estimated,
            song=candidate.title,
            difficulty=candidate.constant,
            current_accuracy=candidate.current_accuracy,
            target_accuracy=candidate.target_accuracy,
            current_rating=candidate.current_rating,
            target_rating=candidate.target_rating,
            potential_gain=candidate.rating_gain or candidate.chart_gain,
            max_possible_gain=max(max_gain, candidate.chart_gain),
            current_rank=candidate.current_rank,
            target_rank=candidate.target_rank,
            fc_status=candidate.fc_status,
            is_new=candidate.is_new,
            priority_score=candidate.score,
            effort_score=effort,
            efficiency=candidate.rating_gain / max(1.0, effort),
            is_value_chart=candidate.rating_gain > 0,
            value_chart_reason=candidate.reason,
            level=candidate.level,
            cover_url=cover_url,
            artist=candidate.artist,
            is_unplayed=candidate.is_unplayed,
            feasibility=candidate.feasibility,
            required_accuracy=candidate.required_accuracy,
            chart_type=candidate.chart_type,
            difficulty_type=candidate.difficulty_type,
            category=candidate.category,
            plays=candidate.plays,
            expected=candidate.expected,
        )
