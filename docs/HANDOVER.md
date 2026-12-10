# 开发者交接与工作备忘

本文档面向新接手或恢复上下文的协作者，集中记录四件事：**当前优先级、关键复算命令、已验证关闭的无效方向、以及开发与合并中的常见陷阱**。具体状态数据见 [00-status.md](00-status.md)，未决冲突见 [CONFLICTS.md](CONFLICTS.md)。

## 1. 目标与工作优先级

本项目的终点是**源码级复原**（文件、模块、函数边界与数据结构与原版 `libgraphwarrust.so` 对齐）。行为一致和画面像素一致是强有力的验证手段，而非最终目标。

当前任务优先级：

1. **P1 — 复原客户端控制器源码，并按已验收边界替换仿制 GDScript**：
   - 以 `client/src/screens/*.gd` 的业务职责定位原版同名 Rust 模块；具体实现取自原版指令、报文或真机帧。原版视图 `.tscn` / 小控件 `.gd` 保留；自建 Godot 适配属于 `_scaffold/`。不能由删减 GDScript 行数、Rust 模型存在或测试通过推导复原完成。
   - **玩家外观页，档案层已闭环（Wave 1 完成），下一步转宿主与场景接入（Wave 2）**：`GraphwarPlayerConfig` 全部 10 方法（含 `new 0x416350` / `load 0x4166b0` 的读盘与 `USERNAME -> USER -> "player"` OS 名字回退、`set_name` 内联于 `PlayerShowcase::on_text_change 0x4efd70`、`set_muted` 内联于 `toggle_mute 0x3b17c9`、三套外观 setter、`lock`/`unlock`、`save 0x417560`）已通过 110 条 Linux 机器码场景逐位验收（[16-client.md](16-client.md) §26.4，`fixtures/player_config_truth.jsonl`），分母外 `real-missing` 已降至 **`0/132`**，并已移除 `src/player_showcase.rs` 中多余的 `queue_redraw()`。**Wave 2 下一步：落地共享 `Rc<RefCell<GraphwarPlayerConfig>>` 的真实 Godot 宿主与原版场景接线，并通过客户端回归后再切换删除 `player_screen.gd` 对应业务段**；当前 `PlayerScreenHost` 仍仅含测试 Recorder，尚未删除任何玩家页 GDScript，C-19 保留未完成链路。
   - **战役控制器（Wave 1 完成，C-16/C-17 已闭环）**：`GraphwarCampaignControl` 全部 5 方法（`get_level_as_int`/`get_current_level`/`load_current_level`/`save_current_level`/`show_hide_campaign_levels`）已通过 91 条 Linux 机器码场景逐位验收（`tools/campaign_control_oracle.py --check`，`0x418820` 升档至 F1）。C-16（`0x9ba978 -> 0x8ab200` 为 `CanvasItem::set_visible`）与 C-17（仅改 `set_visible`、不碰 `BaseButton::set_disabled`、`0x4183b0` 唯一调用方 `0x3afdde` 无尾换行）均已逐位关闭。Wave 2 接通 `GraphwarCampaignControl` / `JoinLevelPopUp` 真实宿主（含 `level_10` 弹窗 `Some(4)` vs 对局 `Some(6)` 差异）后再替换 `client/src/screens/campaign.gd`。
   - **Wave 2A 基础控制面与对局/音频核心已落地**：
     - **基础层（`root-core`）**：C-18（`GraphwarAdSwitch` 改为 `Control`/`IControl`，`BASE_CLASSES 128/0`）与 C-09（`+0x1705 = Option<GraphwarGameState>`，niche `8=None`）已关闭；已补齐 `GraphwarNodes` 递归 DFS、`GraphwarButton` 原生 `+0x40` 回调表、活体 `GodotTextureLoader`（118/118 纹理，缺 `client/assets` 时零报错）、`GraphwarRootNode` 修正后的 15 屏表（`ConfirmPlayExitPopUp` + `ChatPopUp`）、`ShowAndDestroyAdView` 极性修复、叠加弹窗 `show_pop_up 0x3af700` 与全量 39+2 命令总线 `process_button_pressed`（`0x3b0830` 由 F3 升至 F1），`selftest` 同步更新至 `758/758 passed, missing=0`。
     - **对局/音频核心（`play-slice1`）**：`GraphwarPlayScreenControl` 已落地 `add_tie_icon 0x3d9000`、`update_end_game_pop_up 0x3da130`、144 B 有状态核与 4 段 `process 0x3dcbb0`（含 `TimerLabel` 5 空格、`ViewFunctionsLabel` 逆序读 `FunctionHistoryRecorder` 解决 C-07 UI 消费端、`PlayPauseButton`、`YButton`），`GraphwarAudioControl` 已落地 3 段 `process 0x4bfe10`（含 `humm` 斜率+高度调频 PCM 合成器）及 `GodotPlayScreenHost`/`GodotAudioControl` 接缝；全仓 `F1` 升至 **`349/527 (66.2%)`**（B 口径 **`81.9%`**，`M1_strict = 296/527 (56.2%)`，`impl_audit fake=0`）。
   - **Wave 2B 大厅/回放/设置屏控制器核已落地**：
     - **大厅与回放核（`lobby-replay-core`）**：`GraphwarLanVBox` 补齐 `"  {n}  "` 人数格式、`set_room_source(bool)`（仅源切换时清理行）与 5 步 `process`（`is_visible_in_tree()` 前无条件排空 join 通道）；`GraphwarLobbyControl` 补齐 `LobbyControlHost` 精确调用顺序；`GraphwarReplayScreenControl` 证伪并替换旧“后台线程+60 tick 游标”猜测，还原为**主线程每帧 1 条**列表加载器（`ReplayEntryInfo` 默认 `0x01030000`、UTC `"%Y-%m-%d %H:%M:%S"`、6 事件最新值与 `TurnLimitInfo` 覆盖）。
     - **房间设置核（`setup-core`，关闭 `0x4c5b50` 父绑定缺口）**：`GraphwarSetupControl::connect_entry_buttons`（`0x4c4c20`）证实 4 个玩家条目按钮闭包（含 `0x4c5b50` 换队）**直接压入 `GraphwarButton.callbacks`（`+0x40`），不走 Godot 信号**；同步落地 3 个 Godot 信号回调（含修正后的 `self.visibility_changed`）、7 个设置按钮原生 `+0x40` 闭包、3 态聊天图标、精确 `is_leader_local`（`0x4c2b90`）、`update_soldiers/name/rank` 与 9 段 `process`（`0x4d3180` 由 F2 升至 F1，解出 `user://local_ip.config` 崩溃金丝雀）。全仓 `F1` 升至 **`350/527 (66.4%)`**（B 口径 **`82.2%`**，`M1_strict = 310/527 = 58.8%`，`impl_audit` 类型不一致归 0、`fake=0`）。
   - **每段替换的准入条件**：原版函数/模块身份与证据等级明确；调用顺序、状态归属及本段必需依赖闭环；有原版外部真值验收，并通过客户端回归。依赖未知的分支保留当前实现及未知标记，转向另一个有证据的边界；不填猜测逻辑，也不宣布整屏完成。
   - **暂缓整屏切换（Wave 2B/3 场景挂载目标）**：将已验收的 Rust 宿主（`GodotPlayScreenHost` / `GodotAudioControl` / `GodotSetupSceneNodes` / `LanVBoxHost` / `ReplayScreenHost` / `PlayerScreenControl` / `CampaignControl` / `JoinLevelPopUp`）挂入真实 Godot 场景树并逐步切换 `client/src/screens/*.gd` 与 `client/src/audio/gw_audio.gd`；同步完成下游管理器接线（`manager-wiring`）。（原 `0x4c5b50` 换队闭包父绑定缺口已闭环。）
   - **远端事件分发（Wave 1 完成下行 `0x3e2830`）**：`GraphwarRemoteEventHandler::handle_server_remote_event`（Linux `0x3e2830` / arm64 `0x3e6df0` / Win RVA `0x19b180`，下行广播）74/74 判别值（41 显式 + 33 默认）已逐位复原并通过 133 条 Linux 机器码场景验收（`.reference/venv/bin/python tools/remote_dispatch_oracle.py --check`，`0x3e2830` 由 F3 升至 F1）；Wave 2 需补齐下游管理器方法签名缺口（GSM / FunctionManager / LifeManager / ObstacleManager / EventQueue）并迁出 `src/_scaffold/net_events_class.rs` 旧 30 变体 `WireEvent`。`handle_client_remote_event`（Linux `0x3dee00`，服务端处理上行请求）按迁移所需补齐权限/发布链。两侧入口矩阵见 `fixtures/remote_dispatch_entries.tsv`，复跑 `.reference/venv/bin/python tools/remote_dispatch_audit.py --check`。
   - F1 地址审计已清账（`fake=0`、`move=0`）；未据此消除真实源码缺口。函数边界与片段模型仍以 `fixtures/function_coverage.tsv` 的逐行判词为准。
2. **P2 — 补齐剩余函数边界与接线**：
   - `GraphwarTeamManager::get_most_empty_team` 与 `GraphwarTurnManager::get_turn_mode` 已恢复类型/方法真名，旧类型名仅作兼容别名；GSM 的部分同类型模型仍非完整原函数，详见 `fixtures/function_coverage.tsv` 的 F2 判词。
   - 22 个管理器槽位为 `20 wired / 2 layout / 0 assembled / 0 stub`；82 个模块已有覆盖；分母外经类型边界复核的真实缺失已降至 **`0/132`**（玩家档案 `new`/`load` 已补齐，`graphwar_player_config` 8/8；其余仅名字命中的条目仍非完整性证据）。Wave 2 仍须补齐真实 Godot 宿主与 GDScript 切换、下行分发所需的下游管理器方法签名（GSM `set_state`/`disconnection_reason`/`report_fired_function` `retain`、FunctionManager `corrected_function`/点列、`LifeManager` `death_tick`、`ObstacleManager` 待毁查询、`EventQueue` 载荷存储）、GSM 发布事件（tag 44 `EffectInfo`、tag 56 `EntityEffectInfo`）、`handle_tick` 第 ①③ 段及 FunctionManager 的发方向路径。
3. **P3 — 解决跨平台与机制冲突**：按 [CONFLICTS.md](CONFLICTS.md) 逐项补齐 Linux/Windows 联合指令对拍（重点是 C-01 `game.rs` 时序、C-03 Normal AI 复杂度、C-04 `[self+0x11d]` 写点）。
4. **P4 — 符号命名与手册证据补全**：179 个无真名可归属函数与 `docs/guide/` 剩余的推断/未知条目（需补真机样本或运行时观测，单纯重读反汇编收益极低）。

## 2. 环境与常用复算命令

本机外部依赖统一位于 `$PWD/.reference/`（已 gitignore），包含 `cargo-home`、`venv`、`godot`、`game`、`replays/gw2-replays-snapshot`、`steam`（含未 strip 的 Android 2.0.60 `.so`）、`windows`（Windows 2.0.60 `.dll`）与 `upstream`。

```bash
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target
export HOME=$PWD/.agent-work/fakehome

# 1. 单元测试与扩展测试（回归保护，非复原进度）
cargo test --offline
cargo test --offline --features gdext-bindings

# 2. 函数级与模块级覆盖率台账
python3 tools/function_coverage.py --stats
python3 tools/function_coverage.py --check
python3 tools/impl_audit.py --check
COVERAGE_MATRIX_UPSTREAM=$PWD/.reference/upstream \
COVERAGE_MATRIX_PYTHON=$PWD/.reference/venv/bin/python \
python3 tools/coverage_matrix.py --check
.reference/venv/bin/python tools/global_triage.py --denom-outside --check-ledger

# 3. 文档结构与引用检查
python3 tools/check_doc_refs.py
python3 tools/docsec.py check docs/06-verification.md
python3 tools/docsec.py check docs/16-client.md
python3 fixtures/guide_debt_recount.py --check

# 4. 三轴回放行为护栏（必须在冻结语料上运行，三条轴分开汇报）
R=.reference/replays/gw2-replays-snapshot/replays
cargo run --release --offline -q --example replay_attrib -- --dir $R --drive fire  --policy default --json .agent-work/f.jsonl
cargo run --release --offline -q --example replay_attrib -- --dir $R --drive batch --policy default --json .agent-work/b.jsonl
cargo run --release --offline -q --example batch_conv    -- --dir $R --policy strict --drive batch --json .agent-work/c.jsonl
python3 tools/bit_exact_attrib.py --json .agent-work/f.jsonl --axis fire --check-baseline

# 5. 客户端视觉帧对拍（回放流必须带 --seed-replays）
cargo build --offline --features gdext-bindings && cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/
Xvfb :99 -screen 0 1920x1160x24 -listen tcp -ac -nolisten unix &
for S in original ours; do
  python3 tools/frame_capture.py --side $S --flow replay --seed-replays \
    --stop-plan fixtures/frame_capture_freeze_plan.txt --out .agent-work/cap_$S --display-num 81
done
python3 tools/frame_diff.py --orig .agent-work/cap_original --mine .agent-work/cap_ours --screens replay_play,replay_end
```

## 3. 已验证关闭的方向（避免重复试错）

下列假设均已通过实验证伪或已有定论，后续无需再投入时间：

| 假设 / 方向 | 结论 | 关键证据 |
|---|---|---|
| “回放对不上是因为旧版本录制” | 否 | 当前版本新录的 bot-vs-bot 局出现完全相同的 1 ulp 偏差；unicorn 直调原版 `.so` 的输出与我方一致。 |
| “调整采样步长/精度/起点可突破 647/1080” | 否 | 扫描 29 组假设配置，最高仍为 647，无一修复；真因是 211 批回放文件自身字段互斥 + 210 批机制缺口。 |
| “修正常数打印-回代链路引入 1 ulp” | 否 | `corrected_function == function` 在 184/184 DiffEq 批中一致；常数 token 与真机印字 21/21 零 ulp 差。 |
| “1 ulp 出在 AI 开火路径” | 未复现（停查） | 实测 LAN+AI 对局中传入 `0x3c5f70` 的 `&Point` 等于 `start_x`（3/3，0 ulp）；打印级判据无判别力。 |
| “重叠/串发导致整批命中崩溃” | 否 | 89 发交叉命中 0/178；真因是同批更早爆炸的洞已写入掩膜且 `end_x` 早一个采样点。 |
| “为结构指纹补充间接调用图/调权可破 80%” | 否（边际为 0） | 间接调用边将单特征判别力提至 +0.696，但叠加后留出半未涨（78.2→77.0）；3,000 组网格搜索仅比 24 组多 3 例。瓶颈是缺少锚点而非特征权重。 |
| “用调用图角色推断或全局序列对齐定名” | 否 | 角色推断正对照 40.5% 低于基线 44.3%；全局序列对齐仅 4/344 (1.16%)。顺序轴仅在近孪生族内有效（84%），可与结构指纹互补。 |
| “换证据类型（crash 栈 / 关卡表 / 截图）突破命名瓶颈” | 否 | crash 栈构建无符号；关卡表覆盖率极度偏斜仅能作锚；仓库无通用标注帧。 |
| “视觉三屏差异来自引擎版本或部署形态” | 否 | 2×2 因子对照中仅换引擎或部署形态均为 0 px 差异，差异完全来自我方 UI 实现。 |
| “原版弹道用 `draw_*` 绘图原语绘制” | 否 | 弹道通过 `Line2D::add_point`（GOT `0x9bbf98`，唯一引用 `0x498f6e`）逐点追加，线宽 `f32 = 0.125`。 |
| “回放播放时钟是浮点累加器” | 否 | 时基为 `GraphwarTickHandler`，每 tick 精确加 `16,666,666 ns`，暂停状态以 `nanos == 1e9` 表示。 |
| “掩膜每帧重建 / 持有者未知” | 否 | 由 `GraphwarObstacleManager` 偏移 `+0x18` 的 `Arc<Mutex<...>>` 持有（长度 `600,000`），仅开局建一次，随后按事件增量更新。 |
| “段位算法位于客户端” | 否（服务端侧） | `rank_manager` 4 个函数算术指令为 0，所有写入均来自网络收包。 |

## 4. 两把验证尺子

区分以下两种验证口径，避免将离线回放天花板误解为源码复原上限：

1. **单元级机器码对拍**（我方提供输入，直接用 unicorn 运行原版机器码比对输出）：没有理论天花板。目前求值器 372/372、采样器 224 条夹具（Normal/ODE 各 112 条）均已实现逐位相等。
2. **离线回放端到端复现**（从历史回放文件反推输入）：受限于回放文件自身的 3 位小数修正常数、`end_x` 与 `pos_x` 双读点互斥以及随机/时钟因素，离线口径硬上界为 `869/1080 (80.5%)`。改用真机运行时抓取全精度输入可大幅抬高该上限，代价是每次仅覆盖单次运行。

> **红线**：运行时抓到的真机数据只能作为双方的**共同输入**来比对输出，严禁把抓到的原版输出直接塞回计算过程充当断言。

## 5. 开发与合并常见陷阱

1. **地址空间**：仓库文档与工具输出一律使用 **ELF vaddr（= RVA）**，frida 下断为 `base + RVA`；只有 Ghidra/REA 反编译文本中的 `FUN_` / `_DAT_` 地址需加 `0x100000`。
2. **函数指针与 GOT 槽**：gdext 引擎调用与大量回调走 GOT 槽间接调用（`call *0x…(%rip)`），仅扫 `call rel32` 会严重漏报。凡给出“零调用/无写入者”的负结论，必须先用已知阳性槽（如 `0x9bac98`）验证扫描器有效。
3. **静默不生效的三处陷阱**：
   - 增删 `.gd` / `.gdextension` 后未执行 `godot --headless --path client --import`；
   - `cargo build` 后未将新的 `libgw2_rebuild.so` 复制覆盖到 `client/`；
   - 仓库根残留旧的 `target/debug/examples/serve_match`。
4. **worktree 隔离**：每棵 worktree 必须使用独立的 `CARGO_TARGET_DIR`，共用会导致增量编译静默跳过或测试计数漂移。
5. **四份派生台账随 `src/` 同步更新**：修改 `src/` 后必须在同分支重跑 `coverage_matrix.py`、`function_coverage.py` 与 `global_triage.py --denom-outside` 与 `impl_audit.py`，勿手动编辑派生文件。
6. **避免注释写裸地址导致假抬**：`function_coverage.py` 会抓取源码注释里的裸地址作为 `pin=addr` 锚点，记录证据时应写清函数名与夹具行号，并在改完后检查生成物 diff。
7. **冻结语料只读**：`.reference/replays/gw2-replays-snapshot/replays`（401 份回放 + `MANIFEST.tsv` + `SHA256SUMS`）严禁混入新样本；新录制样本统一另放临时目录。
8. **临时产物与 `/tmp`**：`.agent-work/` 为可丢弃临时工作区，文档中不得引用其中的路径作为长期证据；跨命令文件不要放在逐命令隔离的 `/tmp`。
9. **提交前校验**：修改 `src/` 后需同步重跑四份派生台账与文档引用校验，确保无悬空引用与未同步台账（详见 `AGENTS.md` §5）。
