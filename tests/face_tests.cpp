#include "robot/face.hpp"

#include <algorithm>
#include <cstdio>
#include <cstdlib>

namespace {

using robot::Face;
using robot::Pose;
using robot::State;

static_assert(Face::Width == 320 && Face::Height == 240, "CoreS3 frame size");
constexpr int guard = Face::Width;
constexpr uint16_t canary = 0x5a3c;
uint16_t storage[Face::PixelCount + 2 * guard];
uint16_t* const pixels = storage + guard;
uint16_t saved[Face::PixelCount];

void check(bool condition, int line) {
    if (condition) return;
    std::fprintf(stderr, "face_tests.cpp:%d failed\n", line);
    std::exit(1);
}
#define CHECK(condition) check((condition), __LINE__)

void draw(Face& face, State state, const Pose& pose, uint32_t now) {
    std::fill_n(storage, Face::PixelCount + 2 * guard, canary);
    face.render(pixels, state, pose, now);
    for (int i = 0; i < guard; ++i) {
        CHECK(storage[i] == canary);
        CHECK(pixels[Face::PixelCount + i] == canary);
    }
    CHECK(pixels[0] != canary && pixels[0] == pixels[Face::PixelCount - 1]);
}

void save() { std::copy_n(pixels, Face::PixelCount, saved); }
bool unchanged() { return std::equal(pixels, pixels + Face::PixelCount, saved); }

int brightPixels() {
    return static_cast<int>(std::count_if(pixels, pixels + Face::PixelCount,
        [](uint16_t color) { return ((color >> 5) & 63) > 30; }));
}

void expressions() {
    const State states[] = {State::Awake, State::Happy, State::Sleeping, State::Listening,
                            State::Speaking, State::Thinking, State::Error};
    uint64_t sums[7] = {};
    int n = 0;
    for (State state : states) {
        Pose pose;
        if (state == State::Happy) pose.openness = 64;
        if (state == State::Sleeping) pose.openness = 0;
        if (state == State::Error) pose.openness = 62;
        Face face;
        draw(face, state, pose, 0);
        CHECK(brightPixels() > 400);
        uint64_t sum = 0;
        for (int i = 0; i < Face::PixelCount; ++i) sum += pixels[i];
        for (int i = 0; i < n; ++i) CHECK(sum != sums[i]);
        sums[n++] = sum;
        save();
        draw(face, state, pose, 0);
        CHECK(unchanged());
        if (state == State::Thinking || state == State::Speaking || state == State::Sleeping) {
            draw(face, state, pose, 183);
            CHECK(!unchanged());
        }
        pose.gazeX = -100;
        pose.gazeY = 100;
        pose.tilt = 15;
        pose.nod = -100;
        draw(face, state, pose, 800);
        pose.gazeX = 100;
        pose.gazeY = -100;
        pose.tilt = -15;
        pose.nod = 100;
        draw(face, state, pose, 1600);
    }
}

void transitions() {
    Face face;
    Pose pose;
    draw(face, State::Awake, pose, 0);
    const int open = brightPixels();
    save();
    pose.gazeX = 95;
    pose.tilt = 12;
    pose.nod = 38;
    draw(face, State::Awake, pose, 30);
    CHECK(!unchanged());
    save();
    draw(face, State::Awake, pose, 600);
    CHECK(!unchanged());
    save();
    Face other;
    draw(other, State::Awake, pose, 600);
    CHECK(unchanged());
    pose.openness = 0;
    draw(face, State::Awake, pose, 630);
    CHECK(brightPixels() < open / 3);
    pose.openness = 100;
    draw(face, State::Awake, pose, 1000);
    CHECK(unchanged());
    draw(face, State::Error, pose, 1030);
    CHECK(!unchanged());
    save();
    draw(face, State::Error, pose, 1500);
    CHECK(!unchanged());
}

void rollover() {
    Face wrapping, reference;
    Pose pose;
    const uint32_t origin = UINT32_MAX - 50;
    for (uint32_t t : {0u, 30u, 60u, 100u, 170u, 260u, 1000u}) {
        const auto state = t < 30 ? State::Thinking : State::Speaking;
        pose.tilt = t < 30 ? -8 : 0;
        draw(wrapping, state, pose, origin + t);
        save();
        draw(reference, state, pose, origin % 7200 + t);
        CHECK(unchanged());
    }
}

}  // namespace

int main() {
    expressions();
    transitions();
    rollover();
    std::puts("Face tests passed.");
}
