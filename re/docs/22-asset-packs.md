# 22 · `GW2 Asset Pack v1` 资源包规范与双路线构建流程

本篇定义面向美术/音频创作者的 **`GW2 Asset Pack v1`** 标准格式，以及统一资源准备工具的 **路线 A（原版 2.0.60 直通）** 与 **路线 B（自定义资源包编译）**。

- 原版 PCK v4 结构与音频解码细节见 [`17-resources.md`](17-resources.md)
- 一键试玩与 GDExtension 构建流程见 [`18-build.md`](18-build.md) 与 [`client/README.md`](../../client/README.md)

---

## 1. 设计原则与三层物理隔离

仓库严格不收录任何受版权保护的原版美术、字体或音频文件。资产流水线按职责分为三层，默认解耦：

| 层级 | 目录 / 载体 | 职责 | 写入工具 |
|---|---|---|---|
| **原始逆向解包层** | `rsc/`（已 gitignore，仅 `MANIFEST.tsv` 入库） | 完整保存原版 2.0.60 的 692 个原始文件（含 `.gdc`/`.scn`/AdMob 插件），专供逆向分析与摘要核对 | `re/tools/pck_extract.py`（或在路线 A 显式加 `--also-dump-rsc`） |
| **标准交换格式层** | **`GW2 Asset Pack v1`**（目录或 `.zip`） | 创作者可读可编辑的标准媒体包（`.svg`/`.png`/`.webp` + `.ttf`/`.otf` + `.mp3`/`.wav`/`.ogg` + `pack.json`），零 Godot 内部容器 | 手工创作 / `--init-pack` / `--export-pack` |
| **客户端运行时层** | `client/assets/`（开发端）与 `.gw2-build/client/assets/`（独立试玩端，均已 gitignore） | 最终供 Godot 4.7 加载的 `.ctex`/`.fontdata`/`button_font.res`/音频与完整性清单 | `re/tools/extract_assets.py`（`client/run.sh assets`）与 `re/tools/build_client.py`（`./build.sh` / `build.cmd`） |

**两条路线共用统一底层：**
- **路线 A（原版 2.0.60 直通）**：复用 `re/tools/pck_extract.py` 校验 `rsc/MANIFEST.tsv`（692 条 MD5 + SHA-256），原样直通 `.ctex`/`.fontdata`/`button_font.res` 并解码 10 个音频。不经过二次重编码，保持与原版 2.0.60 的逐帧 `0 px` 基线；未显式传入 `--also-dump-rsc` 时不会改动 `rsc/`。
- **路线 B（自定义资源包 / 叠加 / 占位模式）**：由 `re/tools/asset_pack.py` 校验槽位与文件头，通过本机 Godot 4.7 (`--headless --import`) 将创作者提供的标准图片与字体原生编译为 `.ctex` / `.fontdata` / `button_font.res`，并对音频做格式规范化，落盘到与路线 A 完全相同的路径。**无需手搓 `.ctex`/`.fontdata`/`.gdc`，无需修改 `src/*.rs` 或跟踪的 `client/*.import` 映射。**

---

## 2. `GW2 Asset Pack v1` 目录规范

资源包可以是普通目录，也可以是 `.zip` 压缩包（允许单层顶层目录包装，加载时自动剥离，忽略 `__MACOSX/` 与点文件）：

```text
my-pack/                  # 或 my-pack.zip
├── pack.json             # 包元数据（完整包推荐提供；局部 --overlay 可省略）
├── textures/             # 支持 .svg / .png / .webp（同一槽位禁止多个扩展名并存）
│   ├── basic_soldier.svg # 或 .png / .webp
│   ├── return.png
│   ├── skins/
│   │   ├── red.svg
│   │   └── ...           # 共 25 个槽位（含可选 skins/reference）
│   ├── faces/
│   │   ├── regular_eyes.svg
│   │   ├── no_face.png   # 应为透明图
│   │   └── ...           # 共 18 个槽位（含可选 faces/reference）
│   ├── hats/
│   │   ├── crown.webp
│   │   ├── no_hat.png    # 应为透明图
│   │   └── ...           # 共 28 个槽位
│   └── ranks/
│       ├── rank_0.svg
│       └── ...           # rank_0 .. rank_21，共 22 个槽位
├── fonts/                # 支持 .ttf / .otf
│   ├── ComicRelief-Bold.ttf   # [必需] 主界面、按钮与标签粗体
│   ├── EraserRegular.ttf      # [必需] 标题与粉笔手写风字体
│   ├── button_font.ttf        # [可选] 单独覆写 button_font.res（默认复用 ComicRelief-Bold）
│   ├── ComicRelief.ttf        # [可选] 原版遗留备用字体
│   ├── CrayonLibre.ttf        # [可选] 原版遗留备用字体
│   └── EraserDust.ttf         # [可选] 原版遗留备用字体
└── sounds/               # 支持 .mp3 / .wav / .ogg
    ├── explosion.mp3          # [必需] 爆炸音效（.wav/.ogg 需本机 ffmpeg 自动转 .mp3）
    ├── squash.mp3             # [必需] 士兵阵亡音效
    ├── spark.mp3              # [必需] 火花/灰烬音效
    ├── pop.mp3                # [必需] 士兵出现音效
    ├── unpop.mp3              # [必需] 实体移除音效
    ├── humm.wav               # [必需] 轨迹持续嗡鸣（16-bit 单声道 16 kHz PCM WAV）
    ├── tear.mp3               # [可选] 原版孤儿音频
    ├── humm_2.wav             # [可选] 原版孤儿音频
    ├── humm_b.wav             # [可选] 原版孤儿音频
    └── shepard_2.wav          # [可选] 原版孤儿音频
```

### 2.1 `pack.json` 结构

```json
{
  "format": "gw2-asset-pack/v1",
  "name": "My GW2 Custom Pack",
  "version": "1.0.0",
  "author": "Author Name",
  "license": "CC-BY-4.0",
  "description": "Custom replacement art, fonts, and audio for Graphwar II."
}
```

- 若存在 `format` 字段，必须严格等于 `"gw2-asset-pack/v1"`。
- `--export-pack` 与 `--init-pack` 会额外写入 `slots` 参考索引（列出每个槽位的原版参考尺寸与 `required` 标记），仅供创作者查阅，运行时不要求手写。

---

## 3. 全量资源槽位分类与格式规则

仓库中 `re/tools/asset_pack.py` 维护唯一槽位注册表，与 `client/` 下 144 份 `.import` 存根和 `client/button_font.tres.remap` 逐条对应〔观测〕：

### 3.1 贴图槽位（共 142 项：140 必需 + 2 可选）

| 分组 | 数量 | 参考尺寸 | 槽位说明 |
|---|---:|---|---|
| 根目录通用 UI 图标 | 45 | `128 × 128` | `add_bot_option`, `arrow_left`, `arrow_left_bar`, `arrow_right`, `arrow_right_bar`, `axis_option_0..3`, `basic_soldier`, `delete_left`, `delete_right`, `dx_dy_option`, `empty_soldier`, `fx_option`, `hide_extra_buttons`, `hide_names`, `lock`, `minus`, `mute`, `no_chat`, `no_chat_new_chat`, `pause_option`, `play_option`, `plus`, `return`, `show_extra_buttons`, `skip_backward_option`, `skip_forward_option`, `turn_1m/2m/30s/3m/5m/inf`, `turns_sequential`, `turns_simultaneous`, `unlock`, `unmute`, `view_all_functions`, `view_chat`, `view_names`, `view_recent_functions`, `view_single_function`, `x` |
| 根目录大尺寸图标 | 1 | `512 × 512` | `empty_set` |
| 根目录分享按钮 | 3 | `256 × 110` | `share_screenshot`, `share_summary`, `share_video` |
| `ranks/` 段位图标 | 22 | `128 × 128` | `ranks/rank_0` .. `ranks/rank_21` |
| `skins/` 士兵皮肤 | 25 | `512 × 512` | 24 项必需 + 1 项可选参考模板 `skins/reference` |
| `faces/` 表情贴图 | 18 | `512 × 512`（`faces/no_face` 为 `128 × 128`） | 17 项必需（`faces/no_face` 应为透明）+ 1 项可选参考模板 `faces/reference` |
| `hats/` 帽子与发型 | 28 | `512 × 512` | 28 项必需（`hats/no_hat` 应为透明） |

> 创作者未提供 `faces/reference` 或 `skins/reference` 时，工具会自动补一张透明 `512 × 512` 贴图，确保 Godot 扫描 `client/**/*.svg.import` 时零告警。

### 3.2 字体槽位（共 6 项：2 必需 + 4 可选）

- **必需（2 项）**：`fonts/ComicRelief-Bold.(ttf|otf)`、`fonts/EraserRegular.(ttf|otf)`。
- **可选（4 项）**：`fonts/button_font.(ttf|otf)`（不提供时自动由 `ComicRelief-Bold` 生成 `button_font.res`）；`ComicRelief`、`CrayonLibre`、`EraserDust`（原版包遗留但主场景未直接引用的备用字体，包内存在即导入，缺失不报错）。

### 3.3 音频槽位（共 10 项：6 必需 + 4 可选）

- **5 条事件音效（必需）**：`explosion`、`squash`、`spark`、`pop`、`unpop`。
  - 原版与客户端均通过 Godot `ResourceLoader` 加载 `.mp3`。推荐直接提供 `.mp3`；若提供 `.wav` 或 `.ogg`，本机装有 `ffmpeg` 时会自动转码为 `.mp3`。
- **`sounds/humm.wav`（必需）**：
  - 客户端 Rust 侧直接读取原始字节并交由 `hound` 解码，按 `16000 Hz` 推送给 `AudioStreamGenerator`〔观测〕，最终落盘必须为 **16-bit signed mono 16,000 Hz PCM WAV**。
  - 若创作者提供了其他采样率/声道/位深（8/16/24/32-bit）的无压缩 PCM WAV，工具内置纯 Python 标准库重采样器会自动转换为 16-bit 单声道 16 kHz PCM WAV；若输入为 `.mp3`/`.ogg`/压缩 WAV，则调用 `ffmpeg` 转码。
- **4 条游戏内孤儿音频（可选）**：`tear.mp3`、`humm_2.wav`、`humm_b.wav`、`shepard_2.wav`。创作者可不提供；若提供则正常收录。
- **明确排除项**：原版 PCK 中位于 `addons/admob/` 下的第三方广告插件示例素材（如 `music.ogg`、`arial.ttf`、`orange_juice_2_0.ttf`）在客户端零引用，不纳入 `GW2 Asset Pack v1` 规范，也不会被 `--export-pack` 导出。

---

## 4. 常用命令速查

### 4.1 资产准备脚本（开发端 `client/assets/`）

`bash client/run.sh assets ...` 直接转发参数给 `re/tools/extract_assets.py`：

```bash
# 路线 A：原版 2.0.60 直通（默认不写 rsc/；加 --also-dump-rsc 可同步解包 692 个原始文件到 rsc/）
python3 re/tools/extract_assets.py --pck /path/to/Graphwar.pck
python3 re/tools/extract_assets.py --exe /path/to/Graphwar.exe --also-dump-rsc

# 路线 B：完整自定义 GW2 Asset Pack v1（支持目录或 .zip）
python3 re/tools/extract_assets.py --pack /path/to/my-pack.zip

# 增量叠加：在原版或自定义底包之上只替换部分贴图/字体/音频（边画边测）
python3 re/tools/extract_assets.py --pck /path/to/Graphwar.pck --overlay /path/to/skin-patch

# 零原版素材占位试跑：自动生成程序化 SVG 占位图、占位音频并选用本机系统字体
python3 re/tools/extract_assets.py --fill-missing
python3 re/tools/extract_assets.py --pack /path/to/wip-pack --fill-missing --fallback-font /path/to/Font.ttf

# 校验已准备目录（同时兼容原版 2.0.60 与自定义包；加 --strict-original 强制只认原版 2.0.60）
python3 re/tools/extract_assets.py --check
python3 re/tools/extract_assets.py --check --strict-original
```

### 4.2 创作者工具命令（导出参考包 / 初始化空白包 / 静态校验）

```bash
# 从正版 2.0.60 导出一份标准 GW2 Asset Pack v1（纯本地参考模板，严禁再分发或提交入库）
# 实测 142/142 原版 .ctex 为 GST2+WebP，5/5 原版 .fontdata 为 RSCC(Zstd) 内嵌原始 TTF〔观测〕
python3 re/tools/extract_assets.py --pck /path/to/Graphwar.pck --export-pack /path/to/gw2-ref-pack
python3 re/tools/extract_assets.py --pck /path/to/Graphwar.pck --export-pack /path/to/gw2-min.zip --required-only

# 生成 100% 零版权素材的创作者脚手架（带精确尺寸的占位 SVG 与音频模板；加 --empty 只生成 pack.json）
python3 re/tools/extract_assets.py --init-pack /path/to/my-starter-pack

# 仅静态校验包结构、文件头与槽位完整性，不触发 Godot 编译（叠加包可加 --partial）
python3 re/tools/extract_assets.py --validate-pack /path/to/my-pack
python3 re/tools/extract_assets.py --validate-pack /path/to/skin-patch --partial
```

### 4.3 独立试玩构建（`./build.sh` 与 `build.cmd`）

`re/tools/build_client.py` 与上述路线完全共用核心逻辑，且能自动识别目录或含 `pack.json`/`textures/`/`fonts/`/`sounds/` 的 `.zip`：

```bash
# 路线 A：原版 2.0.60 构建
./build.sh /path/to/Graphwar.pck

# 路线 B：直接传入自定义资源包目录或 .zip（自动识别，也可显式写 --pack）
./build.sh /path/to/my-pack.zip
./build.sh --pack /path/to/my-pack --fill-missing

# 叠加模式：在原版之上叠加自定义皮肤/音效补丁
./build.sh /path/to/Graphwar.pck --overlay /path/to/my-overlay

# 零原版素材占位构建
./build.sh --fill-missing --build-only
```

---

## 5. 落盘完整性校验机制

- **路线 A 产物**：保持原有严格 2.0.60 校验（`MANIFEST.tsv` 148 项、`AUDIO_MANIFEST.tsv` 10 项、`original_project_settings.json` 各自锁定原版 SHA-256，不写 `ASSET_PACK.json`）。
- **路线 B / `--overlay` / `--fill-missing` 产物**：额外写入 `ASSET_PACK.json`（`format = "gw2-asset-pack-staged/v1"`），记录两份清单与项目设置的 SHA-256 及来源模式。`verify_client()` 会校验清单与每个落盘文件的大小及 SHA-256、核对全部必需槽位齐全、并复检 `sounds/humm.wav` 的 `16-bit mono 16 kHz PCM` 格式；调用 `--strict-original` 时一律拒绝自定义包。
