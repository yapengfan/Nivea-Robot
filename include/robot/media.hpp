#pragma once

#include <cstddef>
#include <cstdint>

// Hardware-independent messages. Only trusted local control code grants a
// transfer. Neither opening a transport nor receiving bytes grants access.
namespace robot {
namespace media {

enum class Kind : uint8_t { Microphones = 1, Speaker = 2, Frame = 3, Proximity = 4 };

constexpr size_t chunkSize = 1024;
constexpr size_t headerSize = 16;
constexpr size_t overhead = headerSize + 4;
constexpr size_t maxPacket = chunkSize + overhead;
constexpr uint32_t sampleRate = 16000;
constexpr uint32_t frameBytes = 320u * 240u * 2u;

struct Block {
    const uint8_t* data = nullptr;  // Borrowed until the caller reuses the packet.
    size_t size = 0;
    bool last = false;
};

namespace detail {
inline void put(uint8_t* p, uint32_t value, size_t bytes) {
    for (size_t i = 0; i < bytes; ++i) {
        p[i] = static_cast<uint8_t>(value);
        value >>= 8;
    }
}

inline uint32_t get(const uint8_t* p, size_t bytes) {
    uint32_t result = 0;
    while (bytes) result = (result << 8) | p[--bytes];
    return result;
}

inline uint32_t crc(const uint8_t* p, size_t bytes) {
    uint32_t value = 0xffffffffu;
    while (bytes--) {
        value ^= *p++;
        for (int i = 0; i < 8; ++i) {
            value = (value >> 1) ^ ((value & 1) ? 0xedb88320u : 0u);
        }
    }
    return ~value;
}
}  // namespace detail

// One instance per direction and kind, retained for the whole connection.
// now uses local monotonic milliseconds. Session comes from the live caller,
// never from a received packet. Use fresh tickets for each new grant.
class Pipe {
public:
    explicit Pipe(Kind kind) : kind_(kind) {}

    bool grant(uint32_t session, uint32_t ticket, uint32_t now) {
        if (!session || ticket <= ticket_) return false;
        session_ = session;
        ticket_ = ticket;
        started_ = now;
        count_ = 0;
        return true;
    }

    void revoke() { session_ = 0; }

    bool live(uint32_t session, uint32_t now) {
        const uint32_t ttl = kind_ == Kind::Microphones ? 8000u :
                             kind_ == Kind::Speaker ? 60000u :
                             kind_ == Kind::Frame ? 10000u : 2000u;
        if (session != session_ || now - started_ >= ttl) revoke();
        return session_ != 0;
    }

    // Zero on failure. Uses a separate caller-owned output buffer.
    size_t send(uint32_t session, uint32_t now, const uint8_t* payload, size_t size,
                bool last, uint8_t* out, size_t capacity) {
        if (!live(session, now) || !out || !valid(payload, size, last) ||
            capacity < size + overhead) return 0;
        out[0] = 'N';
        out[1] = 'R';
        out[2] = 1;
        out[3] = tag(last);
        detail::put(out + 4, session_, 4);
        detail::put(out + 8, ticket_, 4);
        detail::put(out + 12, count_, 2);
        detail::put(out + 14, static_cast<uint32_t>(size), 2);
        for (size_t i = 0; i < size; ++i) out[headerSize + i] = payload[i];
        detail::put(out + headerSize + size, detail::crc(out, headerSize + size), 4);
        advance(last);
        return size + overhead;
    }

    bool receive(uint32_t session, uint32_t now, const uint8_t* packet, size_t length,
                 Block& block) {
        block = Block{};
        if (!live(session, now) || !packet || length <= overhead || length > maxPacket)
            return false;
        const bool last = (packet[3] & 0x80) != 0;
        const size_t size = length - overhead;
        if (packet[0] != 'N' || packet[1] != 'R' || packet[2] != 1 || packet[3] != tag(last) ||
            detail::get(packet + 4, 4) != session_ || detail::get(packet + 8, 4) != ticket_ ||
            detail::get(packet + 12, 2) != count_ || detail::get(packet + 14, 2) != size ||
            detail::get(packet + length - 4, 4) != detail::crc(packet, length - 4) ||
            !valid(packet + headerSize, size, last)) return false;
        block.data = packet + headerSize;
        block.size = size;
        block.last = last;
        advance(last);
        return true;
    }

private:
    const Kind kind_;
    uint32_t session_ = 0, ticket_ = 0, started_ = 0, count_ = 0;

    uint8_t tag(bool last) const {
        return static_cast<uint8_t>(static_cast<uint8_t>(kind_) | (last ? 0x80 : 0));
    }

    bool valid(const uint8_t* p, size_t size, bool last) const {
        if (!p || !size || size > chunkSize || (!last && size != chunkSize)) return false;
        const size_t total = count_ * chunkSize + size;
        switch (kind_) {
            case Kind::Microphones:
            case Kind::Speaker: {
                const bool mic = kind_ == Kind::Microphones;
                const size_t limit = sampleRate * (mic ? 4u * 8u : 2u * 60u);
                return size % (mic ? 4 : 2) == 0 && (last ? total <= limit : total < limit);
            }
            case Kind::Frame:
                return last ? total == frameBytes : total < frameBytes;
            case Kind::Proximity:
                return last && size == 4 && detail::get(p, 2) <= 2047 &&
                       p[2] <= 100 && p[3] <= 1;
        }
        return false;
    }

    void advance(bool last) {
        if (last) revoke();
        else ++count_;
    }
};

}  // namespace media
}  // namespace robot
