#include <Arduino.h>

#include "robot/console.hpp"
#include "robot/cores3.hpp"

namespace {

robot::Runtime runtime;
void writeLine(const char* line) { Serial.println(line); }
#if defined(NIVEA_CORES3)
robot::CoreS3Board board;
const char* diagnostics() { return board.diagnostics(); }
#else
const char* diagnostics() { return "device=esp32-s3-devkitc-1"; }
#endif
robot::Console console(runtime, writeLine, nullptr, diagnostics);

}  // namespace

void setup() {
    Serial.begin(115200);
#if defined(NIVEA_CORES3)
    board.begin();
    runtime = robot::Runtime(millis(), &board);
#else
    runtime = robot::Runtime(millis());
#endif
    console.status();
}

void loop() {
    const uint32_t now = millis();
    const robot::State previous = runtime.interaction().state();
    runtime.update(now);
#if defined(NIVEA_CORES3)
    board.poll(runtime, now);
#endif
    if (runtime.interaction().state() != previous) console.status();

    // Bound parser work so sustained input cannot starve sensor polling.
    for (unsigned count = 0; count < 64 && Serial.available(); ++count) {
        const int byte = Serial.read();
        if (byte < 0) break;
        console.feed(static_cast<uint8_t>(byte), now);
    }
#if defined(NIVEA_CORES3)
    board.present(runtime, now);
#endif
    delay(1);
}
