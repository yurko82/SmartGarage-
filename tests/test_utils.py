"""
tests/test_utils.py — Модульні тести для server/utils/{jsonstore,sysproc,paths,squad_board}.py
"""
from pathlib import Path

import pytest

from server.utils.jsonstore import JsonStore, atomic_dump, atomic_load
from server.utils.squad_board import SQUAD_BOT_SPECS, append_squad_event, get_squad_state
from server.utils.sysproc import SysProcError, safe_run


class TestJsonStore:
    def test_atomic_dump_and_load(self, tmp_path: Path):
        file_path = tmp_path / "test_data.json"
        payload = {"garage": "open", "temp": 21.5, "tags": ["rf", "ble"]}

        atomic_dump(payload, file_path)
        assert file_path.exists()

        loaded = atomic_load(file_path)
        assert loaded == payload

    def test_atomic_dump_creates_backup(self, tmp_path: Path):
        file_path = tmp_path / "config.json"
        atomic_dump({"version": 1}, file_path)

        # Overwrite with backup
        atomic_dump({"version": 2}, file_path, backup=True)
        bak_file = tmp_path / "config.json.bak"
        assert bak_file.exists()
        assert atomic_load(bak_file) == {"version": 1}
        assert atomic_load(file_path) == {"version": 2}

    def test_corrupted_json_fallback_and_backup(self, tmp_path: Path):
        file_path = tmp_path / "broken.json"
        file_path.write_text("{ broken json content: ", encoding="utf-8")

        res = atomic_load(file_path, default={"fallback": True})
        assert res == {"fallback": True}

        # Verify a .corrupted.*.bak was generated
        corrupted_files = list(tmp_path.glob("broken*.bak"))
        assert len(corrupted_files) >= 1

    def test_json_store_class_crud(self, tmp_path: Path):
        file_path = tmp_path / "store.json"
        store = JsonStore(file_path, default_factory=lambda: {"count": 0})

        data = store.load()
        assert data == {"count": 0}

        def increment(d):
            d["count"] += 5

        updated = store.update(increment)
        assert updated["count"] == 5

        # Check loaded again
        assert store.load()["count"] == 5


class TestSysProc:
    def test_safe_run_echo(self):
        proc = safe_run(["echo", "smartgarage_test"], timeout=2.0)
        assert proc.returncode == 0
        assert "smartgarage_test" in proc.stdout

    def test_safe_run_rejects_shell_true(self):
        with pytest.raises(ValueError, match="shell=True заборонено"):
            safe_run(["echo", "fail"], shell=True)  # type: ignore

    def test_safe_run_invalid_command(self):
        with pytest.raises(ValueError, match="непорожнім списком"):
            safe_run([])

    def test_safe_run_not_found(self):
        with pytest.raises(SysProcError, match="не знайдено"):
            safe_run(["non_existent_binary_xyz_12345"])

    def test_safe_run_timeout(self):
        with pytest.raises(SysProcError, match="Таймаут"):
            safe_run(["sleep", "2"], timeout=0.1)


class TestPaths:
    def test_paths_respect_smartgarage_data_dir(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        from server.utils import paths

        custom_root = tmp_path / "sg_isolated"
        monkeypatch.delenv("SMARTGARAGE_BOARD_DIR", raising=False)
        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(custom_root))

        assert paths.get_data_root() == custom_root
        assert paths.get_data_dir() == custom_root
        assert paths.get_devices_dir() == custom_root / "devices"
        assert paths.get_memory_dir() == custom_root / "memory"
        assert paths.get_logs_dir() == custom_root / "logs"
        assert paths.get_media_dir() == custom_root / "media"
        assert paths.get_rf_mappings_file() == custom_root / "config" / "rf_mappings.json"
        assert paths.get_squad_board_dir() == custom_root / ".agents" / "board"

        assert paths.get_devices_dir().is_dir()
        assert paths.get_memory_dir().is_dir()
        assert paths.get_logs_dir().is_dir()
        assert paths.get_media_dir().is_dir()
        assert paths.get_rf_mappings_file().parent.is_dir()
        assert paths.get_squad_board_dir().is_dir()

    def test_paths_fallback_to_repo_root_without_env(self, monkeypatch: pytest.MonkeyPatch):
        from server.utils import paths

        monkeypatch.delenv("SMARTGARAGE_BOARD_DIR", raising=False)
        monkeypatch.delenv("SMARTGARAGE_DATA_DIR", raising=False)

        assert paths.get_data_root() == paths.REPO_ROOT
        assert paths.get_data_dir() == paths.REPO_ROOT
        assert paths.get_devices_dir() == paths.REPO_ROOT / "devices"
        assert paths.get_memory_dir() == paths.REPO_ROOT / "memory"
        assert paths.get_logs_dir() == paths.REPO_ROOT / "logs"
        assert paths.get_media_dir() == paths.REPO_ROOT / "media"
        assert paths.get_rf_mappings_file() == paths.REPO_ROOT / "config" / "rf_mappings.json"
        assert paths.get_squad_board_dir() == paths.REPO_ROOT / ".agents" / "board"

    def test_squad_board_dir_override_and_repo_root_data_dir(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        from server.utils import paths

        explicit_board = tmp_path / "custom_board"
        monkeypatch.setenv("SMARTGARAGE_BOARD_DIR", str(explicit_board))
        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(tmp_path / "other_data"))
        assert paths.get_squad_board_dir() == explicit_board
        assert explicit_board.is_dir()

        monkeypatch.delenv("SMARTGARAGE_BOARD_DIR", raising=False)
        monkeypatch.setenv("SMARTGARAGE_DATA_DIR", str(paths.REPO_ROOT))
        assert paths.get_squad_board_dir() == paths.REPO_ROOT / ".agents" / "board"


class TestSquadBoard:
    def test_default_squad_state_in_empty_dir(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("SMARTGARAGE_BOARD_DIR", str(tmp_path / "empty_board"))

        state = get_squad_state()
        assert isinstance(state["updated_at"], float)
        assert state["contracts"] == []
        assert state["live_events"] == []

        bots = state["bots"]
        assert [b["id"] for b in bots] == [spec[0] for spec in SQUAD_BOT_SPECS]
        for bot in bots:
            assert bot["status"] == "IDLE"
            assert bot["raw_status"] == "IDLE (READY)"
            assert bot["last_updated"] == "—"
            assert bot["direction"]
            assert bot["task"]
            assert bot["last_check"]
            assert bot["note"]

    def test_parses_bot_cards_and_contracts_latest_first(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        board_dir = tmp_path / "board"
        board_dir.mkdir(parents=True)
        monkeypatch.setenv("SMARTGARAGE_BOARD_DIR", str(board_dir))

        (board_dir / "sg-web-ui.md").write_text(
            "# Картка суббота: `sg-web-ui`\n\n"
            "- **Напрямок**: Веб-сервер Flask та UI штабу\n"
            "- **Статус**: `WORKING`\n"
            "- **Останнє оновлення**: `2026-12-04 18:05`\n"
            "- **Поточне / Останнє завдання**: Будую сторінку /squad.\n"
            "- **Остання перевірка**: `152/152 PASSED`.\n"
            "- **Нотатка для сусідів**: Синхронізовано з sg-config-ops.\n",
            encoding="utf-8",
        )
        (board_dir / "sg-qa-auditor.md").write_text(
            "# Картка суббота: `sg-qa-auditor`\n\n"
            "- **Статус**: `DONE`\n",
            encoding="utf-8",
        )

        sync_lines = ["# CONTRACTS_SYNC\n", "\n"]
        for idx in range(1, 15):
            sync_lines.append(
                f"### [2026-12-04 17:{idx:02d}] `sg-config-ops` -> `sg-web-ui`, `sg-core` | Тема #{idx}\n"
            )
            sync_lines.append(f"- Перша деталь запису {idx}\n")
            sync_lines.append(f"- Друга деталь запису {idx}\n\n")
        (board_dir / "CONTRACTS_SYNC.md").write_text("".join(sync_lines), encoding="utf-8")

        state = get_squad_state()
        bots_by_id = {b["id"]: b for b in state["bots"]}

        assert bots_by_id["sg-web-ui"]["status"] == "WORKING"
        assert bots_by_id["sg-web-ui"]["raw_status"] == "WORKING"
        assert bots_by_id["sg-web-ui"]["last_updated"] == "2026-12-04 18:05"
        assert bots_by_id["sg-web-ui"]["task"] == "Будую сторінку /squad."
        assert bots_by_id["sg-qa-auditor"]["status"] == "DONE"
        assert bots_by_id["sg-core"]["status"] == "IDLE"

        contracts = state["contracts"]
        assert len(contracts) == 12
        assert contracts[0]["topic"] == "Тема #14"
        assert contracts[0]["from_bot"] == "sg-config-ops"
        assert contracts[0]["to_bots"] == "sg-web-ui, sg-core"
        assert contracts[0]["details"] == ["Перша деталь запису 14", "Друга деталь запису 14"]
        assert contracts[-1]["topic"] == "Тема #3"

    def test_append_squad_event_trims_to_100_and_returns_last_30(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        board_dir = tmp_path / "board_events"
        monkeypatch.setenv("SMARTGARAGE_BOARD_DIR", str(board_dir))

        with pytest.raises(ValueError, match="порожнім"):
            append_squad_event("sg-config-ops", "sg-web-ui", "   ")

        for idx in range(1, 106):
            ev = append_squad_event(
                from_bot="sg-config-ops",
                to_bot="sg-web-ui",
                text=f"Подія штабу #{idx}",
                kind="sync",
            )
            assert ev["id"].startswith("evt-")
            assert ev["kind"] == "sync"

        events_file = board_dir / "live_events.jsonl"
        stored_lines = events_file.read_text(encoding="utf-8").splitlines()
        assert len(stored_lines) == 100
        assert "Подія штабу #6" in stored_lines[0]
        assert "Подія штабу #105" in stored_lines[-1]

        state = get_squad_state()
        live_events = state["live_events"]
        assert len(live_events) == 30
        assert live_events[0]["text"] == "Подія штабу #76"
        assert live_events[-1]["text"] == "Подія штабу #105"
        assert all(
            set(item.keys()) == {"id", "ts", "time", "from_bot", "to_bot", "kind", "text"}
            for item in live_events
        )
