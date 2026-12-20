#include "robot/gestures.hpp"

namespace robot {
namespace {

constexpr uint32_t debounceMs = 30;
constexpr uint32_t doubleTapGapMs = 300;
constexpr uint32_t holdMs = 800;

}  // namespace

Gesture Gestures::sample(bool pressed, uint32_t now) {
    // Settle the preceding interval first, even if no tick ran between edges.
    // A down exactly at the gap deadline therefore starts a new tap.
    const Gesture due = update(now);
    if (pressed == raw_) return due;

    raw_ = pressed;
    rawSince_ = now;
    // A bounce back to the stable level can unblock a waiting deadline.
    return due == Gesture::None ? update(now) : due;
}

Gesture Gestures::update(uint32_t now) {
    if (raw_ != pressed_) {
        // An unconfirmed edge may have preceded the tap or hold deadline.
        // Wait for it to settle, then date it from its physical onset.
        if (now - rawSince_ < debounceMs) return Gesture::None;
        pressed_ = raw_;
        stableSince_ = rawSince_;
        if (!pressed_) {
            if (held_) {
                held_ = false;
                return Gesture::None;
            }
            if (pendingTap_) {
                pendingTap_ = false;
                recognizedAt_ = rawSince_ + debounceMs;
                return Gesture::DoubleTap;
            }
            pendingTap_ = true;
        }
    }

    const uint32_t elapsed = now - stableSince_;
    if (pressed_ && !held_ && elapsed >= holdMs) {
        held_ = true;
        pendingTap_ = false;  // A held second press supersedes the first tap.
        recognizedAt_ = stableSince_ + holdMs;
        return Gesture::Hold;
    }
    if (!pressed_ && pendingTap_ && elapsed >= doubleTapGapMs) {
        pendingTap_ = false;
        recognizedAt_ = stableSince_ + doubleTapGapMs;
        return Gesture::Tap;
    }
    return Gesture::None;
}

void Gestures::reset() {
    *this = Gestures{};
}

}  // namespace robot
