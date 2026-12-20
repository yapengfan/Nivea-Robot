#include "robot/face.hpp"

#include <algorithm>
#include <cmath>

namespace robot {
namespace {

using Color = uint16_t;
constexpr float scale = 1.34f;
constexpr uint32_t fadeMs = 170;

constexpr Color rgb(unsigned hex) {
    return static_cast<Color>(((hex >> 8) & 0xf800) | ((hex >> 5) & 0x07e0) |
                              ((hex >> 3) & 0x001f));
}
constexpr Color ink = rgb(0x12383d);
constexpr Color white = rgb(0xffffff);

Color tint(State state) {
    switch (state) {
        case State::Happy:     return rgb(0xffe5a6);
        case State::Listening: return rgb(0xa2eaff);
        case State::Thinking:  return rgb(0xdac8ff);
        case State::Error:     return rgb(0xffb39f);
        case State::Sleeping:  return rgb(0xc1d7f0);
        default:               return rgb(0xa7f6d8);
    }
}

// Five fractional bits fit between the blue and red channels of RGB565.
Color mix(Color a, Color b, int alpha) {
    if (alpha <= 0) return a;
    if (alpha >= 32) return b;
    const int beta = 32 - alpha;
    return static_cast<Color>(((((a & 0xf81f) * beta + (b & 0xf81f) * alpha + 0x8010) >> 5) & 0xf81f)
                          | ((((a & 0x07e0) * beta + (b & 0x07e0) * alpha + 0x0200) >> 5) & 0x07e0));
}

float unit(float x) { return x <= 0.f ? 0.f : x >= 1.f ? 1.f : x; }
float smooth(float x) { return x * x * (3.f - 2.f * x); }

// Fixed animation periods divide 7200, keeping phase continuous at millis() rollover.
float pulse(uint32_t time, uint32_t period) {
    const float t = static_cast<float>(time % period) / static_cast<float>(period);
    return smooth(1.f - std::fabs(2.f * t - 1.f));
}

struct Point { float x, y; };

// Approximate a one-pixel edge ramp from the ellipse equation. No roots,
// divisions or trigonometry in the inner loops.
struct Oval {
    float invX, invY, edgeY, edgeDelta;
    Oval(float rx, float ry)
        : invX(1.f / (rx * rx)), invY(1.f / (ry * ry)),
          edgeY(ry * scale * .5f), edgeDelta((rx - ry) * scale * .5f) {}

    int alpha(float x, float y) const {
        const float u = x * x * invX;
        if (u > 2.f) return 0;
        const float d = (1.f - u - y * y * invY) * (edgeY + edgeDelta * u);
        return static_cast<int>(32.f * unit(.5f + d));
    }
};

struct Canvas {
    Color* pixels;
    float cx, cy, c, s;

    Point point(float x, float y) const {
        return {cx + scale * (x * c - y * s), cy + scale * (x * s + y * c)};
    }

    void eye(int side, float open, float bend, float gazeX, float gazeY, Color color) {
        const Point center = point(side * 52.f, 0);
        const float h = 1.2f + 31.f * open;
        const Oval glow(32, h + 6), rim(28, h + 2), lid(26, h);
        const Oval iris(17, 21), pupil(14, 17), shine(5.5f, 5.5f), sparkle(2, 2);
        const float px = gazeX * .105f, py = gazeY * .14f + bend * .5f;
        const Color halo = mix(ink, color, 3);
        // Collapse the scan area with the eyelid, including room for its
        // curved silhouette and for the vertical displacement due to roll.
        const int half = static_cast<int>((h + 7 + std::fabs(bend) + 32 * std::fabs(s)) * scale) + 1;
        const int x0 = std::max(0, static_cast<int>(center.x) - 48);
        const int x1 = std::min(int(Face::Width), static_cast<int>(center.x) + 50);
        const int y0 = std::max(0, static_cast<int>(center.y) - half);
        const int y1 = std::min(int(Face::Height), static_cast<int>(center.y) + half + 1);
        const float dx = c / scale, dy = -s / scale;
        for (int row = y0; row < y1; ++row) {
            const float a = x0 + .5f - center.x, b = row + .5f - center.y;
            float x = a * dx - b * dy, y = a * dy + b * dx;
            Color* line = pixels + row * Face::Width;
            for (int col = x0; col < x1; ++col, x += dx, y += dy) {
                // Bend both lids, but keep the pupil round behind them.
                const float v = y - bend * unit(1.f - x * x * (1.f / 676.f));
                const int outer = glow.alpha(x, v);
                if (!outer) continue;
                Color pixel = mix(ink, halo, outer);
                pixel = mix(pixel, color, rim.alpha(x, v));
                const int mask = lid.alpha(x, v);
                if (mask) {
                    const float u = x - px, w = y - py;
                    Color inside = mix(white, color, static_cast<int>(16.f + y * .42f));
                    if (open > .075f) {
                        inside = mix(inside, rgb(0x10414a), iris.alpha(u, w));
                        inside = mix(inside, rgb(0x09252f), pupil.alpha(u, w + 1));
                        inside = mix(inside, white, shine.alpha(u + 5.5f, w + 8.5f));
                        inside = mix(inside, white, sparkle.alpha(u - 7, w - 7));
                    }
                    pixel = mix(pixel, inside, mask);
                }
                line[col] = pixel;
            }
        }
    }

    // A round-ended line segment. Coincident endpoints produce a dot.
    void line(Point a, Point b, float radius, Color color, float opacity = 1.f) {
        const float r = radius * scale, pad = r + 1.f;
        const float dx = b.x - a.x, dy = b.y - a.y;
        const float inv = 1.f / std::max(.0001f, dx * dx + dy * dy);
        const float edge = .5f / r;
        const int x0 = std::max(0, static_cast<int>(std::min(a.x, b.x) - pad));
        const int y0 = std::max(0, static_cast<int>(std::min(a.y, b.y) - pad));
        const int x1 = std::min(int(Face::Width), static_cast<int>(std::max(a.x, b.x) + pad + 1));
        const int y1 = std::min(int(Face::Height), static_cast<int>(std::max(a.y, b.y) + pad + 1));
        for (int y = y0; y < y1; ++y) {
            for (int x = x0; x < x1; ++x) {
                const float u = x + .5f - a.x, v = y + .5f - a.y;
                const float t = unit((u * dx + v * dy) * inv);
                const float ex = u - t * dx, ey = v - t * dy;
                const float cover = unit(.5f + (r * r - ex * ex - ey * ey) * edge);
                Color& p = pixels[y * Face::Width + x];
                p = mix(p, color, static_cast<int>(32.f * opacity * cover));
            }
        }
    }

    void curve(Point a, Point control, Point b, Color color, float radius = 2.f) {
        Point last = a;
        for (int j = 1; j <= 12; ++j) {
            const float t = j / 12.f, u = 1.f - t;
            const Point next = {a.x * u * u + control.x * 2 * t * u + b.x * t * t,
                                a.y * u * u + control.y * 2 * t * u + b.y * t * t};
            line(last, next, radius, color);
            last = next;
        }
    }

    void detail(State state, Color color, float amount, uint32_t time) {
        if (amount <= 0) return;
        const Color pen = mix(ink, color, static_cast<int>(32 * amount));
        switch (state) {
        case State::Awake:
            curve(point(-10, 22), point(0, 33), point(10, 22), pen);
            break;
        case State::Happy:
            for (int side : {-1, 1}) {
                const float x = side * 76.f;
                line(point(x - 5, 20), point(x + 5, 20), 4.5f, rgb(0xffa797), amount);
            }
            curve(point(-14, 16), point(-10, 31), point(0, 31), pen);
            curve(point(0, 31), point(10, 31), point(14, 16), pen);
            break;
        case State::Error:
            curve(point(-10, 29), point(0, 15), point(10, 29), pen);
            break;
        case State::Listening: {
            const auto mouth = point(0, 25);
            line(mouth, mouth, 7, pen);
            line(mouth, mouth, 3, ink);
            const float x = 91 + 2 * pulse(time, 1200);
            curve(point(x, -10), point(x + 7, 0), point(x, 10), pen);
            curve(point(x + 7, -16), point(x + 18, 0), point(x + 7, 16), pen);
            break;
        }
        case State::Thinking:
            line(point(-6, 25), point(6, 25), 2, pen);
            for (unsigned j = 0; j < 3; ++j) {
                const auto dot = point(89.f + j * 11.f, -26 - 5 * pulse(time + (2 - j) * 240, 720));
                line(dot, dot, 3, pen);
            }
            break;
        case State::Speaking:
            for (unsigned j = 0; j < 5; ++j) {
                const float x = j * 7.f - 14.f, h = 2 + 7 * pulse(time + j * 131, 450);
                line(point(x, 25 - h), point(x, 25 + h), 2, pen);
            }
            break;
        case State::Sleeping:
            for (unsigned j = 0; j < 2; ++j) {
                const float x = 89 + j * 16.f, y = -22 - j * 10.f - 6 * pulse(time + j * 500, 2400);
                const float r = 3.4f + j * 1.5f;
                const auto a = point(x + r, y - r), b = point(x - r, y + r);
                line(point(x - r, y - r), a, 1.3f, pen);
                line(a, b, 1.3f, pen);
                line(b, point(x + r, y + r), 1.3f, pen);
            }
            break;
        }
    }
};

float follow(float current, float goal, float fraction) {
    return fraction >= 1 || std::fabs(goal - current) < .001f
        ? goal : current + (goal - current) * fraction;
}

int clamp(int value, int limit) { return std::max(-limit, std::min(limit, value)); }

}  // namespace

void Face::render(uint16_t* pixels, State state, const Pose& pose, uint32_t now) {
    if (!pixels) return;
    const uint32_t dt = started_ ? now - last_ : 1000;
    if (!started_) {
        started_ = true;
        current_ = previous_ = state;
        phase_ = now % 7200;
        fade_ = fadeMs;
        from_ = tint(state);
    } else {
        phase_ = (phase_ + dt % 7200) % 7200;
        if (state != current_) {
            previous_ = current_;
            current_ = state;
            from_ = tint_;
            fade_ = 0;
        }
        fade_ = std::min(fadeMs, fade_ + std::min(dt, fadeMs));
    }
    last_ = now;
    const float blend = smooth(static_cast<float>(fade_) / fadeMs);
    tint_ = mix(from_, tint(state), static_cast<int>(blend * 32));

    // Low-pass motion independent of paint rate. Preserve the instant of lid
    // closure during a fast blink instead of smoothing it out of existence.
    const float t = static_cast<float>(std::min<uint32_t>(dt, 320)) / 68.f;
    const float rate = dt >= 320 ? 1.f : 1.f - 1.f / (1.f + t + .5f * t * t);
    gazeX_ = follow(gazeX_, static_cast<float>(clamp(pose.gazeX, 100)), rate);
    gazeY_ = follow(gazeY_, static_cast<float>(clamp(pose.gazeY, 100)), rate);
    tilt_ = follow(tilt_, static_cast<float>(clamp(pose.tilt, 15)), rate);
    nod_ = follow(nod_, static_cast<float>(clamp(pose.nod, 100)), rate);
    const float target = state == State::Sleeping ? 0.f : unit(pose.openness * .01f);
    const bool blink = target < (pose.drowsy ? .20f : .28f) && state != State::Sleeping;
    open_ = blink ? 0.f : follow(open_, target, unit(rate * 1.5f));
    bend_ = follow(bend_, state == State::Happy ? -16.f : 0.f, rate);
    const bool sideNote = state == State::Listening || state == State::Thinking || state == State::Sleeping;
    shift_ = follow(shift_, sideNote ? -8.f : 0.f, rate);
    const float radians = tilt_ * .017453293f;
    const float bend = bend_ + 11.f * (1.f - open_);
    Canvas face{pixels, 160 + shift_ + .1f * gazeX_, 114 + .17f * nod_,
                std::cos(radians), std::sin(radians)};
    std::fill_n(pixels, Face::PixelCount, ink);
    face.eye(-1, open_, bend, gazeX_, gazeY_, tint_);
    face.eye(1, pose.mood == Mood::Puzzled ? open_ * .65f : open_, bend, gazeX_, gazeY_, tint_);
    if (blend < 1) face.detail(previous_, from_, 1 - blend, phase_);
    face.detail(state, tint_, blend, phase_);
    if (pose.mood != Mood::Neutral) {
        const float lift = pose.mood == Mood::Curious ? 7.f : -6.f;
        face.curve(face.point(37, -40), face.point(48, -46), face.point(62, -40 - lift), tint_);
    }
}

}  // namespace robot
