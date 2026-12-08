import re
import time
import urllib.parse
from typing import Any, Dict, List, Optional

import requests

from server.services.ytmusic_service import is_russian_content


def is_russian_station(station: dict[str, Any]) -> bool:
    """Перевіряє, чи є радіостанція російською за країною, мовою, назвою, тегами або доменом."""
    if not isinstance(station, dict):
        return False

    countrycode = str(station.get("countrycode") or "").strip().upper()
    country = str(station.get("country") or "").strip().upper()
    if (
        countrycode in ("RU", "RUS", "RUSSIA")
        or country in ("RU", "RUS", "RUSSIA", "RUSSIAN FEDERATION", "THE RUSSIAN FEDERATION")
        or bool(re.search(r"\bRUSSIA\b", country))
        or is_russian_content(country)
    ):
        return True

    lang = str(station.get("language") or "").lower()
    lang_codes = str(station.get("languagecodes") or "").lower()
    lang_tokens = {t.strip() for t in re.split(r"[,;\s]+", f"{lang},{lang_codes}") if t.strip()}
    if "ru" in lang_tokens or "rus" in lang_tokens or "russian" in lang_tokens or "русск" in lang or "російськ" in lang:
        return True

    name = str(station.get("name") or "")
    tags = str(station.get("tags") or "")
    if is_russian_content(name) or is_russian_content(tags):
        return True

    for url_key in ("url_resolved", "url", "homepage"):
        raw_url = str(station.get(url_key) or "").strip()
        if raw_url:
            try:
                parsed = urllib.parse.urlparse(raw_url)
                if not parsed.hostname and not parsed.scheme:
                    parsed = urllib.parse.urlparse(f"http://{raw_url}")
                host = (parsed.hostname or "").lower().rstrip(".")
                if host:
                    hosts_to_check = {host}
                    try:
                        hosts_to_check.add(host.encode("idna").decode("ascii").lower())
                    except Exception:
                        pass
                    try:
                        hosts_to_check.add(host.encode("ascii").decode("idna").lower())
                    except Exception:
                        pass
                    if any(
                        h in ("ru", "su", "рф", "xn--p1ai")
                        or h.endswith((".ru", ".su", ".рф", ".xn--p1ai"))
                        for h in hosts_to_check
                    ):
                        return True
            except Exception:
                pass
    return False

# Fallback stations if external API is unreachable
DEFAULT_UKRAINIAN_STATIONS: list[dict[str, Any]] = [
    {
        "name": "Hit FM",
        "url": "https://online.hitfm.ua/HitFM",
        "favicon": "https://www.hitfm.ua/static/images/logo.png",
        "tags": "pop,hits,top40",
        "bitrate": 128
    },
    {
        "name": "Radio ROKS",
        "url": "https://online.radioroks.ua/RadioROKS",
        "favicon": "https://www.radioroks.ua/static/images/logo.png",
        "tags": "rock,classic rock",
        "bitrate": 128
    },
    {
        "name": "Kiss FM",
        "url": "https://online.kissfm.ua/KissFM",
        "favicon": "https://www.kissfm.ua/static/images/logo.png",
        "tags": "dance,electronic,club",
        "bitrate": 128
    },
    {
        "name": "Lounge FM",
        "url": "https://online.loungefm.ua/LoungeFM",
        "favicon": "https://loungefm.com.ua/favicon.ico",
        "tags": "lounge,chillout,downtempo",
        "bitrate": 128
    },
    {
        "name": "Радіо Байрактар",
        "url": "https://online.radiobayraktar.com.ua/RadioBayraktar",
        "favicon": "https://www.radiobayraktar.com.ua/static/images/logo.png",
        "tags": "ukrainian,patriot,pop",
        "bitrate": 128
    },
    {
        "name": "Люкс FM",
        "url": "http://lux.radio.tvstitch.com/kyiv/lux_audio_128k",
        "favicon": "https://lux.fm/static/images/lux_logo.png",
        "tags": "pop,dance,ukrainian",
        "bitrate": 128
    },
    {
        "name": "Радіо Relax",
        "url": "https://online.radiorelax.ua/RadioRelax",
        "favicon": "https://www.radiorelax.ua/static/images/logo.png",
        "tags": "relax,light,acoustic",
        "bitrate": 128
    },
    {
        "name": "Radio Jazz",
        "url": "https://online.radiojazz.ua/RadioJazz",
        "favicon": "https://www.radiojazz.ua/static/images/logo.png",
        "tags": "jazz,blues,smooth",
        "bitrate": 128
    },
    {
        "name": "Радіо НВ",
        "url": "http://91.218.212.84:8000/radionv.mp3",
        "favicon": "https://radio.nv.ua/favicon.ico",
        "tags": "news,talk,ukraine",
        "bitrate": 128
    },
    {
        "name": "Наше Радіо",
        "url": "https://online.nasheradio.ua/NasheRadio",
        "favicon": "https://nasheradio.ua/static/images/logo.png",
        "tags": "ukrainian,hits,pop",
        "bitrate": 128
    }
]

API_MIRRORS = [
    "https://de1.api.radio-browser.info",
    "https://at1.api.radio-browser.info",
    "https://nl1.api.radio-browser.info"
]


CYRILLIC_ALIASES = {
    "рокс": "Radio ROKS",
    "радіо рокс": "Radio ROKS",
    "радіорокс": "Radio ROKS",
    "roks": "Radio ROKS",
    "radio roks": "Radio ROKS",
    "хіт": "Hit FM",
    "хіт фм": "Hit FM",
    "хітfm": "Hit FM",
    "hit fm": "Hit FM",
    "hitfm": "Hit FM",
    "hit": "Hit FM",
    "кісс": "Kiss FM",
    "кіс": "Kiss FM",
    "кісс фм": "Kiss FM",
    "кіс фм": "Kiss FM",
    "кісfm": "Kiss FM",
    "kiss fm": "Kiss FM",
    "kissfm": "Kiss FM",
    "kiss": "Kiss FM",
    "люкс": "Люкс FM",
    "люкс фм": "Люкс FM",
    "люксfm": "Люкс FM",
    "lux fm": "Люкс FM",
    "luxfm": "Люкс FM",
    "релакс": "Радіо Relax",
    "радіо релакс": "Радіо Relax",
    "relax": "Радіо Relax",
    "radio relax": "Радіо Relax",
    "джаз": "Radio Jazz",
    "радіо джаз": "Radio Jazz",
    "jazz": "Radio Jazz",
    "radio jazz": "Radio Jazz",
    "байрактар": "Радіо Байрактар",
    "радіо байрактар": "Радіо Байрактар",
    "bayraktar": "Радіо Байрактар",
    "лаундж": "Lounge FM",
    "лаунж": "Lounge FM",
    "лаундж фм": "Lounge FM",
    "лаунж фм": "Lounge FM",
    "lounge fm": "Lounge FM",
    "loungefm": "Lounge FM",
    "lounge": "Lounge FM",
    "наше": "Наше Радіо",
    "наше радіо": "Наше Радіо",
    "нв": "Радіо НВ",
    "радіо нв": "Радіо НВ",
    "промінь": "Промінь",
    "радіо промінь": "Промінь",
    "культура": "Культура",
    "радіо культура": "Культура",
    "армія": "Армія FM",
    "армія фм": "Армія FM",
    "army fm": "Армія FM",
    "мейдан": "Радіо Мейдан",
    "радіо мейдан": "Радіо Мейдан",
}


class RadioService:
    """Service for interacting with Radio Browser open API (https://www.radio-browser.info/)."""

    def __init__(self):
        self._cache_top_stations: list[dict[str, Any]] = []
        self._cache_timestamp: float = 0.0
        self._cache_ttl: float = 1800.0  # 30 minutes

    def _fetch_from_mirrors(self, endpoint_path: str, params: dict[str, Any] | None = None) -> Any | None:
        """Try fetching data across redundant Radio Browser mirrors with timeout."""
        headers = {"User-Agent": "SmartGarage-Radio/1.0"}
        for base_url in API_MIRRORS:
            try:
                url = f"{base_url}{endpoint_path}"
                resp = requests.get(url, params=params, headers=headers, timeout=4.0)
                if resp.status_code == 200:
                    return resp.json()
            except Exception:
                continue
        return None

    def get_top_stations(self, limit: int = 24, country_code: str = "UA") -> list[dict[str, Any]]:
        """Get popular radio stations for a specific country (default Ukraine)."""
        if (country_code or "").strip().upper() in ("RU", "RUS", "RUSSIA"):
            return []

        now = time.time()
        if self._cache_top_stations and (now - self._cache_timestamp < self._cache_ttl):
            return [s for s in self._cache_top_stations if not is_russian_station(s)][:limit]

        data = self._fetch_from_mirrors(
            f"/json/stations/bycountrycodeexact/{country_code}",
            params={"order": "clickcount", "reverse": "true", "limit": limit}
        )

        stations: list[dict[str, Any]] = []
        if data and isinstance(data, list):
            for s in data:
                if is_russian_station(s):
                    continue
                stream_url = s.get("url_resolved") or s.get("url")
                if not stream_url:
                    continue
                stations.append({
                    "id": s.get("stationuuid"),
                    "name": s.get("name", "").strip(),
                    "url": stream_url,
                    "favicon": s.get("favicon", "").strip(),
                    "tags": s.get("tags", "").strip(),
                    "bitrate": s.get("bitrate", 0),
                    "codec": s.get("codec", "MP3"),
                    "country": s.get("countrycode", "")
                })

        if not stations:
            stations = [st for st in DEFAULT_UKRAINIAN_STATIONS if not is_russian_station(st)]

        self._cache_top_stations = stations
        self._cache_timestamp = now
        return stations[:limit]

    def search_stations(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Search stations by name or genre/tag, prioritizing Ukrainian stations."""
        raw_q = query.strip()
        if not raw_q:
            return self.get_top_stations(limit=limit)

        if is_russian_content(raw_q):
            return []

        q_clean = raw_q.lower().replace("радіо", "").replace("radio", "").strip() or raw_q.lower()
        search_term = CYRILLIC_ALIASES.get(q_clean) or CYRILLIC_ALIASES.get(raw_q.lower(), raw_q)

        if is_russian_content(q_clean) or is_russian_content(search_term):
            return []

        # First, check direct match in default top Ukrainian stations
        exact_defaults = []
        term_lower = search_term.lower()
        for st in DEFAULT_UKRAINIAN_STATIONS:
            if is_russian_station(st):
                continue
            if (
                term_lower in st["name"].lower()
                or st["name"].lower() in term_lower
                or term_lower in st["tags"].lower()
            ):
                exact_defaults.append(st)

        params = {"order": "clickcount", "reverse": "true", "limit": limit * 2}
        if raw_q.startswith("tag:"):
            endpoint = f"/json/stations/bytag/{urllib.parse.quote(raw_q[4:].strip())}"
        else:
            endpoint = "/json/stations/search"
            params["name"] = search_term

        data = self._fetch_from_mirrors(endpoint, params=params)

        ua_results: list[dict[str, Any]] = []
        other_results: list[dict[str, Any]] = []

        if data and isinstance(data, list):
            for s in data:
                if is_russian_station(s):
                    continue
                cc = (s.get("countrycode") or "").upper()
                stream_url = s.get("url_resolved") or s.get("url")
                if not stream_url:
                    continue
                st_dict = {
                    "id": s.get("stationuuid"),
                    "name": s.get("name", "").strip(),
                    "url": stream_url,
                    "favicon": s.get("favicon", "").strip(),
                    "tags": s.get("tags", "").strip(),
                    "bitrate": s.get("bitrate", 0),
                    "codec": s.get("codec", "MP3"),
                    "country": cc
                }
                if cc == "UA":
                    ua_results.append(st_dict)
                else:
                    other_results.append(st_dict)

        combined = exact_defaults + ua_results + other_results
        # Deduplicate by URL
        seen_urls = set()
        deduped = []
        for item in combined:
            u = item["url"]
            if u not in seen_urls:
                seen_urls.add(u)
                deduped.append(item)

        return deduped[:limit]


# Global singleton instance
radio_service = RadioService()
