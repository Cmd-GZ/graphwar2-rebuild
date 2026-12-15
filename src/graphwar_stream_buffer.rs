//! `graphwar_stream_buffer`：**帧层**——把一条 `GraphwarEvent` 变成
//! `u16` 大端长度 + JSON 的字节串，以及反过来从不消费半帧地切出整帧。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`），除非明说 `Ghidra`。
//!
//! ## 1. 帧与连接
//!
//! 〔观测〕对局和 Broker 共用 `read_event` 和 `write_event`。
//! 两次前瞻分别请求两字节帧头、包含帧头的整帧。只有第二次看齐才执行
//! `read_exact`。读出的负载直接交给 `GraphwarEvent::deserialize`。
//! 发送时先取 `GraphwarEvent::serialize` 的结果，再分别写长度和正文。
//! Linux 两个入口都以流字段的地址调用标准库，没有发现跨调用残留的字节数组。
//! 〔推断〕临时数组只属于本次操作，短帧由 socket 保留。
//!
//! ## 2. 函数清单（arm64 未 strip 构建 = 权威；x86 用字面量 + 被调者 + 尺寸比闸对位）
//!
//! | 函数 | arm64 vaddr / 字节 | x86 vaddr / 字节 | 比 | 职责 | 等级 |
//! |---|---|---|---|---|---|
//! | `read_event`  | `0x45c51c` / 764  | `0x3d86a0` / 828  | 1.084 | peek→校验→读整帧→JSON | **观测** |
//! | `write_event` | `0x45c818` / 1044 | `0x3d89e0` / 1513 | 1.449 | JSON→长度→两段 `write_all` | **观测** |
//!
//! x86 指 Linux x86-64。字节数取 FDE 长度，不含入口对齐填充。两处对位的判据如下。
//!
//! * `read_event`：x86 `0x3d86a0` 里有 `rol $0x8,%ax`（u16 字节序翻转）、
//!   `cmp $0x1000,%ebp`（4096 上限）、`movabs $0x800000000000004b`（错误判别值），
//!   与 arm64 `rev16` / `cmp w24,#0x1000` / `movk #0x8000,lsl #48` 逐条同构；
//!   它引用的串 `"Message too large"` 在整份 x86 `.so` 里**只被这一个函数引用**。
//! * `write_event`：x86 `0x3d89e0` 引用 `"Failed to serialize event."`、
//!   `"Failed to write to tcp_stream."`（两处）、
//!   `"Failed to write to tcp_stream. Message too long."`，且同样有 `cmp $0xffff`
//!   与 `rol $0x8`。**尺寸比 1.449 超出 0.61–1.19 的闸**，这里靠字面量判等钉死；
//!   超闸的原因**未知**（arm64 侧把两条错误构造 out-line 到了不同的冷块。
//!   **推断**）。
//!
//! x86 `0x3d89e0` 就是 `docs/09` §6 里那句"broker 连接用的写入函数就是 `0x3d89e0`
//! （`cmp $0xffff` 限长、`rol $0x8` 转大端）"的那个函数 ⇒ 本模块是**所有** TCP 通道
//! （对局、broker、局域网直连）共用的帧层，不是某个通道的私有实现。
//!
//! ## 3. 帧头位型与控制流
//!
//! | # | 事实 | 证据 |
//! |---|---|---|
//! | 1 | 长度前缀 **2 字节、大端、只算负载** | arm64 `0x45c58c rev16`（读）/ `0x45c954 rev`+`lsr #0x10`（写）；x86 `rol $0x8` 两处；入房抓包 `0x0045`=69 |
//! | 2 | 读侧上限 **`0x1000` = 4096**，超了报 `"Message too large"`（17 B） | arm64 `0x45c590 cmp w24,#1,lsl #12`；x86 `0x3d8713` |
//! | 3 | 写侧上限 **`0xffff`**，超了报 `"Failed to write to tcp_stream. Message too long."`（48 B） | arm64 `0x45c8d0 lsr x8,x23,#0x10` + `cbz`；x86 `0x3d8ab0 cmp $0xffff` |
//! | 4 | 首次 peek 到 **0 字节**（对端关闭）⇒ `"Connection Lost"`（15 B） | arm64 `0x45c57c cbz x1` → `0x45c604` |
//! | 5 | peek 到 **不足**（`1` 或 `< len+2`）⇒ **不是错误**，返回"这次没有整帧" | arm64 `0x45c584 b.ne` → `0x45c6fc`（只写判别值、不写负载）；`0x45c6c4` 同 |
//! | 6 | 读侧 `read_exact` 读的是 **`len+2`** 字节（把头部一起消费掉），负载从 `buf+2` 开始 | arm64 `0x45c684 add w0,w24,#2`、`0x45c6d4`、`0x45c734 add x0,x22,#2` |
//! | 7 | 〔推断〕`io::Result<Option<GraphwarEvent>>`。Linux、Android 和 Windows `Ok(None)` 判别值 `0x8000_0000_0000_004a`，`Err` = `0x…4b` | `0x45c6fc` 写 `4a`；`0x45c5f0`/`0x45c66c` 写 `4b` + 负载；`GraphwarEvent` 判别值只有 0..=73（74 个），`4a`/`4b` 是它之后的两个 |
//! | 8 | Android 自定义 `io::Error` 的 `ErrorKind` 为 `Other`（`0x28`） | arm64 `0x45c5f8` / `0x45c664` `mov w0,#0x28`；`io::Error::_new` |
//!
//! ### 3.1 Linux 帧层与调用方如何区分空读和断线
//!
//! * 〔观测〕`0x…4a` = `Ok(None)`。半包停在 peek，不消费数据。完整帧解码失败
//!   也返回 None，但已消费该帧。Linux `0x3d890e` 调用 `0x5041b0`，
//!   `0x3d8914..0x3d893f` 原样复制 72 字节，二者在 `0x45a0e1` 汇合。
//! * 〔观测〕EOF 和非阻塞空读均返回 `0x…4b`。前者产生 Connection Lost，
//!   后者透传 WouldBlock，调用方在 `0x45a156` 依据错误种类 13 区分。
//!
//! ## 4. 调用方（谁在用这套帧，**观测**：arm64 `bl` 目标穷举）
//!
//! | 方向 | 调用方 | arm64 | 字节 |
//! |---|---|---|---|
//! | `write_event` | `GraphwarRemoteEventHandler::handle_client_remote_event` | `0x3e3ad0` | 13088 |
//! | `write_event` | `GraphwarClientConnectionHandler::disconnect` | `0x48a8a0` | 948 |
//! | `write_event` | `GraphwarClientConnectionHandler::forward_event` | `0x48ac54` | 464 |
//! | `write_event` | `GraphwarServerConnectionHandler::forward_event` | `0x48badc` | 332 |
//! | `write_event` | `GraphwarServerConnectionHandler::forward_connection_specific_event` | `0x48c02c` | 484 |
//! | `read_event` | `ServerBrokerRequestConnectionClient::process` | `0x3ea0cc` | 688 |
//! | `read_event` | `GraphwarClientConnectionHandler::tick` | `0x48b468` | 1084 |
//! | `read_event` | `GraphwarServerConnectionHandler::tick` | `0x48c644` | 1796 |
//!
//! ⇒ 三条通道（客户端在局、服务端、broker 客户端）**共用**这一个帧层。
//!
//! ## 5. 跨平台验证
//!
//! 〔观测〕`tools/stream_buffer_oracle.py --check --history` 使用原版的
//! `read_exact` 与 `write_all`，仅替代底层的 `peek`、`read`、`write`。
//! 传入已经分类的 `Interrupted` 时，前瞻直接报错，读满和写满会重试。
//! 其余读错误保留，写失败改报 `Other`。原始操作系统错误到种类的转换另计。
//! Android `0x821a6c` 的 Debug 表确认 `Other` 为 40。macOS 2.0.57/60
//! 同名种类编号 41。macOS 各样本的空读与错误首字依次为 `u64::MAX` 和
//! `u64::MAX - 1`。见验证 §113。
//!
//! ## 6. 入房首帧
//!
//! 〔逐位〕原版 2.0.60 `make_new_connection_request_event` 与
//! `fixtures/protocol_live_frames.jsonl` 中 tag 4 的负载一致。
//! 前缀 `00 45` 后紧接以下 69 字节，无 NUL 和换行。
//!
//! ```text
//! {"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}
//! ```

use crate::graphwar_event::GraphwarEvent;
use std::io::{self, Write};

/// 长度前缀的字节数（`u16` 大端）。
///
/// 档位：**逐位**（`rev16` / `rol $0x8`）。
pub const LEN_PREFIX_LEN: usize = 2;

/// 读侧单帧负载上限 = `0x1000`。超了整帧**拒收**（不截断、不跳过）。
///
/// 档位：**逐位**（arm64 `0x45c590 cmp w24,#1,lsl #12`；x86 `0x3d8713 cmp $0x1000,%ebp`）。
pub const MAX_MESSAGE_LEN: usize = 0x1000;

/// 写侧单帧负载上限 = `u16::MAX`。超了**不发**，直接报错。
///
/// 档位：**逐位**（arm64 `0x45c8d0 lsr x8,x23,#0x10` + `cbz`；x86 `0x3d8ab0 cmp $0xffff`）。
pub const MAX_FRAME_PAYLOAD: usize = 0xffff;

/// 对端关闭（peek 到 0 字节）时报的消息，15 字节。档位：**逐位**（`.rodata 0x19e385`）。
pub const MSG_CONNECTION_LOST: &str = "Connection Lost";

/// 帧长超过 [`MAX_MESSAGE_LEN`] 时报的消息，17 字节。档位：**逐位**（`.rodata 0x19e374`）。
pub const MSG_TOO_LARGE: &str = "Message too large";

/// `serde_json` 序列化失败时报的消息，26 字节。档位：**逐位**（`.rodata 0x19e3e2`）。
pub const MSG_SERIALIZE_FAILED: &str = "Failed to serialize event.";

/// 写不动时报的消息，30 字节。档位：**逐位**（`.rodata 0x19e394`）。
pub const MSG_WRITE_FAILED: &str = "Failed to write to tcp_stream.";

/// 负载超过 `u16` 时报的消息，48 字节。档位：**逐位**（`.rodata 0x19e3b2`）。
pub const MSG_WRITE_TOO_LONG: &str = "Failed to write to tcp_stream. Message too long.";

/// `Result<Option<GraphwarEvent>, io::Error>` 里 `Ok(None)` 的判别值。
///
/// Android 的逻辑变体号占 0..=73，`GameInfo` 直接使用首字段容量。
/// 其后的 `0x4a` = `None`、`0x4b` = `Err`。档位：**观测**
/// （`event_tags_arm64.py` 的 74 条 + `0x45c6fc` / `0x45c5f0` 的写点）。
pub const TAG_OK_NONE: u64 = 0x8000_0000_0000_004a;

/// 见 [`TAG_OK_NONE`]：`Err(io::Error)` 的判别值（错误指针在值槽 `+8`）。
pub const TAG_ERR: u64 = 0x8000_0000_0000_004b;

/// 两个自定义 `io::Error` 传入的 `ErrorKind` 实参。档位：**观测**（`0x45c5f8`/`0x45c664` `mov w0,#0x28`）。
/// Android `0x821a6c` 对应 `Other`。此数值仅用于核对该构建。
pub const CUSTOM_ERROR_KIND: u8 = 0x28;

/// 复原测试用传输抽象。线上委托给 `TcpStream` 和 `Read::read_exact`。
pub trait PeekRead {
    /// 看一眼不消费；返回实际可看字节数（可能少于请求）。
    fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize>;
    /// 精确读满；不足即错。
    fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()>;
}

impl PeekRead for std::net::TcpStream {
    fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        std::net::TcpStream::peek(self, buf)
    }

    fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()> {
        io::Read::read_exact(self, buf)
    }
}

impl<T: PeekRead + ?Sized> PeekRead for &mut T {
    fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        (**self).peek(buf)
    }

    fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()> {
        (**self).read_exact(buf)
    }
}

impl PeekRead for &[u8] {
    fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let n = buf.len().min(self.len());
        buf[..n].copy_from_slice(&self[..n]);
        Ok(n)
    }

    fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()> {
        io::Read::read_exact(self, buf)
    }
}

/// 〔观测〕Linux `0x3d86a0`、`0x3d89e0` 直接将流地址交给底层读写方法。
/// 泛型参数允许离线测试提供短读、短写和错误。
#[derive(Debug)]
pub struct GraphwarStreamBuffer<S> {
    /// 底层传输（原版是 `TcpStream`）。`null` 语义（`fd == -1`）由上层用 `Option` 表达。
    pub stream: S,
}

impl<S> GraphwarStreamBuffer<S> {
    /// 〔推断〕原版随连接初始化流字段。独立的 `new` 是复原端构造便利方法。
    pub fn new(stream: S) -> Self {
        GraphwarStreamBuffer { stream }
    }
}

impl<S: PeekRead> GraphwarStreamBuffer<S> {
    /// 〔观测〕Linux `0x3d86a0`、Android `0x45c51c`。只有首次 peek 为零才报断线。
    pub fn read_event(&mut self) -> io::Result<Option<GraphwarEvent>> {
        let mut head = vec![0u8; LEN_PREFIX_LEN];
        match self.stream.peek(&mut head)? {
            0 => return Err(io::Error::other(MSG_CONNECTION_LOST)),
            LEN_PREFIX_LEN => {}
            _ => return Ok(None),
        }

        let len = decode_len([head[0], head[1]]) as usize;
        if len > MAX_MESSAGE_LEN {
            return Err(io::Error::other(MSG_TOO_LARGE));
        }
        let mut frame = vec![0u8; LEN_PREFIX_LEN + len];
        if self.stream.peek(&mut frame)? != frame.len() {
            return Ok(None);
        }
        self.stream.read_exact(&mut frame)?;
        Ok(GraphwarEvent::deserialize(&frame[LEN_PREFIX_LEN..]))
    }
}

impl<S: Write> GraphwarStreamBuffer<S> {
    /// 〔观测〕Linux `0x3d89e0`、Android `0x45c818`。超限时不写前缀。
    pub fn write_event(&mut self, event: &GraphwarEvent) -> io::Result<()> {
        let payload = event
            .serialize()
            .ok_or_else(|| io::Error::other(MSG_SERIALIZE_FAILED))?;
        // 0x45c94c 给前缀单独分配两字节，两个写入期间均存活。
        let prefix = Vec::from(
            encode_len(payload.len()).ok_or_else(|| io::Error::other(MSG_WRITE_TOO_LONG))?,
        );
        // 0x45c970、0x45c9fc。两段写入的错误都替换为同一消息。
        self.stream
            .write_all(&prefix)
            .and_then(|()| self.stream.write_all(&payload))
            .map_err(|_| io::Error::other(MSG_WRITE_FAILED))
    }
}

/// 只算前缀：`u16` 大端。原版写侧的 `rev`+`lsr #0x10` 等价物。
pub fn encode_len(len: usize) -> Option<[u8; LEN_PREFIX_LEN]> {
    if len > MAX_FRAME_PAYLOAD {
        return None;
    }
    Some((len as u16).to_be_bytes())
}

/// 只读前缀：大端 → 长度。原版读侧的 `ldrh` + `rev16` 等价物。
pub fn decode_len(prefix: [u8; LEN_PREFIX_LEN]) -> u16 {
    u16::from_be_bytes(prefix)
}
