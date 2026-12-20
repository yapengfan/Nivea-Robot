#pragma once

#include <cstdint>

namespace robot {

enum class Gesture { None, Tap, DoubleTap, Hold };

// Feed raw edges to sample() and tick update() between edges. Consume the
// result of both calls. Times are monotonic milliseconds modulo 2^32.
class Gestures {
public:
    Gestures() = default;

    Gesture sample(bool pressed, uint32_t now);
    Gesture update(uint32_t now);
    uint32_t recognizedAt() const { return recognizedAt_; }
    void reset();

private:
    uint32_t recognizedAt_ = 0;
    uint32_t rawSince_ = 0;
    uint32_t stableSince_ = 0;
    bool raw_ = false;
    bool pressed_ = false;
    bool pendingTap_ = false;
    bool held_ = false;
};

}  // namespace robot
