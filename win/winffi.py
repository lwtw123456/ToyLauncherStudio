"""Windows 原生接口的 cffi ABI 声明中心：共享同一个 FFI 实例与 C 类型定义。"""
from __future__ import annotations

import cffi

ffi = cffi.FFI()

ffi.cdef(r"""
typedef void *HANDLE;
typedef void *HMODULE;
typedef void *HWND;
typedef int BOOL;
typedef unsigned int DWORD;
typedef unsigned int UINT;
typedef unsigned short WORD;
typedef unsigned long long ULONG_PTR;
typedef unsigned long long WPARAM;
typedef long long LPARAM;
typedef long long LRESULT;

typedef struct {
    void *BaseAddress;
    void *AllocationBase;
    DWORD AllocationProtect;
    WORD PartitionId;
    size_t RegionSize;
    DWORD State;
    DWORD Protect;
    DWORD Type;
} MEMORY_BASIC_INFORMATION;

typedef struct {
    WORD Length;
    WORD MaximumLength;
    void *Buffer;
} UNICODE_STRING;

typedef struct {
    int left;
    int top;
    int right;
    int bottom;
} RECT;

typedef struct {
    HWND hwnd;
    UINT message;
    WPARAM wParam;
    LPARAM lParam;
    DWORD time;
    int pt_x;
    int pt_y;
} MSG;

typedef union ShXmm {
    unsigned char u8[16];
    unsigned short u16[8];
    unsigned int u32[4];
    unsigned long long u64[2];
    float f32[4];
    double f64[2];
} ShXmm;

typedef struct ShContext {
    ShXmm xmm[16];
    size_t rflags;
    size_t r15;
    size_t r14;
    size_t r13;
    size_t r12;
    size_t r11;
    size_t r10;
    size_t r9;
    size_t r8;
    size_t rdi;
    size_t rsi;
    size_t rdx;
    size_t rcx;
    size_t rbx;
    size_t rax;
    size_t rbp;
    size_t rsp;
    size_t trampoline_rsp;
    size_t rip;
} ShContext;

typedef struct {
    DWORD BeginAddress;
    DWORD EndAddress;
    DWORD UnwindInfoAddress;
} RUNTIME_FUNCTION;

typedef struct ShError {
    int code;
    size_t ip;
} ShError;

HANDLE GetCurrentProcess(void);
DWORD GetCurrentThreadId(void);
DWORD GetCurrentProcessId(void);
DWORD GetLastError(void);
void SetLastError(DWORD dwErrCode);
HMODULE GetModuleHandleW(const wchar_t *lpModuleName);
BOOL ReadProcessMemory(HANDLE hProcess, const void *lpBaseAddress, void *lpBuffer, size_t nSize,
                       size_t *lpNumberOfBytesRead);
BOOL WriteProcessMemory(HANDLE hProcess, void *lpBaseAddress, const void *lpBuffer, size_t nSize,
                        size_t *lpNumberOfBytesWritten);
size_t VirtualQuery(const void *lpAddress, MEMORY_BASIC_INFORMATION *lpBuffer, size_t dwLength);
BOOL VirtualProtect(void *lpAddress, size_t dwSize, DWORD flNewProtect, DWORD *lpflOldProtect);
BOOL FlushInstructionCache(HANDLE hProcess, const void *lpBaseAddress, size_t dwSize);
RUNTIME_FUNCTION *RtlLookupFunctionEntry(ULONG_PTR ControlPc, ULONG_PTR *ImageBase, void *HistoryTable);

HANDLE OpenProcess(DWORD dwDesiredAccess, BOOL bInheritHandle, DWORD dwProcessId);
BOOL CloseHandle(HANDLE hObject);
void *GetProcAddress(HMODULE hModule, const char *lpProcName);
HMODULE LoadLibraryExW(const wchar_t *lpLibFileName, HANDLE hFile, DWORD dwFlags);
BOOL QueryFullProcessImageNameW(HANDLE hProcess, DWORD dwFlags, wchar_t *lpExeName, DWORD *lpdwSize);
HANDLE CreateEventW(void *lpEventAttributes, BOOL bManualReset, BOOL bInitialState, const wchar_t *lpName);
HANDLE OpenEventW(DWORD dwDesiredAccess, BOOL bInheritHandle, const wchar_t *lpName);
DWORD WaitForSingleObject(HANDLE hHandle, DWORD dwMilliseconds);

BOOL EnumWindows(BOOL (*lpEnumFunc)(HWND, LPARAM), LPARAM lParam);
HWND GetForegroundWindow(void);
short GetAsyncKeyState(int vKey);
DWORD GetWindowThreadProcessId(HWND hWnd, DWORD *lpdwProcessId);
BOOL IsWindowVisible(HWND hWnd);
BOOL IsIconic(HWND hWnd);
HWND GetWindow(HWND hWnd, UINT uCmd);
int GetWindowTextW(HWND hWnd, wchar_t *lpString, int nMaxCount);
LRESULT SendMessageTimeoutW(HWND hWnd, UINT Msg, WPARAM wParam, LPARAM lParam,
                            UINT fuFlags, UINT uTimeout, ULONG_PTR *lpdwResult);
BOOL IsWindow(HWND hWnd);
HWND GetAncestor(HWND hWnd, UINT gaFlags);
BOOL GetClientRect(HWND hWnd, RECT *lpRect);
long long GetWindowLongPtrW(HWND hWnd, int nIndex);
long long SetWindowLongPtrW(HWND hWnd, int nIndex, long long dwNewLong);
BOOL SetPropW(HWND hWnd, const wchar_t *lpString, void *hData);
void *GetPropW(HWND hWnd, const wchar_t *lpString);
BOOL RemovePropW(HWND hWnd, const wchar_t *lpString);
LRESULT CallWindowProcW(void *lpPrevWndFunc, HWND hWnd, UINT Msg, WPARAM wParam, LPARAM lParam);
LRESULT DefWindowProcW(HWND hWnd, UINT Msg, WPARAM wParam, LPARAM lParam);
UINT RegisterWindowMessageW(const wchar_t *lpString);
BOOL PostMessageW(HWND hWnd, UINT Msg, WPARAM wParam, LPARAM lParam);
BOOL PostThreadMessageW(DWORD idThread, UINT Msg, WPARAM wParam, LPARAM lParam);
BOOL PeekMessageW(MSG *lpMsg, HWND hWnd, UINT wMsgFilterMin, UINT wMsgFilterMax, UINT wRemoveMsg);
int GetMessageW(MSG *lpMsg, HWND hWnd, UINT wMsgFilterMin, UINT wMsgFilterMax);
BOOL TranslateMessage(const MSG *lpMsg);
LRESULT DispatchMessageW(const MSG *lpMsg);
void *SetWinEventHook(DWORD eventMin, DWORD eventMax, HMODULE hmodWinEventProc,
                      void *pfnWinEventProc, DWORD idProcess, DWORD idThread, DWORD dwFlags);
BOOL UnhookWinEvent(void *hWinEventHook);

void *NtUserSetWinEventHook(DWORD eventMin, DWORD eventMax, HMODULE hmodWinEventProc,
                            void *pName, void *pfnWinEventProc, DWORD idProcess,
                            DWORD idThread, DWORD dwFlags);
BOOL NtUserUnhookWinEvent(void *hWinEventHook);

unsigned int sh_abi_version(void);
int sh_inline_create(void *target, void *detour, unsigned int flags,
                     void **out_handle, ShError *out_err);
void *sh_inline_original(void *handle);
void *sh_inline_target(void *handle);
void *sh_inline_detour(void *handle);
int sh_inline_enable(void *handle, ShError *err);
int sh_inline_disable(void *handle, ShError *err);
int sh_inline_enabled(void *handle);
void sh_inline_destroy(void *handle);
int sh_mid_create(void *target, void *detour, unsigned int flags,
                  void **out_handle, ShError *out_err);
int sh_mid_enable(void *handle, ShError *err);
int sh_mid_disable(void *handle, ShError *err);
int sh_mid_enabled(void *handle);
void sh_mid_destroy(void *handle);
""")