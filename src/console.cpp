#include "robot/console.hpp"

#include <cstdio>
#include <cstring>

namespace robot {
namespace {

char* nextWord(char*& cursor) {
    while (*cursor == ' ') ++cursor;
    if (!*cursor) return nullptr;
    char* start = cursor;
    while (*cursor && *cursor != ' ') ++cursor;
    if (*cursor) *cursor++ = '\0';
    return start;
}

bool same(const char* a, const char* b) {
    return a && std::strcmp(a, b) == 0;
}

bool decimal(const char* text, uint32_t& result) {
    if (!text || !*text) return false;
    uint32_t value = 0;
    for (; *text; ++text) {
        if (*text < '0' || *text > '9') return false;
        const unsigned digit = *text - '0';
        if (value > (UINT32_MAX - digit) / 10) return false;
        value = value * 10 + digit;
    }
    result = value;
    return true;
}

bool coordinate(const char* text, int& result) {
    if (!text) return false;
    const bool negative = *text == '-';
    uint32_t value;
    if (!decimal(negative ? text + 1 : text, value) || value > 100) return false;
    result = negative ? -static_cast<int>(value) : static_cast<int>(value);
    return true;
}

const char* const kHelp =
    "status info pose wake sleep touch down up listen wake-word think speak "
    "voice-done voice-error cancel mute unmute activity presence sound light "
    "look vision object hour progress tilt hardware attend reset-touch text mode pace react help";

}  // namespace

void Console::status() const {
    const Expression& e = expressionFor(runtime_.interaction().state());
    char line[64];
    std::snprintf(line, sizeof(line), "state=%s face=%s", e.stateName, e.face);
    writeLine_(line);
}

void Console::info(uint32_t now) const {
    const Interaction& i = runtime_.interaction();
    char line[128];
    std::snprintf(line, sizeof(line),
                  "state=%s muted=%d session=%lu remaining_ms=%lu fault=%s",
                  expressionFor(i.state()).stateName, i.muted(),
                  static_cast<unsigned long>(i.session()),
                  static_cast<unsigned long>(i.remainingMs(now)), faultName(i.fault()));
    writeLine_(line);
}

void Console::pose(uint32_t now) const {
    const Pose p = runtime_.pose(now);
    char line[192];
    std::snprintf(line, sizeof(line),
                  "gaze_x=%d gaze_y=%d openness=%d tilt=%d nod=%d drowsy=%d "
                  "motion=%s activity=%s vision=%d",
                  p.gazeX, p.gazeY, p.openness, p.tilt, p.nod, p.drowsy,
                  motionName(p.motion), activityName(runtime_.activity()),
                  runtime_.visionEnabled(now));
    writeLine_(line);
}

void Console::acknowledge(const char* result) const {
    writeLine_(result);
    status();
}

bool Console::feed(uint8_t byte, uint32_t now) {
    if (byte == '\r' || byte == '\n') {
        // A malformed line is rejected as a unit, including its valid prefix.
        line_[length_] = '\0';
        length_ = 0;
        if (!error_) return execute(now);
        writeLine_(error_);
        error_ = nullptr;
    } else if (!error_) {
        if (byte < 32 || byte > 126) error_ = "error non-printable";
        else if (length_ == sizeof(line_) - 1) error_ = "error line-too-long";
        else line_[length_++] = static_cast<char>(byte);
    }
    return true;
}

bool Console::execute(uint32_t now) {
    char* cursor = line_;
    const char* cmd = nextWord(cursor);
    if (!cmd) return true;
    const char* arg = nextWord(cursor);
    const char* second = nextWord(cursor);
    const auto invalid = [this]() {
        writeLine_("error invalid-argument");
        return true;
    };

    if (same(cmd, "look") || same(cmd, "object")) {
        int x, y;
        if (nextWord(cursor) || !coordinate(arg, x) || !coordinate(second, y))
            return invalid();
        if (same(cmd, "look")) {
            runtime_.lookAt(x, y, now);
            acknowledge("ok");
        } else {
            acknowledge(runtime_.observeObject(x, y, now) ? "ok" : "ignored unauthorized");
        }
        return true;
    }
    if (second) return invalid();

    Event event;
    if (parseEvent(same(cmd, "wake-word") ? "listen" : cmd, event)) {
        bool accepted;
        if (arg) {
            uint32_t session;
            if (!isVoiceReply(event) || !decimal(arg, session) || !session) return invalid();
            runtime_.update(now);
            if (runtime_.interaction().session() != session) {
                acknowledge("ignored stale-session");
                return true;
            }
            accepted = runtime_.reply(event, session, now);
        } else {
            accepted = runtime_.handle(event, now);
        }
        acknowledge(accepted ? "ok" : "ignored invalid-state");
        return true;
    }

    if (same(cmd, "activity")) {
        Activity activity;
        if (same(arg, "idle")) activity = Activity::Idle;
        else if (same(arg, "work")) activity = Activity::Work;
        else if (same(arg, "study")) activity = Activity::Study;
        else if (same(arg, "game")) activity = Activity::Game;
        else if (same(arg, "rest")) activity = Activity::Rest;
        else return invalid();
        runtime_.setActivity(activity, now);
    } else if (same(cmd, "mode")) {
        if (same(arg, "normal")) runtime_.courtesy(Courtesy::Normal);
        else if (same(arg, "quiet")) runtime_.courtesy(Courtesy::Quiet);
        else if (same(arg, "dnd")) runtime_.courtesy(Courtesy::Dnd);
        else return invalid();
    } else if (same(cmd, "pace")) {
        uint32_t ms;
        if (!decimal(arg, ms) || ms < 1000 || ms > 30000) return invalid();
        runtime_.interval(ms);
    } else if (same(cmd, "react")) {
        if (same(arg, "curious")) runtime_.react(Mood::Curious, now);
        else if (same(arg, "puzzled")) runtime_.react(Mood::Puzzled, now);
        else return invalid();
    } else if (same(cmd, "vision")) {
        if (!same(arg, "on") && !same(arg, "off")) return invalid();
        if (same(arg, "on") && runtime_.interaction().state() == State::Sleeping) {
            acknowledge("ignored invalid-state");
            return true;
        }
        runtime_.setVision(same(arg, "on"), now);
    } else if (same(cmd, "presence")) {
        if (!same(arg, "0") && !same(arg, "1")) return invalid();
        runtime_.setPresence(same(arg, "1"), now);
    } else if (same(cmd, "tilt")) {
        int degrees;
        if (!coordinate(arg, degrees) || degrees < -45 || degrees > 45) return invalid();
        runtime_.setTilt(degrees, now);
    } else if (same(cmd, "hour") || same(cmd, "sound") || same(cmd, "light") || same(cmd, "progress")) {
        uint32_t value;
        if (!decimal(arg, value) || value > (same(cmd, "hour") ? 23u : 100u)) return invalid();
        const int level = static_cast<int>(value);
        if (same(cmd, "hour")) runtime_.setHour(level, now);
        else if (same(cmd, "sound")) runtime_.sound(level, now);
        else if (same(cmd, "progress")) runtime_.setProgress(level, now);
        else runtime_.light(level, now);
    } else if (simulationClock_ && same(cmd, "advance")) {
        uint32_t step;
        if (!decimal(arg, step)) return invalid();
        *simulationClock_ += step;
        runtime_.update(*simulationClock_);
        status();
        return true;
    } else if (arg) {
        return invalid();
    } else if (same(cmd, "attend")) {
        acknowledge(runtime_.attend(now) ? "ok" : "ignored invalid-state");
        return true;
    } else if (same(cmd, "reset-touch")) {
        runtime_.resetTouch();
    } else if (same(cmd, "down") || same(cmd, "up")) {
        runtime_.sampleTouch(same(cmd, "down"), now);
    } else {
        if (same(cmd, "status")) status();
        else if (same(cmd, "info")) info(now);
        else if (same(cmd, "pose")) pose(now);
        else if (same(cmd, "hardware")) writeLine_(diagnostics_ ? diagnostics_() : "device=simulator");
        else if (same(cmd, "help")) {
            char help[288];
            std::snprintf(help, sizeof(help), "%s%s", kHelp, simulationClock_ ? " advance quit" : "");
            writeLine_(help);
        } else if (simulationClock_ && same(cmd, "quit")) return false;
        else writeLine_("error unknown-command");
        return true;
    }
    acknowledge("ok");
    return true;
}

}  // namespace robot
