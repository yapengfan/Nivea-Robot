#include "robot/runtime.hpp"

namespace robot {
namespace {
constexpr uint32_t frameInterval = 33;
constexpr uint32_t visionWindow = 10000;
}  // namespace

Runtime::Runtime(uint32_t now, Output* output)
    : interaction_(now), output_(output), lastTick_(now), lastFrame_(now - frameInterval) {}

void Runtime::notify(const Interaction& previous, bool completed) {
    const State state = interaction_.state();
    if (state == previous.state() && previous.muted() == interaction_.muted()) return;

    if (state == State::Sleeping) {
        revokeVision();
        behavior_.clearAttention();
    } else {
        manualSleep_ = false;
    }
    if (!output_) return;
    if (previous.voiceActive() && !interaction_.voiceActive()) {
        output_->onVoice(completed ? VoiceAction::Finish : VoiceAction::Stop, previous.session());
    } else if (interaction_.voiceActive() && state != previous.state()) {
        const VoiceAction action = state == State::Listening ? VoiceAction::Listen :
                                   state == State::Thinking ? VoiceAction::Think : VoiceAction::Speak;
        output_->onVoice(action, interaction_.session());
    }
    output_->onState(interaction_);
}

void Runtime::advance(uint32_t now) {
    if (granted_ && !visionEnabled(now)) revokeVision();
    behavior_.update(now);
    const Interaction previous = interaction_;
    interaction_.update(now);
    notify(previous);
}

void Runtime::tick(Gesture gesture, uint32_t now) {
    if (output_ && !initialized_) {
        initialized_ = true;
        output_->onState(interaction_);
    }
    if (gesture != Gesture::None) {
        // A long simulation step can span both the gesture and its reaction.
        // Never rewind an event delayed by a still-unconfirmed bouncing edge.
        uint32_t at = gestures_.recognizedAt();
        if (now - at > now - lastTick_) at = lastTick_;
        advance(at);
        switch (gesture) {
            case Gesture::Tap: apply(Event::Touch, at); break;
            case Gesture::DoubleTap:
                apply(interaction_.voiceActive() ? Event::Cancel : Event::Listen, at);
                break;
            case Gesture::Hold:
                apply(interaction_.state() == State::Sleeping ? Event::Wake : Event::Sleep, at);
                break;
            case Gesture::None: break;
        }
    }
    advance(now);
    lastTick_ = now;
    if (output_ && now - lastFrame_ >= frameInterval) {
        lastFrame_ = now;
        output_->onFrame(pose(now));
    }
}

void Runtime::update(uint32_t now) {
    tick(gestures_.update(now), now);
}

void Runtime::sampleTouch(bool pressed, uint32_t now) {
    tick(gestures_.sample(pressed, now), now);
}

bool Runtime::apply(Event event, uint32_t now) {
    const Interaction previous = interaction_;
    if (!interaction_.handle(event, now)) return false;
    if (event == Event::Sleep) manualSleep_ = true;
    if (event == Event::Touch) behavior_.touch(now);
    if (event == Event::Mute) behavior_.clearAttention();
    notify(previous, event == Event::VoiceDone);
    return true;
}

bool Runtime::attend(uint32_t now) {
    update(now);
    if (behavior_.dnd() || manualSleep_) return false;
    if (interaction_.state() == State::Sleeping) return apply(Event::Wake, now);
    return interaction_.state() == State::Awake;
}

bool Runtime::handle(Event event, uint32_t now) {
    update(now);
    if (event == Event::Sleep) gestures_.reset();
    return apply(event, now);
}

bool Runtime::reply(Event event, uint32_t session, uint32_t now) {
    update(now);
    return session != 0 && session == interaction_.session() && isVoiceReply(event)
        && apply(event, now);
}

void Runtime::setActivity(Activity activity, uint32_t now) {
    update(now);
    behavior_.setActivity(activity);
}

void Runtime::setProgress(int percent, uint32_t now) {
    update(now);
    if (percent < 0 || percent > 100) return;
    const bool finished = progress_ >= 0 && progress_ < 100 && percent == 100;
    progress_ = percent;
    if (finished && !behavior_.dnd() && interaction_.state() == State::Awake &&
        (activity() == Activity::Idle || activity() == Activity::Work)) {
        apply(Event::Touch, now);
    }
}

void Runtime::setHour(int hour, uint32_t now) {
    update(now);
    behavior_.setHour(hour);
}

void Runtime::setTilt(int degrees, uint32_t now) {
    update(now);
    behavior_.setTilt(degrees);
}

void Runtime::setPresence(bool present, uint32_t now) {
    update(now);
    if (!behavior_.arrival(present)) return;
    if (interaction_.state() == State::Sleeping && !manualSleep_) apply(Event::Wake, now);
    if (interaction_.state() == State::Awake) behavior_.lookAt(0, -20, now);
}

void Runtime::sound(int level, uint32_t now) {
    update(now);
    if (interaction_.state() == State::Awake && !interaction_.muted()) behavior_.sound(level, now);
}

void Runtime::light(int level, uint32_t now) {
    update(now);
    behavior_.light(level);
}

void Runtime::lookAt(int x, int y, uint32_t now) {
    update(now);
    if (interaction_.state() != State::Sleeping) behavior_.lookAt(x, y, now);
}

bool Runtime::visionEnabled(uint32_t now) const {
    return granted_ && now - grantedAt_ < visionWindow && interaction_.state() != State::Sleeping;
}

void Runtime::revokeVision() {
    if (!granted_) return;
    granted_ = false;
    if (output_) output_->onVision(false);
}

void Runtime::setVision(bool enabled, uint32_t now) {
    update(now);
    if (!enabled || interaction_.state() == State::Sleeping) {
        revokeVision();
        return;
    }
    grantedAt_ = now;
    if (!granted_ && output_) output_->onVision(true);
    granted_ = true;
}

bool Runtime::observeObject(int x, int y, uint32_t now) {
    update(now);
    if (!visionEnabled(now)) return false;
    revokeVision();
    behavior_.lookAt(x, y, now);
    return true;
}

}  // namespace robot
