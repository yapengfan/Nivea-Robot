#include <Arduino.h>
#include <M5Unified.h>
#include "robot/ltr553.hpp"
#include "robot/runtime.hpp"

#include <cstdio>
#include <cstdlib>
#include <cstring>

#define CHECK(expr) do { if (!(expr)) { \
    std::fprintf(stderr, "ltr_tests.cpp:%d failed: %s\n", __LINE__, #expr); \
    std::exit(1); \
} } while (false)

FakeM5 M5;
static uint32_t now = 1500;
uint32_t millis() { return now; }

bool FakeI2C::readRegister(uint8_t addr, uint8_t reg, uint8_t* data, size_t n, uint32_t hz) {
    CHECK(addr == 0x23 && hz == 400000);
    CHECK((reg == 0x86 && n == 2) || (reg == 0x8C && n == 1) ||
          (reg == 0x88 && n == 4) || (reg == 0x8D && n == 2));
    ++reads;
    if (offline) return false;
    std::memcpy(data, regs + reg, n);
    return true;
}

bool FakeI2C::writeRegister8(uint8_t addr, uint8_t reg, uint8_t value, uint32_t hz) {
    CHECK(addr == 0x23 && hz == 400000 && reg >= 0x80 && reg <= 0x85);
    ++writes;
    regs[reg] = value;
    return true;
}

int main() {
    using namespace robot;
    auto& bus = M5.In_I2C;
    auto& reg = bus.regs;
    Ltr553 sensor;
    reg[0x87] = 0x05;
    CHECK(!sensor.begin() && bus.writes == 0);
    reg[0x86] = 0x92;
    reg[0x87] = 0;
    CHECK(!sensor.begin() && bus.writes == 0);

    now = 20;
    Runtime runtime(now);
    reg[0x87] = 0x05;
    const unsigned probes = bus.reads;
    CHECK(!sensor.begin());
    sensor.poll(runtime, now + 999);
    CHECK(bus.reads == probes && !sensor.ready());
    now += 1000;
    sensor.poll(runtime, now);
    CHECK(sensor.ready() && reg[0x80] == 0x19 && reg[0x81] == 0x23);
    sensor.poll(runtime, now + 124);
    CHECK(bus.reads == probes + 1);

    const auto sample = [&](uint16_t ps, uint16_t ch0, uint8_t status) {
        reg[0x8C] = status;
        reg[0x8A] = static_cast<uint8_t>(ch0);
        reg[0x8B] = static_cast<uint8_t>(ch0 >> 8);
        reg[0x8D] = static_cast<uint8_t>(ps);
        reg[0x8E] = static_cast<uint8_t>(ps >> 8);
        now += 125;
        sensor.poll(runtime, now);
    };
    sample(0, 120, 4);
    CHECK(runtime.dark());
    sample(0, 800, 0x84);  // Invalid ALS.
    sample(0, 199, 4);
    CHECK(runtime.dark());
    sample(0, 200, 4);
    sample(0, 0, 0);       // Stale ALS.
    CHECK(!runtime.dark());

    runtime.update(now += 45000);
    const auto& state = runtime.interaction();
    sample(0x81FF, 0, 1);  // Saturated PS.
    sample(250, 0, 5);
    CHECK(state.state() == State::Sleeping && !runtime.dark());
    sample(249, 800, 5);   // Cancel a single high spike.
    sample(250, 0, 5);
    CHECK(state.state() == State::Sleeping);
    sample(512, 0, 5);     // Two near samples, hand obscures ambient light.
    CHECK(state.state() == State::Awake && !runtime.dark());

    runtime.update(now += 45000);
    sample(150, 0, 1);
    sample(151, 0, 1);
    sample(150, 0, 1);
    sample(250, 0, 1);
    sample(250, 0, 1);
    CHECK(state.state() == State::Sleeping);  // Never confirmed departure.
    sample(150, 0, 1);
    sample(150, 0, 1);
    sample(250, 0, 1);
    sample(250, 0, 1);
    CHECK(state.state() == State::Awake);

    bus.offline = true;
    for (int i = 0; i < 3; ++i) sample(0, 0, 5);
    CHECK(sensor.ready());
    sample(0, 0, 5);
    const unsigned reads = bus.reads;
    sample(0, 0, 5);
    CHECK(!sensor.ready() && bus.reads == reads && !runtime.dark());
    runtime.update(now += 45000);
    runtime.setPresence(true, now);  // A failed sensor must release its near latch.
    CHECK(state.state() == State::Awake);
    std::puts("LTR553 fake bus tests passed.");
}
