"""Windows 原生接口的 cffi ABI 声明中心：共享同一个 FFI 实例与 C 类型定义。"""
from __future__ import annotations

import cffi

ffi = cffi.FFI()

ffi.cdef(r"""
typedef void *HANDLE;
typedef void *HMODULE;
typedef void *HWND;
typedef void *HKEY;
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
    DWORD dwLowDateTime;
    DWORD dwHighDateTime;
} FILETIME;

typedef struct {
    int left;
    int top;
    int right;
    int bottom;
} RECT;

typedef struct {
    DWORD cb;
    void *lpReserved;
    void *lpDesktop;
    void *lpTitle;
    DWORD dwX;
    DWORD dwY;
    DWORD dwXSize;
    DWORD dwYSize;
    DWORD dwXCountChars;
    DWORD dwYCountChars;
    DWORD dwFillAttribute;
    DWORD dwFlags;
    WORD wShowWindow;
    WORD cbReserved2;
    void *lpReserved2;
    HANDLE hStdInput;
    HANDLE hStdOutput;
    HANDLE hStdError;
} STARTUPINFOW;

typedef struct {
    HANDLE hProcess;
    HANDLE hThread;
    DWORD dwProcessId;
    DWORD dwThreadId;
} PROCESS_INFORMATION;

typedef struct {
    DWORD dwSize;
    DWORD cntUsage;
    DWORD th32ProcessID;
    ULONG_PTR th32DefaultHeapID;
    DWORD th32ModuleID;
    DWORD cntThreads;
    DWORD th32ParentProcessID;
    int th32Pri;
    DWORD dwFlags;
    wchar_t szExeFile[260];
} PROCESSENTRY32W;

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
void *VirtualAllocEx(HANDLE hProcess, void *lpAddress, size_t dwSize,
                     DWORD flAllocationType, DWORD flProtect);
BOOL VirtualFreeEx(HANDLE hProcess, void *lpAddress, size_t dwSize, DWORD dwFreeType);
size_t VirtualQuery(const void *lpAddress, MEMORY_BASIC_INFORMATION *lpBuffer, size_t dwLength);
BOOL VirtualProtect(void *lpAddress, size_t dwSize, DWORD flNewProtect, DWORD *lpflOldProtect);
BOOL FlushInstructionCache(HANDLE hProcess, const void *lpBaseAddress, size_t dwSize);
RUNTIME_FUNCTION *RtlLookupFunctionEntry(ULONG_PTR ControlPc, ULONG_PTR *ImageBase, void *HistoryTable);

HANDLE OpenProcess(DWORD dwDesiredAccess, BOOL bInheritHandle, DWORD dwProcessId);
BOOL CloseHandle(HANDLE hObject);
int RegOpenKeyExW(HKEY hKey, const wchar_t *lpSubKey, DWORD ulOptions, DWORD samDesired,
                  HKEY *phkResult);
int RegEnumKeyExW(HKEY hKey, DWORD dwIndex, wchar_t *lpName, DWORD *lpcchName,
                  DWORD *lpReserved, wchar_t *lpClass, DWORD *lpcchClass,
                  FILETIME *lpftLastWriteTime);
int RegQueryValueExW(HKEY hKey, const wchar_t *lpValueName, DWORD *lpReserved, DWORD *lpType,
                     unsigned char *lpData, DWORD *lpcbData);
int RegCloseKey(HKEY hKey);
void *GetProcAddress(HMODULE hModule, const char *lpProcName);
HMODULE LoadLibraryExW(const wchar_t *lpLibFileName, HANDLE hFile, DWORD dwFlags);
BOOL QueryFullProcessImageNameW(HANDLE hProcess, DWORD dwFlags, wchar_t *lpExeName, DWORD *lpdwSize);
HANDLE CreateEventW(void *lpEventAttributes, BOOL bManualReset, BOOL bInitialState, const wchar_t *lpName);
HANDLE OpenEventW(DWORD dwDesiredAccess, BOOL bInheritHandle, const wchar_t *lpName);
DWORD WaitForSingleObject(HANDLE hHandle, DWORD dwMilliseconds);
DWORD WaitForMultipleObjects(DWORD nCount, HANDLE *lpHandles, BOOL bWaitAll, DWORD dwMilliseconds);
BOOL CreateProcessW(const wchar_t *lpApplicationName, wchar_t *lpCommandLine,
                    void *lpProcessAttributes, void *lpThreadAttributes,
                    BOOL bInheritHandles, DWORD dwCreationFlags, void *lpEnvironment,
                    const wchar_t *lpCurrentDirectory, STARTUPINFOW *lpStartupInfo,
                    PROCESS_INFORMATION *lpProcessInformation);
DWORD ResumeThread(HANDLE hThread);
BOOL TerminateProcess(HANDLE hProcess, UINT uExitCode);
DWORD QueueUserAPC(void *pfnAPC, HANDLE hThread, ULONG_PTR dwData);
HANDLE CreateToolhelp32Snapshot(DWORD dwFlags, DWORD th32ProcessID);
BOOL Process32FirstW(HANDLE hSnapshot, PROCESSENTRY32W *lppe);
BOOL Process32NextW(HANDLE hSnapshot, PROCESSENTRY32W *lppe);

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
void *SetWinEventHook(DWORD eventMin, DWORD eventMax, HMODULE hmodWinEventProc,
                      void *pfnWinEventProc, DWORD idProcess, DWORD idThread, DWORD dwFlags);
BOOL UnhookWinEvent(void *hWinEventHook);

unsigned int sh_abi_version(void);
int sh_inline_create(void *target, void *detour, unsigned int flags,
                     void **out_handle, ShError *out_err);
void *sh_inline_original(void *handle);
int sh_inline_enable(void *handle, ShError *err);
int sh_inline_disable(void *handle, ShError *err);
int sh_inline_enabled(void *handle);
int sh_mid_create(void *target, void *detour, unsigned int flags,
                  void **out_handle, ShError *out_err);
int sh_mid_enable(void *handle, ShError *err);
int sh_mid_disable(void *handle, ShError *err);
int sh_mid_enabled(void *handle);
""")