# ToyLauncherStudio 功能开发 API

## 目标声明

路径：`payload/features/_target.py`。

```python
EXE_NAME = "YuanShen.exe"
WINDOW_TITLE = "原神"

def resolve_exe_path() -> str:
    ...

def setup_ready(ctx: RuntimeContext) -> bool:
    ...
```

- 切换游戏只需修改 `payload/features` 中的目标声明与功能模块。
- `EXE_NAME` 同时作为目标模块名；`EXE_PATH` 是静态启动路径，也可定义 `resolve_exe_path()` 动态获取启动路径。
- 路径来源至少定义 `EXE_PATH` 或 `resolve_exe_path()` 之一；同时定义时优先调用 `resolve_exe_path()`，返回空字符串时回退 `EXE_PATH`。
- `resolve_exe_path()` 在需要启动目标进程时调用，可返回空字符串表示无法解析；抛出异常会作为启动失败原因上报。
- `setup_ready(ctx)` 是可选的目标级默认就绪条件，供所有未单独定义 `setup_ready` 的功能模块共用；不定义表示目标初始化后功能可立即 setup。

## 功能模块

路径：`payload/features/<name>.py`。

```python
ORDER: int = 100

def register(registry: CapabilityRegistry) -> None: ...
def setup_ready(ctx: RuntimeContext) -> bool: ...
def setup(ctx: RuntimeContext) -> None: ...
def summary(state: dict) -> str | None: ...
def validate(state: dict) -> str | None: ...
```

- `register` 必需；`setup_ready`、`setup`、`summary`、`validate` 可选。
- 文件名不以下划线开头；模块按 `(ORDER, 文件名)` 升序加载。
- `setup_ready(ctx)` 是可选的就绪条件：未定义时继承目标声明的 `setup_ready`，两者都未定义则立即满足；模块定义同名函数可覆盖目标默认条件，需要跳过等待时可返回 `True`。子集共用时可把条件放在 `_` 开头的公共模块中导入。
- `setup_ready` 返回假值时暂不执行 `setup`，运行时约每 50ms 重新检查，条件满足后只执行一次 `setup`；条件检查应轻量且不要抛异常，异常按该功能初始化失败上报 `setup_ready:<模块名>`。
- 条件满足或未定义条件时，在初始阶段执行 `setup`；等待条件的模块不会阻塞其他功能初始化和运行时就绪。
- `summary(state)` 返回非空文本时拼入状态摘要；`validate(state)` 返回非空字符串时拒绝该状态。
- 每个模块的 `setup(ctx)` 完成后，再激活该模块 setup 期间延迟的 Hook/订阅开关；初始阶段完成的模块统一激活，延后执行的模块在自身 setup 完成后激活。
- 单个模块加载或初始化失败时上报完整 traceback，并回滚该模块创建的 Hook、订阅、循环任务、状态监听器与动作；其他模块继续初始化。

## 注册能力

```python
registry.add_feature(
    cap_id, label, *, group="功能", section="", hint="",
    short_label="", default=False, hotkey="",
)

registry.add_value(
    cap_id, value_type, label, *, default=None, options=None,
    group="功能", section="", hint="",
    minimum=None, maximum=None, step=None,
)

registry.add_select(
    cap_id, label, options, *, default=None,
    group="功能", section="", hint="",
)

registry.add_action(
    cap_id, label, *, group="功能", section="", hint="",
    short_label="", confirm_title="", confirm_message="", danger=False,
    hotkey="",
)
```

| 名称 | 说明 |
| --- | --- |
| `cap_id` | 状态键或动作 id；不可重复，重复抛出 `ValueError` |
| `label` | 界面显示名称 |
| `value_type` | `int`、`float`、`string`、`select` |
| `group` / `section` | 界面分组与分区 |
| `hint` | 控件提示文本 |
| `short_label` | 状态摘要使用的短名称 |
| `options` | `select` 选项：`Mapping`、字符串序列或 `(value, label)` 序列 |
| `default` | 默认状态；`select` 默认值必须是选项值 |
| `minimum` / `maximum` / `step` | 数值范围与步进 |
| `confirm_title` / `confirm_message` / `danger` | 动作确认文案与危险标记 |
| `hotkey` | 宿主侧热键，仅 `feature` 和 `action` 支持，例如 `Ctrl+F6`、`F7` |

- `add_feature` 创建布尔状态键，默认 `False`，`default` 必须是布尔值。
- `add_value` 创建状态键；数值在状态归一化时按 `minimum`/`maximum` 截断，默认值与范围在注册时校验，`int` 不接受布尔值和浮点输入，`float` 不接受布尔值。
- `add_action` 创建一次性动作，不进入状态字典；`danger=True` 时必须提供 `confirm_message`，否则注册失败；需要确认的动作不能绑定 `hotkey`。
- `summary(state)` 全为空时，摘要回退为已开启功能的 `short_label` 或 `label`。
- 热键由宿主轮询检测，不注册系统热键；前台窗口属于宿主进程或已连接的目标进程时触发。功能热键在已连接时切换布尔状态，动作热键在已连接时触发动作；需要确认的动作不能绑定热键。支持 `Ctrl`、`Alt`、`Shift`、`Win` 修饰键，以及字母、数字、`F1`~`F24`、`Space`、`Tab`、`Enter`、`Esc`、`Backspace`、`Insert`、`Delete`、`Home`、`End`、`PageUp`、`PageDown`、方向键。

## RuntimeContext

```python
ctx.target                 # TargetSpec: exe_name, window_title, setup_ready
ctx.module                 # 目标模块名 target.exe_name
ctx.state                  # dict: 当前完整状态
```

`ctx.target` 由 `payload/features/_target.py` 生成。

### 状态与特征码

```python
ctx.resolve(sig, module=None) -> int
ctx.add_state_listener(listener) -> None
ctx.register_action(action_id, handler) -> None
ctx.report_error(where, exc) -> None
```

| 接口 | 说明 |
| --- | --- |
| `resolve(sig, module=None)` | 在目标模块或指定模块的可执行区域查找特征码并缓存；`module` 支持模块名或 `HMODULE`，默认 `self.module`；未命中抛出 `RuntimeError` |
| `add_state_listener(listener)` | 状态更新后调用无参 `listener()`；异常上报到 `state_listener` |
| `register_action(action_id, handler)` | 注册动作处理器 `handler(ctx)`，响应 `add_action` 注册的动作 |
| `report_error(where, exc)` | 将完整 traceback 经桥接回传到 GUI |

`ctx.state` 在每次状态同步时整体替换。Hook 回调运行在游戏线程；状态监听器与动作处理器运行在桥接业务线程（串行执行，不阻塞桥接心跳）；在 Hook 回调内读取 `ctx.state`，不要原地修改。

### Hook 装饰器

```python
@ctx.inline_hook(target_addr, signature, *, start_disabled=False)
def detour(*args):
    return detour.original(*args)

@ctx.mid_hook(target_addr, *, start_disabled=False)
def mid_detour(hook_ctx):
    ...
```

- `inline_hook`：`signature` 为 C 函数指针声明，如 `"void (*)(void *, float)"`。
- `mid_hook`：回调参数为 `ShContext *`。
- 返回的 Hook 对象会自动保活，并带有：

```python
hook.original(*args)   # 仅 inline hook
hook.enable()
hook.disable()
hook.enabled()
hook.remove()
```

- `setup` 阶段调用 `enable()`、`disable()`、`remove()` 会延迟到本模块 `setup` 完成后生效；`start_disabled=True` 表示默认不启用。
- 同地址只能由一个独立 Hook 独占，或由同类共享 Hub 复用；独立 Hook 重复占址、inline/mid 混用、独立与共享 Hook 冲突都会抛出 `HookConflictError`。同地址跨功能复用必须使用共享 Hook。
- `inline_hook` 回调抛出异常时上报 `inline:<函数名>`；如果本次回调已经成功调用过 `.original(...)`，直接返回该结果，不重复调用原函数；否则调用 `.original(*args)` 兜底，兜底也失败时上报 `inline_fallback:<函数名>`，并返回按 `signature` 推导的安全零值。
- `mid_hook` 回调抛出异常时上报 `mid:<函数名>`；mid hook 没有原函数调用与兜底重试，每次命中只执行一次回调。

### `ShContext`

`mid_hook` 回调收到的 cffi 结构体：

```python
xmm: ShXmm[16]     # 视图: u8[16], u16[8], u32[4], u64[2], f32[4], f64[2]
rflags, r15, r14, r13, r12, r11, r10, r9, r8
rdi, rsi, rdx, rcx, rbx, rax, rbp, rsp
trampoline_rsp, rip
```

### 共享 Hook

```python
hub = ctx.shared_inline(name, target, signature)
hub = ctx.shared_mid(name, target)

sub = ctx.subscribe(hub, name, handler, *, enabled=False)
```

`target` 为地址或返回地址的无参可调用对象。`ctx.subscribe` 自动保活订阅，并将异常上报到 `shared:<订阅名>`。

inline 订阅者：

```python
def handler(next_fn, *args):
    return next_fn(*args)
```

- 必须调用 `next_fn(*args)` 才能继续下游订阅者与原始函数。
- 不调用 `next_fn` 时，当前返回值直接作为 Hook 返回值。
- 回调中调用 `next_fn` 后再抛出异常时，返回已经算出的下游结果，不重复调用下游和原始函数。

Mid 订阅者：

```python
def handler(hook_ctx):
    ...
```

- 按订阅顺序调用，直接修改 `hook_ctx` 中的寄存器/XMM 字段。

订阅者与容错：

```python
sub.enable()
sub.disable()
sub.set_active(active)
sub.close()
sub.is_active
```

- 同一地址可被多个功能共享；首个订阅者激活时创建并启用物理 Hook，最后一个活跃订阅者通过 `disable()`/`close()` 停用时停用物理 Hook。
- 同一 Hub 的全部订阅者 `close()` 后释放地址占用；仅 `disable()` 未 `close()` 时保留占用。`hub.close()` 关闭全部订阅者并释放占用。
- `sub.close()` 永久移除订阅，关闭后再次 `enable()` 会抛出 `RuntimeError`；`disable()` 仅停用，可再次启用。
- 订阅异常被隔离，不向目标线程传播；连续 3 次异常后该订阅者自动停用。
- 同地址混用 inline 与 mid 共享 Hook 抛出 `HookConflictError`；同地址 inline 签名不一致抛出 `SharedHookError`。

### 状态联动

```python
ctx.bind_toggle(key, *handles) -> None
```

将 `ctx.state[key]` 绑定到一组 Hook/订阅/循环任务对象的启停；状态变化时调用每个 handle 的 `enable()` 或 `disable()`，异常上报到 `hook:<名称>`。启停失败的 handle 不会记为已应用，下一次状态同步会重试；首次同步会按当前状态对齐。

### 窗口线程任务

```python
result = ctx.run_on_main_thread(task, timeout_ms=2000)
```

- 将无参可调用 `task` 投递到目标顶层窗口所属线程执行，并同步返回结果。
- 调用线程已经是目标窗口线程时直接执行。
- 同一时间仅允许一个任务排队或执行。
- 失败抛出 `payload.main_thread.MainThreadError`，`code` 为 `unavailable`、`busy` 或 `timeout`。
- `task` 自身的异常在调用线程重新抛出。

### 循环任务

```python
task = ctx.loop_task(
    callback,
    *,
    interval_ms=50,
    main_thread=False,
    start_disabled=False,
)
```

- 按 `interval_ms` 间隔重复执行无参 `callback`，`interval_ms` 必须为大于 0 的数字；首次启用后立即执行一次，之后每次执行结束再等待间隔。
- `main_thread=False` 在共享后台调度线程执行，回调应轻量、快速返回，不要阻塞，否则会拖慢其他循环任务。
- `main_thread=True` 每次投递到目标窗口线程执行，不阻塞后台调度。
- 返回的循环任务对象会自动保活，并带有：

```python
task.enable()
task.disable()
task.enabled        # 属性
task.close()
```

- `start_disabled=True` 表示创建后默认不启用；`setup` 阶段的 `enable()`/`disable()` 延迟到本模块 `setup` 完成后生效，`close()` 会取消尚未生效的启用并永久关闭任务。
- 支持直接传给 `ctx.bind_toggle(key, task)`，状态变化时自动启停。
- 回调异常或主线程投递失败上报到 `loop:<callback 函数名>`；窗口不可用或单次投递超时会跳过当次执行，循环继续。
- 回调内读取 `ctx.state`，不要原地修改。
- `close()` 后循环永久停止，不能再次启用。

## cffi

```python
from win.winffi import ffi
```

共享 `cffi.FFI` 实例，用于函数指针转换、结构体声明与 cffi 内存操作。

```python
fn = ffi.cast("void (*)(int)", addr)
```

## 内存与补丁

```python
from win.winmem import (
    PatchError, module_base, find, scan, pattern, Pattern,
    is_readable, read_bytes, write_bytes, patch,
)
```

```python
module_base(name=None) -> int
pattern(sig) -> Pattern
find(sig, module=None, executable_only=False) -> int | None
scan(sig, module=None, executable_only=False) -> list[int]
is_readable(address, size) -> bool
read_bytes(address, size) -> bytes
write_bytes(address, data) -> bool
patch(address, replacement, *, enable=True) -> _Patch
```

| 接口 | 说明 |
| --- | --- |
| `module_base(name)` | 返回已加载模块基址；`None` 为主模块；未找到返回 `0` |
| `pattern(sig)` | 创建不可变的 `Pattern` 解析链，可链式追加步骤并重复使用 |
| `find(sig, ...)` | 返回地址升序的首个命中地址；`Pattern` 会返回首个完整通过解析链的地址；未命中返回 `None` |
| `scan(sig, ...)` | 返回全部命中地址（`Pattern` 返回解析后的地址），升序去重 |
| `is_readable(address, size)` | 地址范围是否可安全读取 |
| `read_bytes(address, size)` | 读取内存；失败抛出 `PatchError` |
| `write_bytes(address, data)` | 写入内存并处理页保护与指令缓存；返回是否成功 |
| `patch(address, replacement, *, enable=True)` | 创建可启停、可还原的补丁对象 |

- `sig` 支持空格分隔或连续 hex 字符串、bytes，以及 `Pattern`；字符串支持 `?`/`??` 与 `4?` 半字节通配。
- `module` 支持模块名、模块基址（整数）或 `HMODULE`；`None` 扫描全部可读区域。
- `replacement` 支持 bytes-like 或空格分隔的 hex 字符串。

`Pattern` 链式步骤（任一环节读取失败或返回 `0`/`None`，跳过当前匹配继续找下一个）：

| 方法 | 说明 |
| --- | --- |
| `offset(delta)` | 当前地址加有符号偏移 `delta` |
| `follow()` | 从当前地址读 `int32` 相对位移，解析为 RIP 相对目标地址（`address + 4 + rel`） |
| `deref()` | 从当前地址读一个 64 位指针，读到 `0` 视为失败 |
| `follow_jmp()` | 沿 `EB` / `E9` / `FF 25` 跳转链继续解析，最多 64 跳 |
| `function_start()` | 通过 `RtlLookupFunctionEntry` 返回当前地址所在函数起始地址 |
| `cmp(value, size=4)` | 校验当前地址字节；整数按小端 `size` 字节（1/2/4/8），也可直接传 bytes；校验成功后地址不变 |
| `strcmp(text)` | 从当前地址读 RIP 相对位移并校验目标处的 NUL 结尾 UTF-8 字符串；成功后地址不变 |
| `wcscmp(text)` | 从当前地址读 RIP 相对位移并校验目标处的 UTF-16LE 宽字符串；成功后地址不变 |
| `push_addr()` / `pop_addr()` | 保存 / 恢复当前解析地址 |
| `then(fn)` | 追加自定义 Python 步骤：`fn(address)` 返回新地址，或返回 `0`/`None` 表示失败 |

```python
sig = (
    pattern("48 8B 05 ? ? ? ? 48 85 C0")
    .offset(3)
    .follow()
    .deref()
)
addr = find(sig, module="YuanShen.exe", executable_only=True)
```

`Pattern` 不可变，每次链式调用都会返回新对象，可放在 `SIG` 表中复用；需要任意自定义解析逻辑时用 `then(fn)` 接入 Python 函数。

补丁对象：

```python
p.enable() -> bool
p.disable() -> bool
p.enabled -> bool
p.address -> int
p.size -> int

with patch(address, replacement):
    ...
```

- `enable()` 写入替换字节；`disable()` 写回原始字节。
- `with patch(...)` 进入时启用，退出时自动还原。
- 创建失败时：参数非法抛出 `ValueError`，内存不可读/跨区域/启用失败抛出 `PatchError`。