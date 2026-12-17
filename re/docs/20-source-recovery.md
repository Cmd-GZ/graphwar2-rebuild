# 20 · 原版文本源码面回收（`.gd` / `.tscn` / `.tres`）

本篇记录从 `Graphwar.pck` 中回收原始文本源码（`recovered-src/`）的完整方法、校验结果、`.gdc` 字节码格式，以及从中提取的 UI 布局常量表。

- `Graphwar.pck` 解包与媒体资产见 [`17-resources.md`](17-resources.md)
- Rust 模块全量地图（82 个模块）见 [`02-module-map.md`](02-module-map.md)
- 界面台账与控制器规格见 [`16-client.md`](16-client.md)

---

## 1. 回收总览

`Graphwar.pck` 共 692 个文件，其中 **160 个原为文本源码（100% 回收成功，0 失败）**，另有 532 个为非源码二进制产物或元数据（167 `.ctex`、7 `.fontdata`、11 音频、1 `.png`、184 `.import`、158 `.remap`、4 编辑器缓存/配置）〔观测〕：

| 类别 | 输入 | 输出（`recovered-src/`） | 成功率 | 验证级别 |
|---|---|---|---:|---|
| GDScript | 105 `.gdc` | 105 `.gd`（4,210 行 / 90,648 B） | 105/105 | **逐位**（`re/tools/gdc_verify_source.py` 逐 token 对拍） |
| 场景 | 31 `.scn`（25 游戏 + 6 AdMob） | 31 `.tscn`（215,575 B） | 31/31 | **观测**（Godot `SceneState` 往返全等） |
| 资源 | 22 `.res` | 22 `.tres`（17.48 MB，含 5 个内嵌字形图集的主题） | 22/22 | **观测**（属性表往返全等） |
| 工程配置 | `project.binary`（ECFG，1,346 B） | `project.godot`（21 项设置） | 1/1 | **观测**（1,346/1,346 B 全解，type 34 = `PackedStringArray`） |
| 扩展声明 | `Graphwar.gdextension` | 原样文本 | 1/1 | **观测**（逐字节相同） |

注：158 个 `.remap` 文件精确一一映射为 `105 .gd + 31 .tscn + 22 .tres`，提供全部原始作者路径〔观测〕。

**关键架构结论**：105 个 `.gd` 脚本全部为布局自适应小控件或 AdMob/IAP 插件门面（`MarginContainer` 20、`MobileSingletonPlugin` 8、`HBoxContainer` 8、`Control` 6 等），**不含任何屏幕控制器或玩法逻辑**；25 个游戏 `.tscn` 含 **0 条** `[connection]` 节点信号连接，所有游戏流程与事件连接均在 Rust 代码与 `.gd` 的 `connect()` 中完成〔观测〕。

---

## 2. 回收方法与已知有损项

1. **`.gdc` → `.gd`**：使用 GDRE Tools v2.7.4（`--recover --scripts-only --bytecode=4.5.0`，字节码版本 101）按原目录树恢复（避免 `addons/admob/` 下同名 `MobileAds.gdc` 互相覆盖），再用 `re/tools/gdc_verify_source.py` 将恢复出的 `.gd` 重新词法化并与 `.gdc` token 流逐项比对，结果 **105/105 逐 token 一致**〔逐位〕。空白行、注释与负号空格排版在 `.gdc` 中原本就不存在。
2. **`.scn`/`.res` → `.tscn`/`.tres`**：在完整解包的 staging 工程中逐文件启动独立 Godot 4.7.2 headless 进程执行 `ResourceLoader.load()` → `ResourceSaver.save()`，再对比加载后的 `SceneState` / `PROPERTY_USAGE_STORAGE` 属性表，**53/53 全等**〔观测〕。
   - **唯一已知损失**：32 个场景/资源中 `ext_resource` 的 `uid=` 属性未保留，因包内 `uid_cache.bin` 仅登记了 108 条（不含 `.tscn`/`.tres`），Godot 加载时本来就回退到文本路径。
   - **5 个大 `.tres`**：`game_menu_icon_theme.tres`（6.08 MB）、`button_font.tres`（3.72 MB）、`campaign_button_theme_2.tres`（2.56 MB）、`campaign_hidden_button_theme.tres`（2.56 MB）、`campaign_spacer_theme.tres`（2.54 MB）内嵌了 `LumAlpha8` 字形图集的 `PackedByteArray`。
3. **非源码资产**：149 `.svg` / 17 `.png` / 1 `.jpeg` / 7 `.ttf` / 9 音频源文件在导出时已被剥离，包内仅留 `.ctex` / `.fontdata` / 导入流，无法从 `.ctex` 无损逆推原始 `.svg`。

---

## 3. `.gdc` 字节码格式（版本 101）

`re/tools/gdc_disasm.py` 对全部 105 个 `.gdc` 解析至最后一字节（0 残留，共 2,200 标识符、546 常量、14,075 token）〔观测〕：

- **容器**：`"GDSC"` + `u32 version(101)` + `u32 uncompressed_len` + zstd 帧。
- **Payload 结构**（小端）：
  - 4 个计数：`identifier_count`、`constant_count`、`line_count`、`token_count`；
  - `identifiers`：`u32 len` + `len × u32`（每个码点与 `0xb6b6b6b6` 异或，含非 ASCII 如 U+2009）；
  - `constants`：Godot Variant（`u32 type | (flags << 16)`；`type=2` int、`type=3` float32/float64 依 `flags&1` 区分、`type=4/21` String/StringName 4 字节对齐）；
  - `lines` / `columns`：各 `line_count` 组 `(first_token_index, line / col+1)`；
  - `tokens`：每条 8 字节 `(type | operand<<8, source_line)`，仅 `129`（`@注解`）、`130`（标识符）、`131`（常量）使用 `operand`。

---

## 4. UI 布局助手常量表

全部非插件脚本（52 个）中，38 个含字号/尺寸公式（其余为行为脚本、空壳或广告/IAP 桥）〔观测〕：

### 4.1 响应式字号公式（28 处 `font_size = width / N`）

除 `PlayerTabContainer` 使用 `DisplayServer.get_display_safe_area().size` 外，其余 27 处均使用 `get_viewport_rect().size.x`：

| 除数 `N` | 适用脚本 |
|---:|---|
| 8 | `TitleSize` |
| 10 | `ViewFunctionsLabel` |
| 15 | `CampaingButtonSize`、`CampaingLevelsButtons` |
| 20 | `TurnLimitText` |
| 30 | `PlayerTabContainer`、`ExitButtonContainer`、`LanLobbyTitle`、`LevelTitleLabel`、`MainMenuButtonResize`、`RoomName`、`TimerContainer`、`UnlockButtonSize`、`ButtonGrid`、`HBoxContainer`、`ExtraOptionsHBox`、`FireContainer`、`LobbyButtonContainer` |
| 40 | `GameNameContainer`、`GameSetupPlayerEntry`、`IpPopUpMargin`、`LanLobbyFontResize`、`LevelDescriptionScrollContainer` |
| 50 | `ChatContainer` |
| 60 | `FxContainer`、`OffsetContainer`、`VersionLabel` |

### 4.2 尺寸与边距关键表达式

| 脚本 | 规则 / 常量 |
|---|---|
| `ButtonGrid` / `HBoxContainer` / `ExtraOptionsHBox` / `ViewFunctionsLabel` | `desired_size = Vector2(w * 0.15 / 3.0, w * 0.15 / 3.0)`（后两者另含 `plane_container.size.x / 1.66667`） |
| `ExtraOptionPad` / `ViewFunctionPad` | `minimum_y = plane_container.size.x / 1.66667` |
| `FireContainer` / `OffsetContainer` / `OffsetLabel` / `LobbyButtonContainer` / `GameNameContainer` | 宽度比例依次为 `0.07` / `0.09` / `0.12` / `0.20` / `0.24` |
| `ShopButtonsSize` | `minimum_size = (safe_area.size.x / 2 - 50) / 3` |
| `ShowcaseMarginContainer` / `IpPopUpMargin` | 固定边距 `5 px` / `10 px` |
| `SoldierIconMarginContainer` / `HBoxVictoryIcon` | 负边距 `-w / 100` / 负间距 `-w / 10` |
| `MarginContainer` / `MarginContainerPopUpBack` | 动态对齐 `DisplayServer.get_display_safe_area()`（无数字常量） |

---

## 5. 复现命令

```bash
python3 re/tools/pck_extract.py --verify
$PWD/.reference/venv/bin/python re/tools/gdc_disasm.py --all
$PWD/.reference/venv/bin/python re/tools/gdc_verify_source.py
$PWD/.reference/venv/bin/python re/tools/tscn_inventory.py
```
