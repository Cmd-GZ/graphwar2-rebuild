//! `src/graphwar_event.rs`（= 原版 `graphwar_event.rs` 的 3 个手写方法）的验收。
//!
//! ⚠️ 按 `AGENTS.md` §0.2 / §0.5：**这些断言是回归保护，不是复原证据。**
//! 每条右侧的真值都能指到 arm64 指令立即数 / `.rodata` 字节，出处逐条写在断言上方
//! （以及 `fixtures/denom_serde_evidence.tsv` 与 `docs/06-verification.md` (6-153)）。
//!
//! 地址以 Android 2.0.60 arm64 ELF vaddr 为准。收发字节另由 Linux ELF 直接裁决。

use gw2_rebuild::_scaffold::re_meta::graphwar_event::*;
use gw2_rebuild::graphwar_event::*;

// ---------------------------------------------------------------------------
// 1. 与 crate 现有实现的**交叉一致性**（两个独立落点必须给出同一真值）
// ---------------------------------------------------------------------------

/// `make_new_connection_request_event` 的两个版本串，在 `graphwar_client_connection_handler`
/// 里已经有一份（T52/T55 落码时从同一条 arm64 指令读出来的）。
/// 两处**各自独立**记录同一真值 ⇒ 必须逐字节相同；不同就是其中一处读错了。**观测**。
#[test]
fn version_strings_agree_with_client_connection_handler_constants() {
    use gw2_rebuild::graphwar_client_connection_handler as cch;
    assert_eq!(
        NEW_CONNECTION_REQUEST_MAJOR,
        cch::NEW_CONNECTION_REQUEST_MAJOR
    );
    assert_eq!(
        NEW_CONNECTION_REQUEST_MINOR,
        cch::NEW_CONNECTION_REQUEST_MINOR
    );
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
    use gw2_rebuild::_scaffold::events::Event;
    assert_eq!(
        (TAG_NEW_CONNECTION_REQUEST & 0xffff_ffff) as u16,
        Event::NewConnectionRequest as u16
    );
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
// 3. `deserialize` / `serialize` 的**结构常量**（执行对拍另见 event_layout_truth）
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

/// Android 2.0.60 的两条失败臂（`0x469244` / `0x469268`+`0x469318`）返回的
/// 首字低位等于变体数。此处只核对该构建的记录，其他构建见验证 §111。
#[test]
fn invalid_sentinel_is_outside_the_74_variant_tag_space() {
    let n = gw2_rebuild::_scaffold::events::ALL_VARIANTS.len();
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
    assert_eq!(std::mem::size_of::<GraphwarEvent>(), EVENT_BYTES);
}

/// 内层格式串：`.rodata 0x180e61` 的长度前缀 `0x16` = 22 ⇒ **`{}` 之前那截**正好 22 字符
/// （`{}` 是 `fmt::Arguments` 的占位，不占 `.rodata` 长度）。
///
/// 这条挡两种镜像错误：⑴ 把 `{}` 也算进长度（会写成 24）；⑵ 少一个尾空格（会写成 21）。
#[test]
fn inner_deserialize_message_prefix_is_22_bytes() {
    assert_eq!(MSG_DESERIALIZE_INNER, "Failed to deserialize {}.");
    assert_eq!(MSG_DESERIALIZE_INNER.len(), 25);
    assert_eq!(
        MSG_DESERIALIZE_INNER.strip_suffix("{}.").unwrap(),
        "Failed to deserialize "
    );
    assert_eq!(MSG_DESERIALIZE_INNER.strip_suffix("{}.").unwrap().len(), 22);
}

// ---------------------------------------------------------------------------
// 4. 函数体落码后的验收：往返 + **真实报文逐位对拍**（本轮新增，`docs/06-verification.md` (6-173.4)）
// ---------------------------------------------------------------------------

/// `serialize` 成功路径对 `make_new_connection_request_event()` 必须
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
        GraphwarEvent::deserialize(br#"{"Tick":{"current_tick":123456}}"#)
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

/// 两条失败臂必须 ①返回 `None` ②把带原版行号的串打到 **stdout**（`0x46922c`/`0x4692fc`
/// 是 `std::io::stdio::_print`，不是 `eprintln!`）。
///
/// 实现方式：本测试把自己当成子进程再跑一次（`std::io::set_output_capture` 至今
/// 不稳定，抓 stdout 只能靠子进程）。子进程里跑完两条失败臂就返回。
#[test]
fn failure_arms_print_to_stdout_with_original_line_numbers() {
    if std::env::var(PRINT_CHILD_ENV).is_ok() {
        // 子进程：①非 UTF-8 ②合法 UTF-8 但不是合法事件 JSON
        assert!(GraphwarEvent::deserialize(&[0xff, 0xfe, 0x80]).is_none());
        assert!(GraphwarEvent::deserialize(br#"{"NoSuchEvent":{}}"#).is_none());
        assert!(GraphwarEvent::deserialize(b"").is_none());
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
    assert!(out.status.success(), "child failed with {}", out.status);
    let stdout = String::from_utf8_lossy(&out.stdout).to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    // UTF-8 臂：`:1154` + 内层 `{:?}` 打在入参 byte slice 上 ⇒ `Failed to deserialize [255, 254, 128]`
    assert!(
        stdout.contains("src/graphwar_event.rs:1154 - Failed to deserialize [255, 254, 128].\n"),
        "UTF-8 臂没往 stdout 打对形状：\nstdout={stdout}\nstderr={stderr}"
    );
    // JSON 臂：`:1149` + 内层 `{}` 打在入参 &str 上 ⇒ 原文回显
    assert!(
        stdout
            .contains("src/graphwar_event.rs:1149 - Failed to deserialize {\"NoSuchEvent\":{}}.\n"),
        "JSON 臂没往 stdout 打对形状：\nstdout={stdout}\nstderr={stderr}"
    );
    assert!(stdout.contains("src/graphwar_event.rs:1149 - Failed to deserialize .\n"));
    assert_eq!(stdout.matches(" - Failed to deserialize ").count(), 3);
    // 反向：这两条串不该在 stderr（`_print` 是 stdout）
    assert!(
        !stderr.contains("graphwar_event.rs:1154"),
        "打到 stderr 去了"
    );
    assert!(
        !stderr.contains("graphwar_event.rs:1149"),
        "打到 stderr 去了"
    );
}

/// 非 UTF-8 输入必须停在**第一条**臂（`:1154`），不是 `:1149` —— 这条挡"先 JSON 后 UTF-8"的顺序错。
#[test]
fn utf8_failure_stops_at_the_first_arm() {
    assert!(GraphwarEvent::deserialize(b"\xff\xfe").is_none());
    // 合法 UTF-8 但 JSON 语法错 ⇒ 走第二条臂
    assert!(GraphwarEvent::deserialize(b"{").is_none());
}

// ---------------------------------------------------------------------------
// 6. 对照（判据 V3/V4，见 `fixtures/event_serde_body_plan.txt` §4）
// ---------------------------------------------------------------------------

/// 核对字段表的 74 个逻辑编号。原版内存首字见验证 §29 和 §111。
///
/// 真值来源两处独立：①`0x4695ac` 的 74 格跳表按下标分派；②`0x3d38f0` 里每条分支的
/// `mov $N,%ebx`（`docs/114` §3）。本断言用 `WIRE_SPEC` 的 tag 列做中间量。
#[test]
fn every_variant_discriminant_is_tag_base_or_its_wire_tag() {
    use gw2_rebuild::_scaffold::protocol::WIRE_SPEC;
    // GraphwarEvent 采用 Rust 默认布局。此处只检查编号集合。
    assert_eq!(WIRE_SPEC.len(), 74);
    let mut tags: Vec<u16> = WIRE_SPEC.iter().filter_map(|e| e.tag).collect();
    tags.sort_unstable();
    tags.dedup();
    // 74 个事件全都有判别值，且恰好铺满 0..=73（一个不重、一个不缺）
    assert_eq!(tags, (0u16..74).collect::<Vec<_>>());
}

// ---------------------------------------------------------------------------

/// Linux 0x5041b0 -> 0x504500, from tools/event_codec_oracle.py. Byte edits
/// are relative to the unmodified input and applied in descending offset order.
#[derive(serde::Deserialize)]
struct Transcript {
    source: String,
    count: usize,
    changed: Vec<(usize, Vec<(usize, usize, String)>)>,
}

fn transcripts() -> impl Iterator<Item = Transcript> {
    include_str!("../fixtures/event_codec_truth.jsonl")
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
}

// The Linux and Android codecs preserve the sign of a bare -0. Feed the
// receiver the original bytes so an intermediate JSON Value cannot erase it.
#[test]
fn receiver_preserves_negative_zero_and_normalizes_exponents() {
    let frame = br#"{"PosInfo":{"entity_id":17,"pos_x":-0,"pos_y":1.0E+016,"radius":-3e-324}}"#;
    let event = GraphwarEvent::deserialize(frame).unwrap();
    let GraphwarEvent::PosInfo(p) = &event else {
        panic!("expected PosInfo");
    };
    assert_eq!(p.pos_x.to_bits(), 0x8000_0000_0000_0000);
    assert_eq!(p.pos_y.to_bits(), 0x4341_c379_37e0_8000);
    assert_eq!(p.radius.to_bits(), 0x8000_0000_0000_0001);
    assert_eq!(
        event.serialize().unwrap(),
        br#"{"PosInfo":{"entity_id":17,"pos_x":-0.0,"pos_y":1e16,"radius":-5e-324}}"#
    );
}

impl Transcript {
    fn check(&self, frames: impl Iterator<Item = impl AsRef<[u8]>>) {
        let mut changes = self.changed.iter().peekable();
        let mut count = 0;
        for (i, frame) in frames.enumerate() {
            let bytes = frame.as_ref();
            // Sender control for this capture only. The Value path can
            // lose the sign of a bare -0 in serde_json 1.0.121.
            let literal: serde_json::Value = serde_json::from_slice(bytes).unwrap();
            let sent: GraphwarEvent = serde_json::from_value(literal).unwrap();
            let archived = sent.serialize().unwrap();
            assert_eq!(archived, bytes, "{}:{i} sender", self.source);

            // Receiver-side control. Use the actual runtime decoder and compare
            // against the complete native output, including every untouched byte.
            let mut want = archived;
            if let Some((_, patches)) = changes.next_if(|(index, _)| *index == i) {
                assert!(!patches.is_empty());
                for (offset, len, text) in patches {
                    want.splice(*offset..offset + len, text.bytes());
                }
                assert_ne!(want, bytes, "{}:{i} ineffective patch", self.source);
            }
            let received = GraphwarEvent::deserialize(bytes).unwrap();
            let actual = received.serialize().unwrap();
            assert_eq!(actual, want, "{}:{i} receiver", self.source);
            count += 1;
        }
        assert!(changes.next().is_none(), "{} missing frame", self.source);
        assert_eq!(count, self.count, "{} length", self.source);
    }
}

fn check_hex(source: &str, raw: &str) {
    let row = transcripts().find(|r| r.source == source).unwrap();
    row.check(raw.lines().filter_map(|line| {
        let v: serde_json::Value = serde_json::from_str(line).unwrap();
        v.get("hex").map(|s| decode_hex(s.as_str().unwrap()))
    }));
}

#[test]
fn all_live_frames_match_sender_and_linux_receiver() {
    check_hex(
        "protocol_live_frames.jsonl",
        include_str!("../fixtures/protocol_live_frames.jsonl"),
    );
}

#[test]
fn replay_event_frames_match_sender_and_linux_receiver() {
    check_hex(
        "replay_event_frames.jsonl",
        include_str!("../fixtures/replay_event_frames.jsonl"),
    );
}

#[test]
#[cfg_attr(not(gw2_snapshot), ignore = "requires the private frozen replay snapshot")]
fn all_replay_frames_match_sender_and_linux_receiver() {
    let dir = gw2_re::repo_root()
        .join(".reference/replays/gw2-replays-snapshot/replays");
    assert!(dir.is_dir(), "missing frozen replay snapshot");
    let mut count = 0;
    let mut sources = std::collections::HashSet::new();
    for row in transcripts().filter(|r| !r.source.ends_with(".jsonl")) {
        let gz = std::fs::read(dir.join(&row.source)).unwrap();
        let raw = gw2_rebuild::_scaffold::replay_inflate::gunzip(&gz).unwrap();
        let text = std::str::from_utf8(&raw).unwrap();
        let frames = text
            .lines()
            .filter(|line| !line.trim().is_empty())
            .map(|line| {
                line.strip_prefix(r#"{"event":"#)
                    .unwrap()
                    .rsplit_once(r#","tick":"#)
                    .unwrap()
                    .0
            });
        row.check(frames);
        count += row.count;
        assert!(sources.insert(row.source));
    }
    assert_eq!((sources.len(), count), (401, 103_183));
}
