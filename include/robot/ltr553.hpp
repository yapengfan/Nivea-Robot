#pragma once

#include <cstdint>

namespace robot {

class Runtime;

// Call begin() after M5.begin(), then poll() each loop even if begin() returned
// false. An early boot can defer the initial probe until the sensor powers up.
class Ltr553 {
public:
#if defined(NIVEA_CORES3) && !defined(NIVEA_DISABLE_LTR553)
    bool begin();
    void poll(Runtime& runtime, uint32_t now);
    bool ready() const { return ready_; }

private:
    uint32_t lastPoll_ = 0;
    uint8_t failures_ = 0;
    uint8_t confirmations_ = 0;
    bool near_ = false;
    bool ready_ = false;
    bool pendingBoot_ = false;
#else
    bool begin() { return false; }
    void poll(Runtime&, uint32_t) {}
    bool ready() const { return false; }
#endif
};

}  // namespace robot
