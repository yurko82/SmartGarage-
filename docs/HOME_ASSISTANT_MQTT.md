# Home Assistant MQTT Integration — Smart Garage Antigravity

> [!NOTE]
> **Опційний супутній сервіс:** MQTT Bridge для Home Assistant (`python -m server.services.mqtt_bridge`) є **необов'язковим** супутнім сервісом. Основний веб-сервер, голосовий асистент, Telegram-бот та локальна автоматизація Smart Garage працюють автономно без MQTT-брокера.

Цей документ описує підключення Smart Garage до Home Assistant через MQTT з підтримкою **MQTT Auto-Discovery**, налаштування безпеки брокера та приклад конфігурації для ручного налаштування (`configuration.yaml`).

---

## 1. Запуск та налаштування облікових даних

Перед запуском моста налаштуйте брокер Mosquitto та змінні оточення:

1. Задайте `MQTT_USER` (за замовчуванням `smartgarage`) та надійний `MQTT_PASSWORD` (мінімум 8 символів, без плейсхолдера `YOUR_MQTT_PASSWORD`) у файлі `.env`.
2. Запустіть скрипт генерації конфігурації паролів Mosquitto:
   ```bash
   bash scripts/provision_mosquitto.sh
   ```
3. Запустіть опційний MQTT Bridge:
   ```bash
   python -m server.services.mqtt_bridge
   ```
   *(Якщо `MQTT_ALLOW_ANONYMOUS` не увімкнено і `MQTT_PASSWORD` не задано або залишено плейсхолдер `YOUR_MQTT_PASSWORD`, міст завершить роботу з чіткою помилкою конфігурації).*

---

## 2. Контракт топіків ESP32 (`docs/MQTT_CONTRACT.md`)

Міст узгоджений із базовим контрактом `docs/MQTT_CONTRACT.md`:
* `smartgarage/esp32/telemetry` — вхідна телеметрія ESP32 (QoS 0, Retain `false`).
* `smartgarage/esp32/status` — LWT-статус зв'язку ESP32 (`online` / `offline`, QoS 1, Retain `true`).
* `smartgarage/esp32/cmd/relay` — команди керування реле світла/вентиляції у форматі `{"v": 1, "target": "light", "action": "on", "req_id": "..."}` (QoS 1).
* `smartgarage/esp32/ack` — підтвердження виконання команд від ESP32 (QoS 1).

---

## 3. Автоматичне виявлення (MQTT Discovery)

Smart Garage автоматично публікує конфігурації пристроїв у топіки `homeassistant/...` з флагом `retain: true`.
Усі сутності автоматично групуються під єдиним пристроєм **«Smart Garage Antigravity»** (`smartgarage_antigravity_core`).

### Створені сутності:
1. **Освітлення (Switch):** `switch.osvitlennya_garazha`
   - Команди: `ON`, `OFF` у топік `smartgarage/light/set` (транслюється в `smartgarage/esp32/cmd/relay`)
   - Стан: `ON`, `OFF` з топіка `smartgarage/light/state`
2. **Вентиляція (Switch):** `switch.ventilyatsiya_garazha`
   - Команди: `ON`, `OFF` у топік `smartgarage/fan/set` (транслюється в `smartgarage/esp32/cmd/relay`)
   - Стан: `ON`, `OFF` з топіка `smartgarage/fan/state`
3. **Клімат Підвалу:**
   - Температура: `sensor.pidval_temperatura` (`°C`)
   - Вологість: `sensor.pidval_vologist` (`%`)
4. **Клімат 2-го поверху:**
   - Температура: `sensor.2_y_poverkh_temperatura` (`°C`)
   - Вологість: `sensor.2_y_poverkh_vologist` (`%`)
5. **Статус AI Antigravity:** `sensor.status_ai_antigravity` (`idle` / `processing`)
6. **Остання відповідь AI:** `sensor.ostannya_vidpovid_ai`

---

## 4. Ручне налаштування (Manual `configuration.yaml` для Home Assistant)

Якщо ви віддаєте перевагу ручному опису сутностей у Home Assistant замість або на додаток до Auto-Discovery, додайте наступні секції до вашого файлу `configuration.yaml`:

```yaml
mqtt:
  # 💡 Освітлення та 💨 Вентиляція
  switch:
    - name: "Освітлення Гаража"
      unique_id: "manual_smartgarage_light"
      command_topic: "smartgarage/light/set"
      state_topic: "smartgarage/light/state"
      payload_on: "ON"
      payload_off: "OFF"
      state_on: "ON"
      state_off: "OFF"
      icon: "mdi:lightbulb"
      availability_topic: "smartgarage/bridge/status"

    - name: "Вентиляція Гаража"
      unique_id: "manual_smartgarage_fan"
      command_topic: "smartgarage/fan/set"
      state_topic: "smartgarage/fan/state"
      payload_on: "ON"
      payload_off: "OFF"
      state_on: "ON"
      state_off: "OFF"
      icon: "mdi:fan"
      availability_topic: "smartgarage/bridge/status"

  # 🌡️ Кліматичні сенсори та статус AI
  sensor:
    - name: "Підвал Температура"
      unique_id: "manual_smartgarage_basement_temp"
      state_topic: "smartgarage/telemetry"
      value_template: "{{ value_json.floors.basement.temperature }}"
      unit_of_measurement: "°C"
      device_class: temperature
      state_class: measurement
      availability_topic: "smartgarage/bridge/status"

    - name: "Підвал Вологість"
      unique_id: "manual_smartgarage_basement_hum"
      state_topic: "smartgarage/telemetry"
      value_template: "{{ value_json.floors.basement.humidity }}"
      unit_of_measurement: "%"
      device_class: humidity
      state_class: measurement
      availability_topic: "smartgarage/bridge/status"

    - name: "2-й поверх Температура"
      unique_id: "manual_smartgarage_floor2_temp"
      state_topic: "smartgarage/telemetry"
      value_template: "{{ value_json.floors.floor2.temperature }}"
      unit_of_measurement: "°C"
      device_class: temperature
      state_class: measurement
      availability_topic: "smartgarage/bridge/status"

    - name: "2-й поверх Вологість"
      unique_id: "manual_smartgarage_floor2_hum"
      state_topic: "smartgarage/telemetry"
      value_template: "{{ value_json.floors.floor2.humidity }}"
      unit_of_measurement: "%"
      device_class: humidity
      state_class: measurement
      availability_topic: "smartgarage/bridge/status"

    - name: "Статус AI Antigravity"
      unique_id: "manual_smartgarage_ai_status"
      state_topic: "smartgarage/ai/status"
      icon: "mdi:robot"
      availability_topic: "smartgarage/bridge/status"

    - name: "Остання відповідь AI"
      unique_id: "manual_smartgarage_ai_response"
      state_topic: "smartgarage/ai/response"
      icon: "mdi:chat-processing"
      availability_topic: "smartgarage/bridge/status"
```

---

## 5. Надсилання довільних AI-команд з Home Assistant
Ви можете надіслати будь-яку текстову команду AI-помічнику з автоматизації або скрипта Home Assistant через дію `mqtt.publish`:

```yaml
service: mqtt.publish
data:
  topic: "smartgarage/ai/command"
  payload: "Юрій приїхав у гараж, провітри підвал і підготуй освітлення"
```
Відповідь штучного інтелекту буде опубліковано в топік `smartgarage/ai/response`.
