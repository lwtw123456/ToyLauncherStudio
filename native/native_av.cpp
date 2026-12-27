/*
 * native_av.cpp - 目标进程全局 VEH：捕获 ACCESS_VIOLATION 并将异常现场写入固定文件。
 * 仅在 VEH 内做寄存器复制与无堆分配格式化，不调用 Python；写入后让进程按原流程退出。
 */
#include "native_av.h"

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif

#include <windows.h>

#include <cstdint>

namespace {

constexpr DWORD kAccessViolation = 0xC0000005u;
constexpr size_t kReportCapacity = 16384;
constexpr size_t kPathCapacity = 1024;

wchar_t g_report_path[kPathCapacity];
char g_report[kReportCapacity];
uintptr_t g_main_module_base = 0;
volatile LONG g_report_busy = 0;
PVOID g_veh_handle = nullptr;

struct TextBuffer {
    char* data;
    size_t capacity;
    size_t size;
};

void AppendChar(TextBuffer& out, char ch) {
    if (out.size < out.capacity) out.data[out.size++] = ch;
}

void AppendText(TextBuffer& out, const char* text) {
    for (; *text != '\0'; ++text) AppendChar(out, *text);
}

void AppendHexWidth(TextBuffer& out, uint64_t value, int digits) {
    constexpr char kHex[] = "0123456789ABCDEF";
    for (int index = digits - 1; index >= 0; --index) {
        AppendChar(out, kHex[(value >> (index * 4)) & 0x0F]);
    }
}

void AppendHex64(TextBuffer& out, uint64_t value) {
    AppendText(out, "0x");
    AppendHexWidth(out, value, 16);
}

void AppendHex32(TextBuffer& out, uint32_t value) {
    AppendText(out, "0x");
    AppendHexWidth(out, value, 8);
}

void AppendDec(TextBuffer& out, uint64_t value) {
    char digits[24];
    int count = 0;
    if (value == 0) {
        digits[count++] = '0';
    } else {
        while (value != 0 && count < static_cast<int>(sizeof(digits))) {
            digits[count++] = static_cast<char>('0' + value % 10);
            value /= 10;
        }
    }
    while (count > 0) AppendChar(out, digits[--count]);
}

void AppendReg(TextBuffer& out, const char* name, uint64_t value) {
    AppendText(out, name);
    AppendText(out, "=");
    AppendHex64(out, value);
    AppendChar(out, '\n');
}

void AppendAccessType(TextBuffer& out, uint64_t access) {
    if (access == 0) {
        AppendText(out, "read");
    } else if (access == 1) {
        AppendText(out, "write");
    } else if (access == 8) {
        AppendText(out, "execute");
    } else {
        AppendText(out, "other");
    }
}

void BuildReport(TextBuffer& out, const EXCEPTION_POINTERS* info) {
    const EXCEPTION_RECORD* record = info->ExceptionRecord;
    const CONTEXT* context = info->ContextRecord;

    AppendText(out, "ToyLauncher native AV\n");
    AppendText(out, "pid=");
    AppendDec(out, ::GetCurrentProcessId());
    AppendChar(out, '\n');
    AppendText(out, "tid=");
    AppendDec(out, ::GetCurrentThreadId());
    AppendChar(out, '\n');
    AppendText(out, "exception_code=");
    AppendHex32(out, record->ExceptionCode);
    AppendChar(out, '\n');
    AppendText(out, "exception_flags=");
    AppendHex32(out, record->ExceptionFlags);
    AppendChar(out, '\n');
    AppendText(out, "exception_address=");
    AppendHex64(out, static_cast<uint64_t>(reinterpret_cast<uintptr_t>(record->ExceptionAddress)));
    AppendChar(out, '\n');

    if (record->NumberParameters >= 2) {
        AppendText(out, "access_type=");
        AppendAccessType(out, static_cast<uint64_t>(record->ExceptionInformation[0]));
        AppendChar(out, '\n');
        AppendText(out, "access_address=");
        AppendHex64(out, static_cast<uint64_t>(record->ExceptionInformation[1]));
        AppendChar(out, '\n');
    } else {
        AppendText(out, "access_type=none\n");
        AppendText(out, "access_address=0x0000000000000000\n");
    }

    const uint64_t rip = static_cast<uint64_t>(context->Rip);
    const uint64_t base = static_cast<uint64_t>(g_main_module_base);
    AppendText(out, "fault_rip=");
    AppendHex64(out, rip);
    AppendChar(out, '\n');
    AppendText(out, "main_module_base=");
    AppendHex64(out, base);
    AppendChar(out, '\n');
    if (base != 0 && rip >= base) {
        AppendText(out, "rip_rel_main=");
        AppendHex64(out, rip - base);
        AppendChar(out, '\n');
    } else {
        AppendText(out, "rip_rel_main=outside_main_module\n");
    }
    AppendText(out, "context_flags=");
    AppendHex32(out, context->ContextFlags);
    AppendChar(out, '\n');

    AppendReg(out, "rax", static_cast<uint64_t>(context->Rax));
    AppendReg(out, "rbx", static_cast<uint64_t>(context->Rbx));
    AppendReg(out, "rcx", static_cast<uint64_t>(context->Rcx));
    AppendReg(out, "rdx", static_cast<uint64_t>(context->Rdx));
    AppendReg(out, "rsi", static_cast<uint64_t>(context->Rsi));
    AppendReg(out, "rdi", static_cast<uint64_t>(context->Rdi));
    AppendReg(out, "rbp", static_cast<uint64_t>(context->Rbp));
    AppendReg(out, "rsp", static_cast<uint64_t>(context->Rsp));
    AppendReg(out, "r8", static_cast<uint64_t>(context->R8));
    AppendReg(out, "r9", static_cast<uint64_t>(context->R9));
    AppendReg(out, "r10", static_cast<uint64_t>(context->R10));
    AppendReg(out, "r11", static_cast<uint64_t>(context->R11));
    AppendReg(out, "r12", static_cast<uint64_t>(context->R12));
    AppendReg(out, "r13", static_cast<uint64_t>(context->R13));
    AppendReg(out, "r14", static_cast<uint64_t>(context->R14));
    AppendReg(out, "r15", static_cast<uint64_t>(context->R15));
    AppendReg(out, "rflags", static_cast<uint64_t>(context->EFlags));

    if ((context->ContextFlags & CONTEXT_FLOATING_POINT) != 0) {
        for (int index = 0; index < 16; ++index) {
            AppendText(out, "xmm");
            AppendDec(out, static_cast<uint64_t>(index));
            AppendText(out, "=");
            AppendHex64(out, static_cast<uint64_t>(context->VectorRegister[index].High));
            AppendHexWidth(out, static_cast<uint64_t>(context->VectorRegister[index].Low), 16);
            AppendChar(out, '\n');
        }
    } else {
        AppendText(out, "xmm=unavailable\n");
    }
}

LONG CALLBACK NativeAvHandler(PEXCEPTION_POINTERS info) {
    if (info == nullptr || info->ExceptionRecord == nullptr || info->ContextRecord == nullptr) {
        return EXCEPTION_CONTINUE_SEARCH;
    }
    if (info->ExceptionRecord->ExceptionCode != kAccessViolation) {
        return EXCEPTION_CONTINUE_SEARCH;
    }
    if (g_report_path[0] == L'\0') {
        return EXCEPTION_CONTINUE_SEARCH;
    }
    if (::InterlockedCompareExchange(&g_report_busy, 1, 0) != 0) {
        return EXCEPTION_CONTINUE_SEARCH;
    }

    TextBuffer out{g_report, kReportCapacity, 0};
    BuildReport(out, info);

    HANDLE file = ::CreateFileW(g_report_path, GENERIC_WRITE, FILE_SHARE_READ, nullptr,
                                CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file != INVALID_HANDLE_VALUE) {
        DWORD written = 0;
        ::WriteFile(file, g_report, static_cast<DWORD>(out.size), &written, nullptr);
        ::FlushFileBuffers(file);
        ::CloseHandle(file);
    }
    ::InterlockedExchange(&g_report_busy, 0);
    return EXCEPTION_CONTINUE_SEARCH;
}

}

void NativeAvInstall(const wchar_t* path, uintptr_t main_module_base) {
    g_main_module_base = main_module_base;
    size_t index = 0;
    if (path != nullptr) {
        for (; path[index] != L'\0' && index + 1 < kPathCapacity; ++index) {
            g_report_path[index] = path[index];
        }
    }
    g_report_path[index] = L'\0';
    if (g_report_path[0] != L'\0') {
        ::DeleteFileW(g_report_path);
    }
    if (g_veh_handle == nullptr) {
        g_veh_handle = ::AddVectoredExceptionHandler(1, NativeAvHandler);
    }
}