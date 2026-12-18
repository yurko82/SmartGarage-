"""YouTube Music Service for SmartGarage.
Integrates user's personal playlists and Liked Music via local session.
"""

import json
import logging
import os
import random
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

RUSSIAN_CHARS = set("ёъыэЁЪЫЭ")

RUSSIAN_SUBSTRINGS = (
    "російськ",
    "русск",
    "по-русски",
    "російською",
    "російські",
    "росія",
    "московськ",
    "радио",
    "russkiy",
    "russkaya",
    "russkoe",
    "russkikh",
    "rus radio",
)

RUSSIAN_PHRASES = (
    "сектор газа",
    "руки вверх",
    "король и шут",
    "агата кристи",
    "машина времени",
    "би-2",
    "европа плюс",
    "наше радио",
    "дорожное радио",
    "русское радио",
    "авторадио",
    "вести фм",
    "юмор фм",
    "радио маяк",
    "радио дача",
    "радио шансон",
    "макс корж",
    "виктор цой",
    "владимир высоцкий",
    "григорий лепс",
    "михаил круг",
)

RUSSIAN_MARKER_WORDS = {
    "радио", "свет", "пожалуйста", "открой", "закрой",
    "песня", "песню", "песни", "песен", "музыка", "музыку", "музыки",
    "русский", "русская", "русское", "русские", "русскую", "русского", "русских",
    "вруби", "выключи", "привет", "спасибо", "дверь", "окно", "температуры", "комната",
    "здравствуйте", "извините", "хорошо", "конечно", "сегодня", "вчера",
    "сейчас", "здесь", "очень", "громче", "тише", "следующая", "следующий",
    "предыдущая", "предыдущий", "останови", "хватит", "тебя", "меня", "мне",
    "какая", "какой", "какое", "какие", "сколько", "времени", "поставь",
    "жизнь", "утро", "вечер", "звезда", "солнце", "дождь", "снег", "ветер", "огонь",
    "сердце", "счастье", "любовь", "война", "россия", "россии", "россию", "россией",
    "москва", "москвы", "москве", "питер", "страна", "человек",
    "девушка", "парень", "работа", "время", "место", "улица",
    "красный", "синий", "зеленый", "желтый", "черный", "большой",
    "новый", "первый", "второй", "третий", "пять", "шесть", "семь", "восемь", "девять",
    "кино", "шансон", "лепс", "баста", "тимати", "моргенштерн", "инстасамка",
    "любе", "газманов", "киркоров", "пугачева", "аллегрова", "земфира", "сплин",
    "ддт", "наутилус", "чайф", "ария", "аквариум", "ленинград", "шнуров",
    "мияги", "скриптонит", "оксимирон", "кизару", "фараон", "высоцкий", "цой",
    "киш", "russian",
}


def is_russian_content(text: str) -> bool:
    """Check if text contains Russian-specific characters, taboo words, or Russian media phrases."""
    if not text:
        return False
    if any(ch in RUSSIAN_CHARS for ch in text):
        return True
    lower = text.lower()
    if any(sub in lower for sub in RUSSIAN_SUBSTRINGS):
        return True
    if any(phrase in lower for phrase in RUSSIAN_PHRASES):
        return True
    tokens = set(re.findall(r"\b\w+\b", lower))
    return bool(tokens & RUSSIAN_MARKER_WORDS)


class YTMusicService:
    """Manages YouTube Music playlists, Liked Songs, and track selection."""

    @property
    def devices_dir(self) -> Path:
        if self._custom_devices_dir is not None:
            return self._custom_devices_dir
        from server.utils.paths import get_devices_dir
        return get_devices_dir()

    @property
    def cache_file(self) -> Path:
        return self.devices_dir / "ytmusic_playlists.json"

    @property
    def tracks_cache_dir(self) -> Path:
        p = self.devices_dir / "ytmusic_cache"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def __init__(self, devices_dir: Path | None = None):
        self.root_dir = Path(__file__).resolve().parent.parent.parent
        self._custom_devices_dir = devices_dir

        self._lock = threading.Lock()
        self._playlists_cache: list[dict[str, Any]] = []
        self._last_playlists_fetch: float = 0.0

        self.current_playlist_id: str | None = None
        self.current_playlist_title: str | None = None
        self.current_track_index: int = -1
        self.current_shuffle_mode: bool = False
        self._last_played_tracks: list[str] = []

        self._load_cached_playlists()

    def _load_cached_playlists(self):
        """Load cached playlists from disk if available."""
        if self.cache_file.exists():
            try:
                with open(self.cache_file, encoding="utf-8") as f:
                    data = json.load(f)
                    self._playlists_cache = data.get("playlists", [])
                    self._last_playlists_fetch = data.get("timestamp", 0.0)
            except Exception as e:
                logger.warning(f"Failed to read playlists cache: {e}")

    def _save_cached_playlists(self):
        """Save cached playlists to disk."""
        try:
            with open(self.cache_file, "w", encoding="utf-8") as f:
                json.dump({
                    "timestamp": self._last_playlists_fetch,
                    "playlists": self._playlists_cache
                }, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"Failed to save playlists cache: {e}")

    def get_user_playlists(self, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Fetch all user playlists including Liked Music."""
        now = time.time()
        # Cache for 1 hour unless forced
        if not force_refresh and self._playlists_cache and (now - self._last_playlists_fetch < 3600):
            return self._playlists_cache

        from server.devices.bluetooth_speaker import _get_ytdlp_bin
        ytdlp_bin = _get_ytdlp_bin()

        # 1. Start with standard Liked Music playlist
        playlists: list[dict[str, Any]] = [
            {
                "id": "LM",
                "title": "Улюблені пісні (Liked Music)",
                "url": "https://music.youtube.com/playlist?list=LM",
                "is_liked": True,
                "track_count": 0
            }
        ]

        # 2. Extract feed playlists from YouTube account via Firefox cookies
        cmd = [
            ytdlp_bin,
            "--cookies-from-browser", "firefox",
            "--socket-timeout", "10",
            "--flat-playlist",
            "-J",
            "https://www.youtube.com/feed/playlists"
        ]

        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=35)
            if res.returncode == 0 and res.stdout.strip():
                data = json.loads(res.stdout)
                entries = data.get("entries", [])
                for entry in entries:
                    p_id = entry.get("id")
                    title = entry.get("title", "")
                    if not p_id or not title:
                        continue
                    if p_id in ("WL", "LL"):
                        # Watch later or generic liked videos, skip or map
                        continue
                    if is_russian_content(title):
                        continue
                    playlists.append({
                        "id": p_id,
                        "title": title,
                        "url": entry.get("url") or f"https://www.youtube.com/playlist?list={p_id}",
                        "is_liked": False,
                        "track_count": entry.get("playlist_count", 0)
                    })
        except Exception as e:
            logger.error(f"Error fetching user playlists: {e}")

        with self._lock:
            self._playlists_cache = playlists
            self._last_playlists_fetch = now
            self._save_cached_playlists()

        return self._playlists_cache

    def get_playlist_tracks(self, playlist_id_or_url: str, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Get all safe tracks from a specific playlist with disk caching."""
        p_id = playlist_id_or_url
        if "list=" in p_id:
            p_id = p_id.split("list=")[-1].split("&")[0]

        cache_track_file = self.tracks_cache_dir / f"tracks_{p_id}.json"
        if not force_refresh and cache_track_file.exists():
            try:
                # 2 hour cache for tracks
                if time.time() - cache_track_file.stat().st_mtime < 7200:
                    with open(cache_track_file, encoding="utf-8") as f:
                        cached_tracks = json.load(f)
                        if cached_tracks:
                            return cached_tracks
            except Exception:
                pass

        target_url = f"https://www.youtube.com/playlist?list={p_id}"
        from server.devices.bluetooth_speaker import _get_ytdlp_bin
        ytdlp_bin = _get_ytdlp_bin()

        cmd = [
            ytdlp_bin,
            "--cookies-from-browser", "firefox",
            "--socket-timeout", "10",
            "--flat-playlist",
            "-J",
            target_url
        ]

        tracks: list[dict[str, Any]] = []
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=35)
            if res.returncode == 0 and res.stdout.strip():
                data = json.loads(res.stdout)
                entries = data.get("entries", [])
                for entry in entries:
                    title = entry.get("title")
                    track_id = entry.get("id")
                    if not title or not track_id or title == "[Private video]" or title == "[Deleted video]":
                        continue
                    if is_russian_content(title):
                        continue
                    uploader = entry.get("uploader") or entry.get("channel") or ""
                    if is_russian_content(uploader):
                        continue

                    tracks.append({
                        "id": track_id,
                        "title": title,
                        "uploader": uploader,
                        "url": f"https://www.youtube.com/watch?v={track_id}",
                        "duration": entry.get("duration", 0)
                    })

                # Update track count in cache if playlist matches
                for p in self._playlists_cache:
                    if p["id"] == p_id:
                        p["track_count"] = len(tracks)
                        self._save_cached_playlists()
                        break

                if tracks:
                    with open(cache_track_file, "w", encoding="utf-8") as f:
                        json.dump(tracks, f, ensure_ascii=False, indent=2)

        except Exception as e:
            logger.error(f"Error fetching tracks for playlist {p_id}: {e}")

        return tracks

    def find_playlist(self, query: str) -> dict[str, Any] | None:
        """Find a playlist matching user's voice or text query."""
        q = (query or "").lower().strip()
        if not q:
            return None

        # Check for Liked / Favorites keywords
        liked_keywords = (
            "улюблені", "улюблене", "улюблених", "улюблені пісні", "улюблені треки",
            "мої улюблені", "мої пісні", "лайки", "лайкнуті", "сподобалось", "мені сподобалось",
            "liked", "liked music", "favorites", "favourite"
        )
        if q in ("lm", "ll") or any(k in q for k in liked_keywords):
            for p in self.get_user_playlists():
                if p.get("is_liked") or p.get("id") == "LM":
                    return p
            return {
                "id": "LM",
                "title": "Улюблені пісні (Liked Music)",
                "url": "https://music.youtube.com/playlist?list=LM",
                "is_liked": True,
                "track_count": 0
            }

        playlists = self.get_user_playlists()

        # Direct ID match
        for p in playlists:
            if p["id"].lower() == q or p["id"] == query:
                return p

        # Exact or substring match
        for p in playlists:
            title_lower = p["title"].lower()
            if q in title_lower or title_lower in q:
                return p

        # Word match
        q_words = [w for w in q.split() if len(w) > 2]
        for p in playlists:
            title_lower = p["title"].lower()
            if any(w in title_lower for w in q_words):
                return p

        return None

    def get_track_to_play(
        self,
        playlist_id_or_name: str,
        shuffle: bool = False,
        track_id: str | None = None,
        track_title: str | None = None
    ) -> dict[str, Any] | None:
        """Get a track to play from specified playlist (sequential by default or shuffle)."""
        pl = self.find_playlist(playlist_id_or_name)
        if pl:
            p_id = pl["id"]
            p_title = pl["title"]
        else:
            p_id = playlist_id_or_name
            p_title = playlist_id_or_name

        tracks = self.get_playlist_tracks(p_id)
        if not tracks:
            return None

        # Reset or update playlist tracking if new playlist
        if self.current_playlist_id != p_id:
            self.current_playlist_id = p_id
            self.current_playlist_title = p_title
            self.current_track_index = -1
            self._last_played_tracks.clear()

        self.current_shuffle_mode = shuffle

        # 1. User requested a specific track from playlist
        if track_id or track_title:
            found_idx = -1
            for idx, t in enumerate(tracks):
                if track_id and t.get("id") == track_id:
                    found_idx = idx
                    break
                t_title_val = t.get("title")
                if track_title and isinstance(t_title_val, str) and t_title_val.lower() == track_title.lower():
                    found_idx = idx
                    break
            if found_idx != -1:
                self.current_track_index = found_idx
                chosen = tracks[found_idx]
                if chosen["id"] not in self._last_played_tracks:
                    self._last_played_tracks.append(chosen["id"])
                chosen_copy = dict(chosen)
                chosen_copy["playlist_id"] = p_id
                chosen_copy["playlist_title"] = p_title
                chosen_copy["total_tracks"] = len(tracks)
                chosen_copy["track_index"] = found_idx
                return chosen_copy

        # 2. Shuffle mode
        if shuffle:
            available = [t for t in tracks if t["id"] not in self._last_played_tracks]
            if not available:
                self._last_played_tracks.clear()
                available = tracks
            chosen = random.choice(available)
            try:
                self.current_track_index = tracks.index(chosen)
            except ValueError:
                self.current_track_index = 0
            self._last_played_tracks.append(chosen["id"])
            if len(self._last_played_tracks) > 50:
                self._last_played_tracks.pop(0)
            chosen_copy = dict(chosen)
            chosen_copy["playlist_id"] = p_id
            chosen_copy["playlist_title"] = p_title
            chosen_copy["total_tracks"] = len(tracks)
            chosen_copy["track_index"] = self.current_track_index
            return chosen_copy

        # 3. Sequential mode ("одна за одною по черзі")
        if self.current_track_index < 0:
            self.current_track_index = 0
        else:
            self.current_track_index = self.current_track_index % len(tracks)

        chosen = tracks[self.current_track_index]
        if chosen["id"] not in self._last_played_tracks:
            self._last_played_tracks.append(chosen["id"])
        chosen_copy = dict(chosen)
        chosen_copy["playlist_id"] = p_id
        chosen_copy["playlist_title"] = p_title
        chosen_copy["total_tracks"] = len(tracks)
        chosen_copy["track_index"] = self.current_track_index
        return chosen_copy

    def get_next_track_to_play(
        self,
        playlist_id_or_name: str | None = None,
        shuffle: bool | None = None
    ) -> dict[str, Any] | None:
        """Get the next track in order or shuffle for auto-advancing."""
        p_id = playlist_id_or_name or self.current_playlist_id or "LM"
        pl = self.find_playlist(p_id)
        if pl:
            p_id = pl["id"]
            p_title = pl["title"]
        else:
            p_title = p_id

        tracks = self.get_playlist_tracks(p_id)
        if not tracks:
            return None

        self.current_playlist_id = p_id
        self.current_playlist_title = p_title

        is_shuffle = shuffle if shuffle is not None else self.current_shuffle_mode

        if is_shuffle:
            return self.get_track_to_play(p_id, shuffle=True)

        # Advance to next sequential index ("одна за одною по черзі")
        if self.current_track_index < 0:
            self.current_track_index = 0
        else:
            self.current_track_index = (self.current_track_index + 1) % len(tracks)

        chosen = tracks[self.current_track_index]
        if chosen["id"] not in self._last_played_tracks:
            self._last_played_tracks.append(chosen["id"])
        chosen_copy = dict(chosen)
        chosen_copy["playlist_id"] = p_id
        chosen_copy["playlist_title"] = p_title
        chosen_copy["total_tracks"] = len(tracks)
        chosen_copy["track_index"] = self.current_track_index
        return chosen_copy

    def get_prev_track_to_play(
        self,
        playlist_id_or_name: str | None = None,
        shuffle: bool | None = None
    ) -> dict[str, Any] | None:
        """Get the previous track in playlist for stepping back."""
        p_id = playlist_id_or_name or self.current_playlist_id or "LM"
        pl = self.find_playlist(p_id)
        if pl:
            p_id = pl["id"]
            p_title = pl["title"]
        else:
            p_title = p_id

        tracks = self.get_playlist_tracks(p_id)
        if not tracks:
            return None

        self.current_playlist_id = p_id
        self.current_playlist_title = p_title

        is_shuffle = shuffle if shuffle is not None else self.current_shuffle_mode
        if is_shuffle:
            return self.get_track_to_play(p_id, shuffle=True)

        # Step back to previous sequential index
        if self.current_track_index <= 0:
            self.current_track_index = len(tracks) - 1
        else:
            self.current_track_index = (self.current_track_index - 1) % len(tracks)

        chosen = tracks[self.current_track_index]
        chosen_copy = dict(chosen)
        chosen_copy["playlist_id"] = p_id
        chosen_copy["playlist_title"] = p_title
        chosen_copy["total_tracks"] = len(tracks)
        chosen_copy["track_index"] = self.current_track_index
        return chosen_copy

    def get_upcoming_track(self, playlist_id_or_name: str | None = None) -> dict[str, Any] | None:
        """Peek at what track will play next without modifying the playhead position."""
        p_id = playlist_id_or_name or self.current_playlist_id or "LM"
        tracks = self.get_playlist_tracks(p_id)
        if not tracks:
            return None

        if len(tracks) == 1:
            next_idx = 0
        elif self.current_track_index < 0:
            next_idx = 0
        else:
            next_idx = (self.current_track_index + 1) % len(tracks)

        t = tracks[next_idx]
        return {
            "id": t.get("id"),
            "title": t.get("title", ""),
            "uploader": t.get("uploader", ""),
            "duration": t.get("duration", 0),
            "track_index": next_idx,
            "total_tracks": len(tracks)
        }


ytmusic_service = YTMusicService()
