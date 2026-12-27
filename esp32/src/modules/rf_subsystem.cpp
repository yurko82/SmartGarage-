volatile unsigned long g_rf_edge_count = 0;
volatile bool g_ignore_rf_irq = false;
#include <SPI.h>
#include "rf_subsystem.h"
#include "gate_controller.h"
#include "network_manager.h"

RfSubsystem rfSubsystem;

bool RfSubsystem::autoDetectPins() {
    uint8_t perms[6][3] = {
        {11, 12, 13}, // 0: MOSI=11, SCK=12, MISO=13 (стандарт)
        {12, 11, 13}, // 1: MOSI=12, SCK=11, MISO=13
        {13, 12, 11}, // 2: MOSI=13, SCK=12, MISO=11
        {11, 13, 12}, // 3: MOSI=11, SCK=13, MISO=12
        {12, 13, 11}, // 4: MOSI=12, SCK=13, MISO=11
        {13, 11, 12}  // 5: MOSI=13, SCK=11, MISO=12
    };

    uint8_t csn_options[2] = {10, 7};

    for (int c = 0; c < 2; c++) {
        uint8_t csn = csn_options[c];
        uint8_t gdo0 = (csn == 10) ? 7 : 10;

        pinMode(csn, OUTPUT);
        digitalWrite(csn, HIGH);

        for (int p = 0; p < 6; p++) {
            uint8_t mosi = perms[p][0];
            uint8_t sck  = perms[p][1];
            uint8_t miso = perms[p][2];

            pinMode(sck, OUTPUT);
            pinMode(mosi, OUTPUT);
            pinMode(miso, INPUT_PULLUP);
            digitalWrite(sck, LOW);
            digitalWrite(mosi, LOW);

            digitalWrite(csn, LOW);
            delayMicroseconds(50);

            uint8_t cmd = 0xF1;
            for (int i = 7; i >= 0; i--) {
                digitalWrite(mosi, (cmd >> i) & 1);
                delayMicroseconds(5);
                digitalWrite(sck, HIGH);
                delayMicroseconds(5);
                digitalWrite(sck, LOW);
                delayMicroseconds(5);
            }

            uint8_t ver = 0;
            for (int i = 7; i >= 0; i--) {
                digitalWrite(mosi, 0);
                delayMicroseconds(5);
                digitalWrite(sck, HIGH);
                delayMicroseconds(5);
                ver = (ver << 1) | digitalRead(miso);
                digitalWrite(sck, LOW);
                delayMicroseconds(5);
            }
            digitalWrite(csn, HIGH);
            delayMicroseconds(50);

            if (ver == 0x14 || ver == 0x34 || (ver > 0 && ver != 0xFF && (ver & 0x0F) == 0x04)) {
                pin_csn = csn;
                pin_mosi = mosi;
                pin_sck = sck;
                pin_miso = miso;
                pin_gdo0 = gdo0;
                Serial.printf("[AUTO_DETECT] CC1101 (VER=0x%02X) знайдено на CSN=%d, MOSI=%d, SCK=%d, MISO=%d, GDO0=%d\n",
                              ver, csn, mosi, sck, miso, gdo0);
                return true;
            }
        }
    }
    return false;
}

static uint8_t spiByte(uint8_t sck, uint8_t mosi, uint8_t miso, uint8_t val) {
    uint8_t in = 0;
    for (int i = 7; i >= 0; i--) {
        digitalWrite(mosi, (val >> i) & 1);
        delayMicroseconds(5);
        digitalWrite(sck, HIGH);
        delayMicroseconds(5);
        in = (in << 1) | digitalRead(miso);
        digitalWrite(sck, LOW);
        delayMicroseconds(5);
    }
    return in;
}

static void bitbangWrite(uint8_t csn, uint8_t sck, uint8_t mosi, uint8_t miso, uint8_t addr, uint8_t val) {
    pinMode(csn, OUTPUT);
    pinMode(sck, OUTPUT);
    pinMode(mosi, OUTPUT);
    pinMode(miso, INPUT_PULLUP);
    digitalWrite(sck, LOW);
    digitalWrite(csn, LOW);
    delayMicroseconds(5);
    uint32_t to = 2000;
    while (digitalRead(miso) && --to) delayMicroseconds(1);
    spiByte(sck, mosi, miso, addr);
    spiByte(sck, mosi, miso, val);
    digitalWrite(csn, HIGH);
    delayMicroseconds(10);
}

static uint8_t bitbangRead(uint8_t csn, uint8_t sck, uint8_t mosi, uint8_t miso, uint8_t addr) {
    pinMode(csn, OUTPUT);
    pinMode(sck, OUTPUT);
    pinMode(mosi, OUTPUT);
    pinMode(miso, INPUT_PULLUP);
    digitalWrite(sck, LOW);
    digitalWrite(csn, LOW);
    delayMicroseconds(5);
    uint32_t to = 2000;
    while (digitalRead(miso) && --to) delayMicroseconds(1);
    spiByte(sck, mosi, miso, addr | 0x80);
    uint8_t val = spiByte(sck, mosi, miso, 0x00);
    digitalWrite(csn, HIGH);
    delayMicroseconds(10);
    return val;
}

static uint8_t bitbangStrobe(uint8_t csn, uint8_t sck, uint8_t mosi, uint8_t miso, uint8_t strobe) {
    pinMode(csn, OUTPUT);
    pinMode(sck, OUTPUT);
    pinMode(mosi, OUTPUT);
    pinMode(miso, INPUT_PULLUP);
    digitalWrite(sck, LOW);
    digitalWrite(csn, LOW);
    delayMicroseconds(5);
    uint32_t to = 2000;
    while (digitalRead(miso) && --to) delayMicroseconds(1);
    uint8_t status = spiByte(sck, mosi, miso, strobe);
    digitalWrite(csn, HIGH);
    delayMicroseconds(10);
    return status;
}

static uint8_t bitbangReadStatus(uint8_t csn, uint8_t sck, uint8_t mosi, uint8_t miso, uint8_t addr) {
    pinMode(csn, OUTPUT);
    pinMode(sck, OUTPUT);
    pinMode(mosi, OUTPUT);
    pinMode(miso, INPUT_PULLUP);
    digitalWrite(sck, LOW);
    digitalWrite(csn, LOW);
    delayMicroseconds(5);
    uint32_t to = 2000;
    while (digitalRead(miso) && --to) delayMicroseconds(1);
    spiByte(sck, mosi, miso, addr | 0xC0);
    uint8_t val = spiByte(sck, mosi, miso, 0x00);
    digitalWrite(csn, HIGH);
    delayMicroseconds(10);
    return val;
}

// Пакетний запис у CC1101: старший біт 0 (запис), біт 0x40 = burst.
static void bitbangWriteBurst(uint8_t csn, uint8_t sck, uint8_t mosi, uint8_t miso,
                              uint8_t addr, const uint8_t* data, uint8_t len) {
    pinMode(csn, OUTPUT);
    pinMode(sck, OUTPUT);
    pinMode(mosi, OUTPUT);
    pinMode(miso, INPUT_PULLUP);
    digitalWrite(sck, LOW);
    digitalWrite(csn, LOW);
    delayMicroseconds(5);
    uint32_t to = 2000;
    while (digitalRead(miso) && --to) delayMicroseconds(1);
    spiByte(sck, mosi, miso, addr | 0x40);
    for (uint8_t i = 0; i < len; i++) spiByte(sck, mosi, miso, data[i]);
    digitalWrite(csn, HIGH);
    delayMicroseconds(10);
}

// Пакетне читання: біти 0x80 (читання) і 0x40 (burst).
static void bitbangReadBurst(uint8_t csn, uint8_t sck, uint8_t mosi, uint8_t miso,
                             uint8_t addr, uint8_t* out, uint8_t len) {
    pinMode(csn, OUTPUT);
    pinMode(sck, OUTPUT);
    pinMode(mosi, OUTPUT);
    pinMode(miso, INPUT_PULLUP);
    digitalWrite(sck, LOW);
    digitalWrite(csn, LOW);
    delayMicroseconds(5);
    uint32_t to = 2000;
    while (digitalRead(miso) && --to) delayMicroseconds(1);
    spiByte(sck, mosi, miso, addr | 0xC0);
    for (uint8_t i = 0; i < len; i++) out[i] = spiByte(sck, mosi, miso, 0x00);
    digitalWrite(csn, HIGH);
    delayMicroseconds(10);
}

static void ccSpiWrite(uint8_t csn, uint8_t miso, uint8_t addr, uint8_t val) {
    SPI.beginTransaction(SPISettings(500000, MSBFIRST, SPI_MODE0));
    digitalWrite(csn, LOW);
    uint32_t to = 2000;
    while (digitalRead(miso) && --to) delayMicroseconds(1);
    SPI.transfer(addr);
    SPI.transfer(val);
    digitalWrite(csn, HIGH);
    SPI.endTransaction();
    delayMicroseconds(5);
}

static uint8_t ccSpiRead(uint8_t csn, uint8_t miso, uint8_t addr) {
    SPI.beginTransaction(SPISettings(500000, MSBFIRST, SPI_MODE0));
    digitalWrite(csn, LOW);
    uint32_t to = 2000;
    while (digitalRead(miso) && --to) delayMicroseconds(1);
    SPI.transfer(addr | 0x80);
    uint8_t val = SPI.transfer(0x00);
    digitalWrite(csn, HIGH);
    SPI.endTransaction();
    delayMicroseconds(5);
    return val;
}

static uint8_t ccSpiStrobe(uint8_t csn, uint8_t miso, uint8_t cmd) {
    SPI.beginTransaction(SPISettings(500000, MSBFIRST, SPI_MODE0));
    digitalWrite(csn, LOW);
    uint32_t to = 2000;
    while (digitalRead(miso) && --to) delayMicroseconds(1);
    uint8_t status = SPI.transfer(cmd);
    digitalWrite(csn, HIGH);
    SPI.endTransaction();
    delayMicroseconds(5);
    return status;
}

static uint8_t ccSpiReadStatus(uint8_t csn, uint8_t miso, uint8_t addr) {
    SPI.beginTransaction(SPISettings(500000, MSBFIRST, SPI_MODE0));
    digitalWrite(csn, LOW);
    uint32_t to = 2000;
    while (digitalRead(miso) && --to) delayMicroseconds(1);
    SPI.transfer(addr | 0xC0);
    uint8_t val = SPI.transfer(0x00);
    digitalWrite(csn, HIGH);
    SPI.endTransaction();
    delayMicroseconds(5);
    return val;
}

static int ccGetRssi(uint8_t csn, uint8_t miso) {
    int rssi = ccSpiReadStatus(csn, miso, 0x34);
    if (rssi >= 128) return (rssi - 256) / 2 - 74;
    return (rssi / 2) - 74;
}

void RfSubsystem::resetAndConfigure() {
    pinMode(pin_csn, OUTPUT);
    digitalWrite(pin_csn, HIGH);
    pinMode(pin_sck, OUTPUT);
    pinMode(pin_mosi, OUTPUT);
    pinMode(pin_miso, INPUT_PULLUP);

    // CC1101 Manual Reset per TI datasheet
    digitalWrite(pin_csn, LOW);
    delayMicroseconds(10);
    digitalWrite(pin_csn, HIGH);
    delayMicroseconds(50);
    digitalWrite(pin_csn, LOW);
    uint32_t to = 2000;
    while (digitalRead(pin_miso) && --to) delayMicroseconds(1);
    
    // Strobe SRES (0x30)
    bitbangStrobe(pin_csn, pin_sck, pin_mosi, pin_miso, 0x30);
    delay(25); // Час на внутрішній ресет та старт кварцу

    bitbangStrobe(pin_csn, pin_sck, pin_mosi, pin_miso, 0x36); // SIDLE
    delay(5);

    // Запис регістрів 433.92 МГц ASK/OOK (SmartRF Studio)
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x00, 0x0D); // IOCFG2: GDO2 = Serial Data Out
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x02, 0x0D); // IOCFG0: GDO0 = Serial Data Out
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x08, 0x32); // PKTCTRL0: Asynchronous serial mode
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x07, 0x04); // PKTCTRL1
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x0B, 0x06); // FSCTRL1: 152 kHz IF
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x0C, 0x00); // FSCTRL0
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x0D, 0x10); // FREQ2: 433.92 MHz
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x0E, 0xB0); // FREQ1
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x0F, 0x71); // FREQ0
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x10, 0x87); // MDMCFG4: BW 325 kHz
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x11, 0x32); // MDMCFG3
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x12, 0x30); // MDMCFG2: ASK/OOK, no sync mode
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x13, 0x22); // MDMCFG1
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x14, 0xF8); // MDMCFG0
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x15, 0x00); // DEVIATN
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x17, 0x3F); // MCSM1: stay in RX
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x18, 0x18); // MCSM0: autocal
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x19, 0x1D); // FOCCFG
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x1A, 0x1C); // BSCFG
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x1B, 0x03); // AGCCTRL2: OOK - максимальний динамічний діапазон DVGA
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x1C, 0x00); // AGCCTRL1: OOK - Carrier Sense вимкнено
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x1D, 0xD2); // AGCCTRL0: OOK - 4 семпли фільтрації, 4 dB hysteresis (Large)
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x21, 0xB6); // FREND1
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x22, 0x11); // FREND0: PA power index 1 (ASK)
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x23, 0xEA); // FSCAL3
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x24, 0x2A); // FSCAL2
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x25, 0x00); // FSCAL1
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x26, 0x1F); // FSCAL0
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x29, 0x59); // FSTEST
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x2C, 0x81); // TEST2
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x2D, 0x35); // TEST1
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x2E, 0x09); // TEST0

    // PA Table: 8 байтів пакетно (burst). [0]=0 (логічний 0, вимкнено), [1]=0xC0 (логічна 1, +10 дБм)
    const uint8_t paTable[8] = {0x00, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00};
    bitbangWriteBurst(pin_csn, pin_sck, pin_mosi, pin_miso, 0x3E, paTable, 8);
    delay(5);

    uint8_t paCheck[8] = {0};
    bitbangReadBurst(pin_csn, pin_sck, pin_mosi, pin_miso, 0x3E, paCheck, 8);
    if (memcmp(paTable, paCheck, 8) != 0) {
        Serial.println("[CC1101] PATABLE не записався");
    }

    // Калібрування
    bitbangStrobe(pin_csn, pin_sck, pin_mosi, pin_miso, 0x33); // SCAL
    delay(5);
}

void RfSubsystem::init() {
#if defined(RF_USE_WL102_TX) && RF_USE_WL102_TX
    cc1101Available = false;
    wl102TxMode = true;
    pin_gdo0 = PIN_WL102_TX;
    pin_miso = PIN_RF_RX_SIMPLE;
    pinMode(pin_gdo0, OUTPUT);
    digitalWrite(pin_gdo0, LOW);
#if defined(RF_ENABLE_SIMPLE_RX) && RF_ENABLE_SIMPLE_RX
    pinMode(pin_miso, INPUT);
    mySwitch.setReceiveTolerance(60);
    enableReceive();
    Serial.printf("[WL102] Прямий передавач 433.92 МГц (GPIO %d) + приймач (GPIO %d) активовано (без CC1101).\n", pin_gdo0, pin_miso);
#else
    Serial.printf("[WL102] Прямий передавач 433.92 МГц (GPIO %d) активовано (TX-only, RX на D1 Mini).\n", pin_gdo0);
#endif
    gateCtrl.setLedColor(0, 160, 255);
    return;
#endif
    bool ccFound = autoDetectPins();

    if (ccFound) {
        resetAndConfigure();
        enableReceive();
        mySwitch.setReceiveTolerance(80);
        cc1101Available = true;
        wl102TxMode = false;
        gateCtrl.setLedColor(0, 160, 255);
        Serial.printf("[CC1101] Модуль 433.92 МГц налаштовано напряму (CSN=%d, MOSI=%d, SCK=%d, MISO=%d, GDO0=%d).\n",
                      pin_csn, pin_mosi, pin_sck, pin_miso, pin_gdo0);
    } else {
        cc1101Available = false;
        wl102TxMode = false;
        gateCtrl.setLedColor(40, 0, 0);
        Serial.println("[CC1101] Помилка: CC1101 не відповідає.");
    }
}

void RfSubsystem::enableReceive() {
    if (wl102TxMode) {
#if defined(RF_ENABLE_SIMPLE_RX) && RF_ENABLE_SIMPLE_RX
        pinMode(pin_miso, INPUT);
        mySwitch.enableReceive(digitalPinToInterrupt(pin_miso));
#endif
        return;
    }
    pinMode(pin_gdo0, INPUT);
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x02, 0x0D); // GDO0 = Serial Data Output
    bitbangStrobe(pin_csn, pin_sck, pin_mosi, pin_miso, 0x36); // SIDLE
    delayMicroseconds(500);
    bitbangStrobe(pin_csn, pin_sck, pin_mosi, pin_miso, 0x34); // SRX
    delayMicroseconds(800);
    mySwitch.enableReceive(digitalPinToInterrupt(pin_gdo0));
}

void RfSubsystem::disableReceive() {
    mySwitch.disableReceive();
}

RfTxResult RfSubsystem::transmitCode(unsigned long code, unsigned int repeats, unsigned int pulseLength) {
    RfTxResult res;
    if (pulseLength < 100 || pulseLength > 1000) pulseLength = RF_PULSE_LENGTH;

    if (wl102TxMode) {
        disableReceive();
        pinMode(pin_gdo0, OUTPUT);
        digitalWrite(pin_gdo0, LOW);
        mySwitch.enableTransmit(pin_gdo0);
        mySwitch.setProtocol(1, pulseLength);
        mySwitch.setRepeatTransmit(repeats);
        mySwitch.send(code, 24);
        mySwitch.disableTransmit();
        digitalWrite(pin_gdo0, LOW);
        enableReceive();
        res.tx_ok = true;
        res.tx_state = 0x13;
        res.rx_restored = true;
        Serial.printf("[WL102] Сигнал 0x%lX (%lu) надіслано через GPIO %d (повторів=%u, pulse=%u us, rx_pin=%d)\n",
                      code, code, pin_gdo0, repeats, pulseLength, pin_miso);
        return res;
    }

    if (!cc1101Available) return res;
    disableReceive();
    pinMode(pin_gdo0, INPUT);

    bitbangStrobe(pin_csn, pin_sck, pin_mosi, pin_miso, 0x36); // SIDLE
    delayMicroseconds(500);
    // Налаштування ASK/OOK TX: GDO0 переводимо у High-Z вхід модулятора (0x2E) перед STX, щоб уникнути конфлікту драйверів
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x02, 0x2E); // IOCFG0: 0x2E (High-Z / TX serial data input)
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x08, 0x32); // PKTCTRL0: Async serial mode
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x12, 0x30); // MDMCFG2: ASK/OOK
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x22, 0x11); // FREND0: PA_POWER = 1
    const uint8_t paTable[8] = {0x00, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00};
    bitbangWriteBurst(pin_csn, pin_sck, pin_mosi, pin_miso, 0x3E, paTable, 8);

    bitbangStrobe(pin_csn, pin_sck, pin_mosi, pin_miso, 0x35); // STX
    delayMicroseconds(1000);

    // R4.1: перевірка MARCSTATE після STX: 0x13 = TX
    uint8_t marc_tx = bitbangReadStatus(pin_csn, pin_sck, pin_mosi, pin_miso, 0x35) & 0x1F;
    res.tx_state = marc_tx;
    res.tx_ok = (marc_tx == 0x13);

    if (res.tx_ok) {
        mySwitch.enableTransmit(pin_gdo0);
        mySwitch.setProtocol(1, pulseLength);
        mySwitch.setRepeatTransmit(repeats);
        mySwitch.send(code, 24);
        mySwitch.disableTransmit();
    } else {
        Serial.printf("[RF433] Помилка TX: MARCSTATE=0x%02X замість 0x13\n", marc_tx);
    }

    pinMode(pin_gdo0, INPUT);
    enableReceive();

    // R4.2: перевірка повернення в RX (0x0D) протягом 100 мс
    unsigned long start_chk = millis();
    while (millis() - start_chk <= 100) {
        uint8_t marc_rx = bitbangReadStatus(pin_csn, pin_sck, pin_mosi, pin_miso, 0x35) & 0x1F;
        if (marc_rx == 0x0D) {
            res.rx_restored = true;
            break;
        }
        delayMicroseconds(500);
    }

    Serial.printf("[RF433] Сигнал 0x%lX (%lu) надіслано в ефір (повторів=%u, tx_ok=%s, tx_state=0x%02X, rx_restored=%s)\n",
                  code, code, repeats, res.tx_ok ? "true" : "false", res.tx_state, res.rx_restored ? "true" : "false");
    return res;
}

void RfSubsystem::transmitLight(bool state) {
    unsigned long code = state ? RF_CODE_LIGHT_ON : RF_CODE_LIGHT_OFF;
    transmitCode(code, 10);
    Serial.printf("[RF433] Сигнал світла %s надіслано в ефір (код: 0x%lX)\n", state ? "ON" : "OFF", code);
}

void RfSubsystem::setCarrier(bool enable) {
    if (wl102TxMode) {
        pinMode(pin_gdo0, OUTPUT);
        digitalWrite(pin_gdo0, enable ? HIGH : LOW);
        return;
    }
    if (!cc1101Available) return;
    disableReceive();
    if (enable) {
        bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x02, 0x2E);
        pinMode(pin_gdo0, OUTPUT);
        digitalWrite(pin_gdo0, HIGH);
        bitbangStrobe(pin_csn, pin_sck, pin_mosi, pin_miso, 0x36); // SIDLE
        delay(1);
        bitbangStrobe(pin_csn, pin_sck, pin_mosi, pin_miso, 0x35); // STX
        gateCtrl.setLedColor(180, 0, 0);
        Serial.println("RESP:{\"status\":\"ok\",\"carrier\":true,\"freq\":433.92}");
    } else {
        pinMode(pin_gdo0, INPUT);
        enableReceive();
        gateCtrl.setLedColor(0, 160, 255);
        Serial.println("RESP:{\"status\":\"ok\",\"carrier\":false}");
    }
}

void RfSubsystem::startPairing(unsigned long code, int durationSec) {
    rfPairingCode = code;
    rfPairingActive = true;
    rfPairingEndTime = millis() + (unsigned long)durationSec * 1000UL;
    lastPairSendTime = 0;
}

void RfSubsystem::stopPairing() {
    rfPairingActive = false;
    gateCtrl.setLedColor(0, 160, 255);
}

void RfSubsystem::startLearning(int durationSec) {
    rfLearningActive = true;
    rfLearningEndTime = millis() + (unsigned long)durationSec * 1000UL;
    gateCtrl.setLedColor(140, 0, 200);
}

void RfSubsystem::stopLearning() {
    rfLearningActive = false;
    gateCtrl.setLedColor(0, 160, 255);
}

int RfSubsystem::getLearningRemainingSec() const {
    if (!rfLearningActive) return 0;
    long rem = (long)((rfLearningEndTime - millis()) / 1000);
    return rem > 0 ? (int)rem : 0;
}

String RfSubsystem::getDiagnosticsJson() {
    if (wl102TxMode) {
        char buf[260];
        snprintf(buf, sizeof(buf),
                 "{\"diag\":\"wl102_tx\",\"ver\":\"FS1000A+RX\",\"marc\":13,\"rssi\":0,\"gdo0\":%d,\"gdo0_pin\":%d,\"rx_pin\":%d,\"gdo0_wire\":1,\"edges\":0,\"mode\":\"tx_rx_simple\"}",
                 digitalRead(pin_miso), (int)pin_gdo0, (int)pin_miso);
        return String(buf);
    }

    // Ігноруємо переривання GDO0 на час SPI-читання без detachInterrupt (щоб не ламати ISR ESP32-S3)
    g_ignore_rf_irq = true;

    // Тест біт-бенг запису та читання
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x06, 0x42); // PKTLEN = 0x42
    uint8_t bb_tw = bitbangRead(pin_csn, pin_sck, pin_mosi, pin_miso, 0x06);

    byte ver = bitbangReadStatus(pin_csn, pin_sck, pin_mosi, pin_miso, 0x31);
    byte marc = bitbangReadStatus(pin_csn, pin_sck, pin_mosi, pin_miso, 0x35) & 0x1F;
    byte rssiRaw = bitbangReadStatus(pin_csn, pin_sck, pin_mosi, pin_miso, 0x34);
    int rssi = (rssiRaw >= 128) ? ((int)rssiRaw - 256) / 2 - 74 : ((int)rssiRaw / 2) - 74;
    int gdo0 = digitalRead(pin_gdo0);
    unsigned long edges = g_rf_edge_count;

    byte freq2 = bitbangRead(pin_csn, pin_sck, pin_mosi, pin_miso, 0x0D);
    byte freq1 = bitbangRead(pin_csn, pin_sck, pin_mosi, pin_miso, 0x0E);
    byte freq0 = bitbangRead(pin_csn, pin_sck, pin_mosi, pin_miso, 0x0F);
    byte mdmcfg2 = bitbangRead(pin_csn, pin_sck, pin_mosi, pin_miso, 0x12);
    byte pktctrl0 = bitbangRead(pin_csn, pin_sck, pin_mosi, pin_miso, 0x08);
    byte iocfg0 = bitbangRead(pin_csn, pin_sck, pin_mosi, pin_miso, 0x02);

    uint8_t patableBytes[8] = {0};
    bitbangReadBurst(pin_csn, pin_sck, pin_mosi, pin_miso, 0x3E, patableBytes, 8);
    char patableHex[17];
    snprintf(patableHex, sizeof(patableHex), "%02X%02X%02X%02X%02X%02X%02X%02X",
             patableBytes[0], patableBytes[1], patableBytes[2], patableBytes[3],
             patableBytes[4], patableBytes[5], patableBytes[6], patableBytes[7]);

    byte agc2 = bitbangRead(pin_csn, pin_sck, pin_mosi, pin_miso, 0x1B);
    byte agc1 = bitbangRead(pin_csn, pin_sck, pin_mosi, pin_miso, 0x1C);
    byte agc0 = bitbangRead(pin_csn, pin_sck, pin_mosi, pin_miso, 0x1D);
    byte frend0 = bitbangRead(pin_csn, pin_sck, pin_mosi, pin_miso, 0x22);
    byte mcsm1 = bitbangRead(pin_csn, pin_sck, pin_mosi, pin_miso, 0x17);

    // Апаратна перевірка дроту GDO0 -> GPIO 7: примусово ставимо 1 (0x6F) і 0 (0x2F), потім повертаємо 0x0D
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x02, 0x6F);
    delayMicroseconds(20);
    int gdo0_hi = digitalRead(pin_gdo0);
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x02, 0x2F);
    delayMicroseconds(20);
    int gdo0_lo = digitalRead(pin_gdo0);
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, 0x02, 0x0D);
    int gdo0_wire_ok = (gdo0_hi == 1 && gdo0_lo == 0) ? 1 : 0;

    // Якщо CC1101 вилетів з RX (наприклад, у IDLE MARC=1), негайно повертаємо у RX
    if (marc != 0x0D) {
        bitbangStrobe(pin_csn, pin_sck, pin_mosi, pin_miso, 0x36); // SIDLE
        bitbangStrobe(pin_csn, pin_sck, pin_mosi, pin_miso, 0x3A); // SFRX
        enableReceive();
        marc = bitbangReadStatus(pin_csn, pin_sck, pin_mosi, pin_miso, 0x35) & 0x1F;
    }
    g_ignore_rf_irq = false;

    char buf[450];
    snprintf(buf, sizeof(buf),
             "{\"diag\":\"spi_active\",\"ver\":\"0x%02X\",\"marc\":%d,\"rssi\":%d,\"gdo0\":%d,\"gdo0_pin\":%d,\"gdo0_wire\":%d,\"edges\":%lu,\"bb_tw\":%d,\"f\":[%d,%d,%d],\"m2\":%d,\"pk0\":%d,\"io0\":%d,\"csn\":%d,\"mosi\":%d,\"sck\":%d,\"miso\":%d,\"patable\":\"%s\",\"agc2\":%d,\"agc1\":%d,\"agc0\":%d,\"frend0\":%d,\"mcsm1\":%d}",
             ver, marc, rssi, gdo0, (int)pin_gdo0, gdo0_wire_ok, edges, (int)bb_tw, freq2, freq1, freq0, mdmcfg2, pktctrl0, iocfg0, pin_csn, pin_mosi, pin_sck, pin_miso,
             patableHex, agc2, agc1, agc0, frend0, mcsm1);
    return String(buf);
}

void RfSubsystem::update() {
    unsigned long now = millis();

    // 1. Безперервне сполучення (Pairing Mode)
    if (rfPairingActive) {
        if (now < rfPairingEndTime) {
            if (now - lastPairSendTime >= 120) {
                lastPairSendTime = now;
                transmitCode(rfPairingCode, 4);
                gateCtrl.setLedColor(140, 0, 140);
            }
        } else {
            stopPairing();
            Serial.println("[RF_PAIR] Режим безперервного сполучення завершено (таймаут).");
        }
    }

    // 2. Таймаут навчання
    if (rfLearningActive && now > rfLearningEndTime) {
        stopLearning();
        Serial.println("[RF_LEARN] Режим навчання завершено (таймаут).");
    }

    if (!cc1101Available && !wl102TxMode) return;

    // 3. Захист від виходу з RX (IDLE/OVERFLOW/UNDERFLOW) раз на 10 сек (тільки для CC1101)
    if (cc1101Available && !rfPairingActive && (now - lastRxKeepAlive >= 10000)) {
        lastRxKeepAlive = now;
        g_ignore_rf_irq = true;
        byte marc = bitbangReadStatus(pin_csn, pin_sck, pin_mosi, pin_miso, 0x35) & 0x1F;
        if (marc != 0x0D) {
            bitbangStrobe(pin_csn, pin_sck, pin_mosi, pin_miso, 0x36); // SIDLE
            bitbangStrobe(pin_csn, pin_sck, pin_mosi, pin_miso, 0x3A); // SFRX
            enableReceive();
        }
        g_ignore_rf_irq = false;
    }

    // 4. Декодування через RCSwitch
    if (mySwitch.available()) {
        unsigned long val = mySwitch.getReceivedValue();
        unsigned int bits = mySwitch.getReceivedBitlength();
        unsigned int proto = mySwitch.getReceivedProtocol();
        unsigned int delayVal = mySwitch.getReceivedDelay();
        mySwitch.resetAvailable();
        g_rf_raw_capture.ready = false;

        if (val != 0) {
            netManager.publishRfRx(val, bits, proto, delayVal);
            Serial.printf("[RF_RX] Код: %lu (0x%lX) | Біти: %u | Протокол: %u | Затримка: %u\n", val, val, bits, proto, delayVal);
            if (rfLearningActive) {
                Serial.printf("[RF_LEARN] {\"code\":%lu,\"hex\":\"0x%lX\",\"bits\":%u,\"proto\":%u,\"delay\":%u,\"mode\":\"rcswitch\"}\n",
                              val, val, bits, proto, delayVal);
            }
            gateCtrl.setLedColor(0, 200, 0); // Зелений
            currentLedState = 2;
            ledResetTime = now + 1500;
        }
    }
    // 5. Адаптивне декодування raw пульсів
    else if (g_rf_raw_capture.ready) {
        unsigned int count = g_rf_raw_capture.count;
        unsigned int sync = g_rf_raw_capture.sync;
        unsigned long decodedCode = 0;
        unsigned int decodedBits = 0;
        unsigned int avgDelay = 320;
        bool decodeSuccess = false;

        if (count >= 40) {
            unsigned int bestBits = 0;
            unsigned long bestCode = 0;
            unsigned int bestDelay = 320;

            for (unsigned int offset = 1; offset <= 2; offset++) {
                unsigned long curCode = 0;
                unsigned int curBits = 0;
                unsigned long sumShorter = 0;
                bool valid = true;

                for (unsigned int i = offset; i + 1 < count; i += 2) {
                    unsigned int t1 = g_rf_raw_capture.timings[i];
                    unsigned int t2 = g_rf_raw_capture.timings[i+1];
                    unsigned int longer = (t1 > t2) ? t1 : t2;
                    unsigned int shorter = (t1 > t2) ? t2 : t1;

                    // Допуски для 433 МГц OOK (EV1527, PT2262 тощо):
                    // shorter: 95..1300 мкс, longer: 250..3800 мкс
                    // Співвідношення longer / shorter >= 1.4
                    if (shorter < 95 || shorter > 1300 || longer < 250 || longer > 3800 || (longer * 10 < shorter * 14)) {
                        valid = false;
                        break;
                    }

                    bool bitVal = (t1 > t2);
                    curCode = (curCode << 1) | (bitVal ? 1 : 0);
                    curBits++;
                    sumShorter += shorter;
                    if (curBits > 32) {
                        valid = false;
                        break;
                    }
                }

                bool standardLen = (curBits == 20 || curBits == 24 || curBits == 32);
                bool noTrailingTail = (offset + curBits * 2 + 1 >= count);
                if (valid && standardLen && noTrailingTail) {
                    bestBits = curBits;
                    bestCode = curCode;
                    bestDelay = (curBits > 0) ? (sumShorter / curBits) : 320;
                    break;
                }
            }

            // Fallback: суворе декодування Manchester (тільки повні кадри 20/24/32 біти без битих пар/хвостів)
            if (bestBits == 0) {
                unsigned long minPulse = 999999;
                for (unsigned int i = 1; i < count; i++) {
                    unsigned int dur = g_rf_raw_capture.timings[i];
                    if (dur >= 95 && dur < minPulse) {
                        minPulse = dur;
                    }
                }
                if (minPulse >= 95 && minPulse <= 250) {
                    unsigned int baseT = minPulse;
                    for (unsigned int mOffset = 0; mOffset <= 1; mOffset++) {
                        unsigned long mCode = 0;
                        unsigned int mBits = 0;
                        int lastLevel = 1;
                        uint8_t halfBits[72];
                        unsigned int hbCount = 0;
                        bool mValid = true;
                        for (unsigned int i = 1; i < count; i++) {
                            unsigned int t = g_rf_raw_capture.timings[i];
                            unsigned int n = (t + (baseT / 2)) / baseT;
                            if (n < 1 || n > 3 || (hbCount + n) > 68) {
                                mValid = false;
                                break;
                            }
                            for (unsigned int k = 0; k < n; k++) {
                                halfBits[hbCount++] = lastLevel;
                            }
                            lastLevel = 1 - lastLevel;
                        }
                        if (mValid) {
                            for (unsigned int i = mOffset; i + 1 < hbCount; i += 2) {
                                if (halfBits[i] == 1 && halfBits[i+1] == 0) {
                                    mCode = (mCode << 1) | 1;
                                    mBits++;
                                } else if (halfBits[i] == 0 && halfBits[i+1] == 1) {
                                    mCode = (mCode << 1) | 0;
                                    mBits++;
                                } else {
                                    mValid = false;
                                    break;
                                }
                                if (mBits > 32) {
                                    mValid = false;
                                    break;
                                }
                            }
                        }
                        bool mStandardLen = (mBits == 20 || mBits == 24 || mBits == 32);
                        bool mNoTail = (mOffset + mBits * 2 + 1 >= hbCount);
                        if (mValid && mStandardLen && mNoTail) {
                            bestBits = mBits;
                            bestCode = mCode;
                            bestDelay = baseT;
                            break;
                        }
                    }
                }
            }

            if (bestBits == 20 || bestBits == 24 || bestBits == 32) {
                decodeSuccess = true;
                decodedCode = bestCode;
                decodedBits = bestBits;
                avgDelay = bestDelay ? bestDelay : 320;
            }
        }

        if (decodeSuccess) {
            netManager.publishRfRx(decodedCode, decodedBits, 1, avgDelay);
            Serial.printf("[RF_RX_ADAPTIVE] Код: %lu (0x%lX) | Біти: %u | Протокол: 1 | Затримка: %u | Синхропауза: %u\n",
                          decodedCode, decodedCode, decodedBits, avgDelay, sync);
            if (rfLearningActive) {
                Serial.printf("[RF_LEARN] {\"code\":%lu,\"hex\":\"0x%lX\",\"bits\":%u,\"proto\":1,\"delay\":%u,\"sync\":%u,\"mode\":\"adaptive\"}\n",
                              decodedCode, decodedCode, decodedBits, avgDelay, sync);
            }
            gateCtrl.setLedColor(0, 200, 0);
            currentLedState = 2;
            ledResetTime = now + 1500;
        } else if (count >= 16) {
            // Перевіряємо, чи це реальний радіосигнал (середня тривалість >= 110 мкс, щоб відсіяти тепловий шум 50..85 мкс)
            unsigned long totalSample = 0;
            unsigned int sampleN = (count < 20) ? count : 20;
            for (unsigned int k = 1; k < sampleN; k++) totalSample += g_rf_raw_capture.timings[k];
            if (sampleN > 1 && (totalSample / (sampleN - 1)) >= 110) {
                Serial.printf("[RF_RAW_DATA] count=%u sync=%u timings=[", count, sync);
                unsigned int printLimit = (count < 64) ? count : 64;
                for (unsigned int i = 0; i < printLimit; i++) {
                    Serial.printf("%u%s", g_rf_raw_capture.timings[i], (i + 1 < printLimit) ? "," : "");
                }
                Serial.println("]");
                Serial.printf("[RF_RX_RAW] Спіймано радіоімпульси 433 МГц (%u імпульсів, sync=%u us)\n", count, sync);
            }
        }
        g_rf_raw_capture.ready = false;
    }

    // 6. Скидання LED після індикації
    if (ledResetTime != 0 && now >= ledResetTime) {
        ledResetTime = 0;
        currentLedState = 0;
        if (!rfLearningActive && !rfPairingActive) {
            gateCtrl.setLedColor(0, 160, 255);
        }
    }
}

void RfSubsystem::writeRegister(uint8_t addr, uint8_t val) {
    bitbangWrite(pin_csn, pin_sck, pin_mosi, pin_miso, addr, val);
}

uint8_t RfSubsystem::readRegister(uint8_t addr) {
    return bitbangRead(pin_csn, pin_sck, pin_mosi, pin_miso, addr);
}
