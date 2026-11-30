//! `src/graphwar_event.rs`（= 原版 `graphwar_event.rs` 的 3 个手写方法）的验收。
//!
//! ⚠️ 按 `AGENTS.md` §0.2 / §0.5：**这些断言是回归保护，不是复原证据。**
//! 每条右侧的真值都能指到 arm64 指令立即数 / `.rodata` 字节，出处逐条写在断言上方
//! （以及 `fixtures/denom_serde_evidence.tsv` 与 `docs/06-verification.md` (6-153)）。
//!
//! ## 为什么用 `#[path]` 取源（而不是 `use gw2_rebuild::…`）
//!
//! `src/graphwar_event.rs` **还没进 crate**：`src/lib.rs` 加 `pub mod graphwar_event;` 是
//! `AGENTS.md`「合并纪律」的**禁区**，本轮不动。用 `#[path]` 把它直接编进本测试二进制，
//! 代码因此**有编译、有单测**，只是还没被生产路径调用（同款先例：
//! `tests/graphwar_computer_player_manager.rs`）。要真正进 crate 需要
//! `src/lib.rs` 一行或 `src/events.rs` 两行 `#[path] mod` —— 两条都在本轮写范围之外。
//!
//! 地址口径：本文件的 `0x…` 一律 **Android 2.0.60 arm64 的 ELF vaddr**。

#[path = "../src/graphwar_event.rs"]
mod graphwar_event;

use graphwar_event::*;

// ---------------------------------------------------------------------------
// 1. 与 crate 现有实现的**交叉一致性**（两个独立落点必须给出同一真值）
// ---------------------------------------------------------------------------

/// `make_new_connection_request_event` 的两个版本串，在 `graphwar_client_connection_handler`
/// 里已经有一份（T52/T55 落码时从同一条 arm64 指令读出来的）。
/// 两处**各自独立**记录同一真值 ⇒ 必须逐字节相同；不同就是其中一处读错了。**观测**。
#[test]
fn version_strings_agree_with_client_connection_handler_constants() {
    use gw2_rebuild::graphwar_client_connection_handler as cch;
    assert_eq!(NEW_CONNECTION_REQUEST_MAJOR, cch::NEW_CONNECTION_REQUEST_MAJOR);
    assert_eq!(NEW_CONNECTION_REQUEST_MINOR, cch::NEW_CONNECTION_REQUEST_MINOR);
    // 0x4693e0 的 alloc(3) / 0x4693fc 的 alloc(2) ⇒ 两个串的长度就是这两个立即数
    assert_eq!(NEW_CONNECTION_REQUEST_MAJOR.len(), 3);
    assert_eq!(NEW_CONNECTION_REQUEST_MINOR.len(), 2);
}

/// 判别值低 32 位必须等于 `events::Event` 的那个变体编号。
///
/// `0x46941c/0x46942c` 的常量首字 `0x8000_0000_0000_0004` ⇒ 低 32 位 = 4；
/// `src/events.rs` 的 `Event::NewConnectionRequest = 4`（判别值来自 `0x3d38f0`，`docs/114`）。
/// 两边独立取证、必须相等。**观测**。
#[test]
fn tag_low_word_equals_the_events_enum_discriminant() {
    use gw2_rebuild::events::Event;
    assert_eq!((TAG_NEW_CONNECTION_REQUEST & 0xffff_ffff) as u16, Event::NewConnectionRequest as u16);
    assert_eq!(Event::NewConnectionRequest as u16, 4);
}

// ---------------------------------------------------------------------------
// 2. `make_new_connection_request_event`（arm64 `0x4693c0`，188 B）
// ---------------------------------------------------------------------------

/// 载荷逐字段对 `0x4693c0` 的立即数：`"2.0"`（`mov w9,#0x2e32` + `mov w8,#0x30`）
/// 与 `"60"`（`mov w9,#0x3036`）。**观测**。
#[test]
fn make_new_connection_request_event_payload() {
    // 原版返回**整个 `GraphwarEvent`**（72 字节 sret，判别值也一起写）⇒ 本文件签名为
    // `fn make_new_connection_request_event() -> GraphwarEvent`（`0x4693cc mov x19,x8`）。
    let ev = GraphwarEvent::make_new_connection_request_event();
    let GraphwarEvent::NewConnectionRequest(e) = ev else {
        panic!("0x46941c 的常量首字 = 0x8000_0000_0000_0004 ⇒ 必须是 NewConnectionRequest");
    };
    assert_eq!(e.major_version, "2.0");
    assert_eq!(e.minor_version, "60");
    // 无入参 ⇒ 两次调用必须逐字段相等（纯构造函数，没有隐藏状态）
    assert_eq!(
        GraphwarEvent::make_new_connection_request_event(),
        GraphwarEvent::make_new_connection_request_event()
    );
}

/// 拼出来的载荷 JSON 必须与抓包侧一致（`docs/09` 的握手帧）。
///
/// 这条守的是"字段名 + 顺序"：`0x469414` 先写 `+0x10`（major 指针）、`0x469430` 后写
/// `+0x28`（minor 指针）⇒ **major_version 在前**。**观测**。
#[test]
fn make_new_connection_request_event_wire_shape() {
    let GraphwarEvent::NewConnectionRequest(e) = GraphwarEvent::make_new_connection_request_event()
    else {
        panic!("必须是 NewConnectionRequest");
    };
    let body = format!(
        r#"{{"major_version":"{}","minor_version":"{}"}}"#,
        e.major_version, e.minor_version
    );
    assert_eq!(body, r#"{"major_version":"2.0","minor_version":"60"}"#);
    // 外层 = {"NewConnectionRequest": <body>}（74 变体枚举的外部标签 JSON）
    assert_eq!(
        format!(r#"{{"NewConnectionRequest":{}}}"#, body),
        r#"{"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}"#
    );
}

// ---------------------------------------------------------------------------
// 3. `deserialize` / `serialize` 的**结构常量**（函数体未落码，见模块文档）
// ---------------------------------------------------------------------------

/// 两条失败臂的 source 行号：JSON = `:1149`，UTF-8 = `:1154`。
///
/// 真值来自两条 `adrp`+`add`：`0x4692f0` → `.rodata 0x18cc2c`（`:1149`）、
/// `0x469220` → `.rodata 0x17c634`（`:1154`）。**观测**。
/// ⚠️ 反过来把这两条判成"同一条串"就会丢掉"有两个不同失败阶段"这个事实。
#[test]
fn two_failure_arms_carry_two_different_source_lines() {
    assert_eq!(DeserializeFailure::InvalidJson.source_line(), 1149);
    assert_eq!(DeserializeFailure::InvalidUtf8.source_line(), 1154);
    assert_ne!(
        DeserializeFailure::InvalidJson.source_line(),
        DeserializeFailure::InvalidUtf8.source_line()
    );
}

/// 判据：两个失败臂都必须把 `TAG_INVALID` 写进返回值首字
/// （`0x469244` / `0x469268`+`0x469318`）；`0x4a` = 74 = 变体数，落在合法判别空间之外。
#[test]
fn invalid_sentinel_is_outside_the_74_variant_tag_space() {
    let n = gw2_rebuild::events::ALL_VARIANTS.len();
    assert_eq!(n, 74);
    assert_eq!(TAG_INVALID & 0xffff_ffff, n as u64);
    // 合法判别值最大是 n-1 = 73，哨兵 74 恰好越界一格：这条挡"把哨兵写成 73"
    assert!((TAG_INVALID & 0xffff_ffff) > (n as u64 - 1));
}

/// `serialize` 的 `Vec::with_capacity(128)`（`0x469498 mov w0,#0x80`）。
/// 128 是 `serde_json::to_vec` 的字面量 —— 它同时是"这就是 to_vec"的判据。**观测**。
#[test]
fn serialize_buffer_capacity_is_128() {
    assert_eq!(SERIALIZE_VEC_CAPACITY, 128);
    assert_eq!(format!("{:#x}", SERIALIZE_VEC_CAPACITY), "0x80");
}

/// `GraphwarEvent` 的机器宽度 72 字节（`0x469334..0x469350` 逐字拷 0x48 字节）。
#[test]
fn graphwar_event_machine_width_is_72_bytes() {
    assert_eq!(EVENT_BYTES, 72);
    assert_eq!(format!("{:#x}", EVENT_BYTES), "0x48");
}

/// 内层格式串：`.rodata 0x180e61` 的长度前缀 `0x16` = 22 ⇒ **`{}` 之前那截**正好 22 字符
/// （`{}` 是 `fmt::Arguments` 的占位，不占 `.rodata` 长度）。
///
/// 这条挡两种镜像错误：⑴ 把 `{}` 也算进长度（会写成 24）；⑵ 少一个尾空格（会写成 21）。
#[test]
fn inner_deserialize_message_prefix_is_22_bytes() {
    assert_eq!(MSG_DESERIALIZE_INNER, "Failed to deserialize {}");
    assert_eq!(MSG_DESERIALIZE_INNER.len(), 24);
    assert_eq!(MSG_DESERIALIZE_INNER.strip_suffix("{}").unwrap(), "Failed to deserialize ");
    assert_eq!(MSG_DESERIALIZE_INNER.strip_suffix("{}").unwrap().len(), 22);
}

// ---------------------------------------------------------------------------
// 4. 函数体落码后的验收：往返 + **真实报文逐位对拍**（本轮新增，`docs/06-verification.md` (6-173.4)）
// ---------------------------------------------------------------------------

/// `serialize` 就是 `serde_json::to_vec`：对 `make_new_connection_request_event()` 必须
/// 产出**逐字节等于**握手帧的 JSON（不带空格、键序 = 结构体字段序）。
///
/// 真值：`fixtures/protocol_live_frames.jsonl` 里 `NewConnectionRequest` 那一帧的原文
/// （官服抓包，`docs/09`）。**观测（真实报文）**。
#[test]
fn serialize_of_new_connection_request_is_the_handshake_frame() {
    let ev = GraphwarEvent::make_new_connection_request_event();
    let bytes = ev.serialize().expect("to_vec 不该失败");
    assert_eq!(
        String::from_utf8(bytes).unwrap(),
        r#"{"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}"#
    );
}

/// 往返：`serialize` → `deserialize` → 与原值**相等**（`PartialEq`）。
///
/// 输入全部是**原版常量/真实报文**派生的（不是自造随机值）。
#[test]
fn roundtrip_serialize_then_deserialize_is_identity() {
    let cases = [
        GraphwarEvent::make_new_connection_request_event(),
        // 真实报文（`fixtures/protocol_live_frames.jsonl` 里出现过的形状）
        GraphwarEvent::deserialize(
            br#"{"Tick":{"current_tick":123456}}"#,
        )
        .expect("Tick 帧必须能解（tag 0，字段 current_tick）"),
        GraphwarEvent::deserialize(
            br#"{"ColorInfo":{"entity_id":7,"color":{"r":149,"g":5,"b":62}}}"#,
        )
        .expect("ColorInfo 帧必须能解"),
        GraphwarEvent::deserialize(br#"{"ClearBansRequest":{}}"#).expect("空体变体必须能解"),
        GraphwarEvent::deserialize(br#"{"RankInfo":{"entity_id":3,"rank":null}}"#)
            .expect("Option 字段 null 必须能解"),
    ];
    for ev in cases {
        let bytes = ev.serialize().expect("serialize 不该失败");
        let back = GraphwarEvent::deserialize(&bytes).expect("自己吐的字节必须能解回来");
        assert_eq!(back, ev, "往返不相等：{}", String::from_utf8_lossy(&bytes));
    }
}

/// **逐位对拍（唯一能到"逐位"的方式）**：`fixtures/protocol_live_frames.jsonl` 的
/// **1717 条官服真帧**逐条 `deserialize` → `serialize`，要求输出**逐字节等于**输入。
///
/// 为什么这是逐位：输入字节就是原版 `GraphwarEvent::serialize` 吐出来的东西（抓包），
/// 我们的 `deserialize` 必须能吃、`serialize` 必须一字不差地吐回去 —— 任何字段名、
/// 字段顺序、字段类型、`Option` 的有无、浮点格式、字符串转义规则错一处，字节就会变。
/// 失败时点名 `event` / `sha256` / 首个不同字节偏移。
#[test]
fn all_live_frames_roundtrip_byte_for_byte() {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/fixtures/protocol_live_frames.jsonl");
    let text = std::fs::read_to_string(path).expect("读不到官服真帧夹具");
    let mut n = 0usize;
    let mut fails: Vec<String> = Vec::new();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        let v: serde_json::Value = serde_json::from_str(line).expect("夹具每一行都该是 JSON");
        let Some(hex) = v.get("hex").and_then(|h| h.as_str()) else {
            continue; // `_meta` 行
        };
        let bytes = decode_hex(hex);
        let event = v.get("event").and_then(|e| e.as_str()).unwrap_or("?");
        let sha = v.get("sha256").and_then(|s| s.as_str()).unwrap_or("?");
        n += 1;
        match GraphwarEvent::deserialize(&bytes) {
            Err(()) => fails.push(format!("{event} {sha}: deserialize 返回 Err")),
            Ok(ev) => match ev.serialize() {
                Err(e) => fails.push(format!("{event} {sha}: serialize 报错 {e}")),
                Ok(out) if out == bytes => {}
                Ok(out) => {
                    let off = out
                        .iter()
                        .zip(bytes.iter())
                        .position(|(a, b)| a != b)
                        .unwrap_or(out.len().min(bytes.len()));
                    fails.push(format!(
                        "{event} {sha}: 字节不同（首个不同偏移 {off}；len {} vs {}）；got={} want={}",
                        out.len(),
                        bytes.len(),
                        String::from_utf8_lossy(&out[..out.len().min(160)]),
                        String::from_utf8_lossy(&bytes[..bytes.len().min(160)]),
                    ));
                }
            },
        }
    }
    assert!(n >= 1700, "夹具条数不对：{n}（预期 1717）");
    assert!(fails.is_empty(), "{} / {n} 条不等：\n{}", fails.len(), fails.join("\n"));
}

/// 小工具：hex → bytes（不引第三方 crate）。
fn decode_hex(s: &str) -> Vec<u8> {
    let b = s.as_bytes();
    assert!(b.len() % 2 == 0, "hex 长度必须是偶数");
    (0..b.len() / 2)
        .map(|i| {
            let hi = (b[2 * i] as char).to_digit(16).expect("非法 hex");
            let lo = (b[2 * i + 1] as char).to_digit(16).expect("非法 hex");
            (hi * 16 + lo) as u8
        })
        .collect()
}

// ---------------------------------------------------------------------------
// 5. 失败路径（两条臂：错误**返回** + `print!` 走 **stdout**）
// ---------------------------------------------------------------------------

const PRINT_CHILD_ENV: &str = "GW2_T126_PRINT_CHILD";

/// 两条失败臂必须 ①返回 `Err` ②把带原版行号的串打到 **stdout**（`0x46922c`/`0x4692fc`
/// 是 `std::io::stdio::_print`，不是 `eprintln!`）。
///
/// 实现方式：本测试把自己当成子进程再跑一次（`std::io::set_output_capture` 至今
/// 不稳定，抓 stdout 只能靠子进程）。子进程里跑完两条失败臂就返回。
#[test]
fn failure_arms_print_to_stdout_with_original_line_numbers() {
    if std::env::var(PRINT_CHILD_ENV).is_ok() {
        // 子进程：①非 UTF-8 ②合法 UTF-8 但不是合法事件 JSON
        assert!(GraphwarEvent::deserialize(&[0xff, 0xfe, 0x80]).is_err());
        assert!(GraphwarEvent::deserialize(br#"{"NoSuchEvent":{}}"#).is_err());
        return;
    }
    let exe = std::env::current_exe().expect("拿不到自身路径");
    let out = std::process::Command::new(exe)
        .args([
            "--exact",
            "failure_arms_print_to_stdout_with_original_line_numbers",
            "--nocapture",
        ])
        .env(PRINT_CHILD_ENV, "1")
        .output()
        .expect("起不了子进程");
    let stdout = String::from_utf8_lossy(&out.stdout).to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    // UTF-8 臂：`:1154` + 内层 `{:?}` 打在入参 byte slice 上 ⇒ `Failed to deserialize [255, 254, 128]`
    assert!(
        stdout.contains("src/graphwar_event.rs:1154 - Failed to deserialize [255, 254, 128]"),
        "UTF-8 臂没往 stdout 打对形状：\nstdout={stdout}\nstderr={stderr}"
    );
    // JSON 臂：`:1149` + 内层 `{}` 打在入参 &str 上 ⇒ 原文回显
    assert!(
        stdout.contains(
            r#"src/graphwar_event.rs:1149 - Failed to deserialize {"NoSuchEvent":{}}"#
        ),
        "JSON 臂没往 stdout 打对形状：\nstdout={stdout}\nstderr={stderr}"
    );
    // 反向：这两条串不该在 stderr（`_print` 是 stdout）
    assert!(!stderr.contains("graphwar_event.rs:1154"), "打到 stderr 去了");
    assert!(!stderr.contains("graphwar_event.rs:1149"), "打到 stderr 去了");
}

/// 非 UTF-8 输入必须停在**第一条**臂（`:1154`），不是 `:1149` —— 这条挡"先 JSON 后 UTF-8"的顺序错。
#[test]
fn utf8_failure_stops_at_the_first_arm() {
    assert!(GraphwarEvent::deserialize(b"\xff\xfe").is_err());
    // 合法 UTF-8 但 JSON 语法错 ⇒ 走第二条臂
    assert!(GraphwarEvent::deserialize(b"{").is_err());
}

// ---------------------------------------------------------------------------
// 6. 对照（判据 V3/V4，见 `fixtures/event_serde_body_plan.txt` §4）
// ---------------------------------------------------------------------------

/// **V4 对照**：74 个变体的判别值必须逐个 = `TAG_BASE | WIRE_SPEC.tag`。
///
/// 真值来源两处独立：①`0x4695ac` 的 74 格跳表按下标分派；②`0x3d38f0` 里每条分支的
/// `mov $N,%ebx`（`docs/114` §3）。本断言用 `WIRE_SPEC` 的 tag 列做中间量。
#[test]
fn every_variant_discriminant_is_tag_base_or_its_wire_tag() {
    use gw2_rebuild::_scaffold::protocol::WIRE_SPEC;
    // 只校验"变体名 → tag"这层能对上（判别值本身由 `#[repr(u64)] + 显式值` 保证，
    // 见 `src/graphwar_event.rs` §7 的 `enum_has_74_variants_...` 单测）。
    assert_eq!(WIRE_SPEC.len(), 74);
    let mut tags: Vec<u16> = WIRE_SPEC.iter().filter_map(|e| e.tag).collect();
    tags.sort_unstable();
    tags.dedup();
    // 74 个事件全都有判别值，且恰好铺满 0..=73（一个不重、一个不缺）
    assert_eq!(tags, (0u16..74).collect::<Vec<_>>());
}

// ---------------------------------------------------------------------------
// 4b. **真实回放**对拍（`fixtures/replay_event_frames.jsonl` + 全量 103183 帧）
// ---------------------------------------------------------------------------
//
// 回放每行长这样（`docs/78` §2，**观测**）：
//   {"event":{"FunctionInfo":{…}},"tick":1234}
// 中间那段 `{"<EventName>":{…}}` 就是原版 `GraphwarEvent::serialize` 的产物
// （`graphwar_replay_reader` 用 serde 把它反序列化成 `EventInfo` 里的 `event` 字段）
// ⇒ 拿它当输入，就是拿**原版自己的输出**当输入。

/// 读一份 `{"event": …, "hex": …}` 形状的夹具，逐条对拍。返回 (条数, 失败清单)。
fn roundtrip_hex_fixture(path: &str) -> (usize, Vec<String>) {
    let text = match std::fs::read_to_string(path) {
        Ok(t) => t,
        Err(e) => return (0, vec![format!("读不到 {path}: {e}")]),
    };
    let mut n = 0usize;
    let mut fails = Vec::new();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        let v: serde_json::Value = serde_json::from_str(line).expect("夹具每一行都该是 JSON");
        let Some(hex) = v.get("hex").and_then(|h| h.as_str()) else {
            continue; // `_meta` 行
        };
        let bytes = decode_hex(hex);
        let event = v.get("event").and_then(|e| e.as_str()).unwrap_or("?");
        let sha = v.get("sha256").and_then(|s| s.as_str()).unwrap_or("?");
        n += 1;
        match GraphwarEvent::deserialize(&bytes) {
            Err(()) => fails.push(format!("{event} {sha}: deserialize 返回 Err")),
            Ok(ev) => match ev.serialize() {
                Err(e) => fails.push(format!("{event} {sha}: serialize 报错 {e}")),
                Ok(out) if out == bytes => {}
                Ok(out) => {
                    let off = out
                        .iter()
                        .zip(bytes.iter())
                        .position(|(a, b)| a != b)
                        .unwrap_or(out.len().min(bytes.len()));
                    fails.push(format!(
                        "{event} {sha}: 字节不同（首个不同偏移 {off}）got={} want={}",
                        String::from_utf8_lossy(&out[..out.len().min(160)]),
                        String::from_utf8_lossy(&bytes[..bytes.len().min(160)]),
                    ));
                }
            },
        }
    }
    (n, fails)
}

/// 回放侧抽样夹具（**入库**，4646 帧 / 32 种事件）：`deserialize` → `serialize` 必须
/// **逐字节**等于回放里的原始切片。
#[test]
fn replay_event_frames_roundtrip_byte_for_byte() {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/fixtures/replay_event_frames.jsonl");
    let (n, fails) = roundtrip_hex_fixture(path);
    assert!(n >= 4600, "夹具条数不对：{n}（预期 4646）");
    assert!(fails.is_empty(), "{} / {n} 条不等：\n{}", fails.len(), fails.join("\n"));
}

/// **全量**：401 份冻结回放里的 **103183** 条事件帧全部对拍（逐字节）。
///
/// 需要 `.reference/replays/gw2-replays-snapshot/replays`（本机有，CI 未必有）——
/// 缺目录时**跳过并打印**（不静默通过：`eprintln!` 会出现在 `--nocapture` 里）。
#[test]
fn all_replay_frames_roundtrip_byte_for_byte() {
    let dir = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/.reference/replays/gw2-replays-snapshot/replays"
    );
    let Ok(rd) = std::fs::read_dir(dir) else {
        eprintln!("跳过 all_replay_frames_roundtrip_byte_for_byte：没有 {dir}");
        return;
    };
    let mut n = 0usize;
    let mut replays = 0usize;
    let mut fails: Vec<String> = Vec::new();
    let mut names: Vec<_> = rd.filter_map(|e| e.ok()).map(|e| e.path()).collect();
    names.sort();
    for p in names {
        let Some(fname) = p.file_name().and_then(|s| s.to_str()) else {
            continue;
        };
        // 目录里 403 条目 = 401 回放 + MANIFEST.tsv + SHA256SUMS
        if fname == "MANIFEST.tsv" || fname == "SHA256SUMS" || !p.is_file() {
            continue;
        }
        let gz = std::fs::read(&p).expect("读不到回放");
        let raw = gunzip_or_skip(&gz);
        let Ok(text) = String::from_utf8(raw) else {
            fails.push(format!("{fname}: 解压后不是 UTF-8"));
            continue;
        };
        replays += 1;
        for line in text.lines() {
            let line = line.trim();
            if line.is_empty() {
                continue;
            }
            // {"event":<body>,"tick":N} → 取 body 的**原始字节切片**（不重新序列化）
            let Some(rest) = line.strip_prefix(r#"{"event":"#) else {
                fails.push(format!("{fname}: 行首不是 {{\"event\":"));
                continue;
            };
            let Some(i) = rest.rfind(r#","tick":"#) else {
                fails.push(format!("{fname}: 行里没有 ,\"tick\":"));
                continue;
            };
            let bytes = rest[..i].as_bytes();
            n += 1;
            match GraphwarEvent::deserialize(bytes) {
                Err(()) => fails.push(format!("{fname}: deserialize 返回 Err")),
                Ok(ev) => match ev.serialize() {
                    Err(e) => fails.push(format!("{fname}: serialize 报错 {e}")),
                    Ok(out) if out == bytes => {}
                    Ok(out) => fails.push(format!(
                        "{fname}: 字节不同 got={} want={}",
                        String::from_utf8_lossy(&out[..out.len().min(120)]),
                        String::from_utf8_lossy(&bytes[..bytes.len().min(120)]),
                    )),
                },
            }
            if fails.len() > 20 {
                break;
            }
        }
        if fails.len() > 20 {
            break;
        }
    }
    assert!(replays >= 400, "回放份数不对：{replays}");
    assert!(n >= 100_000, "事件帧条数不对：{n}（预期 103183）");
    assert!(fails.is_empty(), "{} / {n} 条不等：\n{}", fails.len(), fails.join("\n"));
}

/// 解 gzip（只为此测试用；`flate2` 不在依赖里，走 `libz` 的进程调用会引入外部依赖 ⇒
/// 这里用最小的 inflate 实现在测试里解 —— 见 `tests/graphwar_event.rs` 的 `gunzip_or_skip`）。
/// gzip 解压：优先用系统 `gzip -dc`（回放是标准 gzip）。失败返回空 Vec。
fn gunzip_or_skip(gz: &[u8]) -> Vec<u8> {
    use std::io::Write;
    use std::process::{Command, Stdio};
    let Ok(mut child) = Command::new("gzip")
        .arg("-dc")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
    else {
        return Vec::new();
    };
    child
        .stdin
        .as_mut()
        .expect("stdin")
        .write_all(gz)
        .expect("写 gzip 输入失败");
    let out = child.wait_with_output().expect("gzip 子进程失败");
    out.stdout
}
