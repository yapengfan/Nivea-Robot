#pragma once

#include "robot/behavior.hpp"

namespace robot {

// One instance per display. Call with a complete, top-down, native-endian
// RGB565 framebuffer. The display driver owns any bus byte swapping.
class Face {
public:
    enum { Width = 320, Height = 240, PixelCount = Width * Height };
    void render(uint16_t* pixels, State state, const Pose& pose, uint32_t now);

private:
    bool started_ = false;
    uint32_t last_ = 0, phase_ = 0, fade_ = 0;
    State current_ = State::Awake, previous_ = State::Awake;
    uint16_t tint_ = 0, from_ = 0;
    float gazeX_ = 0, gazeY_ = 0, tilt_ = 0, nod_ = 0;
    float open_ = 1, bend_ = 0, shift_ = 0;
};

}  // namespace robot
