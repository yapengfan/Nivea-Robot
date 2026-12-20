// The DLL owns the very same runtime, line protocol and pixel renderer as the board.
// Calls for each instance are serialized by its owning GUI thread.
#include "robot/console.hpp"
#include "robot/face.hpp"

#include <cstring>
#include <new>

namespace {
struct Desktop {
    robot::Runtime runtime;
    robot::Face face;
    uint16_t pixels[robot::Face::PixelCount];
};

thread_local char response[512];
void writeLine(const char* line) {
    const auto n = std::strlen(response);
    const auto length = std::strlen(line);
    if (n + length + 2 > sizeof(response)) return;
    std::memcpy(response + n, line, length);
    response[n + length] = '\n';
    response[n + length + 1] = '\0';
}
}

#define API extern "C" __declspec(dllexport)
API Desktop* robot_create(uint32_t listen, uint32_t think, uint32_t speak) {
    Desktop* d = new(std::nothrow) Desktop;
    if (d) d->runtime.timeouts(listen, think, speak);
    return d;
}
API void robot_close(Desktop* d) { delete d; }
API const char* robot_command(Desktop* d, const char* cmd, uint32_t now) {
    response[0] = '\0';
    d->runtime.update(now);
    robot::Console console(d->runtime, writeLine);
    for (; *cmd; ++cmd) console.feed(static_cast<uint8_t>(*cmd), now);
    console.feed('\n', now);
    return response;
}
API void robot_frame(Desktop* d, uint8_t* dest, uint32_t now) {
    auto& r = d->runtime;
    d->face.render(d->pixels, r.interaction().state(), r.pose(now), now);
    for (const auto p : d->pixels) {
        *dest++ = static_cast<uint8_t>((p >> 11) * 255 / 31);
        *dest++ = static_cast<uint8_t>(((p >> 5) & 63) * 255 / 63);
        *dest++ = static_cast<uint8_t>((p & 31) * 255 / 31);
    }
}
