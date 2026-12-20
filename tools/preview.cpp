// Win32 test surface. Runtime owns all transitions, timers and gesture recognition.
#define NOMINMAX
#include <windows.h>
#include <windowsx.h>
#include <commctrl.h>
#include <gdiplus.h>

#include <algorithm>
#include <cmath>
#include <cstring>
#include <cwchar>
#include <string>

#include "robot/console.hpp"
#include "robot/face.hpp"
#include "robot/runtime.hpp"

#pragma comment(lib, "comctl32.lib")
#pragma comment(lib, "gdiplus.lib")
#pragma comment(lib, "gdi32.lib")
#pragma comment(lib, "user32.lib")

namespace {
using namespace Gdiplus;
using robot::Activity;
using robot::Event;
using robot::Fault;
using robot::State;

constexpr DWORD style = WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX | WS_CLIPCHILDREN;
constexpr int width = 724, height = 602;
constexpr ARGB paper = 0xfff3f6f7, white = 0xffffffff, ink = 0xff142f36;
constexpr ARGB subtle = 0xff516973, accent = 0xff087568, line = 0xffdfe8e9;
constexpr ARGB mint = 0xffa7f6d8, warn = 0xffa73d31;

enum Control { Screen, Dialog, Think, Speak, Done, Fail, Mic, TiltLeft, Level,
               TiltRight, Mode, Light, Sound, Person, Count };
struct Button {
    int x, y, w, h;
    const wchar_t* label;
    Event action = Event::Touch;
    HWND hwnd = nullptr;
};
Button buttons[] = {
    {48, 122, robot::Face::Width, robot::Face::Height,
        L"CoreS3 触摸区，单击逗乐，双击对话，长按切换待机", Event::Touch},
    {434, 135, 246, 46, L"开始聆听", Event::Listen},
    {434, 191, 118, 42, L"进入思考", Event::Think},
    {562, 191, 118, 42, L"开始说话", Event::Speak},
    {434, 243, 118, 42, L"正常结束", Event::VoiceDone},
    {562, 243, 118, 42, L"模拟失败", Event::VoiceError},
    {588, 316, 92, 36, L"禁用", Event::Mute},
    {434, 412, 76, 36, L"左倾"},
    {519, 412, 76, 36, L"回正"},
    {604, 412, 76, 36, L"右倾"},
    {144, 500, 138, 36, L"活动 · 空闲"},
    {294, 500, 138, 36, L"光线 · 明亮"},
    {444, 500, 112, 36, L"模拟响声"},
    {568, 500, 112, 36, L"模拟靠近"}
};
static_assert(sizeof(buttons) / sizeof(Button) == Count, "Incomplete control list");

robot::Runtime runtime;
robot::Face face;
const auto& model = runtime.interaction();
HWND window;
float scale = 1;
uint32_t started;
bool holding;
State previous = State::Awake;
Activity lastActivity = Activity::Idle;
uint32_t lastSession;
int lastTilt;
bool wasMuted, wasDark;
const wchar_t* feedback = L"在屏幕中移动鼠标引导视线，或点“开始聆听”模拟一轮对话。";

// Optional parent/child pipe transport. No console allocation or standard I/O
// when launched normally. The GUI thread remains the only owner of Runtime.
namespace bridge {
HANDLE input, output;
bool healthy = true;

bool connect() {
    input = GetStdHandle(STD_INPUT_HANDLE);
    output = GetStdHandle(STD_OUTPUT_HANDLE);
    return GetFileType(input) == FILE_TYPE_PIPE && GetFileType(output) == FILE_TYPE_PIPE;
}

void writeLine(const char* lineText) {
    char lineBuffer[256];
    const auto length = std::strlen(lineText);
    if (!healthy || length >= sizeof(lineBuffer)) {
        healthy = false;
        return;
    }
    std::memcpy(lineBuffer, lineText, length);
    lineBuffer[length] = '\n';
    const DWORD size = static_cast<DWORD>(length + 1);
    DWORD written = 0;
    healthy = WriteFile(output, lineBuffer, size, &written, nullptr) && written == size;
}
robot::Console console(runtime, writeLine);

// One bounded command per frame. The bridge consumes the complete reply
// (one or two short lines) before sending its next command.
bool poll(uint32_t now) {
    uint8_t bytes[128];
    DWORD count;
    if (!PeekNamedPipe(input, bytes, sizeof(bytes), &count, nullptr, nullptr)) return false;
    if (!count) return true;
    DWORD n = 0;
    while (n < count && bytes[n] != '\n' && bytes[n] != '\r') ++n;
    if (n < count) {
        ++n;
        if (bytes[n - 1] == '\r' && n < count && bytes[n] == '\n') ++n;
    }
    if (!ReadFile(input, bytes, n, &count, nullptr) || !count) return false;

    // The clock is real, so the shared Console does not implement simulator
    // commands. Only intercept an exact, standalone quit (even split reads).
    static unsigned matched = 0;
    for (DWORD i = 0; i < count && healthy; ++i) {
        const auto c = bytes[i];
        if (c == '\n' || c == '\r') {
            if (matched == 4) return false;
            matched = 0;
        } else {
            matched = matched < 4 && c == "quit"[matched] ? matched + 1 : 5;
        }
        console.feed(c, now);
    }
    return healthy;
}
}  // namespace bridge

struct StateText { const wchar_t* name; const wchar_t* countdown; const wchar_t* hint; };
StateText describe(State state) {
    switch (state) {
        case State::Awake:     return {L"清醒", L"后待机", L"可以触摸表情，也可以开始新对话。"};
        case State::Sleeping:  return {L"待机", L"", L"长按表情唤醒，或单击逗它开心。"};
        case State::Happy:     return {L"开心", L"后恢复", L"收到了你的触碰！"};
        case State::Listening: return {L"聆听中", L"后超时", L"接下来可以进入思考，也可以直接开始说话。"};
        case State::Thinking:  return {L"思考中", L"后超时", L"正在等待回复。点“开始说话”模拟收到回复。"};
        case State::Speaking:  return {L"说话中", L"后超时", L"点“正常结束”模拟播放完毕，双击表情可以打断对话。"};
        case State::Error:     return {L"出错", L"后恢复", L"对话出现异常。"};
    }
    return {L"", L"", L""};
}

const wchar_t* faultText(Fault fault) {
    switch (fault) {
        case Fault::ListenTimeout: return L"聆听超时，本轮对话已结束。";
        case Fault::ThinkTimeout:  return L"等待回复超时，本轮对话已结束。";
        case Fault::SpeakTimeout:  return L"播放超时，本轮对话已结束。";
        case Fault::VoiceError:    return L"模拟语音失败，本轮对话已结束。";
        default: return L"本轮对话异常结束。";
    }
}

void refresh() {
    lastSession = model.session();
    lastActivity = runtime.activity();
    lastTilt = runtime.tilt();
    wasDark = runtime.dark();
    switch (lastActivity) {
        case Activity::Idle:  buttons[Mode].label = L"活动 · 空闲"; break;
        case Activity::Work:  buttons[Mode].label = L"活动 · 工作"; break;
        case Activity::Study: buttons[Mode].label = L"活动 · 学习"; break;
        case Activity::Game:  buttons[Mode].label = L"活动 · 游戏"; break;
    }
    buttons[Light].label = wasDark ? L"光线 · 昏暗" : L"光线 · 明亮";
    auto& dialog = buttons[Dialog];
    dialog.label = model.voiceActive() ? L"取消对话" : L"开始聆听";
    dialog.action = model.voiceActive() ? Event::Cancel : Event::Listen;
    auto& mic = buttons[Mic];
    mic.label = model.muted() ? L"启用" : L"禁用";
    mic.action = model.muted() ? Event::Unmute : Event::Mute;
    for (int id = 0; id < Count; ++id) {
        const auto& b = buttons[id];
        SetWindowTextW(b.hwnd, b.label);
        EnableWindow(b.hwnd, id == Screen || id >= TiltLeft || model.canHandle(b.action));
    }
    previous = model.state();
    wasMuted = model.muted();
    RedrawWindow(window, nullptr, nullptr, RDW_INVALIDATE | RDW_ALLCHILDREN);
}

uint32_t clockMs() { return GetTickCount() - started; }

// Mouse input is already debounced, yet clicks can arrive in a single clock
// tick. Space successive edges far enough apart for the simulated sensor.
// Only alternating edges are queued, so a counter preserves their order.
class MouseContact {
    uint32_t last_ = 0;
    bool recent_ = false, level_ = false;
    unsigned queued_ = 0;

    void emit(bool down, uint32_t at) {
        recent_ = true;
        level_ = down;
        last_ = at;
        runtime.sampleTouch(down, at);
    }

public:
    void drain(uint32_t now) {
        while (recent_ && now - last_ >= 40) {
            if (!queued_) {
                recent_ = false;
                break;
            }
            --queued_;
            emit(!level_, last_ + 40);
        }
    }

    void edge(bool down, uint32_t now) {
        drain(now);
        if (!recent_) emit(down, now);
        else if (++queued_ > 6) queued_ -= 2; // Drop a pair, never the final level.
    }
} mouseContact;

void advance(uint32_t now) {
    mouseContact.drain(now);
    runtime.update(now);
    if (previous != model.state() || lastSession != model.session() || wasMuted != model.muted()
        || lastActivity != runtime.activity() || wasDark != runtime.dark() || lastTilt != runtime.tilt()) {
        if (wasMuted != model.muted())
            feedback = model.muted() ? L"模拟麦克风已禁用，重新启用后才能开始对话。"
                                     : L"模拟麦克风已启用，可以开始对话。";
        else if (model.state() == State::Error) feedback = faultText(model.fault());
        else if (lastActivity != runtime.activity())
            feedback = runtime.activity() == Activity::Idle ? L"回到空闲模式。"
                : L"专注时减少主动打扰。继续点活动按钮，依次切换工作、学习、游戏和空闲。";
        else if (wasDark != runtime.dark())
            feedback = runtime.dark() ? L"调暗了模拟光线，观察它提前打盹。" : L"恢复明亮的模拟环境。";
        else if (lastTilt != runtime.tilt())
            feedback = runtime.tilt() ? L"已模拟设备侧倾，试试反向倾斜或回正。" : L"设备已回正。";
        else if (previous != State::Error || model.state() != State::Awake)
            feedback = describe(model.state()).hint;
        refresh();
    }
}

void contact(bool down) {
    if (holding == down) return;
    const uint32_t now = clockMs();
    advance(now);
    holding = down;
    mouseContact.edge(down, now);
    advance(now);
    InvalidateRect(window, nullptr, FALSE);
    InvalidateRect(buttons[Screen].hwnd, nullptr, FALSE);
}

LRESULT CALLBACK touchProc(HWND hwnd, UINT msg, WPARAM key, LPARAM data, UINT_PTR, DWORD_PTR) {
    switch (msg) {
        case WM_MOUSEMOVE: {
            RECT r;
            GetClientRect(hwnd, &r);
            POINT point{GET_X_LPARAM(data), GET_Y_LPARAM(data)};
            if (PtInRect(&r, point)) {
                const auto now = clockMs();
                advance(now);
                runtime.lookAt(point.x * 200 / r.right - 100, point.y * 200 / r.bottom - 100, now);
            }
            break;
        }
        case WM_LBUTTONDOWN: case WM_LBUTTONDBLCLK: contact(true); break;
        case WM_KEYDOWN: if (key == VK_SPACE && !(data & (1L << 30))) contact(true); break;
        case WM_KEYUP: if (key == VK_SPACE) contact(false); break;
        case WM_LBUTTONUP: case WM_CANCELMODE: case WM_CAPTURECHANGED:
        case WM_KILLFOCUS: contact(false); break;
    }
    return DefSubclassProc(hwnd, msg, key, data);
}

void simulate(Control id, uint32_t now) {
    if (id == Mode) {
        switch (runtime.activity()) {
            case Activity::Idle:  runtime.setActivity(Activity::Work, now); break;
            case Activity::Work:  runtime.setActivity(Activity::Study, now); break;
            case Activity::Study: runtime.setActivity(Activity::Game, now); break;
            case Activity::Game:  runtime.setActivity(Activity::Idle, now); break;
        }
    } else if (id == Light) {
        runtime.light(runtime.dark() ? 80 : 10, now);
    } else if (id == Sound) {
        runtime.sound(90, now);
        feedback = L"已模拟一次响声。空闲、明亮且麦克风可用时，试试观察它转头。";
    } else if (id == Person) {
        runtime.setPresence(false, now);
        runtime.setPresence(true, now);
        feedback = L"已模拟物体靠近传感器。手动待机、专注或昏暗时不会主动唤醒。";
    } else if (id == TiltLeft || id == TiltRight || id == Level) {
        runtime.setTilt(id == TiltLeft ? -30 : id == TiltRight ? 30 : 0, now);
    }
    advance(now);
    InvalidateRect(window, nullptr, FALSE);
}

void invoke(Control id) {
    // Cache the action before advancing the clock. A timeout may change the
    // cancel button into a start button, but must never start a new session.
    const Event action = buttons[id].action;
    const uint32_t now = clockMs();
    advance(now);
    if (id >= TiltLeft) return simulate(id, now);
    const bool accepted = runtime.handle(action, now);
    advance(now);
    if (!accepted) feedback = L"当前状态不接受这一步操作。";
    else if (action == Event::Cancel) feedback = L"已取消本轮对话。";
    else if (action == Event::VoiceDone) feedback = L"本轮对话已正常结束。";
    InvalidateRect(window, nullptr, FALSE);
}

void rounded(Graphics& g, const RectF& r, float radius, ARGB color) {
    GraphicsPath path;
    const float d = radius * 2;
    path.AddArc(r.X, r.Y, d, d, 180, 90);
    path.AddArc(r.GetRight() - d, r.Y, d, d, 270, 90);
    path.AddArc(r.GetRight() - d, r.GetBottom() - d, d, d, 0, 90);
    path.AddArc(r.X, r.GetBottom() - d, d, d, 90, 90);
    path.CloseFigure();
    SolidBrush brush(color);
    g.FillPath(&brush, &path);
}

void label(Graphics& g, const wchar_t* value, RectF rect, float size, ARGB color,
           StringAlignment align = StringAlignmentNear, bool bold = false) {
    Font font(L"Microsoft YaHei UI", size, bold ? FontStyleBold : FontStyleRegular, UnitPixel);
    StringFormat fmt;
    fmt.SetAlignment(align);
    fmt.SetLineAlignment(StringAlignmentCenter);
    fmt.SetFormatFlags(StringFormatFlagsNoWrap);
    SolidBrush brush(color);
    g.DrawString(value, -1, &font, rect, &fmt, &brush);
}

// Labels and input feedback live outside the display's 320 by 240 pixels.
void paintMonitor(Graphics& g, uint32_t now) {
    const auto state = model.state();
    const auto desc = describe(state);
    const auto pose = runtime.pose(now);
    const ARGB color = state == State::Error ? warn : state == State::Sleeping ? subtle : accent;
    rounded(g, {24, 78, 368, 328}, 19, white);
    label(g, L"CoreS3  ·  320 × 240", {46, 83, 201, 33}, 15, ink, StringAlignmentNear, true);
    const auto name = holding ? L"触摸中" : pose.drowsy ? L"打盹中" : desc.name;
    label(g, name, {258, 83, 112, 33}, 15, color, StringAlignmentFar, true);
    const bool focus = buttons[Screen].hwnd && GetFocus() == buttons[Screen].hwnd;
    rounded(g, {45, 119, 326, 246}, 5, holding ? 0xff45c9aa : focus ? accent : line);
    const uint32_t duration = robot::durationMs(state);
    if (duration) {
        const uint32_t remaining = model.remainingMs(now);
        wchar_t timer[48];
        swprintf_s(timer, L"%.1f 秒%ls", std::ceil(remaining / 100.0) / 10, desc.countdown);
        rounded(g, {48, 382, 178, 4}, 2, line);
        const float w = 178.f * std::min(remaining, duration) / duration;
        if (w > 4) rounded(g, {48, 382, w, 4}, 2, color);
        label(g, timer, {230, 368, 140, 32}, 14, subtle, StringAlignmentFar);
    } else {
        label(g, L"长按表情唤醒", {48, 368, 320, 32}, 14, subtle, StringAlignmentCenter);
    }
}

void paintWindow(Graphics& g) {
    g.Clear(paper);
    rounded(g, {24, 22, 36, 36}, 11, accent);
    rounded(g, {33, 34, 5, 12}, 2.5f, white);
    rounded(g, {46, 34, 5, 12}, 2.5f, mint);
    label(g, L"Nivea Robot", {70, 18, 160, 40}, 23, ink, StringAlignmentNear, true);
    label(g, L"交互预览", {227, 23, 110, 34}, 15, subtle);
    label(g, bridge::input ? L"本地桥接  ·  此窗口不采集声音或图像"
                           : L"本地模拟  ·  不读取桌面，不采集声音或图像",
          {332, 23, 368, 34}, 14, subtle, StringAlignmentFar);

    paintMonitor(g, clockMs());
    auto gesture = [&](float x, float w, const wchar_t* title, const wchar_t* detail) {
        label(g, title, {x, 416, w, 24}, 14, ink, StringAlignmentCenter, true);
        label(g, detail, {x, 441, w, 23}, 13, subtle, StringAlignmentCenter);
    };
    gesture(24, 104, L"单击", L"逗它开心");
    gesture(128, 140, L"双击", L"开始或取消对话");
    gesture(268, 124, L"长按 0.8 秒", L"待机或唤醒");
    Pen border(line);
    g.DrawLine(&border, 128, 423, 128, 455);
    g.DrawLine(&border, 268, 423, 268, 455);

    rounded(g, {414, 78, 286, 388}, 19, white);
    label(g, L"对话测试", {432, 94, 104, 30}, 17, ink, StringAlignmentNear, true);
    std::wstring session = model.voiceActive()
        ? L"会话 #" + std::to_wstring(model.session()) : L"暂无会话";
    label(g, session.c_str(), {530, 94, 152, 30}, 13, subtle, StringAlignmentFar);
    g.DrawLine(&border, 434, 301, 680, 301);
    label(g, L"麦克风", {432, 316, 64, 36}, 14, ink, StringAlignmentNear, true);
    label(g, model.muted() ? L"已禁用" : L"可用", {494, 316, 88, 36}, 14,
          model.muted() ? warn : accent);
    g.DrawLine(&border, 434, 366, 680, 366);
    label(g, L"模拟倾斜", {432, 374, 108, 30}, 14, ink, StringAlignmentNear, true);
    const auto tilt = std::to_wstring(runtime.tilt()) + L"°";
    label(g, tilt.c_str(), {550, 374, 132, 30}, 14, subtle, StringAlignmentFar);
    rounded(g, {24, 484, 676, 68}, 18, white);
    label(g, L"情境模拟", {42, 500, 98, 36}, 16, ink, StringAlignmentNear, true);
    label(g, L"最近反馈", {22, 558, 80, 37}, 13, subtle);
    label(g, feedback, {104, 558, 600, 37}, 14, model.state() == State::Error ? warn : ink);
}

// Preserve the firmware's framebuffer, including its exact RGB565 precision.
void paintScreen(Graphics& g, uint32_t now) {
    constexpr int w = robot::Face::Width, h = robot::Face::Height;
    alignas(4) static uint16_t pixels[robot::Face::PixelCount];
    face.render(pixels, model.state(), runtime.pose(now), now);
    Bitmap frame(w, h, w * 2, PixelFormat16bppRGB565, reinterpret_cast<BYTE*>(pixels));
    g.SetInterpolationMode(InterpolationModeNearestNeighbor);
    g.SetPixelOffsetMode(PixelOffsetModeHalf);
    g.DrawImage(&frame, Rect(0, 0, w, h), 0, 0, w, h, UnitPixel);
}

void paintButton(Graphics& g, Control id, UINT flags) {
    const bool focus = (flags & ODS_FOCUS) && !(flags & ODS_NOFOCUSRECT);
    if (id == Screen) return paintScreen(g, clockMs());
    const bool disabled = flags & ODS_DISABLED;
    const bool pressed = flags & ODS_SELECTED;
    const auto& b = buttons[id];
    const float w = static_cast<float>(b.w), h = static_cast<float>(b.h);
    const bool tilted = (id == TiltLeft && lastTilt < 0) || (id == Level && lastTilt == 0)
                        || (id == TiltRight && lastTilt > 0);
    const ARGB bg = disabled ? 0xfff3f5f6 :
                    id == Dialog ? (pressed ? 0xff08594e : accent) :
                    id == Fail ? (pressed ? 0xfff6dbd7 : 0xffffefec) :
                    id >= TiltLeft && !tilted ? (pressed ? 0xffd9e5eb : 0xffedf3f6) :
                    (pressed ? 0xffc3e4db : 0xffe6f4f0);
    const ARGB fg = disabled ? 0xff7e8e93 :
                    id == Dialog ? white : id == Fail ? warn :
                    id >= TiltLeft && !tilted ? ink : 0xff095e53;
    g.Clear(white);
    rounded(g, {0, 0, w, h}, 10, bg);
    if (focus) {
        rounded(g, {2, 2, w - 4, h - 4}, 9, fg);
        rounded(g, {3.5f, 3.5f, w - 7, h - 7}, 8, bg);
    }
    label(g, b.label, {0, pressed ? 1.f : 0.f, w, h}, id == Dialog ? 16.f : 14.f,
          fg, StringAlignmentCenter, true);
}

// Double-buffer only the control being repainted, usually the face.
template<class Draw>
void paint(HDC target, RECT rect, Draw draw) {
    int w = rect.right - rect.left, h = rect.bottom - rect.top;
    if (w <= 0 || h <= 0) return;
    HDC dc = CreateCompatibleDC(target);
    HBITMAP bmp = CreateCompatibleBitmap(target, w, h);
    HGDIOBJ old = SelectObject(dc, bmp);
    {
        Graphics g(dc);
        g.ScaleTransform(scale, scale);
        g.SetSmoothingMode(SmoothingModeAntiAlias);
        g.SetTextRenderingHint(TextRenderingHintClearTypeGridFit);
        draw(g);
    }
    BitBlt(target, rect.left, rect.top, w, h, dc, 0, 0, SRCCOPY);
    SelectObject(dc, old);
    DeleteObject(bmp);
    DeleteDC(dc);
}

int px(int logical) { return static_cast<int>(std::lround(logical * scale)); }

void layout(UINT dpi, RECT* suggestion = nullptr) {
    RECT frame{};
    AdjustWindowRectExForDpi(&frame, style, FALSE, 0, dpi);
    const int dx = frame.right - frame.left, dy = frame.bottom - frame.top;
    MONITORINFO info{};
    info.cbSize = sizeof(info);
    GetMonitorInfoW(suggestion ? MonitorFromRect(suggestion, MONITOR_DEFAULTTONEAREST)
                               : MonitorFromWindow(window, MONITOR_DEFAULTTONEAREST), &info);
    const RECT area = info.rcWork;
    const int w = area.right - area.left, h = area.bottom - area.top;
    scale = std::min({dpi / 96.f, float(w - dx - 8) / width, float(h - dy - 8) / height});
    const int outerW = px(width) + dx, outerH = px(height) + dy;
    SetWindowPos(window, nullptr, suggestion ? suggestion->left : area.left + (w - outerW) / 2,
                 suggestion ? suggestion->top : area.top + (h - outerH) / 2, outerW, outerH,
                 SWP_NOZORDER | SWP_NOACTIVATE);
    for (auto& b : buttons)
        MoveWindow(b.hwnd, px(b.x), px(b.y), px(b.w), px(b.h), TRUE);
    InvalidateRect(window, nullptr, FALSE);
}

LRESULT CALLBACK process(HWND hwnd, UINT msg, WPARAM key, LPARAM data) {
    switch (msg) {
        case WM_CREATE: {
            window = hwnd;
            started = GetTickCount();
            for (int id = 0; id < Count; ++id) {
                auto& b = buttons[id];
                b.hwnd = CreateWindowExW(0, L"BUTTON", b.label,
                    WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_OWNERDRAW,
                    0, 0, 0, 0, hwnd, reinterpret_cast<HMENU>(INT_PTR(100 + id)),
                    GetModuleHandleW(nullptr), nullptr);
                if (!b.hwnd) return -1;
            }
            if (!SetWindowSubclass(buttons[Screen].hwnd, touchProc, 1, 0)) return -1;
            layout(GetDpiForWindow(hwnd));
            refresh();
            if (!SetTimer(hwnd, 1, 20, nullptr)) return -1;
            return 0;
        }
        case WM_DPICHANGED: layout(LOWORD(key), reinterpret_cast<RECT*>(data)); return 0;
        case WM_ACTIVATE: if (LOWORD(key) == WA_INACTIVE) contact(false); break;
        case WM_SIZE: if (key == SIZE_MINIMIZED) contact(false); break;
        case WM_COMMAND:
            if (HIWORD(key) == BN_CLICKED && LOWORD(key) > 100 && LOWORD(key) < 100 + Count)
                invoke(static_cast<Control>(LOWORD(key) - 100));
            return 0;
        case WM_TIMER: {
            const uint32_t now = clockMs();
            advance(now);
            if (bridge::input) {
                if (!bridge::poll(now)) {
                    DestroyWindow(hwnd);
                    return 0;
                }
                advance(now);
            }
            if (!IsIconic(hwnd)) {
                InvalidateRect(buttons[Screen].hwnd, nullptr, FALSE);
                static uint32_t statusAt = 0;
                if (now - statusAt >= 100) {
                    statusAt = now;
                    RECT monitor{px(24), px(78), px(392), px(406)};
                    InvalidateRect(hwnd, &monitor, FALSE);
                }
            }
            return 0;
        }
        case WM_ERASEBKGND: return 1;
        case WM_PAINT: {
            PAINTSTRUCT ps;
            RECT bounds;
            GetClientRect(hwnd, &bounds);
            HDC dc = BeginPaint(hwnd, &ps);
            paint(dc, bounds, paintWindow);
            EndPaint(hwnd, &ps);
            return 0;
        }
        case WM_DRAWITEM: {
            auto& item = *reinterpret_cast<DRAWITEMSTRUCT*>(data);
            if (item.CtlID < 100 || item.CtlID >= 100 + Count) break;
            auto id = static_cast<Control>(item.CtlID - 100);
            paint(item.hDC, item.rcItem, [&](Graphics& g) { paintButton(g, id, item.itemState); });
            return TRUE;
        }
        case WM_DESTROY: PostQuitMessage(0); return 0;
    }
    return DefWindowProcW(hwnd, msg, key, data);
}
} // namespace

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR args, int show) {
    if (*args && (std::wcscmp(args, L"--bridge") != 0 || !bridge::connect())) return 2;
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    GdiplusStartupInput input;
    ULONG_PTR token;
    if (GdiplusStartup(&token, &input, nullptr) != Ok) return 1;
    WNDCLASSW wc{};
    wc.hInstance = instance;
    wc.lpszClassName = L"NiveaRobotPreview";
    wc.lpfnWndProc = process;
    wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    RegisterClassW(&wc);
    HWND hwnd = CreateWindowExW(0, wc.lpszClassName, L"Nivea Robot · 交互预览", style,
        CW_USEDEFAULT, CW_USEDEFAULT, 1, 1, nullptr, nullptr, instance, nullptr);
    if (hwnd && bridge::input) {
        bridge::console.status();
        if (!bridge::healthy) {
            DestroyWindow(hwnd);
            hwnd = nullptr;
        }
    }
    if (hwnd) {
        ShowWindow(hwnd, show);
        SetFocus(buttons[Screen].hwnd);
        MSG msg;
        while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
            if (!IsDialogMessageW(hwnd, &msg)) {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        }
    }
    GdiplusShutdown(token);
    return hwnd ? 0 : 1;
}
