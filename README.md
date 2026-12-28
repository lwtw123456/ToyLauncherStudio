# ToyLauncherStudio

面向 Windows 原生程序的 Python 动态插桩框架：启动器 GUI、SWH 运行期注入、Early APC 启动期注入与目标进程内 Python 运行时。

## 定位

传统原生实现里，一个功能从界面到内存补丁要横跨多个层次；本框架把基础设施抽离出来，功能作者只写 Python 业务逻辑。

| 需要考虑的事情 | 传统原生实现 | ToyLauncherStudio |
| --- | --- | --- |
| GUI 组件创建与布局 | 每个功能单独考虑 | 注册元数据 |
| 参数类型和范围 | 自行处理 | Registry |
| 主机与目标端通信 | 编写通信逻辑 | Bridge |
| 回调对象生命周期 | 手动管理 | RuntimeContext |
| 业务间共享底层资源 | 手动协调 | Shared Hub |
| 异常信息展示 | 自行输出和收集 | Traceback 回传 |
| 业务逻辑组织 | 混杂不同层次的代码 | 独立 Python 模块 |
| 原生数据访问 | C/C++ 实现 | CFFI |

## 优势

- **开发效率高**：插桩逻辑用 Python 写，心智负担低，不必每改一点就重新编译。
- **完整的 Python 生态**：cffi、标准库及第三方包直接可用，内存读写、结构体解析、协议分析都能就地实现。
- **体积友好**：GUI 与目标进程内都跑在 `.runtime` 里的同一个解释器上，打包体积更紧凑。
- **界面美观**：GUI 基于 tkwebui 构建，而非纯 Tkinter，外观与交互体验更好。
- **Shared Hook 封装**：同一地址的多个 Hook 合并为一份物理 Hook。
- **winmem 内存封装**：特征码搜索、内存读写与可回滚补丁。
- **通用 native 宿主**：`python_bootstrap.dll` 只负责加载 CPython 并执行 `payload/runtime.py`。
- **诊断清晰**：载荷异常经本地桥接回传完整 traceback 并在 GUI 弹出。

## 演示功能

内置功能面向《原神》（`YuanShen.exe`），用于演示框架链路：

- **解锁帧率**：关闭垂直同步并写入目标帧率（默认 120），演示 inline Hook、Shared Hub 与数值控件。
- **隐藏 / 伪装 UID**：修改界面文本，演示 Unity 对象与字符串读取；隐藏 UID 热键 `Ctrl+F6`。
- **允许出圈**：用 MidHook 修改浮点寄存器，演示寄存器级 Hook；热键 `Ctrl+F7`。

当前适配国服 7.3 版本，特征码已经尽量跨版本。如果版本更新后失效且我有空的话，可以继续维护。

## 构建

准备 Python 依赖：

```powershell
pip install cffi tkwebui packgo
```

native 构建需要 Windows x64、MSVC 与 CMake 3.20+。执行：

```powershell
.\build.bat
```

`build.bat` 完成 CMake 构建、PackGo 打包到 `dist\ToyLauncher`，并清理 `build`；`bin` 与 `payload` 作为 assets 随包分发，打包阶段直接调用 PATH 中的 `python` 与 `packgo`，依赖缺失时报错。

## 目录

| 路径 | 内容 |
| --- | --- |
| `main.py` | GUI 入口 |
| `app/` | tkwebui 界面与主题 |
| `host/` | 注入控制器、能力注册表、桥接与协议 |
| `win/` | Win32/cffi 封装、`winmem`、SWH 运行期注入与 Early APC 启动期注入 |
| `payload/` | 目标进程内运行时、主线程调度、Hook 与功能模块 |
| `native/` | `python_bootstrap`、`safetyhook_c` 原生源码 |
| `docs/DEVELOPMENT.md` | 开发 API 文档 |

## 开发

API 文档见 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)。

## 第三方库

- safetyhook（经 `safetyhook_c.dll` 暴露 C ABI）
- cffi
- tkwebui

## 许可

MIT License，详见 [LICENSE](LICENSE)。

第三方 `third_party/safetyhook`（含 Zydis）采用 Boost Software License 1.0，详见 [third_party/safetyhook/LICENSE](third_party/safetyhook/LICENSE)。