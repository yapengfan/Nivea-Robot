#pragma once

#include "robot/runtime.hpp"

namespace robot {

// Both transports use the same bounded parser. The sink writes one complete
// line synchronously. Only a simulator supplies a writable virtual clock.
class Console {
public:
    using WriteLine = void (*)(const char*);
    using Diagnostics = const char* (*)();

    Console(Runtime& runtime, WriteLine writeLine, uint32_t* simulationClock = nullptr,
            Diagnostics diagnostics = nullptr)
        : runtime_(runtime), writeLine_(writeLine), simulationClock_(simulationClock),
          diagnostics_(diagnostics) {}

    void status() const;
    bool feed(uint8_t byte, uint32_t now);  // false only for simulator quit

private:
    Runtime& runtime_;
    WriteLine writeLine_;
    uint32_t* simulationClock_;
    Diagnostics diagnostics_;
    char line_[64];
    unsigned length_ = 0;
    const char* error_ = nullptr;

    bool execute(uint32_t now);
    void info(uint32_t now) const;
    void pose(uint32_t now) const;
    void acknowledge(const char* result) const;
};

}  // namespace robot
