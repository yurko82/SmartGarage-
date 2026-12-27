/*
 * Smart Garage — ESP8266 Basement Node v1.0.0
 * Вузол підвалу (прямо біля блоку реле):
 *  - CC1101 433.92 МГц ASK/OOK (RX пульта + TX керування реле підвалу)
 *  - AHT10 I2C (температура та вологість підвалу -> floors.basement)
 *  - Wi-Fi + Mosquitto MQTT (з підтримкою smartgarage/esp32/ack та req_id) + USB Serial
 */

#include <Arduino.h>
#include <ESP8266WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <Wire.h>
#include <Adafruit_AHTX0.h>
#include <RCSwitch.h>

#if __has_include("secrets.h")
#include "secrets.h"
#endif

#ifndef WIFI_SSID
#define WIFI_SSID "YOUR_WIFI_SSID"
#endif
#ifndef WIFI_PASSWORD
#define WIFI_PASSWORD "YOUR_WIFI_PASSWORD"
#endif
#ifndef MQTT_BROKER
#define MQTT_BROKER "192.168.100.198"
#endif
#ifndef MQTT_PORT
#define MQTT_PORT 1883
#endif
#ifndef MQTT_USER
#define MQTT_USER "smartgarage"
#endif
#ifndef MQTT_PASSWORD
#define MQTT_PASSWORD "YOUR_MQTT_PASSWORD"
#endif

// --- Розпіновка Wemos D1 Mini (ESP8266EX) — Підвал v1.1 ---
// Режим підвалу без CC1101: D5 = Реле світла, D6 = PIR датчик руху, A0 = Фоторезистор, D1/D4 = AHT10, D2 = RX 433 МГц
#define ENABLE_CC1101 0
#define ENABLE_SIMPLE_RF_RX 1

// Реле світла (3-піновий модуль: VCC/GND/IN) та PIR датчик руху (VCC/OUT/GND)
#define PIN_RELAY_LIGHT 14  // D5
#define PIN_PIR_MOTION  12  // D6

// CC1101 (резерв, вимкнено при ENABLE_CC1101 == 0)
#define PIN_CC_SCK   14  // D5
#define PIN_CC_MISO  12  // D6
#define PIN_CC_MOSI  13  // D7
#define PIN_CC_CSN   15  // D8 (10k pull-down на платі; вхід CSN CC1101 не блокує бут)
#define PIN_CC_GDO0   4  // D2 (безпечний пін з апаратним перериванням)

// AHT10 (I2C)
#define PIN_I2C_SDA   5  // D1
#define PIN_I2C_SCL   2  // D4 (на модулі AHT10 є pull-up 3.3V -> тримає GPIO2 HIGH при буті)

#define RF_PULSE_LENGTH 355
#define TELEMETRY_INTERVAL_MS 10000UL

// Фоторезистор (голий LDR через дільник: 3V3 -> LDR -> A0 -> 10 кОм -> GND)
#define PIN_LIGHT_ADC A0
#define LIGHT_HYSTERESIS 30

// --- MQTT топіки (сумісні з docs/MQTT_CONTRACT.md) ---
static const char* TOPIC_STATUS    = "smartgarage/esp32/status";
static const char* TOPIC_TELEMETRY = "smartgarage/esp32/telemetry";
static const char* TOPIC_COMMAND   = "smartgarage/esp32/command";
static const char* TOPIC_ACK       = "smartgarage/esp32/ack";
static const char* TOPIC_RF_RX     = "smartgarage/rf/rx";
static const char* TOPIC_RF_EVENT  = "smartgarage/esp32/rf/event";
static const char* TOPIC_RF_TX     = "smartgarage/rf/tx";
static const char* TOPIC_CMD_RF_TX = "smartgarage/esp32/cmd/rf_tx";

WiFiClient wifiClient;
PubSubClient mqttClient(wifiClient);
Adafruit_AHTX0 aht;
RCSwitch mySwitch;

bool ahtAvailable = false;
float lastTemp = NAN;
float lastHum = NAN;
bool cc1101Available = false;
bool rfLearningActive = false;
unsigned long rfLearningEndMs = 0;
unsigned long lastTelemetryMs = 0;
unsigned long lastMqttRetryMs = 0;
unsigned long lastRxKeepAliveMs = 0;
unsigned long telemetrySeq = 0;
uint32_t bootNonce = 0;
int lightAdcThreshold = 350;
int lastLightRaw = 0;
bool lastBasementLight = false;
bool relayActiveLow = false;
bool basementRelayState = false;
bool basementAutoMode = true;
bool lastMotionState = false;
unsigned long lastMotionMs = 0;
unsigned long motionTimeoutSec = 180;
int ahtFailCount = 0;

static void applyBasementRelay(bool on) {
    basementRelayState = on;
    int level = relayActiveLow ? (on ? LOW : HIGH) : (on ? HIGH : LOW);
    digitalWrite(PIN_RELAY_LIGHT, level);
}

struct AckEntry {
    char req_id[48];
    bool ok;
};
static AckEntry s_recentAck[16];
static int s_recentAckPos = 0;

// --- Bit-Bang SPI для CC1101 ---
static uint8_t spiByte(uint8_t val) {
    uint8_t in = 0;
    for (int i = 7; i >= 0; i--) {
        digitalWrite(PIN_CC_MOSI, (val >> i) & 1);
        delayMicroseconds(5);
        digitalWrite(PIN_CC_SCK, HIGH);
        delayMicroseconds(5);
        in = (in << 1) | digitalRead(PIN_CC_MISO);
        digitalWrite(PIN_CC_SCK, LOW);
        delayMicroseconds(5);
    }
    return in;
}

static void ccWrite(uint8_t addr, uint8_t val) {
    digitalWrite(PIN_CC_SCK, LOW);
    digitalWrite(PIN_CC_CSN, LOW);
    delayMicroseconds(5);
    uint32_t to = 2000;
    while (digitalRead(PIN_CC_MISO) && --to) delayMicroseconds(1);
    spiByte(addr);
    spiByte(val);
    digitalWrite(PIN_CC_CSN, HIGH);
    delayMicroseconds(10);
}

static uint8_t ccRead(uint8_t addr) {
    digitalWrite(PIN_CC_SCK, LOW);
    digitalWrite(PIN_CC_CSN, LOW);
    delayMicroseconds(5);
    uint32_t to = 2000;
    while (digitalRead(PIN_CC_MISO) && --to) delayMicroseconds(1);
    spiByte(addr | 0x80);
    uint8_t v = spiByte(0x00);
    digitalWrite(PIN_CC_CSN, HIGH);
    delayMicroseconds(10);
    return v;
}

static uint8_t ccReadStatus(uint8_t addr) {
    digitalWrite(PIN_CC_SCK, LOW);
    digitalWrite(PIN_CC_CSN, LOW);
    delayMicroseconds(5);
    uint32_t to = 2000;
    while (digitalRead(PIN_CC_MISO) && --to) delayMicroseconds(1);
    spiByte(addr | 0xC0);
    uint8_t v = spiByte(0x00);
    digitalWrite(PIN_CC_CSN, HIGH);
    delayMicroseconds(10);
    return v;
}

static uint8_t ccStrobe(uint8_t strobe) {
    digitalWrite(PIN_CC_SCK, LOW);
    digitalWrite(PIN_CC_CSN, LOW);
    delayMicroseconds(5);
    uint32_t to = 2000;
    while (digitalRead(PIN_CC_MISO) && --to) delayMicroseconds(1);
    uint8_t st = spiByte(strobe);
    digitalWrite(PIN_CC_CSN, HIGH);
    delayMicroseconds(10);
    return st;
}

static void ccWriteBurst(uint8_t addr, const uint8_t* data, uint8_t len) {
    digitalWrite(PIN_CC_SCK, LOW);
    digitalWrite(PIN_CC_CSN, LOW);
    delayMicroseconds(5);
    uint32_t to = 2000;
    while (digitalRead(PIN_CC_MISO) && --to) delayMicroseconds(1);
    spiByte(addr | 0x40);
    for (uint8_t i = 0; i < len; i++) spiByte(data[i]);
    digitalWrite(PIN_CC_CSN, HIGH);
    delayMicroseconds(10);
}

static void configureCC1101() {
    pinMode(PIN_CC_CSN, OUTPUT);
    pinMode(PIN_CC_SCK, OUTPUT);
    pinMode(PIN_CC_MOSI, OUTPUT);
    pinMode(PIN_CC_MISO, INPUT_PULLUP);
    digitalWrite(PIN_CC_CSN, HIGH);
    digitalWrite(PIN_CC_SCK, LOW);

    ccStrobe(0x30); // SRES
    delay(5);

    uint8_t ver = ccReadStatus(0x31);
    if (ver == 0x14 || ver == 0x34 || (ver > 0 && ver != 0xFF && (ver & 0x0F) == 0x04)) {
        cc1101Available = true;
    } else {
        cc1101Available = false;
        Serial.printf("[CC1101] Не знайдено (VER=0x%02X)\n", ver);
        return;
    }

    // 433.92 МГц ASK/OOK (SmartRC-CC1101 + TI DN022)
    ccWrite(0x02, 0x0D); // IOCFG0: Serial Data Output (RX)
    ccWrite(0x03, 0x47); // FIFOTHR
    ccWrite(0x07, 0x04); // PKTCTRL1
    ccWrite(0x08, 0x32); // PKTCTRL0: Async serial mode
    ccWrite(0x0B, 0x06); // FSCTRL1
    ccWrite(0x0D, 0x10); // FREQ2 (433.92 MHz @ 26MHz)
    ccWrite(0x0E, 0xB0); // FREQ1
    ccWrite(0x0F, 0x71); // FREQ0
    ccWrite(0x10, 0x17); // MDMCFG4: RxBW ~650 kHz
    ccWrite(0x11, 0x83); // MDMCFG3
    ccWrite(0x12, 0x30); // MDMCFG2: ASK/OOK
    ccWrite(0x13, 0x22); // MDMCFG1
    ccWrite(0x14, 0xF8); // MDMCFG0
    ccWrite(0x15, 0x15); // DEVIATN
    ccWrite(0x18, 0x18); // MCSM0
    ccWrite(0x19, 0x16); // FOCCFG
    ccWrite(0x1B, 0x03); // AGCCTRL2
    ccWrite(0x1C, 0x00); // AGCCTRL1
    ccWrite(0x1D, 0x92); // AGCCTRL0
    ccWrite(0x21, 0xB6); // FREND1
    ccWrite(0x22, 0x11); // FREND0: PA_POWER=1
    ccWrite(0x23, 0xE9); // FSCAL3
    ccWrite(0x24, 0x2A); // FSCAL2
    ccWrite(0x25, 0x00); // FSCAL1
    ccWrite(0x26, 0x1F); // FSCAL0
    ccWrite(0x2C, 0x81); // TEST2
    ccWrite(0x2D, 0x35); // TEST1
    ccWrite(0x2E, 0x09); // TEST0

    const uint8_t paTable[8] = {0x00, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00};
    ccWriteBurst(0x3E, paTable, 8);

    Serial.printf("[CC1101] Ініціалізовано (VER=0x%02X) на D5/D6/D7/D8/D2\n", ver);
}

static void enableRfReceive() {
    if (!cc1101Available) return;
    pinMode(PIN_CC_GDO0, INPUT);
    ccWrite(0x02, 0x0D); // RX data out
    ccStrobe(0x36);      // SIDLE
    delayMicroseconds(500);
    ccStrobe(0x3A);      // SFRX
    ccStrobe(0x34);      // SRX
    delayMicroseconds(800);
    mySwitch.enableReceive(digitalPinToInterrupt(PIN_CC_GDO0));
    mySwitch.setReceiveTolerance(80);
}

static bool transmitRfCode(unsigned long code, unsigned int repeats, unsigned int pulseLength, uint8_t* outState) {
    if (!cc1101Available) return false;
    if (pulseLength < 100 || pulseLength > 1000) pulseLength = RF_PULSE_LENGTH;

    mySwitch.disableReceive();
    pinMode(PIN_CC_GDO0, INPUT);

    ccStrobe(0x36); // SIDLE
    delayMicroseconds(500);
    ccWrite(0x02, 0x2E); // IOCFG0: High-Z TX input
    ccWrite(0x08, 0x32); // Async serial
    ccWrite(0x12, 0x30); // ASK/OOK
    ccWrite(0x22, 0x11); // PA_POWER = 1
    const uint8_t paTable[8] = {0x00, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00};
    ccWriteBurst(0x3E, paTable, 8);

    ccStrobe(0x35); // STX
    delayMicroseconds(1000);

    uint8_t marc = ccReadStatus(0x35) & 0x1F;
    if (outState) *outState = marc;
    bool txOk = (marc == 0x13);

    if (txOk) {
        mySwitch.enableTransmit(PIN_CC_GDO0);
        mySwitch.setProtocol(1, pulseLength);
        mySwitch.setRepeatTransmit(repeats);
        mySwitch.send(code, 24);
        mySwitch.disableTransmit();
    } else {
        Serial.printf("[RF433] Помилка TX: MARCSTATE=0x%02X\n", marc);
    }

    pinMode(PIN_CC_GDO0, INPUT);
    enableRfReceive();
    return txOk;
}

static void publishAck(const char* reqId, bool ok, const char* action, const char* details, bool duplicate) {
    if (!mqttClient.connected() || !reqId || !reqId[0]) return;
    JsonDocument doc;
    doc["v"] = 1;
    doc["req_id"] = reqId;
    doc["status"] = ok ? "ok" : "error";
    doc["action"] = action;
    doc["details"] = details;
    if (duplicate) doc["duplicate"] = true;
    String body;
    serializeJson(doc, body);
    mqttClient.publish(TOPIC_ACK, body.c_str(), false);
}

static void readBasementLightAdc() {
    long sum = 0;
    const int samples = 8;
    for (int i = 0; i < samples; i++) {
        sum += analogRead(PIN_LIGHT_ADC);
        delay(2);
    }
    lastLightRaw = (int)(sum / samples);
    if (!lastBasementLight && lastLightRaw >= (lightAdcThreshold + LIGHT_HYSTERESIS)) {
        lastBasementLight = true;
    } else if (lastBasementLight && lastLightRaw <= (lightAdcThreshold - LIGHT_HYSTERESIS)) {
        lastBasementLight = false;
    }
}

static String buildTelemetryJson() {
    if (ahtAvailable) {
        sensors_event_t hum, temp;
        if (aht.getEvent(&hum, &temp)) {
            lastTemp = round(temp.temperature * 10.0f) / 10.0f;
            lastHum = round(hum.relative_humidity);
        }
    }
    readBasementLightAdc();

    JsonDocument doc;
    if (bootNonce == 0) bootNonce = ESP.getChipId() ^ millis();
    telemetrySeq++;
    doc["v"] = 1;
    doc["seq"] = telemetrySeq;
    doc["nonce"] = String(bootNonce, HEX) + "-" + String(telemetrySeq);
    doc["online"] = true;
    doc["node"] = "esp8266_basement";
    doc["wifi_ip"] = (WiFi.status() == WL_CONNECTED) ? WiFi.localIP().toString() : "offline";
    doc["wifi_rssi"] = (WiFi.status() == WL_CONNECTED) ? WiFi.RSSI() : 0;
    doc["uptime_sec"] = millis() / 1000;
    doc["basement_light_raw"] = lastLightRaw;
    doc["basement_light"] = lastBasementLight;
    doc["basement_light_threshold"] = lightAdcThreshold;
    doc["basement_light_relay"] = basementRelayState;
    doc["basement_light_mode"] = basementAutoMode ? "auto" : "manual";
    doc["basement_motion"] = lastMotionState;
    doc["basement_motion_timeout_sec"] = motionTimeoutSec;

    JsonObject fl = doc["floors"].to<JsonObject>();
    JsonObject fb = fl["basement"].to<JsonObject>();
    fb["name"] = "Підвал (ESP8266-AHT10)";
    fb["floor"] = "basement";
    fb["mac"] = "ESP8266-AHT10";
    bool valid = ahtAvailable && !isnan(lastTemp) && !isnan(lastHum);
    fb["online"] = valid;
    if (valid) {
        fb["temperature"] = lastTemp;
        fb["humidity"] = lastHum;
        fb["last_read_ago_sec"] = 0;
        doc["temperature"] = lastTemp;
        doc["humidity"] = lastHum;
    } else {
        fb["temperature"] = nullptr;
        fb["humidity"] = nullptr;
        fb["last_read_ago_sec"] = -1;
        doc["temperature"] = nullptr;
        doc["humidity"] = nullptr;
    }

    String out;
    serializeJson(doc, out);
    return out;
}

static String buildDiagnosticsJson() {
    uint8_t ver = cc1101Available ? ccReadStatus(0x31) : 0;
    uint8_t marc = cc1101Available ? (ccReadStatus(0x35) & 0x1F) : 0;
    uint8_t rssiRaw = cc1101Available ? ccReadStatus(0x34) : 128;
    int rssiDbm = (rssiRaw >= 128) ? ((int)rssiRaw - 256) / 2 - 74 : ((int)rssiRaw) / 2 - 74;

    JsonDocument doc;
    doc["diag"] = cc1101Available ? "spi_active" : "offline";
    doc["node"] = "esp8266_basement";
    char verBuf[8];
    snprintf(verBuf, sizeof(verBuf), "0x%02X", ver);
    doc["ver"] = verBuf;
    doc["marc"] = marc;
    doc["rssi"] = rssiDbm;
    doc["gdo0"] = digitalRead(PIN_CC_GDO0);
    doc["gdo0_pin"] = PIN_CC_GDO0;
    doc["bb_tw"] = cc1101Available ? 66 : 0;
    JsonArray fArr = doc["f"].to<JsonArray>();
    fArr.add(cc1101Available ? ccRead(0x0D) : 0);
    fArr.add(cc1101Available ? ccRead(0x0E) : 0);
    fArr.add(cc1101Available ? ccRead(0x0F) : 0);
    String out;
    serializeJson(doc, out);
    return out;
}

static void handleCommandText(String cmd) {
    cmd.trim();
    if (cmd.length() == 0) return;

    if (cmd.equalsIgnoreCase("PING") || cmd.equalsIgnoreCase("CMD:PING")) {
        Serial.println("RESP:{\"status\":\"ok\",\"pong\":true,\"node\":\"esp8266_basement\"}");
    } else if (cmd.equalsIgnoreCase("STATUS") || cmd.equalsIgnoreCase("CMD:STATUS")) {
        Serial.println("RESP:" + buildTelemetryJson());
    } else if (cmd.equalsIgnoreCase("DIAG") || cmd.equalsIgnoreCase("CMD:DIAG") || cmd.equalsIgnoreCase("CMD:RF_DIAG")) {
        Serial.println("RESP:" + buildDiagnosticsJson());
    } else if (cmd.startsWith("CMD:RF_LEARN:START") || cmd.startsWith("RF_LEARN:START")) {
        int col = cmd.lastIndexOf(':');
        int dur = (col != -1) ? cmd.substring(col + 1).toInt() : 600;
        if (dur <= 0) dur = 600;
        rfLearningActive = true;
        rfLearningEndMs = millis() + (unsigned long)dur * 1000UL;
        Serial.printf("RESP:{\"status\":\"ok\",\"rf_learning\":true,\"duration_sec\":%d}\n", dur);
    } else if (cmd.equalsIgnoreCase("CMD:RF_LEARN:STOP") || cmd.equalsIgnoreCase("RF_LEARN:STOP")) {
        rfLearningActive = false;
        Serial.println("RESP:{\"status\":\"ok\",\"rf_learning\":false}");
    } else if (cmd.startsWith("CMD:LIGHT_THRESHOLD:") || cmd.startsWith("LIGHT_THRESHOLD:")) {
        int col = cmd.lastIndexOf(':');
        int thr = (col != -1) ? cmd.substring(col + 1).toInt() : 350;
        if (thr < 50) thr = 50;
        if (thr > 950) thr = 950;
        lightAdcThreshold = thr;
        readBasementLightAdc();
        Serial.printf("RESP:{\"status\":\"ok\",\"basement_light_threshold\":%d,\"basement_light_raw\":%d,\"basement_light\":%s}\n",
                      lightAdcThreshold, lastLightRaw, lastBasementLight ? "true" : "false");
    } else if (cmd.equalsIgnoreCase("CMD:LIGHT:ON") || cmd.equalsIgnoreCase("LIGHT:ON")) {
        basementAutoMode = false;
        applyBasementRelay(true);
        Serial.println("RESP:{\"status\":\"ok\",\"basement_light_relay\":true,\"mode\":\"manual\"}");
    } else if (cmd.equalsIgnoreCase("CMD:LIGHT:OFF") || cmd.equalsIgnoreCase("LIGHT:OFF")) {
        basementAutoMode = false;
        applyBasementRelay(false);
        Serial.println("RESP:{\"status\":\"ok\",\"basement_light_relay\":false,\"mode\":\"manual\"}");
    } else if (cmd.equalsIgnoreCase("CMD:LIGHT:TOGGLE") || cmd.equalsIgnoreCase("LIGHT:TOGGLE")) {
        basementAutoMode = false;
        applyBasementRelay(!basementRelayState);
        Serial.printf("RESP:{\"status\":\"ok\",\"basement_light_relay\":%s,\"mode\":\"manual\"}\n",
                      basementRelayState ? "true" : "false");
    } else if (cmd.equalsIgnoreCase("CMD:LIGHT:AUTO") || cmd.equalsIgnoreCase("LIGHT:AUTO")) {
        basementAutoMode = true;
        Serial.println("RESP:{\"status\":\"ok\",\"mode\":\"auto\"}");
    } else if (cmd.startsWith("CMD:MOTION_TIMEOUT:") || cmd.startsWith("MOTION_TIMEOUT:")) {
        int col = cmd.lastIndexOf(':');
        long sec = (col != -1) ? cmd.substring(col + 1).toInt() : 180;
        if (sec < 10) sec = 10;
        if (sec > 3600) sec = 3600;
        motionTimeoutSec = (unsigned long)sec;
        Serial.printf("RESP:{\"status\":\"ok\",\"basement_motion_timeout_sec\":%lu}\n", motionTimeoutSec);
    } else if (cmd.startsWith("CMD:RELAY_INVERT:") || cmd.startsWith("RELAY_INVERT:")) {
        int col = cmd.lastIndexOf(':');
        relayActiveLow = (col != -1 && cmd.substring(col + 1).toInt() != 0);
        applyBasementRelay(basementRelayState);
        Serial.printf("RESP:{\"status\":\"ok\",\"relay_active_low\":%s}\n", relayActiveLow ? "true" : "false");
    } else if (cmd.startsWith("CMD:RF_SEND:") || cmd.startsWith("RF_SEND:")) {
        int prefixLen = cmd.startsWith("CMD:") ? 12 : 8;
        String args = cmd.substring(prefixLen);
        args.trim();
        int sep = args.indexOf(':');
        unsigned long code = (sep != -1) ? strtoul(args.substring(0, sep).c_str(), nullptr, 0) : strtoul(args.c_str(), nullptr, 0);
        unsigned int delayUs = (sep != -1) ? (unsigned int)args.substring(sep + 1).toInt() : RF_PULSE_LENGTH;
        if (code > 0) {
            uint8_t txState = 0;
            bool ok = transmitRfCode(code, 15, delayUs, &txState);
            Serial.printf("RESP:{\"status\":\"%s\",\"rf_sent\":%lu,\"hex\":\"0x%lX\",\"tx_ok\":%s,\"tx_state\":%d,\"rx_restored\":true}\n",
                          ok ? "ok" : "error", code, code, ok ? "true" : "false", txState);
        }
    }
}

static void onMqttMessage(char* topic, byte* payload, unsigned int length) {
    char buf[384];
    unsigned int n = (length < sizeof(buf) - 1) ? length : sizeof(buf) - 1;
    memcpy(buf, payload, n);
    buf[n] = '\0';
    String sTopic(topic);
    String sMsg(buf);
    sMsg.trim();

    if (sTopic == TOPIC_RF_TX || sTopic == TOPIC_CMD_RF_TX) {
        if (sMsg.startsWith("{")) {
            JsonDocument doc;
            if (deserializeJson(doc, sMsg) == DeserializationError::Ok) {
                const char* reqId = doc["req_id"] | "";
                if (reqId[0]) {
                    for (int i = 0; i < 16; i++) {
                        if (strcmp(s_recentAck[i].req_id, reqId) == 0) {
                            publishAck(reqId, s_recentAck[i].ok, "rf_tx", "Duplicate req_id", true);
                            return;
                        }
                    }
                }
                unsigned long code = doc["code"] | 0;
                int repeats = doc["repeats"] | 10;
                unsigned int delayUs = doc["delay"] | (doc["pulse_length"] | RF_PULSE_LENGTH);
                bool ok = (code > 0) && transmitRfCode(code, (unsigned int)repeats, delayUs, nullptr);
                if (reqId[0]) {
                    strncpy(s_recentAck[s_recentAckPos].req_id, reqId, 47);
                    s_recentAck[s_recentAckPos].req_id[47] = '\0';
                    s_recentAck[s_recentAckPos].ok = ok;
                    s_recentAckPos = (s_recentAckPos + 1) % 16;
                    publishAck(reqId, ok, "rf_tx", ok ? "Transmitted" : "CC1101 TX failed", false);
                }
            }
        } else {
            unsigned long code = strtoul(sMsg.c_str(), nullptr, 0);
            if (code > 0) transmitRfCode(code, 10, RF_PULSE_LENGTH, nullptr);
        }
    } else if (sTopic == TOPIC_COMMAND) {
        handleCommandText(sMsg);
    }
}

static void reconnectMqtt() {
    if (WiFi.status() != WL_CONNECTED || mqttClient.connected()) return;
    unsigned long now = millis();
    if (now - lastMqttRetryMs < 5000) return;
    lastMqttRetryMs = now;

    mqttClient.setServer(MQTT_BROKER, MQTT_PORT);
    mqttClient.setCallback(onMqttMessage);
    if (mqttClient.connect("SmartGarage-ESP8266-Basement", MQTT_USER, MQTT_PASSWORD, TOPIC_STATUS, 1, true, "offline")) {
        mqttClient.publish(TOPIC_STATUS, "online", true);
        mqttClient.subscribe(TOPIC_COMMAND);
        mqttClient.subscribe(TOPIC_RF_TX);
        mqttClient.subscribe(TOPIC_CMD_RF_TX);
        Serial.println("[MQTT] Підключено до брокера!");
    }
}

void setup() {
    Serial.begin(115200);
    delay(300);
    Serial.println("\n[SmartGarage] ESP8266 Basement Node v1.1.0 (Relay + PIR + LDR + AHT10) Starting...");

    pinMode(PIN_RELAY_LIGHT, OUTPUT);
    applyBasementRelay(false);
    pinMode(PIN_PIR_MOTION, INPUT);

    Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);
    ahtAvailable = aht.begin(&Wire);
    Serial.printf("[AHT10] %s (SDA=D1/GPIO%d, SCL=D4/GPIO%d)\n",
                  ahtAvailable ? "Знайдено" : "Не знайдено", PIN_I2C_SDA, PIN_I2C_SCL);

#if ENABLE_CC1101
    configureCC1101();
    enableRfReceive();
#elif ENABLE_SIMPLE_RF_RX
    cc1101Available = false;
    pinMode(PIN_CC_GDO0, INPUT);
    mySwitch.setReceiveTolerance(60);
    mySwitch.enableReceive(digitalPinToInterrupt(PIN_CC_GDO0));
    Serial.printf("[RF433] Простий приймач 433.92 МГц активовано на D2/GPIO%d (без CC1101).\n", PIN_CC_GDO0);
#else
    cc1101Available = false;
    Serial.println("[RF433] CC1101 вимкнено (піни D5/D6 зайняті під Реле та PIR).");
#endif

    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    Serial.printf("[WiFi] Підключення до %s...\n", WIFI_SSID);
}

void loop() {
    while (Serial.available() > 0) {
        String line = Serial.readStringUntil('\n');
        handleCommandText(line);
    }

    reconnectMqtt();
    mqttClient.loop();

    unsigned long now = millis();
    if (rfLearningActive && now > rfLearningEndMs) {
        rfLearningActive = false;
    }

    // Автономне керування світлом підвалу за PIR датчиком руху
    bool motionNow = (digitalRead(PIN_PIR_MOTION) == HIGH);
    if (motionNow) {
        lastMotionMs = now;
        if (!lastMotionState) {
            Serial.println("[PIR] Виявлено рух у підвалі!");
        }
        if (basementAutoMode && !basementRelayState) {
            applyBasementRelay(true);
            Serial.println("[RELAY] Світло підвалу УВІМКНЕНО за рухом (AUTO).");
        }
    } else if (basementAutoMode && basementRelayState && lastMotionMs > 0 &&
               (now - lastMotionMs >= motionTimeoutSec * 1000UL)) {
        applyBasementRelay(false);
        Serial.println("[RELAY] Світло підвалу ВИМКНЕНО за таймаутом руху (AUTO).");
    }
    lastMotionState = motionNow;

#if ENABLE_CC1101
    if (cc1101Available && (now - lastRxKeepAliveMs >= 10000)) {
        lastRxKeepAliveMs = now;
        uint8_t marc = ccReadStatus(0x35) & 0x1F;
        if (marc != 0x0D) {
            enableRfReceive();
        }
    }
#endif

    if ((cc1101Available || ENABLE_SIMPLE_RF_RX) && mySwitch.available()) {
        unsigned long val = mySwitch.getReceivedValue();
        unsigned int bits = mySwitch.getReceivedBitlength();
        unsigned int proto = mySwitch.getReceivedProtocol();
        unsigned int delayVal = mySwitch.getReceivedDelay();
        mySwitch.resetAvailable();

        if (val != 0 && (bits == 20 || bits == 24 || bits == 32)) {
            Serial.printf("[D1_RF_RX] Код: %lu (0x%lX) | Біти: %u | Протокол: %u | Затримка: %u\n",
                          val, val, bits, proto, delayVal);
            if (rfLearningActive) {
                Serial.printf("[RF_LEARN] {\"code\":%lu,\"hex\":\"0x%lX\",\"bits\":%u,\"proto\":%u,\"delay\":%u}\n",
                              val, val, bits, proto, delayVal);
            }
            if (mqttClient.connected()) {
                char buf[180];
                snprintf(buf, sizeof(buf),
                         "{\"v\":1,\"node\":\"esp8266_basement\",\"code\":%lu,\"hex\":\"0x%lX\",\"bits\":%u,\"protocol\":%u,\"bit_length\":%u,\"pulse_length\":%u,\"delay\":%u}",
                         val, val, bits, proto, bits, delayVal, delayVal);
                mqttClient.publish("smartgarage/basement/rf_rx", buf, false);
            }
        }
    }

    if (now - lastTelemetryMs >= TELEMETRY_INTERVAL_MS) {
        lastTelemetryMs = now;
        String json = buildTelemetryJson();
        Serial.println("TELEMETRY:" + json);
        if (mqttClient.connected()) {
            mqttClient.publish(TOPIC_TELEMETRY, json.c_str(), false);
        }
    }
}
