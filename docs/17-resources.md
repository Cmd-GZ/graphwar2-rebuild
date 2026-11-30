# 17 · 游戏资源（`rsc/`）与音频系统

本篇记录 `Graphwar.pck`（PCK v4）的包格式与文件构成、音频资产的完整性校验结果，以及 `graphwar_audio_control`（`SoundHandler`）的播放链路、音量常量与事件映射。

- 客户端播放层（`GwAudio`）见 [`16-client.md`](16-client.md) §9
- 文本源码（`.gd` / `.tscn` / `.tres`）回收见 [`20-source-recovery.md`](20-source-recovery.md)
- 地址统一为 **ELF vaddr**（Ghidra 地址 = ELF vaddr + `0x100000`）。

---

## 1. PCK v4 解包与资源构成

游戏资源不随仓库分发（`rsc/` 已加入 `.gitignore`，仓库仅保存哈希清单 `MANIFEST.tsv`）。拥有原版 `Graphwar.pck` 时，可用纯标准库脚本无损还原并校验 MD5：

```bash
python3 tools/pck_extract.py --verify
# 输出：PCK: Graphwar.pck  godot 4.7.0  pack v4  文件 692 个  file_base=0x70
#       692/692 MD5 全部相符，共 19.6 MiB
```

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

节点类名 **`SoundHandler`**（`.rodata 0x1adeab`），由 `GraphwarRootNode` 在启动阶段初始化（`0x4bf550` 载入资源、`0x4c11d0` 设静音），运行期每帧驱动 `SoundHandler::process`（`0x4bfe10`）〔观测〕。

### 3.1 五条 MP3 音效与事件映射

通过 frida 真机指针追踪与冻结回放逐条对齐（`fixtures/audio_event_map.tsv`），5 个资源槽（`SoundHandler +0x80..+0xc0`）的归属与写死音量常量已全部确定〔观测〕：

| 资源槽 | 路径（`0x4bf550` 载入顺序） | 触发事件与条件 | 音量 (`volume_db`) |
|---|---|---|---|
| `+0x80` | `res://sounds/explosion.mp3` | `EffectInfo { effect_type: ExplosionEffect }` | `-15.0 dB` |
| `+0x90` | `res://sounds/squash.mp3` | `EffectInfo { effect_type: DeathEffect }` | `-15.0 dB` |
| `+0xa0` | `res://sounds/spark.mp3` | `EffectInfo { effect_type: SparkEffect \| AshEffect }`（兜底臂） | `-15.0 dB` |
| `+0xb0` | `res://sounds/pop.mp3` | `SoldierInfo` | `0.0 dB`（未覆写） |
| `+0xc0` | `res://sounds/unpop.mp3` | `EntityRemoved` | `-5.0 dB` |

注：`+0x80..+0xc0` 是 5 个**资源句柄槽**（非 player 槽）；每次播放经 `EffectAudioData::new`（`0x4bed70`）调用 `AudioStreamPlayer::set_stream`（`0x3eb8b0`）+ `set_volume_db`（`0x8adf10`）+ `play`（`0x8ae4c0`）〔观测〕。

### 3.2 `humm.wav` 的流式播放路径

- **读取**：`0x4bf681` 通过 `FileAccess::get_file_as_bytes("res://sounds/humm.wav")` 直接读取原始 WAV 字节，不走 Godot 资源导入器，再交由 **`hound-3.5.1`**（`0x50a080`）解码为 16-bit PCM——这就是为何 `humm.wav` 是包内唯一保留的原始 WAV 文件〔观测〕。
- **播放**：`SoundHandler::process`（`0x4bfe10`）使用 `AudioStreamGenerator`（`mix_rate = 16000.0f`、`buffer_length = 0.1f`），将 `i16` 样本除以 `32767.0f` 后调用 `AudioStreamGeneratorPlayback::push_buffer`（`0x8ba630`）〔观测〕。
- **触发时机**：实测与 `FunctionActive.active_tick` 精确同步（0 tick 差），作为弹道飞行期间的连续嗡鸣音〔观测〕。

### 3.3 静音机制

`0x4c11d0(self, mute: bool)` 将 `self+0xd0 = mute`，计算有效静音值 `mute | self[0xd1]`，随后调用 `AudioServer::get_bus_index("Master")` 与 `AudioServer::set_bus_mute(bus, effective_mute)`（`0x89d7a0`），静音作用于整条 `Master` 总线〔观测〕。

---

## 4. 孤儿音频与未确定项

1. **4 个未引用音频**：`tear.mp3`、`humm_2.wav`、`humm_b.wav`、`shepard_2.wav` 在 `.so`、`ResourceLoader::load` 实机日志及反编译 `.gd`/`.tscn` 中均无引用〔观测（负结果）〕。
2. **`self+0xd1` 第二静音源**：参与 `mute | self[0xd1]`，写入点与语义〔未知〕。
3. **`pop.mp3` / `unpop.mp3` 的合并播放行为**：实机观测到连续入队 11 条 `SoldierInfo` 时仅实际调用 `play` 1 次，队列去重/清理细节待进一步确认〔未知〕。
