#pragma once

#include "robot/behavior.hpp"
#include "robot/gestures.hpp"

namespace robot {

enum class VoiceAction { Listen, Think, Speak, Finish, Stop };

// Optional hardware boundary. Callbacks execute on the main loop. Enqueue work
// and return promptly. Feed asynchronous results back via Runtime::reply().
class Output {
public:
    virtual ~Output() = default;
    virtual void onVoice(VoiceAction, uint32_t /* session */) {}
    virtual void onVision(bool /* allowed */) {}
    virtual void onState(const Interaction&) {}
    virtual void onFrame(const Pose&) {}
};

class Runtime {
public:
    explicit Runtime(uint32_t now = 0, Output* output = nullptr);

    void update(uint32_t now);
    bool handle(Event event, uint32_t now);
    bool reply(Event event, uint32_t session, uint32_t now);
    bool attend(uint32_t now);
    void resetTouch() { gestures_.reset(); }
    void sampleTouch(bool pressed, uint32_t now);

    void timeouts(uint32_t listen, uint32_t think, uint32_t speak) {
        interaction_.timeouts(listen, think, speak);
    }
    void courtesy(Courtesy mode) { behavior_.courtesy(mode); }
    void interval(uint32_t ms) { behavior_.interval(ms); }
    void react(Mood mood, uint32_t now) {
        update(now);
        if (interaction_.state() == State::Awake) behavior_.react(mood, now);
    }
    void setActivity(Activity activity, uint32_t now);
    void setProgress(int percent, uint32_t now);
    void setHour(int hour, uint32_t now);
    void setTilt(int degrees, uint32_t now);
    void setPresence(bool present, uint32_t now);
    void sound(int level, uint32_t now);
    void light(int level, uint32_t now);
    void lookAt(int x, int y, uint32_t now);

    void setVision(bool enabled, uint32_t now);
    bool visionEnabled(uint32_t now) const;
    bool observeObject(int x, int y, uint32_t now);

    const Interaction& interaction() const { return interaction_; }
    Activity activity() const { return behavior_.activity(); }
    bool dark() const { return behavior_.dark(); }
    int tilt() const { return behavior_.tilt(); }
    Pose pose(uint32_t now) const { return behavior_.pose(interaction_, now); }

private:
    void advance(uint32_t now);
    void tick(Gesture gesture, uint32_t now);
    bool apply(Event event, uint32_t now);
    void notify(const Interaction& previous, bool completed = false);
    void revokeVision();

    Interaction interaction_;
    Behavior behavior_;
    Gestures gestures_;
    Output* output_;
    uint32_t lastTick_;
    uint32_t lastFrame_;
    uint32_t grantedAt_ = 0;
    bool granted_ = false;
    bool manualSleep_ = false;
    int progress_ = -1;
    bool initialized_ = false;
};

}  // namespace robot
