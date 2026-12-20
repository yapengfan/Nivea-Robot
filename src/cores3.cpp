#if defined(NIVEA_CORES3)

#include "robot/cores3.hpp"
#include <M5Unified.h>
#include <esp_heap_caps.h>
#include <cmath>
#include <cstdio>
#include <cstring>

namespace robot {
namespace {
#if defined(NIVEA_AUDIO_BENCH)
constexpr bool benchAudio = true;
#else
constexpr bool benchAudio = false;
#endif

int axis(int pixel, int extent) {
    return (pixel * 200) / (extent - 1) - 100;
}
}  // namespace

void CoreS3Board::begin() {
    auto cfg = M5.config();
    cfg.external_display_value = 0;
    cfg.output_power = false;
    cfg.internal_mic = benchAudio;
    cfg.internal_spk = benchAudio;
    cfg.internal_imu = true;
    cfg.internal_rtc = true;
    cfg.pmic_button = true;
    M5.begin(cfg);
    compatible_ = M5.getBoard() == m5::board_t::board_M5StackCoreS3;
    if (!compatible_) return;  // No board-specific I2C writes on another model.

    // M5GFX 0.3.x maps rotation zero to the native landscape orientation.
    M5.Display.setRotation(0);
    M5.Display.setBrightness(100);
    if (M5.Display.width() == Face::Width && M5.Display.height() == Face::Height) {
        pixels_ = static_cast<uint16_t*>(heap_caps_malloc(
            Face::PixelCount * sizeof(uint16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    }
    if (!pixels_) {
        M5.Display.fillScreen(0);
        M5.Display.setTextColor(0xffff);
        M5.Display.drawString("Check LCD / PSRAM. USB: hardware", 8, 12);
    }
    // The renderer emits native-endian RGB565, not bus-order bytes.
    M5.Display.setSwapBytes(true);
    proximity_.begin();
    lastRtc_ = millis() - 60000u;
}

void CoreS3Board::poll(Runtime& runtime, uint32_t now) {
    if (!compatible_) return;
    M5.update();
    bool pressed = false;
    for (unsigned index = 0; index < M5.Touch.getCount(); ++index) {
        const auto& point = M5.Touch.getDetail(index);
        if (!point.isPressed()) continue;
        pressed = true;
        runtime.lookAt(axis(point.x, Face::Width), axis(point.y, Face::Height), now);
        break;
    }
    if (pressed != touched_) {
        touched_ = pressed;
        runtime.sampleTouch(pressed, now);
    }
    if (M5.BtnPWR.wasClicked()) {
        runtime.handle(runtime.interaction().state() == State::Sleeping ? Event::Wake : Event::Sleep, now);
    }
    if (now - lastImu_ >= 50) {
        lastImu_ = now;
        float x, y, z;
        if (M5.Imu.isEnabled() && M5.Imu.getAccel(&x, &y, &z)) {
            const float norm2 = x*x + y*y + z*z;
            if (norm2 > 0.50f && norm2 < 1.70f) {
                const float angle = std::atan2(x, std::sqrt(y*y + z*z)) * 57.29578f;
                roll_ += (angle - roll_) * 0.22f;
                runtime.setTilt(static_cast<int>(std::round(roll_)), now);
            }
        }
    }
    if (now - lastRtc_ >= 60000) {
        lastRtc_ = now;
        m5::rtc_datetime_t clock;
        if (M5.Rtc.isEnabled() && M5.Rtc.getDateTime(&clock) &&
            clock.date.isValid() && clock.date.year >= 2026 && clock.time.isValid()) {
            lastHour_ = clock.time.hours;
            runtime.setHour(lastHour_, now);
        }
    }
    proximity_.poll(runtime, now);
#if defined(NIVEA_AUDIO_BENCH)
    pollAudio();
#endif
}

void CoreS3Board::present(const Runtime& runtime, uint32_t now) {
    if (!redraw_ || !pixels_) return;
    redraw_ = false;
    Pose pose = runtime.pose(now);
    if (level_ > 0 && runtime.interaction().state() == State::Listening) pose.nod -= level_ / 5;
    M5.Display.waitDMA();
    face_.render(pixels_, runtime.interaction().state(), pose, now);
    M5.Display.pushImage(0, 0, Face::Width, Face::Height, pixels_);
}

const char* CoreS3Board::diagnostics() const {
    static char report[192];
    std::snprintf(report, sizeof(report),
        "device=cores3 detected=%d lcd=%dx%d buffer=%d psram=%lu imu=%d ltr=%d hour=%d audio_bench=%d level=%d",
        compatible_, static_cast<int>(M5.Display.width()), static_cast<int>(M5.Display.height()),
        pixels_ != nullptr, static_cast<unsigned long>(ESP.getPsramSize()), M5.Imu.isEnabled(),
        proximity_.ready(), lastHour_, benchAudio, level_);
    return report;
}

#if defined(NIVEA_AUDIO_BENCH)
// Explicit calibration build only. Retain a short local stereo buffer during
// Listening. Do not store, transmit or transcribe raw samples.
void CoreS3Board::onVoice(VoiceAction action, uint32_t) {
    if (!compatible_) return;
    if (metering_) {
        M5.Mic.end();
        metering_ = inFlight_ = false;
        level_ = 0;
        std::memset(samples_, 0, sizeof(samples_));
    }
    M5.Speaker.stop();
    if (action == VoiceAction::Listen) {
        M5.Speaker.end();
        metering_ = M5.Mic.begin();
    } else if (action == VoiceAction::Speak && M5.Speaker.begin()) {
        M5.Speaker.setVolume(24);
        M5.Speaker.tone(660, 90);
    }
}

void CoreS3Board::pollAudio() {
    if (!metering_ || M5.Mic.isRecording()) return;
    if (inFlight_) {
        unsigned sum = 0;
        for (int16_t sample : samples_) sum += std::abs(static_cast<int>(sample));
        const int scaled = static_cast<int>(sum / (512 * 48));
        level_ = scaled > 100 ? 100 : scaled;
    }
    inFlight_ = M5.Mic.record(samples_, 512, 16000, true);
}
#else
void CoreS3Board::onVoice(VoiceAction, uint32_t) {}
#endif

}  // namespace robot
#endif
