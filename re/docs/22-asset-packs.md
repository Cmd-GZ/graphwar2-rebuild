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
- **路线 A（原版 2.0.60 直通）** 先核对 PCK 内部的 MD5，再对照 `rsc/MANIFEST.tsv` 的 692 个路径、大小与 SHA-256。工具原样复制 `.ctex`、`.fontdata` 和 `button_font.res`，并解码 10 个音频。〔逐位〕完整性校验只覆盖这些资源及项目设置。帧差还受运行时和渲染器影响，需另行采样。仅显式传入 `--also-dump-rsc` 才写入 `rsc/`。
- **路线 B（自定义资源包 / 叠加 / 占位模式）**：由 `re/tools/asset_pack.py` 校验槽位与文件头，通过本机 Godot 4.7 (`--headless --import`) 将创作者提供的标准图片与字体原生编译为 `.ctex` / `.fontdata` / `button_font.res`，并对音频做格式规范化，落盘到与路线 A 完全相同的路径。**无需手搓 `.ctex`/`.fontdata`/`.gdc`，无需修改 `src/*.rs` 或跟踪的 `client/*.import` 映射。**

直接用 `bash client/run.sh assets` 或 `build_support/extract_assets.py` 编译自定义资源时，`--godot` 优先于 `GODOT`。可以给出可执行文件、`PATH` 中的命令名或 macOS 的 `Godot.app`。例如 `--godot ./godot` 固定使用当前目录的程序。指定的程序缺失、启动失败或版本不属于 4.7 时，编译停止并说明原因。两项都未指定时才自动探测，若没有可用程序会列出已查到的不兼容版本。一键构建仍固定使用 Godot 4.7.2 stable。

---

## 2. `GW2 Asset Pack v1` 目录规范

资源包可以是普通目录或 `.zip` 压缩包。ZIP 可多一层外包装目录。工具忽略 `__MACOSX/` 与点文件，跳过未识别的文件，拒绝重复路径、绝对路径和链接。单文件上限为 64 MiB，总计 512 MiB。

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
│   └── ...                    # [可选] 备用字体见 §3.2
└── sounds/               # 支持 .mp3 / .wav / .ogg
    ├── explosion.mp3          # [必需] 爆炸音效（.wav/.ogg 需本机 ffmpeg 自动转 .mp3）
    ├── squash.mp3             # [必需] 士兵阵亡音效
    ├── spark.mp3              # [必需] 火花/灰烬音效
    ├── pop.mp3                # [必需] 士兵出现音效
    ├── unpop.mp3              # [必需] 实体移除音效
    ├── humm.wav               # [必需] 轨迹持续嗡鸣（16-bit 单声道 16 kHz PCM WAV）
    └── ...                    # [可选] 其余 4 项见 §3.3
```

### 2.1 `pack.json` 结构

```json
{
  "format": "gw2-asset-pack/v1",
  "name": "My GW2 Custom Pack",
  "version": "1.0.0",
  "author": "Author Name",
  "license": "Unspecified",
  "description": "Custom replacement art, fonts, and audio for Graphwar II."
}
```

- 若存在 `format` 字段，必须严格等于 `"gw2-asset-pack/v1"`。
- `license` 记录创作者声明。初始化模板留为 `Unspecified`。分享前请逐项确认素材和字体的授权范围。
- `--export-pack` 与 `--init-pack` 会额外写入 `slots` 参考索引（列出每个槽位的原版参考尺寸与 `required` 标记），仅供创作者查阅，运行时不要求手写。

---

## 3. 全量资源槽位分类与格式规则

〔观测〕`re/tools/asset_pack.py` 的 142 个贴图槽位和两个必需字体对应 `client/` 下的 144 份 `.import` 存根。`client/button_font.tres.remap` 另指向派生资源 `button_font.res`。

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

> 创作者未提供 `faces/reference` 或 `skins/reference` 时，工具会为相应的导入路径补一张透明 `512 × 512` 贴图。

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

`--export-pack` 和 `--init-pack` 只接受空目录、新目录或尚不存在的 ZIP 路径，避免覆盖原始安装包和已经编辑的素材。导出原版字体需要 Python 3.14 的 `compression.zstd`、`zstandard` 模块或 `zstd` 命令之一。

```bash
# 从正版 2.0.60 导出一份标准 GW2 Asset Pack v1（纯本地参考模板，严禁再分发或提交入库）
# 实测 142/142 原版 .ctex 为 GST2+WebP，5/5 原版 .fontdata 为 RSCC(Zstd) 内嵌原始 TTF〔观测〕
python3 re/tools/extract_assets.py --pck /path/to/Graphwar.pck --export-pack /path/to/gw2-ref-pack
python3 re/tools/extract_assets.py --pck /path/to/Graphwar.pck --export-pack /path/to/gw2-min.zip --required-only

# 默认生成占位 SVG 与音频模板。加 --empty 只生成 pack.json 和 README.txt
python3 re/tools/extract_assets.py --init-pack /path/to/my-starter-pack

# 仅静态校验包结构、文件头与槽位完整性，不触发 Godot 编译（叠加包可加 --partial）
python3 re/tools/extract_assets.py --validate-pack /path/to/my-pack
python3 re/tools/extract_assets.py --validate-pack /path/to/skin-patch --partial
```

### 4.3 独立试玩构建（`./build.sh` 与 `build.cmd`）

`re/tools/build_client.py` 可识别原版包、自定义目录和 ZIP。Windows 在命令行中将 `./build.sh` 换成 `build.cmd` 即可。

```bash
./build.sh /path/to/Graphwar.pck
./build.sh /path/to/my-pack.zip
./build.sh --pack /path/to/my-pack --fill-missing
./build.sh /path/to/Graphwar.pck --overlay /path/to/my-overlay
./build.sh --fill-missing --build-only
```

---

## 5. 落盘完整性校验机制

- **路线 A 产物**：保持原有严格 2.0.60 校验（`MANIFEST.tsv` 148 项、`AUDIO_MANIFEST.tsv` 10 项、`original_project_settings.json` 各自锁定原版 SHA-256，不写 `ASSET_PACK.json`）。
- **路线 B、`--overlay` 和 `--fill-missing`** 另写 `ASSET_PACK.json`（`format = "gw2-asset-pack-staged/v1"`）。复用本地缓存前，`verify_client()` 会核对两份清单和项目设置摘要、槽位名称和计数、各文件的大小、SHA-256 和文件头，以及 `sounds/humm.wav` 的 `16-bit mono 16 kHz PCM` 格式。重复行和额外路径会使校验失败。只有全部通过后才复制清单内的文件和元数据。
- 两条路线都由构建器把六个必需音频槽位从工程内的 `assets/sounds/` 复制到运行目录 `sounds/`。可选音频仍随缓存校验。`.gdignore` 与 `humm.wav.import` 由构建器生成，制作资源包时只需提供槽位文件。

自定义摘要由本地工具生成，可检测文件损坏，不能证明来源。`--check --strict-original` 按路线 A 的固定摘要核对内容。`--validate-pack` 只检查输入包，实际导入与主场景加载仍须通过构建验证。
