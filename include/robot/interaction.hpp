#pragma once

#include <cstdint>

namespace robot {

// Keep the original six state values stable for display adapters.
enum class State { Awake, Sleeping, Happy, Listening, Speaking, Error, Thinking };

enum class Event {
    Wake, Sleep, Touch, Listen, Speak, VoiceDone, VoiceError,
    Think, Cancel, Mute, Unmute, Text
};

enum class Fault { None, VoiceError, ListenTimeout, ThinkTimeout, SpeakTimeout };

struct Expression {
    const char* stateName;
    const char* face;
};

const Expression& expressionFor(State state);
uint32_t durationMs(State state);
const char* faultName(Fault fault);
bool parseEvent(const char* command, Event& event);
bool isVoiceReply(Event event);

class Interaction {
public:
    explicit Interaction(uint32_t now = 0) : enteredAt_(now) {}

    State state() const { return state_; }
    Fault fault() const { return fault_; }
    bool muted() const { return muted_; }
    void timeouts(uint32_t listen, uint32_t think, uint32_t speak);
    uint32_t duration() const;
    bool voiceActive() const;
    uint32_t session() const { return voiceActive() ? sequence_ : 0; }
    uint32_t remainingMs(uint32_t now) const;
    bool canHandle(Event event) const;

    void update(uint32_t now);
    bool handle(Event event, uint32_t now);

private:
    State state_ = State::Awake;
    Fault fault_ = Fault::None;
    bool muted_ = false;
    uint32_t listen_ = 12000, think_ = 20000, speak_ = 60000;
    uint32_t enteredAt_;
    uint32_t sequence_ = 0;

    void enter(State state, uint32_t now, Fault fault = Fault::None);
};

}  // namespace robot
