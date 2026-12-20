#include "robot/console.hpp"

#include <cstdio>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

namespace {

void writeLine(const char* line) {
    std::puts(line);
    std::fflush(stdout);
}

}  // namespace

int main() {
#ifdef _WIN32
    // Pass control bytes (including Ctrl+Z) through to the serial parser.
    _setmode(_fileno(stdin), _O_BINARY);
#endif
    uint32_t now = 0;
    robot::Runtime runtime(now);
    robot::Console console(runtime, writeLine, &now);
    console.status();
    for (int byte; (byte = std::getchar()) != EOF;) {
        if (!console.feed(static_cast<uint8_t>(byte), now)) return 0;
    }
    if (std::ferror(stdin)) return 1;
    console.feed('\n', now);  // Accept an unterminated final line in a script.
    return 0;
}
