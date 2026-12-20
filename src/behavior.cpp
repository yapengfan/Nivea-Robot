#include "robot/behavior.hpp"

namespace robot {
namespace {

int clamp(int value, int low, int high) {
    return value < low ? low : value > high ? high : value;
}

// Piecewise linear wave from 0 to amplitude and back. Animation only depends
// on the clock, so displays and the desktop preview can run at different FPS.
int pulse(uint32_t elapsed, unsigned period, int amplitude) {
    const int phase = static_cast<int>(elapsed % period);
    const int half = static_cast<int>(period / 2);
    return (phase < half ? phase : half * 2 - phase) * amplitude / half;
}

int blink(uint32_t elapsed, bool sleepy, int openness) {
    const unsigned period = sleepy ? 2800 : 4300;
    const unsigned width = sleepy ? 720 : 200;
    const unsigned phase = elapsed % period;
    if (phase < period - width) return openness;
    return openness - pulse(phase - (period - width), width, openness);
}

// Pseudo-random targets per time slot. No frame-dependent random calls, so
// the simulator can replay a whole sequence with one advance command.
int glance(uint32_t slot, int radius) {
    uint32_t x = (slot + 1u) * 2654435761u;
    x ^= x >> 16;
    x *= 2246822519u;
    x ^= x >> 13;
    return static_cast<int>(x % (radius * 2u + 1u)) - radius;
}

}  // namespace

const char* motionName(Motion motion) {
    switch (motion) {
        case Motion::Still: return "still";
        case Motion::Turn:  return "turn";
        case Motion::Nod:   return "nod";
        case Motion::Shake: return "shake";
        case Motion::Track: return "track";
        case Motion::Rest:  return "rest";
    }
    return "unknown";
}

const char* activityName(Activity activity) {
    switch (activity) {
        case Activity::Idle:  return "idle";
        case Activity::Work:  return "work";
        case Activity::Study: return "study";
        case Activity::Game:  return "game";
        case Activity::Rest:  return "rest";
    }
    return "unknown";
}

bool Behavior::quiet() const {
    return courtesy_ != Courtesy::Normal || activity_ != Activity::Idle;
}

bool Behavior::dim() const {
    return dark_ || (hour_ >= 0 && (hour_ < 7 || hour_ >= 22));
}

void Behavior::setHour(int hour) {
    if (hour >= 0 && hour <= 23) hour_ = hour;
}

void Behavior::setTilt(int degrees) {
    roll_ = clamp(degrees, -45, 45);
}

void Behavior::light(int level) {
    // Two thresholds prevent rapid changes near the dark/light boundary.
    if (level <= 15) dark_ = true;
    if (level >= 25) dark_ = false;
}

bool Behavior::arrival(bool present) {
    const bool arrived = !present_ && present;
    present_ = present;
    return arrived && !quiet() && !dim();
}

void Behavior::react(Mood mood, uint32_t now) {
    if (quiet() || dim()) return;
    mood_ = mood;
    moodAt_ = now;
}

void Behavior::update(uint32_t now) {
    if (now - moodAt_ >= 1600) mood_ = Mood::Neutral;
    if (tracking_ && now - targetAt_ >= 1800) tracking_ = false;
    if (startled_ && now - soundAt_ >= 3000) startled_ = false;
    if (affection_ && now - touchAt_ >= 8000) affection_ = 0;
}

void Behavior::lookAt(int x, int y, uint32_t now) {
    x_ = clamp(x, -100, 100);
    y_ = clamp(y, -100, 100);
    targetAt_ = now;
    tracking_ = true;
}

void Behavior::sound(int level, uint32_t now) {
    if (level < 70 || quiet() || dim() || startled_) return;
    soundAt_ = now;
    startled_ = true;
}

void Behavior::touch(uint32_t now) {
    if (affection_ < 3) ++affection_;
    touchAt_ = now;
}

void Behavior::clearAttention() {
    mood_ = Mood::Neutral;
    tracking_ = false;
    startled_ = false;
}

Pose Behavior::pose(const Interaction& interaction, uint32_t now) const {
    Pose p;
    const State state = interaction.state();
    const uint32_t remaining = interaction.remainingMs(now);
    const uint32_t age = interaction.duration() - remaining;
    switch (state) {
        case State::Sleeping:
            p.motion = Motion::Rest;
            p.openness = 0;
            p.nod = 26 + pulse(now, 3200, 12);
            p.tilt = 6;
            return p;
        case State::Happy:
            p.motion = Motion::Nod;
            p.openness = 64;
            p.nod = pulse(age, 600, 20 + static_cast<int>(affection_) * 12);
            p.tilt = affection_ >= 2 ? -9 : 6;
            return p;
        case State::Listening:
            p.tilt = 7;
            p.nod = -8;
            break;
        case State::Thinking:
            p.gazeX = -40 + pulse(age, 2400, 80);
            p.gazeY = -48;
            p.tilt = -8;
            p.openness = 82;
            break;
        case State::Speaking:
            p.motion = Motion::Nod;
            p.nod = pulse(age, 540, 18);
            break;
        case State::Error:
            p.motion = Motion::Shake;
            p.tilt = age < 1000 ? pulse(age + 125, 500, 24) - 12 : 0;
            p.gazeY = 32;
            p.openness = 62;
            return p;
        case State::Awake:
            p.drowsy = remaining <= 8000 || activity_ == Activity::Rest || (dim() && age >= 8000);
            if (p.drowsy) {
                p.openness = 46;
                p.nod = pulse(age, 2800, 36);
                p.motion = Motion::Rest;
            } else if (!quiet()) {
                const uint32_t slot = age / glanceMs_;
                if (slot > 0) {
                    const uint32_t seed = (now - age) ^ (slot * 2u);
                    p.gazeX = glance(seed, 36);
                    p.gazeY = glance(seed + 1, 17);
                }
                if (startled_ && now - soundAt_ < 900) {
                    p.motion = Motion::Turn;
                    p.gazeX = 55;
                    p.gazeY = -24;
                    p.tilt = 12;
                }
            }
            break;
    }

    if (state == State::Awake && !p.drowsy && !quiet()) {
        if (mood_ != Mood::Neutral && now - moodAt_ < 1600) p.mood = mood_;
        else if (startled_ && now - soundAt_ < 900) p.mood = Mood::Curious;
        else if (age / glanceMs_ % 5 == 3 && age % glanceMs_ < 700)
            p.mood = Mood::Curious;
        if (p.mood != Mood::Neutral) {
            p.tilt = p.mood == Mood::Curious ? 12 : -13;
            p.nod = p.mood == Mood::Curious ? -10 : 6;
            if (p.mood == Mood::Puzzled) p.openness = 76;
            p.motion = Motion::Turn;
        }
    }
    // Direct targets outrank idle movements, never a fault or a sleeping face.
    if (tracking_ && now - targetAt_ < 1800 &&
        (state == State::Awake || state == State::Listening)) {
        p.motion = Motion::Track;
        p.drowsy = false;
        p.openness = 100;
        p.nod = y_ / 4;
        p.gazeX = x_;
        p.gazeY = y_;
        p.tilt = x_ / 12;
    }
    if (state == State::Awake && !p.drowsy && (roll_ < -4 || roll_ > 4)) {
        p.tilt = clamp(p.tilt - roll_ / 3, -15, 15);
        if (p.motion == Motion::Still) {
            p.motion = Motion::Turn;
            p.gazeX = clamp(p.gazeX - roll_, -100, 100);
        }
    }
    p.openness = blink(age, p.drowsy, p.openness);
    if (!p.drowsy && age % 12900 >= 8810 && age % 12900 <= 8990)
        p.openness -= pulse(age % 12900 - 8810, 180, p.openness);
    return p;
}

}  // namespace robot
