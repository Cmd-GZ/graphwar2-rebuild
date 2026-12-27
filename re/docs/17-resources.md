# 17 · 游戏资源（`rsc/`）与音频系统

本篇记录 `Graphwar.pck`（PCK v4）的包格式与文件构成、音频资产的完整性校验结果，以及 `GraphwarAudioControl`的播放链路、音量常量与事件映射。

- 客户端播放层见 [`16-client.md` §88](16-client.md)
- 自定义美术/字体/音频资源包规范与双路线提取见 [`22-asset-packs.md`](22-asset-packs.md)
- 文本源码（`.gd` / `.tscn` / `.tres`）回收见 [`20-source-recovery.md`](20-source-recovery.md)
- 地址统一为 **ELF vaddr**（Ghidra 地址 = ELF vaddr + `0x100000`）。

---

## 1. PCK v4 解包与资源构成

游戏资源不随仓库分发。`rsc/` 仅跟踪 `MANIFEST.tsv`，原始工件留在本地。玩家请使用[一键构建](../../client/README.md)。下列开发命令分别用于全量解包、准备开发用客户端和复核本地资源。

```bash
python3 re/tools/pck_extract.py --pck /path/to/Graphwar.pck --verify
python3 re/tools/extract_assets.py --exe /path/to/Graphwar.exe
python3 re/tools/extract_assets.py --check
```

两种提取器都接受 `--pck`、`--exe` 和 `--zip`。省略路径时先读 `GW2_PCK`，再找本机 `.reference/game/Graphwar.pck`、仓库根目录和上一级目录的 `Graphwar.pck`。原始解包默认在 `rsc/` 重建 Linux 和 Windows 共用的清单。遇到匹配的 Mac 包则输出到 `rsc/macos/`。其他版本须用独立的 `--out`，避免覆盖基准。

〔逐位〕2.0.60 Windows EXE 的末 12 B 依次为小端 `u64` 长度和 `GDPC`。从文件末尾减去这 12 B 和长度，得到包起点。下表及目录项的偏移均在截出的 PCK 内解释。Linux 独立包和 Windows 内嵌包的文件内容与目录均一致，见[跨平台对拍](19-android.md)。[Godot 4.7 PCK 读取实现](https://github.com/godotengine/godot/blob/4.7-stable/core/io/file_access_pack.cpp)可供对照。

〔观测〕玩家入口先核验 692 条 MD5，再以路径排序，按 `rsc/MANIFEST.tsv` 格式重建包含文件大小和 SHA-256 的整份清单。编码为 UTF-8，含表头与末尾 LF。Linux 与 Windows 要求清单全文相同，Mac 按同格式的整份摘要核验。两份清单的摘要固定在 [PCK 读取器](../../build_support/pck_extract.py)。逐项混用各版内容会被拒绝。

〔逐位〕Mac 2.0.60 原始 ZIP 与包内独立 PCK 生成同一清单。完整原包有 63 项差异，见[跨平台对拍](19-android.md)。[客户端校验器](../../build_support/client_assets.py)按输出清单另验摘要，图形清单只因 `button_font.res` 不同而有两个合法值。音频和项目设置各一个。图形、字体和样式资源 148 份，音频 10 份（6 个 MP3、3 个转换后的 WAV 和原始 `humm.wav`，未导出 Ogg）。`--check` 对清单本身和每个文件进行复核，缺音频也会非零退出。原版实际播放的六个资源见 §3。

### 1.1 PCK v4 头部布局（实测）

| 偏移 | 字段 | 本包实测值 |
|---|---|---|
| `0x00` | magic | `GDPC`（`0x43504447`） |
| `0x04` | `pack_version` | `4`（文件目录移至包尾） |
| `0x08..0x10` | Godot 版本 | `4.7.0` |
| `0x14` | `pack_flags` | `2`（实测偏移须以 `file_base` 为基准，MD5 692/692 吻合） |
| `0x18` | `file_base` | `0x70` |
| `0x20` | `directory_offset` | `0x138f440` |

### 1.2 692 个文件的构成〔观测〕

| 扩展名 | 数量 | 说明 |
|---|---:|---|
| `.import` / `.remap` | 184 / 158 | 导入配置与路径重映射表 |
| `.ctex` | 167 | 压缩纹理（源自 149 `.svg` + 17 `.png` + 1 `.jpeg`） |
| `.gdc` | 105 | GDScript 字节码（均为布局/UI 小控件与插件脚本，无玩法逻辑） |
| `.scn` | 31 | 二进制场景（25 个游戏场景 + 6 个 AdMob 插件样例） |
| `.res` | 22 | 主题、样式与字体资源 |
| `.fontdata` / `.mp3str` / `.sample` / `.oggvorbisstr` / `.wav` | 7 / 6 / 3 / 1 / 1 | 字体与音频 |
| `.png` / `.cfg` / `.bin` / `.gdextension` | 1 / 3 / 2 / 1 | 图标、工程配置与扩展声明 |

### 1.3 玩家版纹理映射

〔观测〕149 条 SVG 路径中 7 条属于插件，其余 142 条由 `client/` 下的文本 `.svg.import` 映射到 `res://assets/` 下的本地 `.ctex`。构建时从根目录和 `skins/`、`faces/`、`hats/`、`ranks/` 一起暂存。定位一个图标时可先查原始路径，例如 `res://skins/yellow.svg`。若直接读 `res://assets/skins/yellow.ctex`，即使解码相同，Godot 也可能返回另一个对象。两轮导入、缓存和解码的复测见[验证 §190](06-verification.md#190-贴图路径与缓存对象)。

〔观测〕逻辑 SVG 路径使用 `Texture2D` 类型提示。编辑器在找不到源 SVG 时可直接加载本地 CTEX，此时使用 `CompressedTexture2D`。类型提示、缺失资源和表内释放顺序的复测见[验证 §258](06-verification.md#258-贴图的键值与释放顺序)。

---

## 2. 音频资源清单与完整性验证

PCK 中共有 **11 个音频内容文件**（6 个 `.mp3str`、3 个 `.sample`、1 个 `.oggvorbisstr`、1 个源 `sounds/humm.wav`）以及对应的 `.import` 存根〔逐位 + 观测〕：

| 资源 | 类别 | 大小 (B) | 格式参数 | 验证结果 |
|---|---|---:|---|---|
| `explosion.mp3` | `AudioStreamMP3` | 59,855 | 24 kHz / 160k CBR / 124 帧 | PCK MD5 ✓，容器至 `EOF-4`（`RSRC`）✓ |
| `squash.mp3` | `AudioStreamMP3` | 13,667 | 44.1 kHz / VBR / 32 帧 | 同上 |
| `spark.mp3` | `AudioStreamMP3` | 24,911 | 48 kHz / 256k CBR / 32 帧 | 同上 |
| `pop.mp3` | `AudioStreamMP3` | 3,131 | 44.1 kHz / VBR / 7 帧 | 同上 |
| `unpop.mp3` | `AudioStreamMP3` | 16,175 | 24 kHz / 160k CBR / 33 帧 | 同上 |
| `tear.mp3` | `AudioStreamMP3` | 17,767 | 44.1 kHz / VBR / 42 帧 | 同上（**孤儿资源**，无代码引用） |
| `humm.wav` | 原始 WAV | 260,380 | 16-bit mono 16 kHz PCM（data 260,218 B） | PCK MD5 ✓，RIFF 块链完好 |
| `humm_b.wav` | `AudioStreamWAV` | 260,594 | 16-bit mono 16 kHz | PCM SHA-256 与 `humm.wav` 完全相同（孤儿） |
| `humm_2.wav` | `AudioStreamWAV` | 113,882 | 16-bit mono 16 kHz（3.55 s） | 容器与 PCM 完整（孤儿） |
| `shepard_2.wav` | `AudioStreamWAV` | 640,666 | 16-bit mono 16 kHz（20.01 s） | 容器与 PCM 完整（孤儿） |
| `music.ogg` | `AudioStreamOggVorbis` | 1,854,570 | 44.1 kHz stereo / 114 页 / 112.58 s | 属 `addons/admob/` 样例，非游戏音乐 |

**关键结构澄清**：
- **包内全部 11 个音频文件均无损坏**（PCK MD5 692/692 通过，10 个 Godot 二进制容器均解析至 `EOF-4` 的 `RSRC` 结束魔数，`slack = 0`）〔逐位〕。
- `.oggvorbisstr` 内部不含 `OggS` 页头，而是 Godot 拆包后的 `OggPacketSequence`（114 组包、6,920 个 Vorbis 包，重封装后 `ffmpeg` 解码零告警）〔观测〕。
- `.so` 中的 `corrupt deflate stream` 字面量属于 `miniz_oxide-0.7.4`（纹理压缩），与音频无关；音频 WAV 解码库为 `hound-3.5.1`。

---

## 3. 播放链路、音量常量与事件映射（`graphwar_audio_control`）

〔观测〕`GraphwarRootNode` 在启动阶段构造 `GraphwarAudioControl`（Linux `0x3a439c → 0x4bf550`），挂到根对象 `+0x16f0`，从玩家配置取值后在 `0x3a4413` 设置静音。每帧由 `GraphwarAudioControl::process`（`0x4bfe10`）驱动播放。原版与复原端先取五个 `AudioStreamMP3` 及一个 WAV，再从整个窗口查找 `MuteButton`。构造、失败分支及 PCM 全量摘要见[音频构造对照](06-verification.md#199-音频构造器与静音按钮查找范围)。

〔观测〕预注册和早期音频观测台账里的 `SoundHandler` 是旧标签。Linux `0x73b5e0` 选中 `0x736f756e`（`soun`），`0x73b5e9` 引用 `0x1adeab` 的 `SoundHandler`，随后写入 `trak` 与 `tkhd`。锁定的 `minimp4.rs` 提交 `f528d5d` 中，`packages/minimp4-sys/minimp4.h` 第 656、1189、1303–1311 行给出了同一音轨描述和分支。它属于 MP4 写入逻辑。游戏侧的方法归属取自 Android 符号及 Windows COFF，见 [验证记录](06-verification.md) §125。

### 3.1 五条 MP3 音效与事件映射

通过 frida 真机指针追踪与冻结回放逐条对齐（`fixtures/audio_event_map.tsv`），5 个资源槽（`GraphwarAudioControl +0x80..+0xc0`）的归属与写死音量常量已全部确定〔观测〕：

| 资源槽 | 路径（`0x4bf550` 载入顺序） | 触发事件与条件 | 音量 (`volume_db`) |
|---|---|---|---|
| `+0x80` | `res://sounds/explosion.mp3` | `EffectInfo { effect_type: ExplosionEffect }` | `-15.0 dB` |
| `+0x90` | `res://sounds/squash.mp3` | `EffectInfo { effect_type: DeathEffect }` | `-15.0 dB` |
| `+0xa0` | `res://sounds/spark.mp3` | `EffectInfo { effect_type: SparkEffect \| AshEffect }`（兜底臂） | `-15.0 dB` |
| `+0xb0` | `res://sounds/pop.mp3` | `SoldierInfo` | `0.0 dB`（显式设置） |
| `+0xc0` | `res://sounds/unpop.mp3` | `EntityRemoved` | `-5.0 dB` |

〔观测〕`+0x80..+0xc0` 为五个资源句柄。`soldier_info_event` 在 `0x4bf38f` 清零 `xmm0`，经 `0x4bf39e` 调用构造器，在 `0x4bee79` 给 `pop` 设置 `+0.0 dB`。入队时 `EffectAudioData::new`（`0x4bed70`）创建播放器并调用 `set_stream`（`0x3eb8b0`）、`set_volume_db`（`0x8adf10`）。`process` 在 `0x4c0c7a..0x4c0c9e` 查找已到期、未播放且未启动的第一条，`0x4c0cba` 调 `play`（`0x8ae4c0`），`0x4c0cc0` 标记已启动，接着直接进入清理。`0x4c0cd5` 调 `0x3caef0`，只留下未到期或正在播放的记录。

〔逐位〕例如同轮 14 个士兵出现，建立 14 条，实际调用一次 `pop.mp3` 的 `play`，其余 13 条当轮释放。两类不同音效也共享这个限制。即便首个播放器启动失败，本轮也不尝试第二个。见 `fixtures/audio_control_truth.jsonl` 的 `load`、`one-shot`、`failed-start`。

〔观测〕Linux、Android、Windows 与两种 macOS 架构按表中顺序传入五个原始路径，随后读取 `res://sounds/humm.wav`。Linux 原包用五个 `.mp3.import` 存根指向各自的 `.mp3str`，包内没有这五个源 MP3。WAV 则直接保留源文件。桌面玩家构建从校验过的 `assets/sounds/` 缓存复制六项至 `sounds/`，让 Godot 重新导入五个 MP3，并为 WAV 指定 `importer="keep"`。详见[参数与样本对照](06-verification.md#368-音频路径与采样闭包)。

### 3.2 `humm.wav` 的流式播放路径

- **读取**：`0x4bf681` 通过 `FileAccess::get_file_as_bytes("res://sounds/humm.wav")` 直接读取原始 WAV 字节，不走 Godot 资源导入器，再交由 **`hound-3.5.1`**（`0x50a080`）解码为 16-bit PCM——这就是为何 `humm.wav` 是包内唯一保留的原始 WAV 文件〔观测〕。
- **播放**：`GraphwarAudioControl::process`（`0x4bfe10`）使用 `AudioStreamGenerator`（`mix_rate = 16000.0f`、`buffer_length = 0.1f`），将 `i16` 样本除以 `32767.0f` 后调用 `AudioStreamGeneratorPlayback::push_buffer`（`0x8ba630`）〔观测〕。
- 〔观测〕`0x4bff08` 调 `0x456f80`，在 `0x3bf6e1..0x3bf6ed` 判断 `d = 当前整数刻 − active_tick > 0` 且 `30d < 点数`。绘制侧 `0x4b6339` 调 `0x456df0`，`0x3be60b` 给点数加 1800，通常多显示 60 刻。旧实测记录的是上一条 tick 入口缓存值，见 [C-21](CONFLICTS.md)。
- 〔观测〕向引擎取到播放对象并转型后才锁定轨迹。已暂停时不填缓冲区，余量为零时提交空数组。返回回放列表时可能保留先前的生成器。两种轨迹的双声道样本、暂停和退出测试见[验证 §203](06-verification.md#203-音频帧的时钟和锁)。

### 3.3 静音机制

〔观测〕用户静音位 `+0xd0` 决定按钮图标，隐式静音位 `+0xd1` 不改图标。任一位为真都会静音 `Master` 总线。Windows `update_muted`（RVA `0xce7d0`）和 Linux 两个设置入口（`0x4c11d0`、`0x4bf000`）都按总线名查索引再调用 `set_bus_mute`。点击按钮时，先翻转控制器的用户位再写入玩家配置。关闭隐式静音不会重置用户的选择。

---

## 4. 孤儿音频与未确定项

1. **4 个未引用音频**：`tear.mp3`、`humm_2.wav`、`humm_b.wav`、`shepard_2.wav` 在 `.so`、`ResourceLoader::load` 实机日志及反编译 `.gd`/`.tscn` 中均无引用〔观测（负结果）〕。
2. 〔观测〕`0x4bf000` 的 `set_hidden_muted` 写 `+0xd1`，与用户静音相或控制 Master 总线，单独改变该位不会换按钮图标。回放到达第一检查点时不自动把隐藏静音位置 1。手动暂停的写入时机见[原版按钮与总线检查](06-verification.md#169-初次暂停静音与整库回放入口)。
3. 〔观测〕实机连续入队 11 个士兵时仅播放一次，符合 §3.1 的队列控制流。不同帧已开始的声音可以重叠。
