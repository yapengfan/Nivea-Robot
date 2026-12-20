#include "robot/media.hpp"

#include <cstdio>
#include <cstdlib>
#include <cstring>

#define CHECK(expr) do { if (!(expr)) { \
    std::fprintf(stderr, "media_tests.cpp:%d failed: %s\n", __LINE__, #expr); \
    std::exit(1); \
} } while (false)

namespace {
using namespace robot::media;

const uint8_t mic[] = {0, 128, 255, 127, 0x34, 0x12, 0, 0};
const uint8_t speaker[] = {0, 128, 255, 127};
const uint8_t pixels[chunkSize] = {0, 248};
const uint8_t proximity[] = {250, 0, 50, 1};
uint8_t packet[maxPacket];

void vectorTest(Kind kind, const uint8_t* data, size_t n, bool last, bool print) {
    Pipe tx(kind), rx(kind);
    Block block;
    CHECK(!tx.send(7, 50, data, n, last, packet, maxPacket));
    CHECK(tx.grant(7, 23, 50) && rx.grant(7, 23, 50));
    CHECK(!tx.send(7, 55, data, n, last, packet, n + overhead - 1));
    const size_t len = tx.send(7, 55, data, n, last, packet, maxPacket);
    CHECK(len == n + overhead);
    CHECK(!rx.receive(7, 56, packet, len - 1, block));
    packet[headerSize] ^= 1;
    CHECK(!rx.receive(7, 56, packet, len, block));
    packet[headerSize] ^= 1;
    CHECK(rx.receive(7, 56, packet, len, block));
    CHECK(block.last == last && block.size == n && std::memcmp(data, block.data, n) == 0);
    CHECK(!rx.receive(7, 56, packet, len, block));  // Duplicate.
    CHECK(!block.data && !block.size && !block.last);
    if (print) {
        for (size_t i = 0; i < len; ++i) std::printf("%02x", static_cast<unsigned>(packet[i]));
        std::puts("");
    }
}

void permissions() {
    Pipe tx(Kind::Speaker), rx(Kind::Speaker);
    Block block;
    CHECK(!tx.grant(0, 1, 0) && !tx.grant(1, 0, 0));
    CHECK(tx.grant(8, 1, 0));
    CHECK(!tx.send(8, 2, speaker, 3, true, packet, maxPacket));
    const size_t len = tx.send(8, 2, speaker, sizeof(speaker), true, packet, maxPacket);
    CHECK(len && !rx.receive(8, 2, packet, len, block));
    CHECK(rx.grant(8, 1, 0));
    rx.revoke();
    CHECK(!rx.grant(8, 1, 2) && !rx.receive(8, 2, packet, len, block));
    CHECK(rx.grant(8, 2, 0));
    CHECK(!rx.receive(8, 2, packet, len, block));  // Superseded ticket.
    CHECK(!rx.live(9, 3) && !rx.live(8, 4));       // Session changed.
    const uint32_t start = UINT32_MAX - 50;
    CHECK(rx.grant(9, 3, start));
    CHECK(rx.live(9, start + 59999) && !rx.live(9, start + 60000));

    Pipe ps(Kind::Proximity);
    const uint8_t invalid[] = {0, 8, 20, 0};
    CHECK(ps.grant(10, 4, 0));
    CHECK(!ps.send(10, 1, invalid, sizeof(invalid), true, packet, maxPacket));
    CHECK(!ps.live(10, 2000));
}

void wholeFrame() {
    Pipe tx(Kind::Frame), rx(Kind::Frame);
    Block block;
    CHECK(tx.grant(1, 1, 0) && rx.grant(1, 1, 0));
    CHECK(!tx.send(1, 1, pixels, chunkSize, true, packet, maxPacket));
    for (size_t i = 0; i < frameBytes / chunkSize; ++i) {
        const bool last = i + 1 == frameBytes / chunkSize;
        CHECK(tx.send(1, 5, pixels, chunkSize, last, packet, maxPacket) == maxPacket);
        CHECK(rx.receive(1, 7, packet, maxPacket, block));
        CHECK(block.last == last && block.size == chunkSize);
    }
    CHECK(!rx.live(1, 8) && !tx.live(1, 8));
}
}  // namespace

int main(int argc, char** argv) {
    using namespace robot::media;
    const bool print = argc == 2 && std::strcmp(argv[1], "--vectors") == 0;
    vectorTest(Kind::Microphones, mic, sizeof(mic), true, print);
    vectorTest(Kind::Speaker, speaker, sizeof(speaker), true, print);
    vectorTest(Kind::Frame, pixels, sizeof(pixels), false, print);
    vectorTest(Kind::Proximity, proximity, sizeof(proximity), true, print);
    permissions();
    wholeFrame();
    if (!print) std::puts("Media protocol tests passed.");
}
