import json
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from server.logger.logger import Logger
from server.services.action_scheduler import ActionScheduler, action_scheduler


class AutomationEngine:

    @property
    def rules_path(self) -> Path:
        if getattr(self, "_custom_rules_path", None) is not None:
            return self._custom_rules_path  # type: ignore[return-value]
        from server.utils.paths import get_data_root
        return get_data_root() / "config" / "automation_rules.json"

    @rules_path.setter
    def rules_path(self, val: Path | str | None) -> None:
        self._custom_rules_path = Path(val) if val is not None else None

    def __init__(
        self,
        esp32: Any = None,
        projector: Any = None,
        memory: Any = None,
        logger: Any = None,
        rules_path: Path | str | None = None,
        scheduler: ActionScheduler | None = None,
        action_callback: Callable[[str, str, dict[str, Any]], Any] | None = None,
    ):
        self.esp32 = esp32
        self.projector = projector
        self.memory = memory
        self.logger = logger or Logger()
        self.enabled = True
        self._lock = threading.RLock()

        self._custom_rules_path = Path(rules_path) if rules_path is not None else None
        self.scheduler: ActionScheduler = scheduler or action_scheduler
        self.action_callback = action_callback

        # Track previous states to trigger edge-based automations
        self._last_car_present = False
        self._last_motion = False
        self._owner_present: bool | None = None
        self._last_activity_ts: float = time.time()

        # Deduplication & timer tracking
        self._inactivity_triggered_rules: set[str] = set()
        self._schedule_last_run: dict[str, str] = {}
        self._pending_rule_timers: dict[str, str] = {}
        self._execution_history: list[dict[str, Any]] = []

        self._rules_meta: dict[str, Any] = {
            "version": "1.0",
            "description": "Конфігурація правил автоматизації вимкнення освітлення Smart Garage.",
        }
        self.rules: list[dict[str, Any]] = []
        self.load_rules()

    def load_rules(self) -> list[dict[str, Any]]:
        """Завантажити декларативні правила автоматизації з JSON-файлу."""
        with self._lock:
            path = self.rules_path
            if not path.exists():
                self.rules = []
                return []
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    if "version" in raw:
                        self._rules_meta["version"] = raw["version"]
                    if "description" in raw:
                        self._rules_meta["description"] = raw["description"]
                    loaded_rules = raw.get("rules", [])
                elif isinstance(raw, list):
                    loaded_rules = raw
                else:
                    loaded_rules = []
                self.rules = [dict(r) for r in loaded_rules if isinstance(r, dict)]
            except Exception as e:
                self.logger.error(f"Помилка завантаження правил автоматизації з {path}: {e}")
                self.rules = []
            return [dict(r) for r in self.rules]

    def save_rules(self) -> bool:
        """Атомарно зберегти поточні правила автоматизації у JSON-файл."""
        with self._lock:
            path = self.rules_path
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                payload = {
                    "version": self._rules_meta.get("version", "1.0"),
                    "description": self._rules_meta.get(
                        "description",
                        "Конфігурація правил автоматизації вимкнення освітлення Smart Garage.",
                    ),
                    "rules": self.rules,
                }
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                tmp.replace(path)
                return True
            except Exception as e:
                self.logger.error(f"Помилка збереження правил автоматизації в {path}: {e}")
                return False

    def list_rules(self) -> list[dict[str, Any]]:
        """Повернути копію списку всіх правил автоматизації."""
        with self._lock:
            return [dict(r) for r in self.rules]

    def get_rule(self, rule_id: str) -> dict[str, Any] | None:
        """Отримати правило за його ідентифікатором."""
        with self._lock:
            for r in self.rules:
                if r.get("id") == rule_id:
                    return dict(r)
        return None

    def toggle_rule(self, rule_id: str, enabled: bool | None = None) -> dict[str, Any] | None:
        """Увімкнути або вимкнути правило автоматизації та зберегти конфігурацію."""
        with self._lock:
            target: dict[str, Any] | None = None
            for r in self.rules:
                if r.get("id") == rule_id:
                    target = r
                    break
            if target is None:
                return None

            new_state = (not bool(target.get("enabled", False))) if enabled is None else bool(enabled)
            target["enabled"] = new_state

            if not new_state:
                self._cancel_rule_timer_locked(rule_id)
                self._inactivity_triggered_rules.discard(rule_id)

            self.save_rules()
            return dict(target)

    def update_rule(
        self,
        rule_id: str,
        params: dict[str, Any] | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any] | None:
        """Оновити параметри та/або стан правила автоматизації."""
        with self._lock:
            target: dict[str, Any] | None = None
            for r in self.rules:
                if r.get("id") == rule_id:
                    target = r
                    break
            if target is None:
                return None

            if isinstance(params, dict):
                existing_params = dict(target.get("params") or {})
                existing_params.update(params)
                target["params"] = existing_params

            if enabled is not None:
                target["enabled"] = bool(enabled)
                if not target["enabled"]:
                    self._cancel_rule_timer_locked(rule_id)
                    self._inactivity_triggered_rules.discard(rule_id)

            self.save_rules()
            return dict(target)

    def _cancel_rule_timer_locked(self, rule_id: str) -> None:
        timer_id = self._pending_rule_timers.pop(rule_id, None)
        if timer_id and self.scheduler:
            self.scheduler.cancel(timer_id)

    def cancel_pending_timers(self) -> None:
        """Скасувати всі очікуючі таймери правил автоматизації."""
        with self._lock:
            for rule_id in list(self._pending_rule_timers.keys()):
                self._cancel_rule_timer_locked(rule_id)

    def _execute_rule(self, rule: dict[str, Any]) -> dict[str, Any]:
        """Виконати дію правила (через action_callback або контролер ESP32)."""
        rule_id = str(rule.get("id") or "")
        zone = str(rule.get("zone") or "").strip()
        action = str(rule.get("action") or "off").strip().lower()
        ok = False

        try:
            if self.action_callback is not None:
                ok = bool(self.action_callback(zone, action, dict(rule)))
            elif self.esp32 is not None:
                if zone in ("main", "main_light"):
                    if action == "off":
                        self.esp32.light_off()
                    else:
                        self.esp32.light_on()
                    ok = bool(getattr(self.esp32, "last_command_ok", True))
                elif zone in ("fan", "main_fan"):
                    if action == "off":
                        self.esp32.fan_off()
                    else:
                        self.esp32.fan_on()
                    ok = bool(getattr(self.esp32, "last_command_ok", True))
                elif hasattr(self.esp32, "control_zone"):
                    ok = bool(self.esp32.control_zone(zone, action))
        except Exception as e:
            self.logger.error(f"Помилка виконання правила автоматизації '{rule_id}': {e}")
            ok = False

        record = {
            "rule_id": rule_id,
            "zone": zone,
            "action": action,
            "success": ok,
            "timestamp": time.time(),
        }
        with self._lock:
            self._pending_rule_timers.pop(rule_id, None)
            self._execution_history.append(record)
            if len(self._execution_history) > 100:
                self._execution_history.pop(0)

        self.logger.info(
            f"⚙️ [AUTOMATION] Правило '{rule_id}' ({zone} -> {action}): {'успішно' if ok else 'не виконано'}"
        )
        return record

    def _schedule_departure_rule_locked(self, rule: dict[str, Any]) -> dict[str, Any]:
        rule_id = str(rule.get("id") or "")
        raw_params = rule.get("params")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        delay_seconds = max(0.0, float(params.get("delay_seconds", 60)))

        self._cancel_rule_timer_locked(rule_id)
        rule_snapshot = dict(rule)

        def _run_scheduled_rule() -> dict[str, Any]:
            return self._execute_rule(rule_snapshot)

        rec = self.scheduler.schedule(
            delay_seconds=delay_seconds,
            action_fn=_run_scheduled_rule,
            description=f"Автоматизація '{rule.get('name', rule_id)}'",
            session_id="automation",
        )
        self._pending_rule_timers[rule_id] = rec["id"]
        return {
            "rule_id": rule_id,
            "scheduled": True,
            "timer_id": rec["id"],
            "delay_seconds": delay_seconds,
        }

    def handle_presence_event(
        self,
        entry: dict[str, Any],
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        """Обробити подію присутності (ARRIVED/DEPARTED) для правил автоматизації."""
        if not self.enabled or not isinstance(entry, dict):
            return []

        event = str(entry.get("event") or "").upper()
        role = str(entry.get("role") or "").lower()
        name = str(entry.get("person_name") or "").lower()
        is_owner = ("owner" in role) or ("власник" in name)
        if not is_owner:
            return []

        cur_ts = float(now) if now is not None else time.time()
        results: list[dict[str, Any]] = []

        with self._lock:
            if event == "ARRIVED":
                self._owner_present = True
                self._last_activity_ts = cur_ts
                self._inactivity_triggered_rules.clear()
                for r in self.rules:
                    if r.get("trigger") == "owner_departure":
                        self._cancel_rule_timer_locked(str(r.get("id") or ""))
            elif event == "DEPARTED":
                self._owner_present = False
                for r in self.rules:
                    if r.get("enabled") and r.get("trigger") == "owner_departure":
                        results.append(self._schedule_departure_rule_locked(r))

        return results

    def evaluate_telemetry(
        self,
        telemetry: dict[str, Any],
        now: float | None = None,
        dt: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Called whenever new telemetry arrives from ESP32 or core polling."""
        if not self.enabled or not isinstance(telemetry, dict):
            return []

        cur_ts = float(now) if now is not None else time.time()
        cur_dt = dt if dt is not None else datetime.fromtimestamp(cur_ts)
        rules_to_execute: list[dict[str, Any]] = []
        scheduled_actions: list[dict[str, Any]] = []

        with self._lock:
            car_present = bool(telemetry.get("car_present"))
            motion = bool(telemetry.get("motion_detected"))

            presence_active: bool | None = None
            if "presence_active" in telemetry:
                presence_active = bool(telemetry.get("presence_active"))
            elif "owner_present" in telemetry:
                presence_active = bool(telemetry.get("owner_present"))
            else:
                presence_active = self._owner_present

            if "owner_present" in telemetry:
                new_owner_present = bool(telemetry.get("owner_present"))
                if self._owner_present is True and not new_owner_present:
                    for r in self.rules:
                        if r.get("enabled") and r.get("trigger") == "owner_departure":
                            scheduled_actions.append(self._schedule_departure_rule_locked(r))
                elif new_owner_present:
                    for r in self.rules:
                        if r.get("trigger") == "owner_departure":
                            self._cancel_rule_timer_locked(str(r.get("id") or ""))
                self._owner_present = new_owner_present

            if motion or car_present or presence_active is True:
                self._last_activity_ts = cur_ts
                self._inactivity_triggered_rules.clear()

            for rule in self.rules:
                if not rule.get("enabled"):
                    continue
                rule_id = str(rule.get("id") or "")
                trigger = str(rule.get("trigger") or "").strip()
                raw_rule_params = rule.get("params")
                rule_params: dict[str, Any] = raw_rule_params if isinstance(raw_rule_params, dict) else {}

                if trigger == "inactivity_timeout":
                    timeout_min = float(rule_params.get("timeout_minutes", 30))
                    timeout_sec = max(0.0, timeout_min * 60.0)
                    check_presence = bool(rule_params.get("check_presence", True))
                    if check_presence and presence_active is True:
                        continue
                    if not motion and (cur_ts - self._last_activity_ts) >= timeout_sec:
                        if rule_id not in self._inactivity_triggered_rules:
                            self._inactivity_triggered_rules.add(rule_id)
                            rules_to_execute.append(dict(rule))

                elif trigger == "time_schedule":
                    schedule_time = str(rule_params.get("schedule_time", "")).strip()
                    raw_days = rule_params.get("days_of_week", [1, 2, 3, 4, 5, 6, 7])
                    days = [int(d) for d in raw_days] if isinstance(raw_days, list) else [1, 2, 3, 4, 5, 6, 7]
                    date_key = cur_dt.strftime("%Y-%m-%d")
                    if schedule_time and cur_dt.isoweekday() in days and cur_dt.strftime("%H:%M") == schedule_time:
                        if self._schedule_last_run.get(rule_id) != date_key:
                            self._schedule_last_run[rule_id] = date_key
                            rules_to_execute.append(dict(rule))

            self._last_car_present = car_present
            self._last_motion = motion

        executed_actions = [self._execute_rule(r) for r in rules_to_execute]
        return scheduled_actions + executed_actions

    def scenario_car_arrival(self):
        """Scenario: Vehicle arrives home."""
        self.logger.info("🚗 Executing Scenario: Car Arrival")
        actions = []
        if self.esp32:
            self.esp32.light_on()
            actions.append("Освітлення увімкнено")

        if self.projector and self.projector.is_reachable():
            self.projector.render_and_send_slide(
                title="Ласкаво просимо додому!",
                subtitle="Сценарій: Прибуття авто",
                details=["Освітлення: 100%", "Паркувальне місце: Готове"]
            )
            actions.append("Слайд привітання на проекторі")

        return True, "🚗 Сценарій 'Прибуття авто' виконано: " + ", ".join(actions)

    def scenario_departure(self):
        """Scenario: Vehicle departs."""
        self.logger.info("🚗 Executing Scenario: Departure")
        actions = []
        if self.esp32:
            self.esp32.light_off()
            actions.append("Освітлення вимкнено")

        if self.projector:
            self.projector.stop_mirroring()
            self.projector.stop_video()
            actions.append("Проектор переведено в режим очікування")

        return True, "🔒 Сценарій 'Від'їзд' виконано: " + ", ".join(actions)

    def scenario_night_mode(self):
        """Scenario: Night Security Auto-Lock."""
        self.logger.info("🌙 Executing Scenario: Night Security Mode")
        actions = []
        if self.esp32:
            self.esp32.light_off()
            self.esp32.fan_off()
            actions.append("Всі прилади та освітлення знеструмлено")

        if self.projector:
            self.projector.stop_mirroring()
            self.projector.stop_video()
            actions.append("Проектор вимкнено")

        return True, "🌙 Сценарій 'Нічний режим' активовано: " + ", ".join(actions)

    def scenario_cinema_mode(self):
        """Scenario: Garage Cinema / Media Lounge."""
        self.logger.info("🍿 Executing Scenario: Garage Cinema")
        actions = []
        if self.esp32:
            self.esp32.light_off()
            self.esp32.fan_off()
            actions.append("Освітлення вимкнено")

        if self.projector and self.projector.is_reachable():
            self.projector.render_and_send_slide(
                title="Smart Garage Cinema",
                subtitle="Режим кінотеатру активовано",
                details=["Головне світло: Вимкнено", "Екран: HY350MAX Full HD", "Очікування вибору медіа..."]
            )
            actions.append("Проектор HY350MAX активовано")

        return True, "🍿 Сценарій 'Кінотеатр у гаражі' активовано: " + ", ".join(actions)

    def scenario_gas_alarm(self):
        """Scenario: Emergency Ventilation & Safety (Disabled: gas sensor not installed)."""
        self.logger.info("Сценарій аварійного газу відхилено: газовий датчик не встановлений.")
        return False, "⚠️ Функція недоступна: газовий датчик не встановлений."

    def list_scenarios(self):
        return """Доступні сценарії автоматизації Smart Garage:
  1. 🚗 'Прибуття авто' (команда: 'я приїхав', 'сценарій прибуття')
  2. 🔒 'Від'їзд' (команда: 'я поїхав', 'сценарій від'їзд')
  3. 🌙 'Нічний режим' (команда: 'добраніч', 'нічний режим')
  4. 🍿 'Кінотеатр у гаражі' (команда: 'кінотеатр', 'режим кіно')"""
