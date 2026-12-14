#pragma once

#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include <HTTPClient.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include "esp_wifi.h"
#include "config.h"

class NetworkManager {
public:
    void init();
    void update();
    void processSerialCommand(String cmd);
    void sendTelemetryToServer();
    void publishMqttTelemetry();
    void publishRfRx(unsigned long code, unsigned int bits, unsigned int proto, unsigned int delay);
    void publishRelayState(const char* zone, bool state);
    void publishAck(const char* reqId, const char* status, const char* action, const char* target, const char* details, bool duplicate = false);
    bool isMqttConnected();

private:
    void setupWebServer();
    void checkWifiConnection();
    void reconnectMqtt();
    bool isRequestAuthorized();
    String buildTelemetryJson();

    WebServer server{80};
    WiFiClient espMqttClient;
    PubSubClient mqttClient{espMqttClient};

    unsigned long lastTelemetryTime = 0;
    unsigned long lastWifiCheckTime = 0;
    unsigned long lastWifiRetryTime = 0;
    unsigned long lastMqttRetryTime = 0;
    unsigned long wifiDisconnectedSince = 0;
    uint32_t telemetrySeq = 0;
    uint32_t bootNonce = 0;
};

extern NetworkManager netManager;