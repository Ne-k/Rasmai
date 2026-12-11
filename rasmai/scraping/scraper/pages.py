from datetime import datetime
from typing import List, Dict, Optional, Any, Set, Tuple
import re
import requests
import unicodedata
import logging
from urllib.parse import urlparse

from rasmai.config import get_maimai_base_url
from rasmai.scraping.otoge.search import search_song
from rasmai.scraping.scraper.markup import attr, parse, select, select_one, text
from rasmai.scraping.scraper.session import SessionRejected, SignedOutMidRead
from rasmai.engine.analysis import calculate_rating, loose_title
from rasmai.storage.models import SongInfo

logger = logging.getLogger(__name__)


class ScorePages:
    """Reading the score lists and the song pages of maimai DX NET."""

    def _normalize_official_song_name(self, text: str) -> str:
        normalized = unicodedata.normalize("NFKC", text or "").replace("\u3000", " ")
        cleaned = re.sub(r"[◆☆★♪♡♢•·−\s]", "", normalized).strip()
        # the song whose whole title is one ideographic space keeps that as its name, as the database does
        return cleaned or ("　" if text and not text.strip() else "")

    def _music_type_from_icon(self, icon_src: Optional[str], difficulty_number: int) -> str:
        if difficulty_number == 10:
            return "dx"
        if not icon_src:
            return "std"
        if "music_dx.png" in icon_src:
            return "dx"
        if "music_standard.png" in icon_src:
            return "std"
        return "std"

    def _fetch_official_html(self, session: requests.Session, url: str, referer: str) -> str:
        response = session.get(
            url,
            headers={"Referer": referer},
            allow_redirects=False,
            timeout=30,
        )
        if response.status_code != 200:
            location = response.headers.get("Location", "")
            # maimai sends every dead session to the same error page part way through a read: signing
            # in elsewhere ends this one. Naming it lets the command say what to do instead of showing a 302.
            if "/maimai-mobile/error" in location and urlparse(url).hostname == urlparse(get_maimai_base_url("jp")).hostname:
                # Japan signs in afresh from the stored SEGA ID on every read, so being signed out part way
                # (the player opening the site on their phone, say) says nothing about the password. Treated
                # as a lost session it marked the account expired, stopped its reads and started the
                # deletion clock on a sign-in that still worked; as a passing failure the next read retries.
                raise SignedOutMidRead("maimaidx.jp signed this read out part way through, usually because the account was "
                                       "opened somewhere else at the same moment. Try again in a few minutes.")
            if "/maimai-mobile/error" in location:
                raise SessionRejected(
                    "maimai DX NET signed this session out part way through the read. That usually means the "
                    "account was opened somewhere else. Run /login to link again.")
            suffix = f" -> {location}" if location else ""
            raise ValueError(f"Failed to fetch official page: HTTP {response.status_code}{suffix}")
        return response.text

    def _listed_official_charts(self, html: str, difficulty_number: int) -> Tuple[Set[Tuple[str, str, str]], int]:
        """Every chart a score list shows, played or not, as (loose title, type, difficulty), and how many of them are unplayed.

        The list holds the songs this player can pick: one still behind an area, a ticket or an event is not on it yet. The
        unplayed count is what says the list shows songs without a score at all, which is what makes a missing one mean locked.

        :rtype: Tuple[Set[Tuple[str, str, str]], int]
        """
        difficulty = {0: "basic", 1: "advanced", 2: "expert", 3: "master", 4: "remaster"}.get(difficulty_number)
        if difficulty is None:
            return set(), 0
        tree = parse(html)
        listed: Set[Tuple[str, str, str]] = set()
        unplayed = 0
        for block in tree.css(f".music_{difficulty}_score_back"):
            name_element = select_one(block, ".music_name_block")
            title = loose_title(text(name_element, " ")) if name_element else ""
            if not title:
                continue
            parent = block.parent if block.parent else block
            icon_element = select_one(parent, "img.music_kind_icon")
            listed.add((title, self._music_type_from_icon(attr(icon_element, "src") if icon_element else "", difficulty_number), difficulty))
            if not re.search(r"\d+\.?\d*%", " ".join(text(b, " ") for b in select(block, ".music_score_block"))):
                unplayed += 1
        return listed, unplayed

    def _parse_official_score_page(self, html: str, difficulty_number: int) -> List[SongInfo]:
        tree = parse(html)
        selector_map = {
            0: ".music_basic_score_back",
            1: ".music_advanced_score_back",
            2: ".music_expert_score_back",
            3: ".music_master_score_back",
            4: ".music_remaster_score_back",
            10: ".music_utage_score_back",
        }
        selector = selector_map.get(difficulty_number)
        if not selector:
            return []

        songs: List[SongInfo] = []
        for block in tree.css(selector):
            score_blocks = select(block, ".music_score_block")
            if not score_blocks:
                continue

            parent = block.parent if block.parent else block
            icon_element = select_one(parent, "img.music_kind_icon") if parent else None
            icon_src = attr(icon_element, "src") if icon_element else ""
            music_type = self._music_type_from_icon(icon_src, difficulty_number)

            name_element = select_one(block, ".music_name_block")
            level_element = select_one(block, ".music_lv_block")
            if not name_element or not level_element or len(score_blocks) < 2:
                continue

            achievement_match = re.search(r"(\d+\.?\d*)%", text(score_blocks[0], " "))
            dx_match = re.search(r"([\d,]+)\s*/\s*[\d,]+", text(score_blocks[1], " "))
            if not achievement_match or not dx_match:
                continue

            fs = "none"
            fc = "none"
            h30_elements = select(block, ".h_30")
            if len(h30_elements) >= 1:
                fs_src = attr(h30_elements[0], "src")
                if "fdxp.png" in fs_src:
                    fs = "fdx+"
                elif "fdx.png" in fs_src:
                    fs = "fdx"
                elif "fsp.png" in fs_src:
                    fs = "fs+"
                elif "fs.png" in fs_src:
                    fs = "fs"
                elif "sync.png" in fs_src:
                    fs = "sync"
            if len(h30_elements) >= 2:
                fc_src = attr(h30_elements[1], "src")
                if "app.png" in fc_src:
                    fc = "ap+"
                elif "ap.png" in fc_src:
                    fc = "ap"
                elif "fcp.png" in fc_src:
                    fc = "fc+"
                elif "fc.png" in fc_src:
                    fc = "fc"

            difficulty_name = {
                0: "basic",
                1: "advanced",
                2: "expert",
                3: "master",
                4: "remaster",
                10: "utage",
            }.get(difficulty_number, "basic")

            idx_input = select_one(block, "input[name='idx']") or (select_one(parent, "input[name='idx']") if parent else None)
            official_idx = attr(idx_input, "value").strip() if idx_input else ""

            level_text = text(level_element, " ")
            level_match = re.search(r"(\d+\.?\d*)", level_text)
            level_value = float(level_match.group(1)) if level_match else float(difficulty_number)

            accuracy_percent = float(achievement_match.group(1))

            song = SongInfo(
                rank=0,
                name=self._normalize_official_song_name(text(name_element, " ")),
                genre="",
                difficulty=level_value,
                accuracy=accuracy_percent,
                rating=calculate_rating(level_value, accuracy_percent),
                fc_status=fc.upper(),
                is_new=False,
                potential_gains={},
                level=level_text,
                difficulty_type=difficulty_name,
                chart_type=music_type,
                dx_score=int(dx_match.group(1).replace(",", "")),
                fs_status=fs.upper(),
                official_idx=official_idx,
            )

            if song.name:
                try:
                    extra_data = search_song(self.otoge_db, song.name)
                    if extra_data:
                        song.artist = extra_data.get("artist", song.artist)
                        cover = extra_data.get("cover", "")
                        if cover:
                            if "/" in cover:
                                cover = cover.split("/")[-1]
                            if "?" in cover:
                                cover = cover.split("?")[0]
                            song.cover_url = cover
                except Exception as error:
                    logger.debug(f"Failed to enrich song '{song.name}' from cache: {error}")

            songs.append(song)

        return songs

    def _parse_official_recent_songs(self, html: str, region: str) -> List[Dict[str, Any]]:
        tree = parse(html)
        recent_songs: List[Dict[str, Any]] = []

        for record in tree.css(".p_10.t_l.f_0.v_b"):
            track_text = select_one(record, ".sub_title > .red")
            track_match = re.search(r"(?:TRACK|曲目)\s*(\d+)", text(track_text, " ") if track_text else "", re.I)
            if not track_match:
                continue

            time_text_elem = select_one(record, ".sub_title > .v_b:not(.red)")
            time_match = re.search(r"(\d{4})/(\d{2})/(\d{2})\s+(\d{2}):(\d{2})", text(time_text_elem, " ") if time_text_elem else "")
            if not time_match:
                continue

            year, month, day, hour, minute = time_match.groups()
            try:
                played_at = datetime.fromisoformat(f"{year}-{month}-{day}T{hour}:{minute}:00+09:00")
            except ValueError:      # digits in the right places that are no date, such as month 13
                continue

            level_element = select_one(record, ".music_lv_back")
            level = text(level_element, " ") if level_element else ""

            diff_img = select_one(record, "img.playlog_diff")
            diff_img_src = attr(diff_img, "src") if diff_img else ""
            difficulty_number = 0
            difficulty = "basic"
            if "utage" in diff_img_src:
                difficulty_number = 10
                difficulty = "utage"
            elif "remaster" in diff_img_src:
                difficulty_number = 4
                difficulty = "remaster"
            elif "master" in diff_img_src:
                difficulty_number = 3
                difficulty = "master"
            elif "expert" in diff_img_src:
                difficulty_number = 2
                difficulty = "expert"
            elif "advanced" in diff_img_src:
                difficulty_number = 1
                difficulty = "advanced"

            basic_block = select_one(record, ".basic_block")
            song_name = ""
            if basic_block:
                for node in basic_block.iter(include_text=True):
                    if node.is_text_node and node.text_content.strip():
                        song_name = node.text_content.strip()
                song_name = self._normalize_official_song_name(song_name)
            if not song_name:
                continue

            # rendered as 92<span>.6173%</span>, so the pieces must be joined without a separator
            achievement_element = select_one(record, ".playlog_achievement_txt")
            achievement_text = text(achievement_element, "") if achievement_element else ""
            achievement_match = re.search(r"(\d+\.?\d*)%", achievement_text)
            if not achievement_match:
                continue

            dx_score_element = select_one(record, ".playlog_score_block > .f_15")
            dx_score_text = text(dx_score_element, " ") if dx_score_element else ""
            dx_score_match = re.search(r"(\d+(?:,\d+)?)\s*/\s*(\d+(?:,\d+)?)", dx_score_text)
            if not dx_score_match:
                continue

            result_images = select(record, ".playlog_result_innerblock > img")
            fc = "NONE"
            fs = "NONE"
            if result_images:
                fc_src = attr(result_images[0], "src")
                if "appplus.png" in fc_src or "app.png" in fc_src:
                    fc = "AP+"
                elif "ap.png" in fc_src:
                    fc = "AP"
                elif "fcplus.png" in fc_src or "fcp.png" in fc_src:
                    fc = "FC+"
                elif "fc.png" in fc_src:
                    fc = "FC"
            if len(result_images) > 1:
                fs_src = attr(result_images[1], "src")
                if "fsdplus.png" in fs_src:
                    fs = "FDX+"
                elif "fsd.png" in fs_src:
                    fs = "FDX"
                elif "fsplus.png" in fs_src or "fsp.png" in fs_src:
                    fs = "FS+"
                elif "fs.png" in fs_src:
                    fs = "FS"
                elif "sync.png" in fs_src:
                    fs = "SYNC"

            music_kind_icon = select_one(record, "img.playlog_music_kind_icon")
            music_type = "dx" if difficulty == "utage" else self._music_type_from_icon(attr(music_kind_icon, "src") if music_kind_icon else "", difficulty_number)

            idx_input = select_one(record, "input[name='idx']")
            idx = attr(idx_input, "value") if idx_input else ""
            if not idx:
                continue

            recent_songs.append({
                "songName": song_name,
                "level": level,
                "musicType": music_type,
                "difficulty": difficulty,
                "difficultyNumber": difficulty_number,
                "achievement": round(float(achievement_match.group(1)) * 10000),
                "dxScore": int(dx_score_match.group(1).replace(",", "")),
                "maxDxScore": int(dx_score_match.group(2).replace(",", "")),
                "fc": fc,
                "fs": fs,
                "track": int(track_match.group(1)),
                "playedAt": played_at,
                "idx": idx,
            })

        return recent_songs

    def _parse_official_albums(self, html: str, region: str) -> List[Dict[str, Any]]:
        tree = parse(html)
        albums: List[Dict[str, Any]] = []
        base_url = get_maimai_base_url(region)

        for block in tree.css(".m_10.p_5.f_0"):
            song_name_block = select_one(block, ".black_block")
            if not song_name_block:
                continue

            diff_element = select_one(block, ".p_r")
            diff_class_str = attr(diff_element, "class") if diff_element else ""
            difficulty = "basic"
            if "utage" in diff_class_str:
                difficulty = "utage"
            elif "remaster" in diff_class_str:
                difficulty = "remaster"
            elif "master" in diff_class_str:
                difficulty = "master"
            elif "expert" in diff_class_str:
                difficulty = "expert"
            elif "advanced" in diff_class_str:
                difficulty = "advanced"

            music_kind_icon = select_one(block, ".music_kind_icon")
            music_type = "dx" if difficulty == "utage" else self._music_type_from_icon(attr(music_kind_icon, "src") if music_kind_icon else "", 0)

            block_info = select_one(block, ".block_info")
            taken_at_text = text(block_info, " ") if block_info else ""
            taken_at_match = re.search(r"(\d{4})/(\d{2})/(\d{2})\s+(\d{2}):(\d{2})", taken_at_text)
            if not taken_at_match:
                continue
            year, month, day, hour, minute = taken_at_match.groups()
            try:
                taken_at = datetime.fromisoformat(f"{year}-{month}-{day}T{hour}:{minute}:00+09:00")
            except ValueError:
                continue

            image_element = select_one(block, "img.w_430")
            image_url = ""
            if image_element and attr(image_element, "src"):
                image_src = attr(image_element, "src")
                image_url = image_src if image_src.startswith("http") else f"{base_url}{image_src}"
            if not image_url:
                continue

            venue_block = select_one(block, ".see_through_block")
            venue = text(venue_block, " ") if venue_block else None

            albums.append({
                "songName": self._normalize_official_song_name(text(song_name_block, " ")),
                "musicType": music_type,
                "difficulty": difficulty,
                "takenAt": taken_at,
                "imageUrl": image_url,
                "venue": venue,
            })

        return albums

    def _parse_hidden_official_songs(self, html: str, all_songs_data: Dict[int, List[SongInfo]]) -> List[Dict[str, Any]]:
        tree = parse(html)
        hidden_songs: List[Dict[str, Any]] = []
        selector_map = {
            0: ".music_basic_score_back",
            1: ".music_advanced_score_back",
            2: ".music_expert_score_back",
            3: ".music_master_score_back",
            4: ".music_remaster_score_back",
        }

        for difficulty_number, selector in selector_map.items():
            for block in tree.css(selector):
                name_element = select_one(block, ".music_name_block")
                icon_element = select_one(block, "img.music_kind_icon")
                score_blocks = select(block, ".music_score_block")
                if not name_element or not icon_element or not score_blocks:
                    continue
                song_name = self._normalize_official_song_name(text(name_element, " "))
                if any(song.name == song_name for song in all_songs_data.get(difficulty_number, [])):
                    continue
                achievement_match = re.search(r"(\d+\.?\d*)%", text(score_blocks[0], " "))
                if not achievement_match:
                    continue
                hidden_accuracy = float(achievement_match.group(1))
                hidden_idx_input = select_one(block, "input[name='idx']") or (
                    select_one(block.parent, "input[name='idx']") if block.parent else None
                )
                hidden_songs.append({
                    "difficultyNumber": difficulty_number,
                    "song": SongInfo(
                        rank=0,
                        name=song_name,
                        genre="",
                        difficulty=float(difficulty_number),
                        accuracy=hidden_accuracy,
                        rating=0,
                        fc_status="",
                        is_new=False,
                        potential_gains={},
                        level={0: "BASIC", 1: "ADVANCED", 2: "EXPERT", 3: "MASTER", 4: "Re:MASTER"}.get(difficulty_number, "MASTER"),
                        difficulty_type={0: "basic", 1: "advanced", 2: "expert", 3: "master", 4: "remaster"}.get(difficulty_number, "basic"),
                        chart_type=self._music_type_from_icon(attr(icon_element, "src"), difficulty_number),
                        official_idx=attr(hidden_idx_input, "value").strip() if hidden_idx_input else "",
                    ),
                })

        return hidden_songs
