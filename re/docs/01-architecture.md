# 01 · 整体架构

## 1. 三层结构

Graphwar II 是一个 **Godot 4.7** 工程，全部核心玩法逻辑与主要界面控制器均用 **Rust** 编写，以 GDExtension 动态库形式挂载到引擎中；GDScript 仅承担少量小控件布局与移动端广告插件桥接。

```text
┌────────────────────────────────────────────────────────┐
│ Godot 4.7 导出模板 (Graphwar.x86_64)                   │ 引擎、渲染、输入、场景树
├────────────────────────────────────────────────────────┤
│ GDScript (.gdc) × 105  +  场景 (.scn) × 31             │ 界面小控件、布局与 AdMob 插件
├────────────────────────────────────────────────────────┤
│ libgraphwarrust.so  (Rust + godot-rust GDExtension)    │ 全部玩法逻辑与主界面控制器
└────────────────────────────────────────────────────────┘
```

依据（观测）：

- `Graphwar.pck` 解包得到 692 个文件，其中 105 个 `.gdc` 和 31 个 `.scn` 不包含回合、采样、命中、关卡生成或联机核心逻辑；启动快照的 2,724 条信号连接中仅 27 条为业务连接，其余按钮交互均通过 `input_text` 交由 Rust `GraphwarRootNode` 分派。
- 未 strip 的 Android 2.0.60 `.symtab` 显示原版 Rust crate `graphwarrust` 共包含 **82 个模块**（66 个 `graphwar_*` 模块与 16 个无前缀模块），覆盖函数解析、弹道采样、障碍掩膜、回合状态机、AI 进化、联机协议、回放录制与界面绘制。

## 2. 逆向切入点

Linux 目标二进制 `libgraphwarrust.so` 已经过 `strip`（无符号表），且包含大量 Rust 泛型单态化与内联代码，但存在四条关键静态与跨平台切入点：

1. **Rust `panic::Location` 锚点**：位于 `.data.rel.ro`（经 `.rela.dyn` 重定位），保留了 `src/<module>.rs:line:col` 字符串指针，可将 527 个函数精确归属到源文件与行号。
2. **`.rodata` 连续字面量**：如 token 枚举变体名序列、74 种协议事件名及 21 关描述文本。
3. **Ghidra 函数边界**：Linux `.so` 以 Ghidra 函数表为准（共 13,503 个函数，其中 13,263 个位于 `.text`）。注意：早期基于 `.eh_frame` 导出的 13,430 条记录因编码解析错误已作废（详见 [02-module-map.md](02-module-map.md)）。
4. **跨构建符号表**：同版本（2.0.60）的 Android arm64 `.so`（未 strip `.symtab`）与 Windows x86-64 `.dll`（含 COFF 符号）提供了大量原版函数与类型真名。

## 3. 地址约定

| 坐标系 | 说明 | 示例 |
|---|---|---|
| **ELF 虚拟地址（vaddr / RVA）** | 本仓库文档、工具输出与 `objdump` / frida 统一使用 | `0x3c2530` |
| **Ghidra / REA 反编译地址** | 仅在读取 Ghidra 反编译文本 `FUN_` / `_DAT_` 时出现，等于 `vaddr + 0x100000` | `0x4c2530` |

## 4. 核心开火数据流

```text
玩家输入文本 "sin(x)"
  │  graphwar_function_input.rs    输入框仅移除空格并做 28 条字符折叠
  ▼
前缀 (Polish) token 列表            math_function.rs  玩家输入解析 @0x4ed670，AI 常量折叠另见 @0x4ebbe0
  │  graphwar_shot_calculator.rs   计算修正常数 c = y0 - f(±x0) 并重写修正串（ODE 模式无修正）
  ▼
等弦长采样点序列                     graphwar_shot_calculator.rs @0x3c2530（step = 0.01，起点加最多 20,000 个新点）
  │  graphwar_obstacle_manager.rs  在 1000×600 位图掩膜上逐点检测障碍并截断，命中处挖 r = 0.5 圆洞
  │  graphwar_shot_calculator.rs   在保留路径上扫描存活实体（按 ID 排除射手，严格 distance < radius）
  ▼
协议事件广播                         FunctionInfo / FunctionPoints / LifeQueuedDeath / EffectInfo / FunctionActive
```

## 5. 复原分层策略

按照确定性与依赖方向由内向外推进：

1. **纯算法层**（已逐位验证）：函数解析与求值、等弦长二分采样与 RK4、障碍光栅化与点测、ChaCha12 关卡生成。
2. **规则与协议层**（已逐位/观测验证）：74 种协议事件编解码、60 Hz tick 时钟、回合状态机、同时回合制结算、统一胜负规则与 AI 进化。
3. 实时客户端 `GraphwarGameClient` 在 22 个具体类型上登记 69 个订阅。`client/src/` 只保留回收的视图脚本。演示检查另用 `RootWiring`，两种装配的区别见[管理器台账](161-manager-gaps.md)。

## 6. 当前仍待完全解开的架构边界

- 对 527 行项目定位表外的 12,736 个 `.text` 起点继续核对源码归属。它们包括独立函数和指令中间的切段，完整函数内仍可能有项目 `panic::Location`。
- 客户端屏幕控制器在 Rust 侧（特别是 `GraphwarRootNode`、`GraphwarPlayScreenControl` 与 `GraphwarGameStateManager`）的完整状态流转与未定字段（见 [16-client.md](16-client.md) 与 [CONFLICTS.md](CONFLICTS.md)）。
- 官方远程服务端（撮合 / Global Broker 等不随客户端分发的逻辑；注：玩家段位实际由客户端 `GraphwarLocalPlayerManager` 读取本地 `user://campaign.save` 发出 `RankRequest`(66)）。
