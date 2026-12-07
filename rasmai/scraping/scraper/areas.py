from datetime import datetime
from typing import List, Dict, Optional, Any
import re
import logging

from rasmai.config import get_maimai_base_url
from rasmai.scraping.scraper.markup import attr, parse, select_one, text
from rasmai.scraping.scraper.session import cookie_jar_to_header
from rasmai.scraping.scraper.area_images import _period_bounds, cache_area_image

logger = logging.getLogger(__name__)


class AreaPages:
    """Reading the area travel map, its events and the ones that have ended."""

    def _parse_official_event_data(self, html: str, region: str) -> Dict[str, Any]:
        tree = parse(html)
        base_url = get_maimai_base_url(region)

        def parse_period(period_str: Optional[str]) -> Optional[List[int]]:
            if not period_str:
                return None
            # the label reads "Event period：" on the international site and differently on Japan's; the
            # dates themselves are written the same way on both, so only they are matched
            match = re.search(
                r"(?P<sy>\d{4})/(?P<sm>\d{2})/(?P<sd>\d{2})\s+(?P<sh>\d{2}):(?P<smin>\d{2})～(?P<ey>\d{4})/(?P<em>\d{2})/(?P<ed>\d{2})\s+(?P<eh>\d{2}):(?P<emin>\d{2})",
                period_str,
            )
            if not match:
                return None
            start = datetime.fromisoformat(f"{match.group('sy')}-{match.group('sm')}-{match.group('sd')}T{match.group('sh')}:{match.group('smin')}:00+09:00")
            end = datetime.fromisoformat(f"{match.group('ey')}-{match.group('em')}-{match.group('ed')}T{match.group('eh')}:{match.group('emin')}:00+09:00")
            return [int(start.timestamp() * 1000), int(end.timestamp() * 1000)]

        area_events: List[Dict[str, Any]] = []
        for block in tree.css(".m_10.m_t_0.f_0"):
            name_element = select_one(block, ".map_name_block_inner")
            basic_block = select_one(block, ".basic_block")
            image_element = select_one(block, "img.w_180")
            if not name_element or not basic_block or not image_element:
                continue

            image_src = attr(image_element, "src")
            image_url = image_src if image_src.startswith("http") else f"{base_url}{image_src}"
            # the small line under the distance: "NEXT REWARD <n> Km" while travelling, "--" once every reward is
            # taken, a first-play gift note before the first play, and nothing at all on the area being travelled
            # when the site shows its running total instead
            note_element = select_one(block, ".f_11")
            reward_element = select_one(note_element, ".f_14") if note_element else None
            reward_text = text(reward_element, " ") if reward_element else ""
            state = "in_progress"
            next_reward_distance: Optional[int] = None
            if note_element is not None and reward_element is None:
                state = "not_started"
            elif reward_text == "--":
                state = "completed"
            elif reward_element is not None:
                digits = re.sub(r"[^\d]", "", reward_text)
                next_reward_distance = int(digits) if digits else None    # 0 means a reward is waiting at this distance

            area_events.append({
                "name": text(name_element, " "),
                "currentDistance": int(re.sub(r"[^\d]", "", text(basic_block, " ")) or "0"),
                "nextRewardDistance": next_reward_distance,
                "state": state,
                "imageUrl": image_url,
            })

        event_area_events: List[Dict[str, Any]] = []
        for block in tree.css(".eventmap_container"):
            name_element = select_one(block, ".map_name_block_inner")
            basic_block = select_one(block, ".basic_block")
            image_element = select_one(block, "img.w_180")
            if not name_element or not basic_block or not image_element:
                continue

            image_src = attr(image_element, "src")
            image_url = image_src if image_src.startswith("http") else f"{base_url}{image_src}"
            # the small line under the distance: "NEXT REWARD <n> Km" while travelling, "--" once every reward is
            # taken, a first-play gift note before the first play, and nothing at all on the area being travelled
            # when the site shows its running total instead
            note_element = select_one(block, ".f_11")
            reward_element = select_one(note_element, ".f_14") if note_element else None
            reward_text = text(reward_element, " ") if reward_element else ""
            state = "in_progress"
            next_reward_distance: Optional[int] = None
            if note_element is not None and reward_element is None:
                state = "not_started"
            elif reward_text == "--":
                state = "completed"
            elif reward_element is not None:
                digits = re.sub(r"[^\d]", "", reward_text)
                next_reward_distance = int(digits) if digits else None    # 0 means a reward is waiting at this distance

            period_element = select_one(block, ".t_r.f_11.white")
            event_period = parse_period(text(period_element, " ") if period_element else None)

            event_area_events.append({
                "name": text(name_element, " "),
                "currentDistance": int(re.sub(r"[^\d]", "", text(basic_block, " ")) or "0"),
                "nextRewardDistance": next_reward_distance,
                "state": state,
                "imageUrl": image_url,
                "eventPeriod": event_period,
            })

        return {"areaEvents": area_events, "eventAreaEvents": event_area_events}

    def _parse_official_ended_events(self, html: str, region: str) -> List[Dict[str, Any]]:
        """The Event Area Ended page: each past event's name, its dates and its banner; the site keeps no distance for them.

        :param html: The page source to read.
        :type html: str
        :param region: ``"intl"``, ``"jp"`` or ``"cn"``.
        :type region: str
        :rtype: List[Dict[str, Any]]
        """
        tree = parse(html)
        base_url = get_maimai_base_url(region)
        ended: List[Dict[str, Any]] = []
        for name_element in tree.css(".map_name_block_s_inner"):
            block = name_element.parent.parent if name_element.parent else None      # the .w_250 column beside the banner
            if block is None:
                continue
            name = text(name_element, " ")
            if not name:
                continue
            period = _period_bounds(text(block, " "))
            banner = block.prev
            while banner is not None and banner.tag != "img":
                banner = banner.prev
            image_src = attr(banner, "src").strip() if banner else ""
            image_url = image_src if image_src.startswith("http") else (f"{base_url}{image_src}" if image_src else "")
            ended.append({"name": name, "eventPeriod": period, "imageUrl": image_url, "state": "ended"})
        return ended

    def fetch_official_areas(self, region: str = "intl") -> Dict[str, Any]:
        """The three map pages with the current session: every area and event area with its distance and state, and the events that ended.

        :param region: ``"intl"``, ``"jp"`` or ``"cn"``.
        :type region: str
        :rtype: Dict[str, Any]
        """
        session = getattr(self, "_official_session", None)
        if session is None:
            raise ValueError("Not signed in")
        base_url = get_maimai_base_url(region)
        referer = f"{base_url}/maimai-mobile/"
        area_html = self._fetch_official_html(session, f"{base_url}/maimai-mobile/map/", referer)
        event_area_html = self._fetch_official_html(session, f"{base_url}/maimai-mobile/map/eventMap/", referer)
        events_data = self._parse_official_event_data(area_html, region)
        events_data["eventAreaEvents"] = self._parse_official_event_data(event_area_html, region).get("eventAreaEvents", [])
        try:
            ended_html = self._fetch_official_html(session, f"{base_url}/maimai-mobile/map/eventMapLog/", referer)
            events_data["endedEvents"] = self._parse_official_ended_events(ended_html, region)
        except Exception as error:
            logger.info(f"Ended events page not read: {error}")
            events_data["endedEvents"] = []
        cookies = getattr(self, "_official_cookie_header", "") or cookie_jar_to_header(session)
        for event in events_data["areaEvents"] + events_data["eventAreaEvents"] + events_data["endedEvents"]:
            event["imageKey"] = cache_area_image(str(event.get("imageUrl") or ""), cookies)
        self.events_data = events_data
        self.events_read_at = datetime.now()
        return events_data
