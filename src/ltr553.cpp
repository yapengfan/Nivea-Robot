#include "robot/ltr553.hpp"

#if defined(NIVEA_CORES3) && !defined(NIVEA_DISABLE_LTR553)

#include "robot/runtime.hpp"
#include <Arduino.h>
#include <M5Unified.h>

namespace robot {
namespace {

constexpr uint8_t address = 0x23;
constexpr uint32_t busHz = 400000;
constexpr uint32_t pollMs = 125;

// Provisional raw thresholds. Calibrate with the final glass and enclosure.
// PS measures close reflections (a hand or object), not room occupancy.
constexpr int enterCounts = 250;
constexpr int leaveCounts = 150;
constexpr int countsPerLightStep = 8;  // Relative CH0 scale, not calibrated lux.

bool readBytes(uint8_t reg, uint8_t* data, size_t size) {
    return M5.In_I2C.readRegister(address, reg, data, size, busHz);
}

bool writeByte(uint8_t reg, uint8_t value) {
    return M5.In_I2C.writeRegister8(address, reg, value, busHz);
}

bool configure() {
    // Lite-On LTR-553ALS-WA, register map pp. 14-24. Do not reconfigure
    // the shared bus or write anything before both identification bytes match.
    uint8_t id[2];
    if (!readBytes(0x86, id, sizeof(id)) || id[0] != 0x92 || id[1] != 0x05) return false;
    return writeByte(0x81, 0x00) &&  // PS standby during configuration
           writeByte(0x80, 0x00) &&  // ALS standby
           writeByte(0x82, 0x2B) &&  // IR LED 40 kHz, 50% duty, 50 mA peak
           writeByte(0x83, 0x04) &&  // 4 pulses
           writeByte(0x84, 0x02) &&  // PS every 100 ms
           writeByte(0x85, 0x01) &&  // ALS every 100 ms, 100 ms integration
           writeByte(0x80, 0x19) &&  // ALS active, 48x
           writeByte(0x81, 0x23);    // PS active, 16x, saturation reporting
}

}  // namespace

bool Ltr553::begin() {
    *this = Ltr553{};
    lastPoll_ = millis();
    // The part needs at least 100 ms from power-on. Allow one late probe
    // for a slow cold start, with no delay or busy-wait in the main loop.
    ready_ = lastPoll_ >= 100 && configure();
    pendingBoot_ = !ready_ && lastPoll_ < 1000;
    return ready_;
}

void Ltr553::poll(Runtime& runtime, uint32_t now) {
    if (pendingBoot_ && now - lastPoll_ >= 1000) {
        pendingBoot_ = false;
        lastPoll_ = now;
        ready_ = configure();
    }
    if (!ready_ || now - lastPoll_ < pollMs) return;
    lastPoll_ = now;

    // Check freshness before reading. ALS must be read CH1 first, then CH0
    // in one burst. PS is an independent 11-bit little-endian sample.
    uint8_t status, als[4], ps[2];
    if (!readBytes(0x8C, &status, 1) ||
        ((status & 0x04) && !readBytes(0x88, als, sizeof(als))) ||
        ((status & 0x01) && !readBytes(0x8D, ps, sizeof(ps)))) {
        confirmations_ = 0;
        if (++failures_ >= 4) {
            ready_ = false;
            if (near_) runtime.setPresence(false, now);
        }
        return;
    }
    failures_ = 0;

    if (status & 0x01) {
        if (ps[1] & 0x80) {
            confirmations_ = 0;  // Saturation is not a valid arrival.
        } else {
            const int count = ps[0] | ((ps[1] & 0x07) << 8);
            const bool change = near_ ? count <= leaveCounts : count >= enterCounts;
            if (!change) {
                confirmations_ = 0;
            } else if (++confirmations_ >= 2) {
                confirmations_ = 0;
                near_ = !near_;
                runtime.setPresence(near_, now);
            }
        }
    }

    // A hand covering the sensor should not switch the robot to night mode.
    // Runtime applies its existing 15/25 dark/light hysteresis.
    if ((status & 0x84) == 0x04 && !near_ && !confirmations_) {
        const int ch0 = als[2] | (als[3] << 8);
        const int level = ch0 / countsPerLightStep;
        runtime.light(level < 100 ? level : 100, now);
    }
}

}  // namespace robot

#endif
