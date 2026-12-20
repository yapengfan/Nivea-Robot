// Optional local TTS helper. No microphone, network, XML or input file support.
#define NOMINMAX
#include <windows.h>
#include <sapi.h>
#include <wrl/client.h>

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cwchar>
#include <fcntl.h>
#include <io.h>
#include <string>
#include <vector>

#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "sapi.lib")

namespace {
using Microsoft::WRL::ComPtr;
enum Exit { Success = 0, BadInput = 2, NoChinese = 3, SpeechError = 4, WaveError = 5 };

struct Options {
    bool check = false, list = false, notify = false;
    bool hasRate = false, hasVolume = false;
    long rate = 0, volume = 100;
    const wchar_t* name = nullptr;
    const wchar_t* path = nullptr;
};

bool number(const wchar_t* text, long low, long high, long& value) {
    if (!*text || !std::wcschr(L"+-0123456789", *text)) return false;
    wchar_t* end;
    value = std::wcstol(text, &end, 10);
    return end != text && !*end && value >= low && value <= high;
}

bool parse(int argc, wchar_t** argv, Options& options) {
    for (int i = 1; i < argc; ++i) {
        const std::wstring key(argv[i]);
        if (key == L"--voices" && argc == 2) options.list = true;
        else if (key == L"--check" && !options.check) options.check = true;
        else if (key == L"--notify" && !options.notify) options.notify = true;
        else if (key == L"--wav" && !options.path && i + 1 < argc) options.path = argv[++i];
        else if (key == L"--voice-name" && !options.name && i + 1 < argc) {
            options.name = argv[++i];
            if (!*options.name || std::wcspbrk(options.name, L"\r\n") ||
                std::wcsncmp(options.name, L"--", 2) == 0) return false;
        } else if (key == L"--rate" && !options.hasRate && i + 1 < argc) {
            if (!number(argv[++i], -10, 10, options.rate)) return false;
            options.hasRate = true;
        } else if (key == L"--volume" && !options.hasVolume && i + 1 < argc) {
            if (!number(argv[++i], 0, 100, options.volume)) return false;
            options.hasVolume = true;
        } else return false;
    }
    return !(options.check && options.path);
}

bool message(DWORD channel, std::wstring text) {
    text += L"\r\n";
    const HANDLE out = GetStdHandle(channel);
    DWORD mode, written;
    if (GetConsoleMode(out, &mode)) {
        return WriteConsoleW(out, text.data(), static_cast<DWORD>(text.size()), &written, nullptr)
            && written == text.size();
    }
    const int count = static_cast<int>(text.size());
    const int size = WideCharToMultiByte(CP_UTF8, 0, text.data(), count, nullptr, 0, nullptr, nullptr);
    if (size <= 0) return false;
    std::string bytes(size, '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.data(), count, &bytes[0], size, nullptr, nullptr);
    // Write directly to the pipe, with no stdio buffering or deferred flush.
    return WriteFile(out, bytes.data(), static_cast<DWORD>(size), &written, nullptr)
        && written == static_cast<DWORD>(size);
}

int fail(Exit code, std::wstring reason, HRESULT hr = S_OK) {
    if (FAILED(hr)) {
        wchar_t detail[24];
        swprintf_s(detail, L" (0x%08lX)", static_cast<unsigned long>(hr));
        reason += detail;
    }
    message(STD_ERROR_HANDLE, reason);
    return code;
}

bool readText(std::wstring& text) {
    constexpr size_t maxChars = 4096;
    char bytes[maxChars * 4 + 1];
    _setmode(_fileno(stdin), _O_BINARY);
    const size_t count = std::fread(bytes, 1, sizeof(bytes), stdin);
    if (std::ferror(stdin) || !count || count == sizeof(bytes)) return false;
    wchar_t wide[maxChars * 2];
    const int length = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS,
                                          bytes, static_cast<int>(count), wide, maxChars * 2);
    if (!length) return false;
    size_t chars = 0;
    for (int i = wide[0] == 0xFEFF ? 1 : 0; i < length; ++i) {
        const wchar_t ch = wide[i];
        if (ch < 32 && ch != '\n' && ch != '\r' && ch != '\t') return false;
        // Strict UTF-8 conversion guarantees correctly paired surrogates.
        if (!IS_LOW_SURROGATE(ch) && ++chars > maxChars) return false;
        text += ch;
    }
    return text.find_first_not_of(L" \r\n\t\u3000") != std::wstring::npos;
}

std::wstring attribute(ISpDataKey* key, const wchar_t* name) {
    wchar_t* raw = nullptr;
    if (!key || FAILED(key->GetStringValue(name, &raw)) || !raw) return {};
    std::wstring value(raw);
    CoTaskMemFree(raw);
    return value;
}

// SAPI Language holds semicolon-separated hexadecimal language IDs.
int preference(const std::wstring& languages) {
    int rank = 0;
    const wchar_t* p = languages.c_str();
    while (*p) {
        wchar_t* end = nullptr;
        const auto id = std::wcstoul(p, &end, 16);
        if (end == p || id > 0xffff || (*end && *end != ';')) break;
        if (id == 0x804) return 3;  // Prefer mainland Mandarin.
        if (id == 0x404 || id == 0x1004) rank = 2;
        else if (PRIMARYLANGID(id) == LANG_CHINESE) rank = std::max(rank, 1);
        if (!*end) break;
        p = end + 1;
    }
    return rank;
}

struct Candidate {
    ComPtr<ISpObjectToken> token;
    std::wstring name;
    int rank;
};

int chooseVoice(ISpVoice* voice, const Options& options) {
    ComPtr<ISpObjectTokenCategory> category;
    ComPtr<IEnumSpObjectTokens> tokens;
    HRESULT hr = CoCreateInstance(CLSID_SpObjectTokenCategory, nullptr, CLSCTX_INPROC_SERVER,
                                  IID_PPV_ARGS(category.GetAddressOf()));
    if (SUCCEEDED(hr)) hr = category->SetId(SPCAT_VOICES, FALSE);
    if (SUCCEEDED(hr)) hr = category->EnumTokens(nullptr, nullptr, tokens.GetAddressOf());
    if (FAILED(hr)) return fail(SpeechError, L"无法枚举本机 SAPI 音色", hr);

    std::vector<Candidate> candidates;
    for (;;) {
        ComPtr<ISpObjectToken> token;
        hr = tokens->Next(1, token.GetAddressOf(), nullptr);
        if (hr == S_FALSE) break;
        if (FAILED(hr)) return fail(SpeechError, L"无法读取 SAPI 音色", hr);
        ComPtr<ISpDataKey> attrs;
        token->OpenKey(L"Attributes", attrs.GetAddressOf());
        const auto languages = attribute(attrs.Get(), L"Language");
        auto name = attribute(token.Get(), nullptr);
        if (name.empty()) name = attribute(attrs.Get(), L"Name");
        if (options.check) message(STD_OUTPUT_HANDLE, L"voice=" + name + L" language=" + languages);
        const int rank = preference(languages);
        if (!rank || (options.name && name != options.name)) continue;
        if (options.list && (name.empty() || name.find_first_of(L"\r\n") != std::wstring::npos)) continue;
        candidates.push_back({token, name, rank});
    }
    std::stable_sort(candidates.begin(), candidates.end(),
                     [](const Candidate& a, const Candidate& b) { return a.rank > b.rank; });
    std::vector<std::wstring> listed;
    for (const auto& candidate : candidates) {
        hr = voice->SetVoice(candidate.token.Get());
        if (FAILED(hr)) continue;
        if (!options.list) {
            if (options.check) message(STD_OUTPUT_HANDLE, L"selected=" + candidate.name);
            return Success;
        }
        if (std::find(listed.begin(), listed.end(), candidate.name) != listed.end()) continue;
        if (!message(STD_OUTPUT_HANDLE, candidate.name))
            return fail(SpeechError, L"无法输出音色列表。");
        listed.push_back(candidate.name);
    }
    if (!listed.empty()) return Success;
    if (options.name)
        return fail(NoChinese, L"指定的中文音色不可用，请从 --voices 输出中选择完整名称。", hr);
    return fail(NoChinese, L"没有可用的中文 SAPI 音色。请安装 Windows 桌面中文语音包后再试。", hr);
}

bool localPath(const std::wstring& path) {
    if (path.size() < 4 || path[1] != ':' || (path[2] != '\\' && path[2] != '/') ||
        path.find(':', 2) != std::wstring::npos) return false;
    const wchar_t root[] = {path[0], ':', '\\', 0};
    const UINT type = GetDriveTypeW(root);
    return type == DRIVE_FIXED || type == DRIVE_REMOVABLE || type == DRIVE_RAMDISK;
}

// SAPI only supports SPFM_CREATE_ALWAYS for WAV output. Give it a newly
// reserved sibling, then publish the closed file with a no-replace rename.
struct PendingWave {
    wchar_t name[MAX_PATH] = {};
    bool reserved = false;
    bool create(const std::wstring& path) {
        const auto dir = path.substr(0, path.find_last_of(L"\\/") + 1);
        reserved = GetTempFileNameW(dir.c_str(), L"nvs", 0, name) != 0;
        return reserved;
    }
    bool publish(const wchar_t* path) {
        if (!MoveFileW(name, path)) return false;
        reserved = false;
        return true;
    }
    ~PendingWave() { if (reserved) DeleteFileW(name); }
};

// A queued Speak is not evidence of playback. Wait for the selected stream's
// start event, and still propagate errors that occur after that point.
HRESULT speakQueued(ISpVoice* voice, const std::wstring& text) {
    const ULONGLONG mask = SPFEI(SPEI_START_INPUT_STREAM) | SPFEI(SPEI_END_INPUT_STREAM);
    HRESULT hr = voice->SetNotifyWin32Event();
    if (SUCCEEDED(hr)) hr = voice->SetInterest(mask, mask);
    ULONG stream = 0;
    if (SUCCEEDED(hr)) hr = voice->Speak(text.c_str(), SPF_IS_NOT_XML | SPF_ASYNC, &stream);
    if (FAILED(hr)) return hr;
    hr = voice->WaitForNotifyEvent(10000);
    if (hr != S_OK) return FAILED(hr) ? hr : HRESULT_FROM_WIN32(ERROR_TIMEOUT);
    // Only the start and end events were enabled. Neither owns a payload.
    SPEVENT event{};
    ULONG fetched = 0;
    hr = voice->GetEvents(1, &event, &fetched);
    if (FAILED(hr)) return hr;
    SPVOICESTATUS status{};
    hr = voice->GetStatus(&status, nullptr);
    if (FAILED(hr) || FAILED(status.hrLastResult)) return FAILED(hr) ? hr : status.hrLastResult;
    if (!fetched || event.ulStreamNum != stream || event.eEventId != SPEI_START_INPUT_STREAM)
        return E_FAIL;
    if (!message(STD_OUTPUT_HANDLE, L"playing")) return E_FAIL;
    hr = voice->WaitUntilDone(INFINITE);
    if (SUCCEEDED(hr)) hr = voice->GetStatus(&status, nullptr);
    return FAILED(hr) ? hr : status.hrLastResult;
}

int synthesize(const Options& options, const std::wstring& text) {
    const wchar_t* path = options.path;
    PendingWave pending;
    ComPtr<ISpVoice> voice;
    HRESULT hr = CoCreateInstance(CLSID_SpVoice, nullptr, CLSCTX_INPROC_SERVER,
                                  IID_PPV_ARGS(voice.GetAddressOf()));
    if (FAILED(hr)) return fail(SpeechError, L"无法打开 Windows SAPI", hr);
    const int selected = chooseVoice(voice.Get(), options);
    if (selected != Success || options.check || options.list) return selected;
    if (options.hasRate) hr = voice->SetRate(options.rate);
    if (SUCCEEDED(hr) && options.hasVolume) hr = voice->SetVolume(static_cast<USHORT>(options.volume));
    if (FAILED(hr)) return fail(SpeechError, L"无法设置 SAPI 语速或音量", hr);

    ComPtr<ISpStream> wave;
    if (path) {
        if (GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES)
            return fail(WaveError, L"目标文件已存在，请指定一个新文件。");
        if (!pending.create(path))
            return fail(WaveError, L"无法在目标目录创建 WAV 文件。", HRESULT_FROM_WIN32(GetLastError()));
        const WAVEFORMATEX format = {WAVE_FORMAT_PCM, 1, 22050, 44100, 2, 16, 0};
        hr = CoCreateInstance(CLSID_SpStream, nullptr, CLSCTX_INPROC_SERVER,
                              IID_PPV_ARGS(wave.GetAddressOf()));
        if (SUCCEEDED(hr))
            hr = wave->BindToFile(pending.name, SPFM_CREATE_ALWAYS, &SPDFID_WaveFormatEx, &format, 0);
        if (SUCCEEDED(hr)) hr = voice->SetOutput(wave.Get(), FALSE);
        if (FAILED(hr)) return fail(WaveError, L"无法创建新 WAV 文件，请检查路径和文件是否已存在。", hr);
    }

    // A file sink is silent and supplies no playback-start event.
    hr = options.notify && !path ? speakQueued(voice.Get(), text)
                                : voice->Speak(text.c_str(), SPF_IS_NOT_XML, nullptr);
    voice.Reset();
    if (wave) {
        const HRESULT closed = wave->Close();
        if (FAILED(closed)) return fail(WaveError, L"写入 WAV 失败", closed);
    }
    if (FAILED(hr)) return fail(SpeechError, L"中文语音合成失败", hr);
    if (path && !pending.publish(path))
        return fail(WaveError, L"保存 WAV 失败，目标文件可能已存在。", HRESULT_FROM_WIN32(GetLastError()));
    return Success;
}
}  // namespace

int wmain(int argc, wchar_t** argv) {
    Options options;
    if (!parse(argc, argv, options))
        return fail(BadInput, L"robot-speech.exe --voices\r\n"
                    L"robot-speech.exe [--check | --wav <本机绝对路径>] [--voice-name <完整音色名>] "
                    L"[--rate -10..10] [--volume 0..100] [--notify]");
    if (options.path && !localPath(options.path))
        return fail(BadInput, L"WAV 路径必须为本机盘符开头的绝对路径。");
    std::wstring text;
    if (!options.check && !options.list && !readText(text))
        return fail(BadInput, L"请通过标准输入传入 1 至 4096 个字符的 UTF-8 纯文本。");
    const HRESULT hr = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    if (FAILED(hr)) return fail(SpeechError, L"无法初始化 COM", hr);
    const int result = synthesize(options, text);
    CoUninitialize();
    return result;
}
