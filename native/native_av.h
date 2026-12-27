/*
 * native_av.h - 目标进程 native AV 现场采集安装入口。
 * 安装后把 ACCESS_VIOLATION 的线程与寄存器现场追加到统一错误日志。
 */
#pragma once

#include <cstdint>

void NativeAvInstall(const wchar_t* path, uintptr_t main_module_base);