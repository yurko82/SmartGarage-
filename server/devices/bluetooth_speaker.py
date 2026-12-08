import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

try:
    from server.logger.logger import Logger as _GarageLogger
except ImportError:
    _GarageLogger = None  # type: ignore[assignment,misc]

import logging as _logging


def _default_logger():
    if _GarageLogger is not None:
        return _GarageLogger()
    return _logging.getLogger("BluetoothSpeaker")


def _get_ytdlp_bin() -> str:
    """Dynamically locate yt-dlp binary without hardcoded paths."""
    venv_bin = Path(sys.executable).parent / "yt-dlp"
    if venv_bin.exists():
        return str(venv_bin)
    sys_bin = shutil.which("yt-dlp")
    if sys_bin:
        return sys_bin
    return "yt-dlp"


def _get_ffmpeg_bin() -> str:
    """Dynamically locate ffmpeg binary without hardcoded paths."""
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return exe
    except Exception:
        pass
    sys_bin = shutil.which("ffmpeg")
    if sys_bin:
        return sys_bin
    return "ffmpeg"


def _is_blocked_russian_url(url: str) -> bool:
    """Перевіряє, чи вказує URL на російський домен (.ru, .su, .рф, .xn--p1ai)."""
    from urllib.parse import urlparse
    try:
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        if not host:
            return False
        hosts_to_check = {host}
        try:
            hosts_to_check.add(host.encode("idna").decode("ascii").lower())
        except Exception:
            pass
        try:
            hosts_to_check.add(host.encode("ascii").decode("idna").lower())
        except Exception:
            pass
        return any(
            h in ("ru", "su", "рф", "xn--p1ai")
            or h.endswith((".ru", ".su", ".рф", ".xn--p1ai"))
            for h in hosts_to_check
        )
    except Exception:
        return False


class BluetoothSpeakerController:
    """Controller for Bluetooth Audio Speakers (e.g. JX-BT 1st Floor, JBL Clip 5).
    Handles pairing/connection, volume adjustments, and audio playback via PipeWire/PulseAudio.
    """

    _custom_config_path: Path | None = None
    _custom_media_dir: Path | None = None

    @property
    def config_path(self) -> Path:
        if self._custom_config_path is not None:
            return self._custom_config_path
        from server.utils.paths import get_devices_dir
        return get_devices_dir() / "bluetooth_devices.json"

    @config_path.setter
    def config_path(self, val: Path | str | None) -> None:
        self._custom_config_path = Path(val) if val else None

    @property
    def media_dir(self) -> Path:
        if self._custom_media_dir is not None:
            return self._custom_media_dir
        from server.utils.paths import get_media_dir
        return get_media_dir()

    @media_dir.setter
    def media_dir(self, val: Path | str | None) -> None:
        self._custom_media_dir = Path(val) if val else None

    def __init__(self, mac: str | None = None, name: str | None = None, logger=None):
        from server.devices_config import get_configured_speakers_list, get_speaker_config

        if not mac:
            def_spk = get_speaker_config("floor1") or (get_configured_speakers_list() or [{}])[0]
            mac = def_spk.get("mac", "00:11:22:33:44:01")
            name = name or def_spk.get("name", "JX-BT (1-й поверх)")

        self.mac = mac.upper().strip()
        self.name = name or "Колонка"
        self.logger = logger or _default_logger()
        self.sink_name = f"bluez_output.{self.mac.replace(':', '_')}.1"
        self._lock = threading.Lock()

        self._custom_config_path = None
        self._custom_media_dir = None
        self.media_dir.mkdir(parents=True, exist_ok=True)

        self._player_proc: subprocess.Popen | None = None
        self._current_track: str | None = None
        self._current_track_duration: int = 0
        self._playback_start_time: float | None = None
        self._playback_offset: int = 0
        self._pause_time: float | None = None
        self._last_played_file: str | None = None
        self._last_played_title: str | None = None
        self._is_paused = False
        self._active_stream = False
        self._cached_volume = 33
        self._last_stream_url: str | None = None
        self._last_stream_title: str | None = None

        self._playlist_autoplay = False
        self._playlist_id: str | None = None
        self._playlist_shuffle = False
        self._is_loading_next_track = False
        self._current_track_id: str | None = None

        self._defer_next_playback = False
        self._defer_fallback_sec = 6.0
        self._deferred_playback: dict[str, Any] | None = None

        self._auto_detect_active_speaker()

        self._stop_watchdog = False
        self._watchdog_thread = threading.Thread(target=self._watchdog_loop, daemon=True, name="SpeakerWatchdog")
        self._watchdog_thread.start()

        self._playlist_monitor_thread = threading.Thread(target=self._playlist_monitor_loop, daemon=True, name="PlaylistMonitor")
        self._playlist_monitor_thread.start()

    def _auto_detect_active_speaker(self):
        """Auto-detect which configured speaker is currently connected."""
        speakers = self.get_configured_speakers()
        for s in speakers:
            m = s["mac"]
            try:
                res = subprocess.run(["bluetoothctl", "info", m], capture_output=True, text=True, timeout=2.0)
                if "Connected: yes" in res.stdout:
                    self.set_active_speaker(m, s["name"])
                    self.set_volume(33)
                    return
            except Exception:
                pass

    def _watchdog_loop(self):
        """Active watchdog to maintain Bluetooth connection and auto-heal radio streaming 24/7."""
        while not getattr(self, "_stop_watchdog", False):
            try:
                time.sleep(5.0)

                # Maintain internal microphone routing and unmuted state
                self._maintain_microphone_state()

                if not getattr(self, "_active_stream", False) or getattr(self, "_is_paused", False):
                    continue

                # 1. Verify Bluetooth connection
                if not self.is_connected():
                    self.logger.warning(f"[Watchdog] Bluetooth speaker {self.name} ({self.mac}) disconnected. Reconnecting...")
                    if self.connect():
                        self.logger.info(f"[Watchdog] Successfully reconnected to {self.name}.")
                        time.sleep(1.0)
                        if self._last_stream_url:
                            self._restart_stream()
                    continue

                # 2. Check if player process is alive
                proc_alive = False
                with self._lock:
                    if self._player_proc and self._player_proc.poll() is None:
                        proc_alive = True

                if not proc_alive and self._last_stream_url:
                    self.logger.warning(f"[Watchdog] Player process died. Restarting stream '{self._last_stream_title}'...")
                    self._restart_stream()

            except Exception as e:
                self.logger.error(f"[Watchdog] Error in watchdog loop: {e}")

    def _restart_stream(self):
        """Internal helper to restart active stream without resetting active flag."""
        if not self._last_stream_url:
            return
        url = self._last_stream_url
        title = self._last_stream_title
        self.play_stream(url, track_title=title, is_recovery=True)

    def _playlist_monitor_loop(self):
        """Monitors track playback and automatically advances to next song in playlist when finished."""
        while not getattr(self, "_stop_watchdog", False):
            try:
                time.sleep(0.5)

                if not getattr(self, "_playlist_autoplay", False):
                    continue

                if getattr(self, "_is_paused", False) or getattr(self, "_is_loading_next_track", False):
                    continue

                # Check if current player process has completed
                proc = None
                with self._lock:
                    proc = self._player_proc

                if proc is None:
                    continue

                # If process has exited (poll() is not None)
                if proc.poll() is not None:
                    with self._lock:
                        if self._player_proc == proc:
                            self._player_proc = None
                    start_time = getattr(self, "_playback_start_time", None)
                    played_secs = (time.time() - start_time) if start_time else 0
                    self.logger.info(f"[AutoPlay] Track '{self._current_track}' ended (played {int(played_secs)}s). Auto-advancing to next song...")
                    self._play_next_in_playlist()

            except Exception as e:
                self.logger.error(f"[AutoPlay] Error in playlist monitor loop: {e}")
                time.sleep(1.0)

    def _play_next_in_playlist(self) -> bool:
        """Advance to next track in active playlist and play it."""
        if getattr(self, "_is_loading_next_track", False):
            return False
        self._is_loading_next_track = True
        try:
            from server.services.ytmusic_service import ytmusic_service
            p_id = getattr(self, "_playlist_id", None) or ytmusic_service.current_playlist_id or "LM"
            shuffle = getattr(self, "_playlist_shuffle", False)

            for attempt in range(3):
                if not getattr(self, "_playlist_autoplay", False):
                    return False

                track = ytmusic_service.get_next_track_to_play(p_id, shuffle=shuffle)
                if not track:
                    self.logger.warning(f"[AutoPlay] No next track available in playlist '{p_id}'. Stopping autoplay.")
                    self._playlist_autoplay = False
                    return False

                p_title = track.get("playlist_title", "Плейлист")
                t_title = track.get("title", "")
                uploader = track.get("uploader", "")
                if uploader.endswith(" - Topic"):
                    uploader = uploader[:-8]
                target_query = f"{t_title} {uploader}".strip() if uploader else t_title
                duration = track.get("duration", 0)
                force_stream = bool(duration and duration > 600)

                self.logger.info(f"[AutoPlay] Playing next track ({attempt + 1}/3): '{t_title}' from '{p_title}'...")
                ok = self.play_youtube(target_query, track_title=t_title, force_stream=force_stream, keep_autoplay=True, duration=duration)
                if ok:
                    with self._lock:
                        self._current_track = f"🎵 {t_title}"
                        self._current_track_id = track.get("id")
                        self._current_track_duration = duration
                    return True
                else:
                    self.logger.warning(f"[AutoPlay] Failed to start '{t_title}'. Retrying with next track...")
                    time.sleep(1.0)

            self.logger.error("[AutoPlay] Failed to start track after 3 attempts. Stopping autoplay.")
            self._playlist_autoplay = False
            return False
        except Exception as e:
            self.logger.error(f"[AutoPlay] Exception advancing to next track: {e}")
            return False
        finally:
            self._is_loading_next_track = False

    def _maintain_microphone_state(self):
        """Maintain ALC256 internal mic routed to physical pin 0x1b and unmuted in PipeWire."""
        try:
            cget = subprocess.run(["amixer", "-c", "0", "cget", "numid=6"], capture_output=True, text=True, timeout=1.0)
            if "values=0" in cget.stdout or "values=1" in cget.stdout:
                subprocess.run(["amixer", "-c", "0", "cset", "numid=6", "2"], capture_output=True, timeout=1.0)
                subprocess.run(["amixer", "-c", "0", "sset", "Internal Mic Boost,1", "2"], capture_output=True, timeout=1.0)
                subprocess.run(["amixer", "-c", "0", "sset", "Capture", "63"], capture_output=True, timeout=1.0)
            vol = subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"], capture_output=True, text=True, timeout=1.0)
            if "MUTED" in vol.stdout:
                subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "0"], capture_output=True, timeout=1.0)
        except Exception:
            pass

    def get_configured_speakers(self) -> list:
        """Load list of configured speaker devices."""
        speakers = []
        if self.config_path.exists():
            try:
                import json
                with open(self.config_path, encoding="utf-8") as f:
                    data = json.load(f)
                for mac, info in data.items():
                    if info.get("type") == "speaker":
                        speakers.append({
                            "mac": mac.upper().strip(),
                            "name": info.get("alias") or info.get("name") or "Колонка",
                            "floor": info.get("floor", "garage")
                        })
            except Exception:
                pass
        if not speakers:
            from server.devices_config import get_configured_speakers_list
            speakers = get_configured_speakers_list()
        if not speakers:
            speakers = [
                {"mac": "00:11:22:33:44:01", "name": "JX-BT (1-й поверх)", "floor": "floor1"},
                {"mac": "00:11:22:33:44:02", "name": "Юрій: JBL Clip 5", "floor": "garage"}
            ]
        return speakers

    def set_active_speaker(self, mac: str, name: str | None = None):
        """Switch active speaker target."""
        self.mac = mac.upper().strip()
        if name:
            self.name = name
        else:
            for s in self.get_configured_speakers():
                if s["mac"] == self.mac:
                    self.name = s["name"]
                    break
        self.sink_name = f"bluez_output.{self.mac.replace(':', '_')}.1"

    def is_connected(self, mac: str | None = None) -> bool:
        """Check if the Bluetooth speaker is currently connected via PipeWire, HCI, or BlueZ."""
        target_mac = (mac or self.mac).upper().strip()
        sink_mac_str = target_mac.replace(":", "_")

        # 1. Direct check: PipeWire has an active registered sink for this Bluetooth device
        try:
            res_pw = subprocess.run(
                ["pactl", "list", "sinks", "short"],
                capture_output=True,
                text=True,
                timeout=1.5
            )
            if res_pw.returncode == 0 and sink_mac_str in res_pw.stdout:
                return True
        except Exception:
            pass

        # 2. Check active Bluetooth ACL baseband connections (instant kernel check)
        try:
            res_hci = subprocess.run(
                ["hcitool", "con"],
                capture_output=True,
                text=True,
                timeout=1.0
            )
            if res_hci.returncode == 0 and target_mac in res_hci.stdout:
                return True
        except Exception:
            pass

        # 3. Fallback: BlueZ management status via bluetoothctl
        try:
            res = subprocess.run(
                ["bluetoothctl", "info", target_mac],
                capture_output=True,
                text=True,
                timeout=2.0
            )
            return "Connected: yes" in res.stdout
        except Exception:
            return False

    def connect(self, mac: str | None = None) -> bool:
        """Connect to the Bluetooth speaker and set as default audio sink."""
        if mac:
            self.set_active_speaker(mac)

        if self.is_connected():
            subprocess.run(
                ["pactl", "set-default-sink", self.sink_name],
                capture_output=True,
                timeout=3.0
            )
            vol = self.get_volume()
            if vol == 0:
                self.set_volume(self._cached_volume or 33)
            self.logger.info(f"{self.name} is already connected.")
            return True

        self.logger.info(f"Connecting to Bluetooth speaker {self.name} ({self.mac})...")
        try:
            # Автоматичне зняття блокування rfkill та увімкнення контролера Bluetooth
            subprocess.run(["rfkill", "unblock", "bluetooth"], capture_output=True, timeout=2.0)
            subprocess.run(["bluetoothctl", "power", "on"], capture_output=True, timeout=3.0)

            res = subprocess.run(
                ["bluetoothctl", "connect", self.mac],
                capture_output=True,
                text=True,
                timeout=8.0
            )
            time.sleep(1.0)
            if not self.is_connected():
                # Attempt pairing if not yet paired
                subprocess.run(["bluetoothctl", "pair", self.mac], capture_output=True, text=True, timeout=8.0)
                time.sleep(0.5)
                subprocess.run(["bluetoothctl", "connect", self.mac], capture_output=True, text=True, timeout=8.0)
                time.sleep(1.0)

            if self.is_connected():
                # Set as default audio sink
                subprocess.run(
                    ["pactl", "set-default-sink", self.sink_name],
                    capture_output=True,
                    timeout=3.0
                )
                vol = self.get_volume()
                if vol < 33:
                    self.set_volume(33)
                self.logger.info(f"Connected to {self.name} successfully.")
                return True
            return False
        except Exception as e:
            self.logger.error(f"Error connecting to speaker: {e}")
            return False

    def disconnect(self) -> bool:
        """Disconnect the Bluetooth speaker."""
        self.stop()
        try:
            subprocess.run(
                ["bluetoothctl", "disconnect", self.mac],
                capture_output=True,
                text=True,
                timeout=5.0
            )
            return True
        except Exception as e:
            self.logger.error(f"Error disconnecting speaker: {e}")
            return False

    def get_volume(self) -> int:
        """Get current volume percentage for the speaker sink."""
        try:
            res = subprocess.run(
                ["pactl", "get-sink-volume", self.sink_name],
                capture_output=True,
                text=True,
                timeout=3.0
            )
            if res.returncode == 0:
                # e.g., "Volume: front-left: 49152 /  75% / -7.50 dB,   front-right: 49152 /  75% / -7.50 dB"
                for part in res.stdout.split("/"):
                    part_clean = part.strip()
                    if part_clean.endswith("%"):
                        val_str = part_clean.replace("%", "").strip()
                        if val_str.isdigit():
                            self._cached_volume = int(val_str)
                            return self._cached_volume
        except Exception:
            pass
        return self._cached_volume

    def set_volume(self, volume_percent: int) -> bool:
        """Set volume (0..100%)."""
        vol = max(0, min(100, int(volume_percent)))
        self._cached_volume = vol
        try:
            subprocess.run(
                ["pactl", "set-sink-volume", self.sink_name, f"{vol}%"],
                capture_output=True,
                timeout=3.0
            )
            # Also set default sink volume
            subprocess.run(
                ["pactl", "set-sink-volume", "@DEFAULT_AUDIO_SINK@", f"{vol}%"],
                capture_output=True,
                timeout=3.0
            )
            return True
        except Exception as e:
            self.logger.error(f"Error setting volume: {e}")
            return False


    def is_playing(self) -> bool:
        """Check if audio is actively playing."""
        with self._lock:
            if self._player_proc and self._player_proc.poll() is None:
                if not self.is_connected():
                    return False
                return True
            return False

    def resume_or_replay_last(self) -> bool:
        """Resume paused playback or replay the last active stream on the active speaker."""
        if not self.is_connected():
            if not self.connect():
                return False
        if self._is_paused:
            return self.resume()
        if hasattr(self, "_last_stream_url") and self._last_stream_url:
            return self.play_stream(self._last_stream_url, track_title=getattr(self, "_last_stream_title", None))
        return False

    def set_defer_next_playback(self, enabled: bool = True, fallback_delay_sec: float = 6.0):
        """Set whether the next playback start should be deferred until triggered (or timeout)."""
        with self._lock:
            self._defer_next_playback = bool(enabled)
            self._defer_fallback_sec = float(fallback_delay_sec)

    def cancel_defer_flag(self):
        """Cancel the defer flag if no playback was actually queued."""
        with self._lock:
            self._defer_next_playback = False

    def defer_playback(self, action_fn, fallback_delay_sec: float | None = None) -> bool:
        """
        Defers audio playback (e.g. while AI assistant response is spoken via TTS).
        Can be triggered immediately via trigger_deferred_playback() when TTS finishes,
        or will automatically start when fallback_delay_sec expires.
        """
        timeout = fallback_delay_sec if fallback_delay_sec is not None else self._defer_fallback_sec
        with self._lock:
            self._cancel_deferred_playback_internal()
            # Stop any currently active player process so the room is quiet while AI speaks
            if self._player_proc:
                try:
                    import signal
                    pgid = os.getpgid(self._player_proc.pid)
                    if pgid != os.getpgrp():
                        os.killpg(pgid, signal.SIGKILL)
                    else:
                        self._player_proc.kill()
                except Exception:
                    pass
                self._player_proc = None

            def _fallback_runner():
                try:
                    self.logger.info("[Speaker] Fallback delay expired, starting deferred playback...")
                    self.trigger_deferred_playback()
                except Exception as e:
                    self.logger.error(f"[Speaker] Error in fallback deferred playback: {e}")

            timer = threading.Timer(timeout, _fallback_runner)
            timer.daemon = True
            self._deferred_playback = {
                "action": action_fn,
                "timer": timer,
                "created_at": time.time(),
            }
            timer.start()
            self.logger.info(f"[Speaker] Playback deferred for up to {timeout:.1f}s or until TTS ends.")
            return True

    def has_deferred_playback(self) -> bool:
        with self._lock:
            return getattr(self, "_deferred_playback", None) is not None

    def cancel_deferred_playback(self, locked: bool = False) -> bool:
        if not locked:
            with self._lock:
                return self._cancel_deferred_playback_internal()
        else:
            return self._cancel_deferred_playback_internal()

    def _cancel_deferred_playback_internal(self) -> bool:
        dp = getattr(self, "_deferred_playback", None)
        if dp:
            timer = dp.get("timer")
            if timer and timer.is_alive():
                timer.cancel()
            self._deferred_playback = None
            return True
        return False

    def trigger_deferred_playback(self) -> bool:
        """Immediately executes the deferred playback action and cancels the fallback timer."""
        action = None
        with self._lock:
            dp = getattr(self, "_deferred_playback", None)
            if not dp:
                return False
            timer = dp.get("timer")
            if timer and timer.is_alive():
                timer.cancel()
            action = dp.get("action")
            self._deferred_playback = None

        if callable(action):
            self.logger.info("[Speaker] Triggering deferred playback now (TTS speech completed).")
            try:
                threading.Thread(target=action, daemon=True, name="DeferredPlaybackRunner").start()
                return True
            except Exception as e:
                self.logger.error(f"[Speaker] Failed to execute deferred playback action: {e}")
                return False
        return False

    def stop(self, manual: bool = True) -> bool:
        """Stop current audio playback reliably."""
        with self._lock:
            self._cancel_deferred_playback_internal()
            if manual:
                self._active_stream = False
                self._playlist_autoplay = False
                self._last_stream_url = None
                self._last_stream_title = None
            if self._player_proc:
                try:
                    import signal
                    pgid = os.getpgid(self._player_proc.pid)
                    if pgid != os.getpgrp():
                        os.killpg(pgid, signal.SIGKILL)
                    else:
                        self._player_proc.kill()
                except Exception:
                    try:
                        self._player_proc.kill()
                    except Exception:
                        pass
                self._player_proc = None
            try:
                subprocess.run(["pkill", "-9", "-f", "souphttpsrc"], capture_output=True, timeout=2.0)
                subprocess.run(["pkill", "-9", "-f", "gst-launch-1.0"], capture_output=True, timeout=2.0)
                subprocess.run(["pkill", "-9", "-f", "gst-play-1.0"], capture_output=True, timeout=2.0)
                subprocess.run(["pkill", "-9", "-f", "pactl list sinks short"], capture_output=True, timeout=2.0)
                subprocess.run(["pkill", "-9", "-f", "bluez_output"], capture_output=True, timeout=2.0)
            except Exception:
                pass
            if manual:
                self._current_track = None
                self._current_track_duration = 0
                self._playback_offset = 0
                self._last_played_file = None
            self._playback_start_time = None
            self._pause_time = None
            self._is_paused = False
            time.sleep(0.2)
        return True

    def switch_speaker(self, target_mac: str) -> bool:
        """Seamlessly switch active output to target Bluetooth speaker, transferring stream if active."""
        target_mac = (target_mac or "").upper().strip()
        if not target_mac:
            return False
        if ":" not in target_mac:
            for s in self.get_configured_speakers():
                if s.get("floor", "").upper() == target_mac or target_mac in s.get("name", "").upper():
                    target_mac = s["mac"].upper().strip()
                    break
        if not target_mac or ":" not in target_mac:
            self.logger.warning(f"Rejected unknown speaker target '{target_mac}' without modifying active speaker.")
            return False

        if target_mac == self.mac and self.is_connected():
            return True

        old_mac = self.mac
        was_playing = self.is_playing()
        last_url = getattr(self, "_last_stream_url", None)
        last_title = getattr(self, "_last_stream_title", None)

        self.logger.info(f"Switching speaker from {old_mac} to {target_mac} (was_playing={was_playing})...")

        # 1. Stop playback on old speaker
        self.stop()

        # 2. Disconnect old speaker if different
        if old_mac and old_mac != target_mac:
            try:
                subprocess.run(["bluetoothctl", "disconnect", old_mac], capture_output=True, timeout=5.0)
                time.sleep(0.5)
            except Exception as e:
                self.logger.warning(f"Error disconnecting old speaker {old_mac}: {e}")

        # 3. Set active speaker and connect
        self.set_active_speaker(target_mac)
        connected = self.connect(target_mac)

        # 4. If playback was active, resume streaming on the new speaker seamlessly
        if connected and was_playing and last_url:
            time.sleep(0.5)
            self.play_stream(last_url, track_title=last_title)

        return connected

    def pause(self) -> bool:
        """Pause playback (SIGSTOP)."""
        with self._lock:
            if self._player_proc and self._player_proc.poll() is None:
                try:
                    import signal
                    os.killpg(os.getpgid(self._player_proc.pid), signal.SIGSTOP)
                    self._is_paused = True
                    self._pause_time = time.time()
                    return True
                except Exception as e:
                    self.logger.error(f"Error pausing audio: {e}")
        return False

    def resume(self) -> bool:
        """Resume paused playback (SIGCONT)."""
        with self._lock:
            if self._player_proc and self._player_proc.poll() is None and self._is_paused:
                try:
                    import signal
                    os.killpg(os.getpgid(self._player_proc.pid), signal.SIGCONT)
                    self._is_paused = False
                    if self._pause_time and self._playback_start_time:
                        self._playback_start_time += (time.time() - self._pause_time)
                    self._pause_time = None
                    return True
                except Exception as e:
                    self.logger.error(f"Error resuming audio: {e}")
        return False

    def _detect_duration(self, filepath: str) -> int:
        """Detect duration of audio file in seconds via gst-discoverer-1.0."""
        try:
            res = subprocess.run(["gst-discoverer-1.0", filepath], capture_output=True, text=True, timeout=2.0)
            if res.returncode == 0:
                import re
                m = re.search(r"Duration:\s*(\d+):(\d+):(\d+)", res.stdout)
                if m:
                    h, m_val, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
                    return h * 3600 + m_val * 60 + s
        except Exception:
            pass
        return 0

    def seek(self, position_seconds: int) -> bool:
        """Seek to specific position in currently playing track."""
        with self._lock:
            target_file = getattr(self, "_last_played_file", None)
            target_title = getattr(self, "_last_played_title", None) or self._current_track
            dur = getattr(self, "_current_track_duration", 0)
            was_paused = self._is_paused
            is_active = self.is_playing() or was_paused

            if not target_file or not is_active:
                return False

            pos = max(0, int(position_seconds))
            if dur > 0 and pos >= dur:
                pos = max(0, dur - 2)

        ok = self.play_file(target_file, track_title=target_title, start_pos=pos, duration=dur)
        if ok and was_paused:
            self.pause()
        return ok

    def play_file(self, filepath: str, track_title: str | None = None, start_pos: int = 0, duration: int = 0) -> bool:
        """Play a local media file or direct stream URL strictly on the active Bluetooth speaker."""
        if filepath.startswith("http://") or filepath.startswith("https://"):
            from server.services.ytmusic_service import is_russian_content
            if _is_blocked_russian_url(filepath) or (track_title and is_russian_content(track_title)):
                self.logger.warning(f"Blocked Russian audio URL '{track_title}' ({filepath}) (Hard taboo policy)")
                return False
            file_uri = filepath
            title = track_title or "Аудіотрек"
        else:
            p = Path(filepath)
            if not p.is_absolute():
                p = self.media_dir / p

            if not p.exists():
                self.logger.error(f"File not found: {p}")
                return False

            title = track_title or p.stem.replace("_", " ").title()
            file_uri = p.as_uri()

        # Ensure speaker is connected
        if not self.is_connected():
            self.logger.info(f"Speaker {self.name} not connected, attempting connect...")
            if not self.connect():
                self.logger.error(f"Cannot play '{title}': Bluetooth speaker {self.name} is not connected.")
                return False

        self.stop(manual=False)
        sink_arg = f"pipewiresink target-object={self.sink_name}" if self.is_connected() else "pipewiresink"

        start_secs = max(0, int(start_pos))
        if start_secs > 0:
            cmd = [
                "gst-play-1.0",
                f"--audiosink={sink_arg}",
                "--videosink=fakesink",
                "--no-interactive",
                f"-s={start_secs}",
                file_uri
            ]
        else:
            cmd = [
                "gst-launch-1.0",
                "playbin",
                f"uri={file_uri}",
                "video-sink=fakesink",
                f"audio-sink={sink_arg}"
            ]

        def _start_proc():
            try:
                with self._lock:
                    self._player_proc = subprocess.Popen(
                        cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        preexec_fn=os.setsid
                    )
                    self._current_track = title
                    self._last_played_file = filepath
                    self._last_played_title = title
                    self._playback_offset = start_secs
                    self._playback_start_time = time.time()
                    self._is_paused = False
                    self._pause_time = None
                    if duration > 0:
                        self._current_track_duration = duration
                    elif not filepath.startswith("http") and not getattr(self, "_current_track_duration", 0):
                        self._current_track_duration = self._detect_duration(str(p if 'p' in locals() else filepath))
                self.logger.info(f"Playing '{title}' (offset {start_secs}s) on {self.name} ({self.sink_name}).")
                return True
            except Exception as e:
                self.logger.error(f"Error starting playback: {e}")
                return False

        if getattr(self, "_defer_next_playback", False):
            self._defer_next_playback = False
            self._current_track = title
            self._last_played_file = filepath
            self._last_played_title = title
            return self.defer_playback(_start_proc)

        return _start_proc()

    def play_stream(self, stream_url: str, track_title: str | None = None, is_recovery: bool = False) -> bool:
        """Stream an internet radio station URL reliably with live buffers and auto-reconnect."""
        target_url = stream_url.strip()
        if not target_url:
            return False

        from urllib.parse import urlparse
        parsed = urlparse(target_url)
        if parsed.scheme not in ("http", "https"):
            self.logger.warning(f"Rejected invalid audio stream URL scheme '{parsed.scheme}': {target_url}")
            return False

        from server.services.ytmusic_service import is_russian_content
        if _is_blocked_russian_url(target_url) or (track_title and is_russian_content(track_title)):
            self.logger.warning(f"Blocked Russian radio stream '{track_title}' ({target_url}) (Hard taboo policy)")
            return False

        title = track_title or "Інтернет-радіо"

        # Ensure speaker is connected
        if not self.is_connected():
            self.logger.info(f"Speaker {self.name} not connected, attempting connect...")
            if not self.connect():
                self.logger.error(f"Cannot stream '{title}': Bluetooth speaker {self.name} is not connected.")
                return False

        # Clear stream info before stopping so watchdog cannot race to resurrect previous station
        with self._lock:
            self._active_stream = False
            self._last_stream_url = None
            self._last_stream_title = None

        self.stop(manual=True)
        self._playlist_autoplay = False
        time.sleep(0.2)

        # Ensure volume is audible (at least 33% by default)
        vol = self.get_volume()
        if vol < 33:
            self.set_volume(33)

        sink_target = self.sink_name if self.is_connected() else "@DEFAULT_AUDIO_SINK@"
        sink_mac_str = self.mac.replace(":", "_")
        # Live radio stream pipeline with 15s input buffer + 10s output PCM queue to absorb mobile Wi-Fi jitter
        loop_cmd = (
            f"while true; do "
            f"if ! pactl list sinks short 2>/dev/null | grep -q \"{sink_mac_str}\"; then "
            f"  bluetoothctl connect {self.mac} >/dev/null 2>&1 || true; "
            f"  sleep 2; "
            f"  if ! pactl list sinks short 2>/dev/null | grep -q \"{sink_mac_str}\"; then "
            f"    sleep 3; "
            f"    continue; "
            f"  fi; "
            f"fi; "
            f"gst-launch-1.0 souphttpsrc location=\"{target_url}\" keep-alive=true is-live=true timeout=20 retries=5 ! "
            f"queue2 max-size-time=15000000000 max-size-bytes=10485760 max-size-buffers=0 ! "
            f"decodebin ! audioconvert ! audioresample ! "
            f"queue max-size-time=10000000000 max-size-bytes=10485760 max-size-buffers=0 ! "
            f"pipewiresink target-object=\"{sink_target}\"; "
            f"sleep 1; "
            f"done"
        )
        cmd = ["/bin/bash", "-c", loop_cmd]

        def _start_stream():
            try:
                with self._lock:
                    self._player_proc = subprocess.Popen(
                        cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        preexec_fn=os.setsid
                    )
                    self._current_track = f"📻 {title}"
                    self._last_stream_url = target_url
                    self._last_stream_title = title
                    self._playback_start_time = time.time()
                    self._is_paused = False
                    self._active_stream = True
                self.logger.info(f"Streaming radio '{title}' from {target_url} on {self.name}.")
                return True
            except Exception as e:
                self.logger.error(f"Error starting radio stream '{title}': {e}")
                return False

        if getattr(self, "_defer_next_playback", False):
            self._defer_next_playback = False
            self._current_track = f"📻 {title}"
            self._active_stream = True
            self._last_stream_url = target_url
            self._last_stream_title = title
            return self.defer_playback(_start_stream)

        return _start_stream()

    def play_youtube(self, query: str, track_title: str | None = None, force_stream: bool = False, keep_autoplay: bool = False, duration: int = 0) -> bool:
        """Search and play a track from YouTube or local media cache."""
        if not keep_autoplay:
            self._playlist_autoplay = False

        target = query.strip()
        if not target:
            return False

        # Clean YouTube / YouTube Music platform suffixes and prefixes
        import re
        clean_target = re.sub(
            r"(?i)\s*(?:на\s+|в\s+|з\s+|через\s+)?(?:youtube\s+music|ютуб\s+м[ью]з[іе]к|ютуб\s+музика|youtube|ютуб|ютубі)\b",
            "",
            target,
        ).strip(" \"'.,:;-")
        if clean_target:
            target = clean_target

        if not target or target.lower() in (
            "пісню", "пісня", "музику", "музика", "музон", "трек",
            "якусь пісню", "просто пісню", "якусь музику", "щось", "що-небудь"
        ):
            target = "ADAM - Сильно Сильно"

        # ЖОРСТКЕ ТАБУ НА РОСІЙСЬКУ МУЗИКУ ТА КОНТЕНТ
        from server.services.ytmusic_service import is_russian_content
        if (
            is_russian_content(target)
            or (track_title and is_russian_content(track_title))
            or ((target.startswith("http://") or target.startswith("https://")) and _is_blocked_russian_url(target))
        ):
            self.logger.warning(f"Blocked Russian media playback query: '{target}' (Hard taboo policy)")
            return False

        display_title = track_title or target

        search_target = target if (target.startswith("http://") or target.startswith("https://")) else f"ytsearch1:{target}"

        if force_stream:
            try:
                cmd_g = [
                    _get_ytdlp_bin(),
                    "--extractor-args", "youtube:player_client=android,web",
                    "-f", "18/bestaudio/best",
                    "-g",
                    search_target
                ]
                res_g = subprocess.run(cmd_g, capture_output=True, text=True, timeout=10)
                if res_g.returncode == 0 and res_g.stdout.strip():
                    direct_url = res_g.stdout.strip().split("\n")[-1]
                    if direct_url.startswith("http"):
                        return self.play_file(direct_url, track_title=display_title)
            except Exception as e:
                self.logger.error(f"Instant stream URL extraction failed: {e}")

        # Check direct file path match first
        target_path = Path(target)
        if target_path.exists() and target_path.is_file():
            return self.play_file(str(target_path), track_title=display_title)
        if (self.media_dir / target).exists():
            return self.play_file(str(self.media_dir / target), track_title=display_title)

        # Check local media matches by name
        UA_LAT_TABLE = {
            'а': 'a', 'б': 'b', 'в': 'v', 'г': 'h', 'ґ': 'g', 'д': 'd', 'е': 'e', 'є': 'ye', 'ж': 'zh', 'з': 'z',
            'и': 'y', 'і': 'i', 'ї': 'yi', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p',
            'р': 'r', 'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'shch',
            'ь': '', 'ю': 'yu', 'я': 'ya'
        }
        clean_target = target_path.stem.replace("_", " ").lower()
        translit_target = "".join(UA_LAT_TABLE.get(ch, ch) for ch in clean_target)

        is_laptop_local_query = any(k in clean_target for k in (
            "ноутбук", "ноута", "ноут", "диск", "локальн", "комп"
        ))

        if self.media_dir.exists():
            local_candidates = [
                f for f in sorted(self.media_dir.iterdir())
                if f.is_file() and not f.name.endswith(".part") and not f.name.startswith("stream_") and not f.name.startswith("test_")
            ]
            for f in local_candidates:
                clean_name = f.stem.replace("_", " ").lower()
                words = [w for w in clean_target.split() if len(w) > 2]
                t_words = [w for w in translit_target.split() if len(w) > 2]
                if (
                    clean_target in clean_name
                    or clean_name in clean_target
                    or translit_target in clean_name
                    or clean_name in translit_target
                    or (words and all(word in clean_name for word in words))
                    or (t_words and all(word in clean_name for word in t_words))
                    or any(w in clean_name for w in t_words if len(w) > 3)
                    or any(w in clean_name for w in words if len(w) > 3)
                ):
                    return self.play_file(str(f), track_title=display_title or f.stem.replace("_", " ").title())

            # If user explicitly asked for local song from laptop without specific name
            if is_laptop_local_query and local_candidates:
                return self.play_file(str(local_candidates[0]), track_title=display_title or local_candidates[0].stem.replace("_", " ").title())

        # If not found locally, download/stream via yt-dlp
        import hashlib
        hash_name = hashlib.md5(target.encode("utf-8")).hexdigest()[:10]
        cached_file = self.media_dir / f"stream_{hash_name}.mp4"

        if cached_file.exists() and cached_file.stat().st_size > 100000:
            return self.play_file(str(cached_file), track_title=display_title, duration=duration)

        search_target = target if (target.startswith("http://") or target.startswith("https://")) else f"ytsearch1:{target}"
        ffmpeg_bin = _get_ffmpeg_bin()

        cmd_dl = [
            _get_ytdlp_bin(),
            "--ffmpeg-location", ffmpeg_bin,
            "--extractor-args", "youtube:player_client=android,web",
            "-f", "18/best[ext=mp4][height<=720]/136+140/best/bestaudio",
            "--no-playlist",
            "-o", str(cached_file),
            search_target
        ]
        if not os.environ.get("TESTING"):
            cmd_dl_cookies = list(cmd_dl)
            cmd_dl_cookies.insert(3, "--cookies-from-browser")
            cmd_dl_cookies.insert(4, "firefox")
        else:
            cmd_dl_cookies = cmd_dl

        try:
            subprocess.run(cmd_dl_cookies, capture_output=True, text=True, timeout=60)
            if not cached_file.exists() or cached_file.stat().st_size <= 10000:
                if cmd_dl_cookies != cmd_dl:
                    subprocess.run(cmd_dl, capture_output=True, text=True, timeout=60)

            if cached_file.exists() and cached_file.stat().st_size > 10000:
                try:
                    all_streams = sorted([f for f in self.media_dir.glob("stream_*.mp4") if f.is_file()], key=lambda x: x.stat().st_mtime)
                    if len(all_streams) > 8:
                        for old_st in all_streams[:-8]:
                            old_st.unlink(missing_ok=True)
                except Exception:
                    pass
                return self.play_file(str(cached_file), track_title=display_title, duration=duration)
        except Exception as e:
            self.logger.error(f"Error downloading audio for JBL: {e}")

        # Fallback: instant direct streaming via yt-dlp -g for long mixes or failed downloads
        try:
            cmd_g = [
                _get_ytdlp_bin(),
                "--extractor-args", "youtube:player_client=android,web",
                "-f", "18/bestaudio/best",
                "-g",
                search_target
            ]
            res_g = subprocess.run(cmd_g, capture_output=True, text=True, timeout=10)
            if res_g.returncode == 0 and res_g.stdout.strip():
                direct_url = res_g.stdout.strip().split("\n")[-1]
                if direct_url.startswith("http"):
                    return self.play_file(direct_url, track_title=display_title)
        except Exception as e:
            self.logger.error(f"Instant stream URL extraction failed: {e}")

        return False

    def play_playlist(self, playlist_name_or_id: str = "LM", shuffle: bool = False, track_id: str | None = None):
        """Play a track from user's YouTube Music playlist or Liked Songs with continuous auto-advance."""
        try:
            from server.services.ytmusic_service import ytmusic_service
            track = ytmusic_service.get_track_to_play(playlist_name_or_id, shuffle=shuffle, track_id=track_id)
            if not track:
                return False, None, None

            p_id = track.get("playlist_id", playlist_name_or_id)
            p_title = track.get("playlist_title", "Плейлист")
            t_title = track.get("title", "")
            uploader = track.get("uploader", "")
            if uploader.endswith(" - Topic"):
                uploader = uploader[:-8]
            target_query = f"{t_title} {uploader}".strip() if uploader else t_title
            duration = track.get("duration", 0)
            force_stream = bool(duration and duration > 600)

            # Enable auto-play queue for continuous playback
            self._playlist_autoplay = True
            self._playlist_id = p_id
            self._playlist_shuffle = shuffle

            ok = self.play_youtube(target_query, track_title=t_title, force_stream=force_stream, keep_autoplay=True, duration=duration)
            if ok:
                with self._lock:
                    self._current_track = f"🎵 {t_title}"
                    self._current_track_id = track.get("id")
                    self._current_track_duration = duration
            return ok, p_title, t_title
        except Exception as e:
            self.logger.error(f"Error playing playlist '{playlist_name_or_id}': {e}")
            return False, None, None

    def play_liked(self, shuffle: bool = False):
        """Play a track from user's Liked Music (Улюблені)."""
        return self.play_playlist("LM", shuffle=shuffle)

    def play_next(self, shuffle: bool | None = None):
        """Play next track from current YouTube Music playlist."""
        try:
            from server.services.ytmusic_service import ytmusic_service
            p_id = getattr(self, "_playlist_id", None) or ytmusic_service.current_playlist_id or "LM"
            if shuffle is not None:
                self._playlist_shuffle = shuffle
            self._playlist_autoplay = True
            self._playlist_id = p_id
            track = ytmusic_service.get_next_track_to_play(p_id, shuffle=self._playlist_shuffle)
            if not track:
                return False, None, None

            p_title = track.get("playlist_title", "Плейлист")
            t_title = track.get("title", "")
            uploader = track.get("uploader", "")
            if uploader.endswith(" - Topic"):
                uploader = uploader[:-8]
            target_query = f"{t_title} {uploader}".strip() if uploader else t_title
            duration = track.get("duration", 0)
            force_stream = bool(duration and duration > 600)

            ok = self.play_youtube(target_query, track_title=t_title, force_stream=force_stream, keep_autoplay=True, duration=duration)
            if ok:
                with self._lock:
                    self._current_track = f"🎵 {t_title}"
                    self._current_track_id = track.get("id")
                    self._current_track_duration = duration
            return ok, p_title, t_title
        except Exception as e:
            self.logger.error(f"Error playing next track: {e}")
            return False, None, None

    def play_prev(self, shuffle: bool | None = None):
        """Play previous track from current YouTube Music playlist."""
        try:
            from server.services.ytmusic_service import ytmusic_service
            p_id = getattr(self, "_playlist_id", None) or ytmusic_service.current_playlist_id or "LM"
            if shuffle is not None:
                self._playlist_shuffle = shuffle
            self._playlist_autoplay = True
            self._playlist_id = p_id
            track = ytmusic_service.get_prev_track_to_play(p_id, shuffle=self._playlist_shuffle)
            if not track:
                return False, None, None

            p_title = track.get("playlist_title", "Плейлист")
            t_title = track.get("title", "")
            uploader = track.get("uploader", "")
            if uploader.endswith(" - Topic"):
                uploader = uploader[:-8]
            target_query = f"{t_title} {uploader}".strip() if uploader else t_title
            duration = track.get("duration", 0)
            force_stream = bool(duration and duration > 600)

            ok = self.play_youtube(target_query, track_title=t_title, force_stream=force_stream, keep_autoplay=True, duration=duration)
            if ok:
                with self._lock:
                    self._current_track = f"🎵 {t_title}"
                    self._current_track_id = track.get("id")
                    self._current_track_duration = duration
            return ok, p_title, t_title
        except Exception as e:
            self.logger.error(f"Error playing previous track: {e}")
            return False, None, None

    def get_status(self) -> dict[str, Any]:
        """Get comprehensive speaker status."""
        connected = self.is_connected()
        playing = self.is_playing()
        volume = self.get_volume()

        elapsed = 0
        if playing and self._playback_start_time is not None:
            offset = getattr(self, "_playback_offset", 0)
            if self._is_paused and self._pause_time is not None:
                elapsed = int(self._pause_time - self._playback_start_time) + offset
            else:
                elapsed = int(time.time() - self._playback_start_time) + offset

        duration = getattr(self, "_current_track_duration", 0) or 0
        if duration > 0 and elapsed > duration:
            elapsed = duration

        track_title = self._current_track
        if not track_title and playing:
            last_t = getattr(self, "_last_stream_title", None)
            track_title = f"📻 {last_t}" if last_t else "Аудіопотік"

        upcoming = None
        if getattr(self, "_playlist_autoplay", False) or getattr(self, "_playlist_id", None):
            try:
                from server.services.ytmusic_service import ytmusic_service
                upcoming = ytmusic_service.get_upcoming_track(getattr(self, "_playlist_id", None))
            except Exception:
                pass

        speaker_items = []
        active_floor: str | None = None
        for s in self.get_configured_speakers():
            smac = s["mac"]
            sfloor = s.get("floor", "garage")
            is_active = (smac == self.mac)
            if is_active:
                active_floor = sfloor
            speaker_items.append({
                "mac": smac,
                "name": s["name"],
                "floor": sfloor,
                "active": is_active,
                "connected": self.is_connected(smac)
            })

        if active_floor is None:
            name_upper = (self.name or "").upper()
            if "JX-BT" in name_upper or "1-Й ПОВЕРХ" in name_upper or "1 ПОВЕРХ" in name_upper or "FLOOR1" in name_upper:
                active_floor = "floor1"
            else:
                active_floor = "garage"

        return {
            "mac": self.mac,
            "name": self.name,
            "floor": active_floor,
            "connected": connected,
            "volume": volume,
            "playing": playing,
            "paused": self._is_paused,
            "current_track": track_title if playing else None,
            "elapsed_seconds": max(0, elapsed),
            "duration_seconds": max(0, duration),
            "upcoming_track": upcoming,
            "can_seek": bool(duration > 0 and not getattr(self, "_active_stream", False)),
            "autoplay": getattr(self, "_playlist_autoplay", False),
            "sink_name": self.sink_name,
            "speakers": speaker_items
        }
