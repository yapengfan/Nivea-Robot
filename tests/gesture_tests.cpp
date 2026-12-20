#include "robot/gestures.hpp"

#include <cstdio>
#include <cstdlib>

namespace {

using robot::Gesture;
using robot::Gestures;

void check(Gesture actual, Gesture expected, int line) {
    if (actual == expected) return;
    std::fprintf(stderr, "gesture_tests.cpp:%d expected %d, got %d\n",
                 line, static_cast<int>(expected), static_cast<int>(actual));
    std::exit(1);
}

#define EXPECT(call, result) check((call), Gesture::result, __LINE__)

void debounceAndTap(uint32_t t) {
    Gestures g;
    EXPECT(g.sample(true, t), None);
    EXPECT(g.sample(false, t + 29), None);
    EXPECT(g.update(t + 600), None);
    EXPECT(g.sample(true, t + 700), None);
    EXPECT(g.sample(true, t + 712), None);  // Polling does not restart debounce.
    EXPECT(g.sample(false, t + 730), None);
    EXPECT(g.sample(true, t + 759), None);  // Release bounce.
    EXPECT(g.sample(false, t + 780), None);
    EXPECT(g.update(t + 1079), None);
    EXPECT(g.update(t + 1080), Tap);
    EXPECT(g.update(t + 1500), None);
}

void secondPress(uint32_t t) {
    Gestures g;
    EXPECT(g.sample(true, t), None);
    EXPECT(g.sample(false, t + 50), None);
    EXPECT(g.sample(true, t + 349), None);
    EXPECT(g.update(t + 350), None);  // Second down not yet debounced.
    EXPECT(g.sample(false, t + 379), None);
    EXPECT(g.update(t + 408), None);
    EXPECT(g.update(t + 409), DoubleTap);
    EXPECT(g.update(t + 900), None);

    g.reset();
    EXPECT(g.sample(true, t), None);
    EXPECT(g.sample(false, t + 50), None);
    EXPECT(g.sample(true, t + 350), Tap);  // Gap exactly 300 ms.
    EXPECT(g.sample(false, t + 400), None);
    EXPECT(g.update(t + 700), Tap);

    g.reset();
    EXPECT(g.sample(true, t), None);
    EXPECT(g.sample(false, t + 50), None);
    EXPECT(g.sample(true, t + 349), None);
    EXPECT(g.sample(false, t + 351), Tap);  // Noise near the deadline.
    EXPECT(g.update(t + 900), None);
}

void longPress(uint32_t t) {
    Gestures g;
    EXPECT(g.sample(true, t), None);
    EXPECT(g.update(t + 799), None);
    EXPECT(g.update(t + 800), Hold);
    EXPECT(g.update(t + 3000), None);
    EXPECT(g.sample(false, t + 4000), None);
    EXPECT(g.update(t + 5000), None);

    g.reset();
    EXPECT(g.sample(true, t), None);
    EXPECT(g.sample(false, t + 799), None);
    EXPECT(g.update(t + 800), None);  // No hold during release debounce.
    EXPECT(g.update(t + 1099), Tap);

    g.reset();
    EXPECT(g.sample(true, t), None);
    EXPECT(g.sample(false, t + 790), None);
    EXPECT(g.sample(true, t + 810), Hold);  // False release across deadline.
    EXPECT(g.sample(false, t + 830), None);
    EXPECT(g.update(t + 1200), None);

    g.reset();
    EXPECT(g.sample(true, t), None);
    EXPECT(g.sample(false, t + 80), None);
    EXPECT(g.sample(true, t + 180), None);
    EXPECT(g.sample(false, t + 980), Hold);  // No intermediate ticks.
    EXPECT(g.update(t + 1800), None);
}

void cancelPendingGesture() {
    Gestures g;
    EXPECT(g.sample(true, 0), None);
    EXPECT(g.sample(false, 80), None);
    EXPECT(g.update(110), None);
    g.reset();
    EXPECT(g.update(800), None);
    EXPECT(g.sample(true, 900), None);
    EXPECT(g.update(1000), None);
    g.reset();
    EXPECT(g.update(2000), None);
}

}  // namespace

int main() {
    // Cross millis() rollover during debounce, the double-tap gap and a hold.
    const uint32_t starts[] = {0, UINT32_MAX - 15, UINT32_MAX - 200, UINT32_MAX - 750};
    for (uint32_t start : starts) {
        debounceAndTap(start);
        secondPress(start);
        longPress(start);
    }
    cancelPendingGesture();
    std::puts("Gesture tests passed.");
}
