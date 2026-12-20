#include "robot/interaction.hpp"

#include <cstring>

namespace robot {
namespace {

struct Behavior {
    Expression expression;
    uint32_t duration;
    State next;
    Fault timeout;
};

constexpr Behavior behaviors[] = {
    {{"awake",     "(o_o)"},     45000, State::Sleeping, Fault::None},
    {{"sleeping",  "(-_-) zZ"},      0, State::Sleeping, Fault::None},
    {{"happy",     "(^_^)"},      1200, State::Awake,    Fault::None},
    {{"listening", "(o_o)?"},    12000, State::Error,    Fault::ListenTimeout},
    {{"speaking",  "(^o^)"},     60000, State::Error,    Fault::SpeakTimeout},
    {{"error",     "(!_!)"},      2000, State::Awake,    Fault::None},
    {{"thinking",  "(._.)..."},  20000, State::Error,    Fault::ThinkTimeout},
};

constexpr struct {
    const char* command;
    Event event;
} commands[] = {
    {"text", Event::Text}, {"wake", Event::Wake}, {"sleep", Event::Sleep}, {"touch", Event::Touch},
    {"listen", Event::Listen}, {"think", Event::Think}, {"speak", Event::Speak},
    {"voice-done", Event::VoiceDone}, {"voice-error", Event::VoiceError},
    {"cancel", Event::Cancel}, {"mute", Event::Mute}, {"unmute", Event::Unmute},
};

const Behavior& behaviorFor(State state) {
    return behaviors[static_cast<unsigned>(state)];
}

}  // namespace

bool Interaction::voiceActive() const {
    return state_ == State::Listening || state_ == State::Thinking || state_ == State::Speaking;
}

void Interaction::timeouts(uint32_t listen, uint32_t think, uint32_t speak) {
    if (listen >= 1000 && listen <= 300000) listen_ = listen;
    if (think >= 1000 && think <= 300000) think_ = think;
    if (speak >= 1000 && speak <= 300000) speak_ = speak;
}

uint32_t Interaction::duration() const {
    if (state_ == State::Listening) return listen_;
    if (state_ == State::Thinking) return think_;
    if (state_ == State::Speaking) return speak_;
    return durationMs(state_);
}

uint32_t Interaction::remainingMs(uint32_t now) const {
    const uint32_t duration = this->duration();
    const uint32_t elapsed = now - enteredAt_;
    return elapsed < duration ? duration - elapsed : 0;
}

void Interaction::enter(State state, uint32_t now, Fault fault) {
    state_ = state;
    enteredAt_ = now;
    fault_ = fault;
}

void Interaction::update(uint32_t now) {
    // Advance from each deadline, not from the time the loop happened to resume.
    // Unsigned subtraction also works across one millis() rollover.
    while (true) {
        const auto& behavior = behaviorFor(state_);
        const uint32_t limit = duration();
        if (!limit || now - enteredAt_ < limit) return;
        enter(behavior.next, enteredAt_ + limit, behavior.timeout);
    }
}

bool Interaction::canHandle(Event event) const {
    switch (event) {
        case Event::Wake:
        case Event::Text:
        case Event::Touch:      return !voiceActive();
        case Event::Listen:     return !voiceActive() && !muted_;
        case Event::Think:      return state_ == State::Listening;
        case Event::Speak:      return !muted_ && (state_ == State::Listening || state_ == State::Thinking);
        case Event::VoiceDone:
        case Event::VoiceError:
        case Event::Cancel:     return voiceActive();
        case Event::Sleep:
        case Event::Mute:
        case Event::Unmute:     return true;
    }
    return false;
}

bool Interaction::handle(Event event, uint32_t now) {
    update(now);
    if (!canHandle(event)) return false;
    switch (event) {
        case Event::Wake:
        case Event::Cancel:
        case Event::VoiceDone:  enter(State::Awake, now); break;
        case Event::Sleep:      enter(State::Sleeping, now); break;
        case Event::Touch:      enter(State::Happy, now); break;
        case Event::Text:
        case Event::Listen:
            if (++sequence_ == 0) ++sequence_;  // Zero always means no active session.
            enter(event == Event::Listen ? State::Listening : State::Thinking, now);
            break;
        case Event::Think:      enter(State::Thinking, now); break;
        case Event::Speak:      enter(State::Speaking, now); break;
        case Event::VoiceError: enter(State::Error, now, Fault::VoiceError); break;
        case Event::Mute:
            muted_ = true;
            if (voiceActive()) enter(State::Awake, now);
            break;
        case Event::Unmute:     muted_ = false; break;
    }
    return true;
}

const Expression& expressionFor(State state) {
    return behaviorFor(state).expression;
}

uint32_t durationMs(State state) {
    return behaviorFor(state).duration;
}

const char* faultName(Fault fault) {
    switch (fault) {
        case Fault::None:         return "none";
        case Fault::VoiceError:   return "voice-error";
        case Fault::ListenTimeout: return "listen-timeout";
        case Fault::ThinkTimeout: return "think-timeout";
        case Fault::SpeakTimeout: return "speak-timeout";
    }
    return "unknown";
}

bool parseEvent(const char* command, Event& event) {
    for (const auto& entry : commands) {
        if (std::strcmp(command, entry.command) == 0) {
            event = entry.event;
            return true;
        }
    }
    return false;
}

bool isVoiceReply(Event event) {
    return event == Event::Think || event == Event::Speak || event == Event::VoiceDone ||
           event == Event::VoiceError || event == Event::Cancel;
}

}  // namespace robot
