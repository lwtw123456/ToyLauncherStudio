/*
 * python_bootstrap.cpp - SWH (SetWinEventHook INCONTEXT) 注入的通用 Python 载荷宿主。
 * Boot 线程从 ROOT\.runtime 加载 python3xx.dll，同步执行 ROOT\payload\runtime.py，释放 GIL 后置完成事件。
 * 启动前置失败时追加写入 ROOT\logs\error.log 并触发 Ready，供 Host 读取真实失败原因。
 */
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif

#include <windows.h>

#include "native_av.h"

#include <cwchar>
#include <iterator>
#include <string>

namespace {

constexpr wchar_t kEntryScript[] = L"payload\\runtime.py";
constexpr wchar_t kReadyEvent[] = L"Local\\PythonBootstrap.Ready.{pid}";
constexpr wchar_t kLoadedEvent[] = L"Local\\PythonBootstrap.Loaded.{pid}";
constexpr wchar_t kBootEvent[] = L"Local\\PythonBootstrap.Booting.{pid}";

HMODULE g_self_module = nullptr;
HANDLE g_loaded_event = nullptr;

std::wstring ModulePath(HMODULE module) {
    wchar_t path[MAX_PATH * 2]{};
    const DWORD len = ::GetModuleFileNameW(module, path, static_cast<DWORD>(std::size(path)));
    return len == 0 ? std::wstring{} : std::wstring(path, len);
}

std::wstring DirOfModule(HMODULE module) {
    const std::wstring full = ModulePath(module);
    const size_t slash = full.find_last_of(L"\\/");
    return slash == std::wstring::npos ? std::wstring{} : full.substr(0, slash);
}

std::wstring ParentDir(const std::wstring& dir) {
    const size_t slash = dir.find_last_of(L"\\/");
    return slash == std::wstring::npos ? std::wstring{} : dir.substr(0, slash);
}

std::string WideToUtf8(const std::wstring& wide) {
    if (wide.empty()) return {};
    const int bytes = ::WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()),
                                            nullptr, 0, nullptr, nullptr);
    if (bytes <= 0) return {};
    std::string out(static_cast<size_t>(bytes), '\0');
    ::WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()), out.data(), bytes,
                          nullptr, nullptr);
    return out;
}

bool IsPython3xDll(const wchar_t* name) {
    const size_t len = std::wcslen(name);
    return len > 7 && ::_wcsnicmp(name, L"python3", 7) == 0 && name[7] >= L'0' && name[7] <= L'9' &&
           ::_wcsicmp(name + len - 4, L".dll") == 0;
}

std::wstring FindPythonDll(const std::wstring& root_dir) {
    const std::wstring runtime_dir = root_dir + L"\\.runtime";
    const std::wstring pattern = runtime_dir + L"\\python3*.dll";
    WIN32_FIND_DATAW data{};
    HANDLE find = ::FindFirstFileW(pattern.c_str(), &data);
    if (find == INVALID_HANDLE_VALUE) return {};

    std::wstring path;
    do {
        if (!(data.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) && IsPython3xDll(data.cFileName)) {
            path = runtime_dir + L"\\" + data.cFileName;
            break;
        }
    } while (::FindNextFileW(find, &data));
    ::FindClose(find);
    return path;
}

std::string EscapePyString(const std::string& text) {
    std::string out;
    out.reserve(text.size() + 8);
    for (const char ch : text) {
        if (ch == '\\' || ch == '"') out.push_back('\\');
        if (ch == '\n') {
            out += "\\n";
        } else if (ch == '\r') {
            out += "\\r";
        } else {
            out.push_back(ch);
        }
    }
    return out;
}

std::string ReadFileUtf8(const std::wstring& path) {
    HANDLE file = ::CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0,
                                nullptr);
    if (file == INVALID_HANDLE_VALUE) return {};

    LARGE_INTEGER size{};
    if (!::GetFileSizeEx(file, &size) || size.QuadPart <= 0 || size.QuadPart > 4 * 1024 * 1024) {
        ::CloseHandle(file);
        return {};
    }
    std::string data(static_cast<size_t>(size.QuadPart), '\0');
    DWORD read = 0;
    const BOOL ok = ::ReadFile(file, data.data(), static_cast<DWORD>(data.size()), &read, nullptr);
    ::CloseHandle(file);
    if (!ok) return {};
    data.resize(read);
    return data;
}

std::wstring ExpandPid(std::wstring text, DWORD pid) {
    const std::wstring token = L"{pid}";
    const std::wstring value = std::to_wstring(pid);
    size_t pos = 0;
    while ((pos = text.find(token, pos)) != std::wstring::npos) {
        text.replace(pos, token.size(), value);
        pos += value.size();
    }
    return text;
}

void SignalReady(const std::wstring& ready_event) {
    const std::wstring name = ExpandPid(ready_event, ::GetCurrentProcessId());
    HANDLE event = ::OpenEventW(EVENT_MODIFY_STATE, FALSE, name.c_str());
    if (event != nullptr) {
        ::SetEvent(event);
        ::CloseHandle(event);
    }
}

void AppendUtf8File(const std::wstring& path, const std::string& data) {
    HANDLE file = ::CreateFileW(path.c_str(), FILE_APPEND_DATA,
                                FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
                                OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file != INVALID_HANDLE_VALUE) {
        DWORD written = 0;
        ::WriteFile(file, data.data(), static_cast<DWORD>(data.size()), &written, nullptr);
        ::CloseHandle(file);
    }
}

void FailBoot(const std::wstring& log_path, const std::wstring& message) {
    const std::string line = "\n[ToyLauncher boot error] pid=" +
                             std::to_string(::GetCurrentProcessId()) + " " +
                             WideToUtf8(message) + "\n";
    AppendUtf8File(log_path, line);
    SignalReady(kReadyEvent);
}

DWORD WINAPI Boot(LPVOID) {
    const DWORD pid = ::GetCurrentProcessId();
    const std::wstring loaded_name = ExpandPid(kLoadedEvent, pid);
    HANDLE existing_loaded = ::OpenEventW(SYNCHRONIZE, FALSE, loaded_name.c_str());
    if (existing_loaded != nullptr) {
        ::CloseHandle(existing_loaded);
        return 0;
    }

    const std::wstring boot_name = ExpandPid(kBootEvent, pid);
    ::SetLastError(0);
    const HANDLE booting = ::CreateEventW(nullptr, TRUE, FALSE, boot_name.c_str());
    if (booting == nullptr) return 0;
    if (::GetLastError() == ERROR_ALREADY_EXISTS) {
        ::CloseHandle(booting);
        return 0;
    }

    const std::wstring dll_dir = DirOfModule(g_self_module);
    const std::wstring root_dir = ParentDir(dll_dir);
    const std::wstring log_dir = root_dir + L"\\logs";
    const std::wstring log_path = log_dir + L"\\error.log";
    ::CreateDirectoryW(log_dir.c_str(), nullptr);
    NativeAvInstall(log_path.c_str(),
                    reinterpret_cast<uintptr_t>(::GetModuleHandleW(nullptr)));
    auto fail_boot = [&](const std::wstring& message) -> DWORD {
        ::CloseHandle(booting);
        FailBoot(log_path, message);
        return 0;
    };

    const std::wstring python_path = FindPythonDll(root_dir);
    if (python_path.empty()) {
        return fail_boot(L"找不到 Python 运行库: " + root_dir + L"\\.runtime\\python3*.dll");
    }

    const std::wstring script_path = root_dir + L"\\" + kEntryScript;
    const std::string code = ReadFileUtf8(script_path);
    if (code.empty()) {
        return fail_boot(L"读取入口脚本失败或内容为空: " + script_path);
    }

    HMODULE python = ::LoadLibraryExW(python_path.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (python == nullptr) {
        const DWORD load_error = ::GetLastError();
        return fail_boot(L"加载 Python 运行库失败（Win32 错误 " + std::to_wstring(load_error) +
                         L"）: " + python_path);
    }

    auto initialize_ex = reinterpret_cast<void (*)(int)>(::GetProcAddress(python, "Py_InitializeEx"));
    auto is_initialized = reinterpret_cast<int (*)(void)>(::GetProcAddress(python, "Py_IsInitialized"));
    auto run_simple_string =
        reinterpret_cast<int (*)(const char*, void*)>(::GetProcAddress(python, "PyRun_SimpleStringFlags"));
    auto save_thread =
        reinterpret_cast<void* (*)(void)>(::GetProcAddress(python, "PyEval_SaveThread"));
    auto gil_ensure = reinterpret_cast<int (*)(void)>(::GetProcAddress(python, "PyGILState_Ensure"));
    auto gil_release = reinterpret_cast<void (*)(int)>(::GetProcAddress(python, "PyGILState_Release"));
    if (initialize_ex == nullptr || is_initialized == nullptr || run_simple_string == nullptr ||
        save_thread == nullptr || gil_ensure == nullptr || gil_release == nullptr) {
        return fail_boot(L"Python 运行库缺少必要导出函数: " + python_path);
    }

    const std::string wrapped =
        "__file__ = \"" + EscapePyString(WideToUtf8(script_path)) + "\"\n"
        "exec(compile(open(__file__, \"rb\").read(), __file__, \"exec\"), globals())\n";

    const bool already_initialized = is_initialized() != 0;
    int run_result = 0;
    if (already_initialized) {
        const int gil_state = gil_ensure();
        run_result = run_simple_string(wrapped.c_str(), nullptr);
        gil_release(gil_state);
    } else {
        initialize_ex(0);
        run_result = run_simple_string(wrapped.c_str(), nullptr);
        save_thread();
    }
    if (run_result != 0) {
        return fail_boot(L"执行入口脚本失败: " + script_path);
    }

    ::SetLastError(0);
    HANDLE loaded = ::CreateEventW(nullptr, TRUE, FALSE, loaded_name.c_str());
    if (loaded == nullptr) {
        const DWORD event_error = ::GetLastError();
        return fail_boot(L"创建 Loaded 事件失败（Win32 错误 " + std::to_wstring(event_error) + L"）");
    }
    g_loaded_event = loaded;
    ::CloseHandle(booting);
    SignalReady(kReadyEvent);
    return 0;
}

}

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        ::DisableThreadLibraryCalls(module);
        g_self_module = module;
        // 只需要 PIN 住 boot 自己；python 由 Boot 线程 LoadLibrary 后常驻，不依赖外部映射。
        HMODULE pinned = nullptr;
        ::GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_PIN | GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS,
                             reinterpret_cast<LPCWSTR>(&DllMain), &pinned);
        const HANDLE thread = ::CreateThread(nullptr, 4 * 1024 * 1024, Boot, nullptr, 0, nullptr);
        if (thread != nullptr) ::CloseHandle(thread);
    }
    return TRUE;
}

extern "C" __declspec(dllexport) void CALLBACK WinEventProc(HWINEVENTHOOK, DWORD, HWND, LONG, LONG,
                                                           DWORD, DWORD) {
    // 仅作为 SWH in-context 回调入口；实际注入流程由 DllMain 启动的 Boot 线程完成。
}