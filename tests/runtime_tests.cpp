#include "robot/runtime.hpp"

#include <cstdio>
#include <cstdlib>

namespace {
using namespace robot;

void check(bool ok, int line, const char* expr) {
    if (!ok) {
        std::fprintf(stderr, "runtime_tests.cpp:%d failed: %s\n", line, expr);
        std::exit(1);
    }
}
#define CHECK(expr) check((expr), __LINE__, #expr)

struct Recorder : Output {
    unsigned phases = 0, states = 0, frames = 0, grants = 0;
    uint32_t session = 0;
    bool vision = false;
    VoiceAction action = VoiceAction::Stop;
    void onVoice(VoiceAction next, uint32_t id) override {
        if (next == VoiceAction::Listen) CHECK(!session && id != 0);
        else CHECK(session && id == session);
        ++phases;
        action = next;
        session = next == VoiceAction::Finish || next == VoiceAction::Stop ? 0 : id;
    }
    void onState(const Interaction&) override { ++states; }
    void onFrame(const Pose&) override { ++frames; }
    void onVision(bool enabled) override { ++grants; vision = enabled; }
};

void voiceAndOutput(uint32_t t) {
    Recorder out;
    Runtime r(t, &out);
    const Interaction& i = r.interaction();
    r.update(t);
    CHECK(out.frames == 1 && out.states == 1);
    r.update(t + 32);
    CHECK(out.frames == 1);
    r.update(t + 33);
    CHECK(out.frames == 2);
    CHECK(r.handle(Event::Listen, t + 40));
    CHECK(out.session == 1 && out.action == VoiceAction::Listen);
    CHECK(!r.reply(Event::Sleep, 1, t + 41));
    CHECK(r.reply(Event::Think, 1, t + 42));
    CHECK(out.action == VoiceAction::Think);
    CHECK(!r.reply(Event::Think, 1, t + 43));
    CHECK(r.reply(Event::Speak, 1, t + 44));
    CHECK(out.action == VoiceAction::Speak);
    CHECK(r.reply(Event::VoiceDone, 1, t + 45));
    CHECK(out.action == VoiceAction::Finish && out.phases == 4);
    CHECK(r.handle(Event::Listen, t + 46));
    CHECK(!r.reply(Event::VoiceDone, 1, t + 47));
    CHECK(!r.reply(Event::VoiceDone, 0, t + 48));
    CHECK(i.session() == 2 && out.phases == 5);
    CHECK(!r.reply(Event::Speak, 2, t + 12046));
    CHECK(i.fault() == Fault::ListenTimeout && out.action == VoiceAction::Stop);
    CHECK(out.phases == 6 && i.session() == 0);
    r.update(t + 59046);
    CHECK(i.state() == State::Sleeping && i.fault() == Fault::None);
    CHECK(r.handle(Event::Listen, t + 60000));
    CHECK(r.handle(Event::Mute, t + 60001));
    CHECK(!i.voiceActive() && i.muted() && out.action == VoiceAction::Stop);
    CHECK(!r.handle(Event::Listen, t + 60002));
    CHECK(r.handle(Event::Unmute, t + 60003));
    CHECK(r.handle(Event::Listen, t + 60004));
    r.update(t + 123456);  // Skip error and recovery in a single step.
    CHECK(i.state() == State::Sleeping && !out.session && out.phases == 10);
}

void gesturesAndDeadlines(uint32_t t) {
    Runtime r(t);
    const auto& i = r.interaction();
    r.sampleTouch(true, t);
    r.sampleTouch(false, t + 80);
    r.update(t + 1000);
    CHECK(i.state() == State::Happy && i.remainingMs(t + 1000) == 580);
    r.update(t + 1580);
    CHECK(i.state() == State::Awake);
    r.sampleTouch(true, t + 1600);
    r.update(t + 60000);
    CHECK(i.state() == State::Sleeping);
    r.setPresence(true, t + 60001);
    CHECK(i.state() == State::Sleeping);  // The hold preceded auto-sleep.
    r.sampleTouch(false, t + 60002);
    r.sampleTouch(true, t + 60100);
    r.sampleTouch(false, t + 60900);
    CHECK(i.state() == State::Awake);
    r.sampleTouch(true, t + 61000);
    r.sampleTouch(false, t + 61100);
    r.handle(Event::Sleep, t + 61200);
    r.update(t + 62000);
    CHECK(i.state() == State::Sleeping);  // Explicit sleep cleared the queued tap.
}

void vision(uint32_t t) {
    Recorder out;
    Runtime r(t, &out);
    CHECK(!r.observeObject(0, 0, t));
    r.setVision(true, t + 1);
    CHECK(out.vision && r.visionEnabled(t + 10000));
    CHECK(!r.observeObject(10, 10, t + 10001));
    CHECK(!out.vision && out.grants == 2);
    r.setVision(true, t + 11000);
    CHECK(r.observeObject(-80, 60, t + 11001));
    CHECK(!out.vision && r.pose(t + 11001).gazeX == -80);
    CHECK(!r.observeObject(90, 80, t + 11002));
    r.setVision(true, t + 11003);
    r.handle(Event::Sleep, t + 11004);
    r.setVision(true, t + 11005);
    CHECK(!out.vision && out.grants == 6);
    r.handle(Event::Wake, t + 11006);
    CHECK(!r.visionEnabled(t + 11006) && r.pose(t + 11006).motion == Motion::Still);
}

void context(uint32_t t) {
    Runtime r(t);
    r.update(t + 4200);
    CHECK(r.pose(t + 4200).openness == 0);
    r.update(t + 4300);
    CHECK(r.pose(t + 4300).openness == 100);
    r.light(10, t + 6000);
    r.light(20, t + 8000);
    CHECK(r.pose(t + 8000).drowsy);
    r.light(25, t + 8100);
    CHECK(!r.pose(t + 8100).drowsy);
    r.setActivity(Activity::Study, t + 9000);
    r.sound(90, t + 9010);
    CHECK(r.pose(t + 9010).motion == Motion::Still);
    r.setPresence(true, t + 45001);
    CHECK(r.interaction().state() == State::Sleeping);
    r.setActivity(Activity::Idle, t + 45002);
    r.setPresence(true, t + 45003);  // A continuous high level cannot wake it.
    CHECK(r.interaction().state() == State::Sleeping);
    r.setPresence(false, t + 45004);
    r.setPresence(true, t + 45005);
    CHECK(r.interaction().state() == State::Awake);
    CHECK(r.pose(t + 45005).motion == Motion::Track);
    r.sound(80, t + 47000);
    CHECK(r.pose(t + 47000).motion == Motion::Turn);
    r.sound(99, t + 48000);
    CHECK(r.pose(t + 48000).motion == Motion::Still);
    r.handle(Event::Touch, t + 50000);
    const int first = r.pose(t + 50300).nod;
    r.handle(Event::Touch, t + 51000);
    CHECK(r.pose(t + 51300).nod > first);
    r.handle(Event::Touch, t + 60000);
    CHECK(r.pose(t + 60300).nod == first);
}

void desktopPolicy() {
    Runtime r;
    r.sampleTouch(true, 0);
    r.sampleTouch(false, 70);
    r.sampleTouch(true, 160);
    r.sampleTouch(false, 230);
    r.resetTouch();
    r.update(266);
    CHECK(!r.interaction().voiceActive());
    r.timeouts(3000, 4000, 5000);
    r.handle(Event::Mute, 300);
    CHECK(r.handle(Event::Text, 301));
    CHECK(!r.handle(Event::Speak, 302));
    CHECK(r.interaction().remainingMs(302) == 3999);
    r.handle(Event::Cancel, 303);
    r.handle(Event::Unmute, 304);
    r.react(Mood::Puzzled, 305);
    CHECK(r.pose(306).mood == Mood::Puzzled);
    r.courtesy(Courtesy::Dnd);
    CHECK(r.pose(307).mood == Mood::Neutral);
    r.setProgress(2, 309);
    r.setProgress(100, 310);
    CHECK(r.interaction().state() == State::Awake);
    r.setActivity(Activity::Rest, 311);
    CHECK(r.pose(312).drowsy);
    r.courtesy(Courtesy::Normal);
    r.setActivity(Activity::Idle, 2200);
    CHECK(r.pose(2201).mood == Mood::Neutral);
    CHECK(r.handle(Event::Listen, 2300));
    CHECK(r.interaction().remainingMs(2301) == 2999);
    CHECK(!r.attend(2302));
    r.update(60000);
    CHECK(r.interaction().state() == State::Sleeping);
    r.courtesy(Courtesy::Dnd);
    CHECK(!r.attend(60001));
    r.courtesy(Courtesy::Normal);
    CHECK(r.attend(60002));
    r.handle(Event::Sleep, 60003);
    CHECK(!r.attend(60004));
}

void progressAndMotion() {
    Runtime r;
    r.setProgress(100, 1);  // Initial snapshot is not a completion.
    CHECK(r.interaction().state() == State::Awake);
    r.setProgress(42, 2);
    r.setProgress(100, 3);
    CHECK(r.interaction().state() == State::Happy);
    r.setProgress(100, 1203);
    CHECK(r.interaction().state() == State::Awake);
    r.setProgress(50, 1204);
    r.handle(Event::Listen, 1205);
    r.setProgress(100, 1206);
    CHECK(r.interaction().state() == State::Listening);
    r.lookAt(-1000, 1000, 1207);
    CHECK(r.pose(1207).gazeX == -100 && r.pose(1207).gazeY == 100);
    r.handle(Event::Think, 1210);
    r.handle(Event::Speak, 1900);
    CHECK(r.pose(1900).motion == Motion::Nod);
    for (uint32_t now = 1900; now < 120000; now += 17) {
        r.update(now);
        const Pose p = r.pose(now);
        CHECK(p.gazeX >= -100 && p.gazeX <= 100 && p.gazeY >= -100 && p.gazeY <= 100);
        CHECK(p.tilt >= -15 && p.tilt <= 15 && p.nod >= -100 && p.nod <= 100);
        CHECK(p.openness >= 0 && p.openness <= 100);
    }
}

}  // namespace

int main() {
    const uint32_t starts[] = {0, UINT32_MAX - 50, UINT32_MAX - 9950};
    for (uint32_t start : starts) {
        voiceAndOutput(start);
        gesturesAndDeadlines(start);
        vision(start);
        context(start);
    }
    desktopPolicy();
    progressAndMotion();
    std::puts("Runtime tests passed.");
}
