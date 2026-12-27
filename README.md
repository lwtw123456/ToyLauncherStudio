# ToyLauncherStudio

用 Python 写 mod 核心逻辑的框架：把原本开发体验相当糟糕的编程工作，变成日常写 Python 的体验。

启动器 GUI、进程注入与游戏内 Hook 串成一条通用链路。目标游戏与具体功能都可替换；仓库内置的三个《原神》功能只用于演示链路完整可用。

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

- **用 Python 写 mod 逻辑**：心智负担低，开发效率大幅提升，逆向时专注特征与 Hook 点。
- **完整的 Python 生态**：cffi、标准库及第三方包直接可用，内存读写、结构体解析、协议分析都能就地实现。
- **体积友好**：GUI 与游戏内都跑在 `.runtime` 里的同一个解释器上，打包体积更紧凑。
- **界面美观**：GUI 基于 tkwebui 构建，而非纯 Tkinter，外观与交互体验更好。
- **Shared Hook 封装**：同一地址的 inline / Mid Hook 由 `SharedInlineHook` / `SharedMidHook` 按地址合并为一份物理 Hook。
- **winmem 内存封装**：`find` / `scan` 特征码、`module_base`、自动处理页保护与指令缓存的读写、`patch` 可回滚补丁。
- **通用 native 宿主**：`python_bootstrap.dll` 只负责加载 CPython 并执行 `payload/runtime.py`，不感知具体游戏。
- **注入与诊断**：通过 `SetWinEventHook(INCONTEXT)` 注入，无需外部注入器；载荷异常经本地桥接回传完整 traceback 并在 GUI 弹出。

## 演示功能

内置功能面向《原神》（`YuanShen.exe`），用于演示框架链路：

- **解锁帧率**：关闭垂直同步并写入目标帧率（默认 120），演示 inline Hook、Shared Hub 与数值控件。
- **隐藏 / 伪装 UID**：修改界面文本，演示 Unity 对象与字符串读取。
- **允许出圈**：用 MidHook 修改浮点寄存器，演示寄存器级 Hook。

当前适配国服 7.3 版本，部分特征码来自芙芙启动器。以后如果有空的话，可以继续维护。

## 架构

```text
ToyLauncherStudio/
├─ main.py                     GUI 入口
├─ app/                        tkwebui 界面、主题、设置页与对话框
├─ host/                       注入控制器、能力注册表、本地状态桥接与目标配置
├─ win/                        Win32 / cffi 封装、winmem、SWH 注入
├─ native/                     C++ 源码：python_bootstrap、safetyhook_c
├─ payload/
│  ├─ runtime.py               目标进程内通用运行时（ctx）
│  ├─ safetyhook_c.py          共享 Hook 与 cffi Hook 封装
│  └─ features/                mod 功能模块（演示功能在此）
├─ third_party/safetyhook/     safetyhook + Zydis
├─ CMakeLists.txt / build.bat  native 构建与打包脚本
└─ bin/                        编译产物（由 CMake 生成）
```

## 写一个功能

在 `payload/features/` 中新建 `.py` 文件，实现 `register` / `summary` / `setup` 即被自动发现：

```python
def register(registry):
    registry.add_feature("my_toggle", "我的功能", section="演示")
    registry.add_value("my_value", "int", "数值", section="演示", default=1)


def summary(state):
    return "我的功能" if state.get("my_toggle") else ""


def setup(ctx):
    addr = ctx.resolve(MY_SIGNATURE)

    @ctx.inline_hook(addr, "void (*)(void *)", start_disabled=True)
    def on_call(self_ptr):
        return on_call.original(self_ptr)

    ctx.bind_toggle("my_toggle", on_call)
```

## 第三方库

- **safetyhook**：提供底层 inline / Mid Hook 能力，经 `safetyhook_c.dll` 暴露为 C ABI。
- **cffi**：Win32 API、内存读写与 Hook 函数指针声明的 ABI 绑定。
- **tkwebui**：GUI 界面库，基于 Tkinter 提供现代化外观与组件。

## 构建

**打包需要 Python**，命令行准备依赖：

```powershell
pip install cffi tkwebui packgo
```

native 部分另需 Windows x64 与 MSVC（CMake 3.20+）。依赖就绪后执行：

```powershell
.\build.bat
```

## 许可

MIT License，详见 [LICENSE](LICENSE)。

第三方 `third_party/safetyhook`（含 Zydis）采用 Boost Software License 1.0，详见 [third_party/safetyhook/LICENSE](third_party/safetyhook/LICENSE)。

