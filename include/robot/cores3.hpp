#pragma once

#if defined(NIVEA_CORES3)
#include "robot/runtime.hpp"
#include "robot/face.hpp"
#include "robot/ltr553.hpp"

namespace robot {

class CoreS3Board final : public Output {
public:
    void begin();
    void poll(Runtime& runtime, uint32_t now);
    void present(const Runtime& runtime, uint32_t now);
    const char* diagnostics() const;
    void onFrame(const Pose&) override { redraw_ = true; }
    void onVoice(VoiceAction action, uint32_t session) override;

private:
    Face face_;
    Ltr553 proximity_;
    uint16_t* pixels_ = nullptr;
    bool redraw_ = true;
    bool touched_ = false;
    bool compatible_ = false;
    uint32_t lastImu_ = 0, lastRtc_ = 0;
    float roll_ = 0;
    int lastHour_ = -1;
    int level_ = 0;
#if defined(NIVEA_AUDIO_BENCH)
    int16_t samples_[512] = {};
    bool metering_ = false;
    bool inFlight_ = false;
    void pollAudio();
#endif
};

}  // namespace robot
#endif
