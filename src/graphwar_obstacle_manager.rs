//! 原版障碍数据与管理器。Linux 入口、掩膜和事件载荷见 `tools/obstacle_manager_oracle.py`。
//! 旧 `ObstacleTable` 只作为独立验收探针，活体管理器的 80 B 对象同时承载行为和状态。
//!
//! # 一、这个模块里有什么（`观测`，arm64 2.0.60 `.symtab` 原文）
//!
//! | 函数 | arm64 | x86 2.0.60 | `panic::Location` |
//! |---|---|---|---|
//! | `GraphwarObstacleManager::new` | `0x426300` (284) | `0x3f2360` | `src/graphwar_obstacle_manager.rs:208:40` |
//! | `GraphwarObstacleManager::is_obstacle` | `0x425474` (528) | `0x3f15b0` | `:89:28`（与 `draw_circle` 共用锚） |
//! | `GraphwarObstacleManager::add_obstacle` | `0x425684` (492) | `0x3f17a0` | `:258:26` |
//! | `GraphwarObstacleManager::clear_obstacles` | `0x425870` (452) | `0x3f19a0` | `:252:41` |
//! | `GraphwarObstacleManager::destroy_obstacle` | `0x425a34` (492) | `0x3f1b30` | `:263:26` |
//! | `GraphwarObstacleManager::queue_destroy_obstacle` | `0x426094` (620) | `0x3f20f0` | `:269:26` |
//! | `GraphwarObstacleManager::handle_tick_event` | `0x425c20` (272) | `0x3f1d30` | `:295:18` |
//! | `GraphwarObstacleManager::generate_obstacles` | `0x425d30` (868) | `0x3f1e50` | `0x466c40` 调用，入口清图，循环 `0x3f1f4a` 加圆 |
//! | `GraphwarObstacleData::draw_circle` | `0x4251e0` (660) | `0x3f11e0` | `:89:28` |
//! | `GraphwarObstacleData::add_obstacle` | — | — | DLL `0x180103750` |
//! | `GraphwarObstacleData::get_send_data` | — | — | DLL `0x180103790` |
//! | `GraphwarObstacleData::destroy_obstacle` | — | — | DLL `0x180103820` |
//! | `GraphwarObstacleData::new` | — | — | DLL `0x180103860` |
//! | `GraphwarObstacleManager::is_destruction_queued` | — | — | DLL `0x180104450` |
//!
//! 表中标出 DLL 地址的四个数据方法由 Windows 2.0.60 符号定名。绘圆有独立 Linux 入口。
//!
//! # 二、80 字节 = **5 个字段**（`观测`，三份构建逐偏移一致）
//!
//! | 偏移 | 宽 | 类型 | 证据（指令地址） | 档位 |
//! |---|---|---|---|---|
//! | `+0x00` | 8 | `Weak<RefCell<GraphwarObstacleManager>>`（弱自句柄） | `new` 里做 `Weak::clone`：`cmn x21,#-1`（`Weak::new` 哨兵）→ `ldr x8,[x21,#0x8]`/`adds`/`str`（弱计数 +1）→ 塞进订阅闭包：arm64 `0x42633c`–`0x42635c`；x86 `0x3f2399`–`0x3f23a3`（`cmp r15,-1`、`inc [r15+8]`）；DLL `0x1801047f8`–`0x180104806`。构造点把 `RcBox` 指针写进该槽：arm64 `0x419b70` `stp xzr, x19, [x19, #0x10]`、DLL `0x18013f634` `mov %rsi,0x18(%rsi)`。析构交给 `drop_in_place<Weak<RefCell<GraphwarObstacleManager>>>`（`0x416ff8` / DLL `0x18013c480`） | **观测** |
//! | `+0x08` | 8 | `Rc<RefCell<GraphwarEventQueue>>` | 4 个入口都读它、`+0x10` 是 `RefCell` 借用位、`+0x18` 当 `&mut GraphwarEventQueue` 传给 `add_event`：arm64 `add_obstacle` `0x42572c`、`clear_obstacles` `0x4258d4`、`destroy_obstacle` `0x425adc`、`queue_destroy_obstacle` `0x42620c`；x86 `0x3f184b` / `0x3f1a05` / `0x3f1bde` / `0x3f228c`；DLL `0x180103b6f` 等。构造点第二实参（arm64 `x20`、DLL `%rdi`） | **观测** |
//! | `+0x10` | 8 | `Weak<RefCell<GraphwarModuleContainer>>` | `new` 的第三个实参（arm64 `x21`→`RcBox+0x28`；x86 `0x52313c` `r15`→`[rbx+0x28]`；DLL `%rbx`）。析构 `drop_in_place<Weak<RefCell<GraphwarModuleContainer>>>`（arm64 `0x419c2c`、DLL `0x18013f6e7`） | **观测** |
//! | `+0x18` | 8 | `Arc<Mutex<GraphwarObstacleData>>` | 查询与直接修改网格时读取此槽：arm64 `0x425488` / `0x4256a8` / `0x425888` / `0x425a58`；x86 `0x3f15bc` / `0x3f17b4` / `0x3f19b1` / `0x3f1b44`。锁字 `+0x10`、中毒位 `+0x14`、数据 `+0x18`（数据里 `ptr@+0x20`、`len@+0x28`）。析构 `Arc::drop_slow` + 存在 `drop_in_place<ArcInner<Mutex<GraphwarObstacleData>>>`（DLL `0x18013c810`） | **观测** |
//! | `+0x20` | 48 | `HashMap<u32, Vec<[f64; 3]>>`（待销毁队列） | `RawTable`：`ctrl@+0x20`、`bucket_mask@+0x28`、`growth_left@+0x30`、`items@+0x38`，`RandomState@+0x40`（16 B）。决定性指令：arm64 `0x425c50` `add x0, x0, #0x40` → `BuildHasher::hash_one`（`0x3ec7f0`）、`0x425c68` `add x0, x19, #0x20` → `RawTable::remove_entry`（`0x3c6620`）；x86 `0x3f2110` `lea r12,[rdi+0x40]`、`0x3f2128` `mov rcx,[r14+0x20]`；DLL `0x18010455f` / `0x180104577`。键 = 4 字节（`movl %esi, -0x20(%rcx,%r8)`，`cmpl %esi,-0x20(%r12)`）；值 = `Vec<[f64; 3]>`（插入时 `RawVec::grow_one`、元素步长 `0x18`、析构 `dealloc(ptr, 24*cap)`）；构造时 `RandomState` 来自线程局部 `KEYS`（DLL `0x18013f60f`–`0x18013f62c`） | **观测** |
//!
//! 尺寸的独立证据：`RcBox<RefCell<GraphwarObstacleManager>>` 的分配是
//! **`0x68` = 104 = 24 + 80**（arm64 `0x419aa4`、DLL `0x18013f562`，错误路径的
//! `handle_alloc_error(size=0x68)` 也对得上）。`+0x20 + 48 = 0x50 = 80` 自洽。
//!
//! `new` 的签名（`观测`）：`new(&mut GraphwarEventHandler, Rc<RefCell<GraphwarEventQueue>>,
//! Weak<RefCell<GraphwarModuleContainer>>) -> Rc<RefCell<Self>>`——第一个实参在构造完之后
//! 被拿去 `GraphwarEventHandler::subscribe_to_event("tick_event", len 0xa, 闭包)`
//! （arm64 `0x4263a0`、x86 `0x3f23f0` 经 GOT `0x9bac88`），这是这个管理器**唯一**一条订阅。
//!
//! # 三、内层 `GraphwarObstacleData` = **24 字节**：一张 1000×600 的字节网格（`观测`）
//!
//! `ArcInner<Mutex<GraphwarObstacleData>>` 的分配是 **`0x30` = 48 = 16 + 8 + 24**
//! （arm64 `0x419b00`、DLL `0x18013f5c6`）⇒ 内层 24 字节，正好是一个 `Vec<u8>` 的尺寸
//! （本工具链 `Vec` 的内存序是 `cap@0 / ptr@8 / len@0x10`，见 `Vec` 布局自检）：
//!
//! | `Data+` | 内容 | 证据 |
//! |---|---|---|
//! | `+0x00` | `cap` = **600000** | `movq $0x927c0, (%rsi)`（DLL `0x180103895`）；arm64 `0x419b24` |
//! | `+0x08` | `ptr`（600000 字节缓冲） | `%rdi`（`__rust_alloc(0x927c0, 1)` 的结果） |
//! | `+0x10` | `len` = **600000** | `movq $0x927c0, 0x10(%rsi)` |
//!
//! 缓冲用 `memset(0xff, 600000)` 初始化（DLL `0x18010388e`、arm64 `0x419af8`）⇒ **`0xff` = 空**。
//! 网格尺寸与索引式（`观测`，arm64 `is_obstacle` `0x4254c4`–`0x425534`，全是 `双精度` 常量）：
//!
//! ```text
//! x = trunc(1000.0 * p.x / 50.0 + 500.0)   ; 合法区间 [0, 999]   （cmp #0x3e7）
//! y = trunc(1000.0 * p.y / 50.0 + 300.0)   ; 合法区间 [0, 599]   （cmp #0x257）
//! index = y * 1000 + x                     ; mul w9, w9, #1000
//! 有障碍 ⇔ grid[index] != 0xff
//! ```
//!
//! ⇒ 600000 = 1000 × 600，与 `GraphwarObstacleData` 的 24 字节完全对得上。
//! 越界直接判为阻挡。填充值在 `0x3f1815` 为 0，在 `0x3f1ba5` 为 255。
//!
//! # 四、时间与事件
//!
//! 〔观测〕`0x3f20fe` 直接以传入的 u32 tick 为键，`0x3f2275..0x3f2288`
//! 保留三元组和插入次序。仅同键的 tick 会移除整桶。清图只重填网格，不动排队表。
//! `0x3f1840` 及 `0x3f1bd3` 在发事件前解锁，加圆和挖洞发布时网格可读。
//! `0x3f1a35` 清图事件发布时仍持锁。机器码探针在真实 add_event 入口逐次断言锁字。
//! 〔推断〕`draw_circle` 接收可写切片，依据是 rdi / rsi 分别传地址和长度。
//! 不能单凭寄存器排除编译器对 self 的拆分。

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_plane::to_pixel;
use crate::weak_caller::WeakCaller;

// 仅供旧的无引擎装配探针以及其回归测试使用。
pub use crate::_scaffold::obstacle_probe::ObstacleTable;

/// 原版 `GraphwarObstacleData`（**24 字节**，`观测`）：一张 1000×600 的字节网格。
///
/// 内存序与 `Vec<u8>` 完全相同（`cap@0 / ptr@8 / len@0x10`），`cap == len == 600000`。
/// 原版是"只含一个 `Vec<u8>` 的 newtype"还是裸 `Vec<u8>`，**在布局层不可区分**
/// （`推断`：newtype；依据是它有自己的类型名与 4 个方法）。
#[repr(transparent)]
pub struct GraphwarObstacleData {
    /// 网格：`index = y * 1000 + x`，`0xff` = 空。
    pub cells: Vec<u8>,
}

/// 网格宽（像素列）：`x = trunc(1000 * p.x / 50 + 500)` 的上界 + 1（`观测`）。
pub const GRID_COLS: usize = 1000;
/// 网格高（像素行）：`y = trunc(1000 * p.y / 50 + 300)` 的上界 + 1（`观测`）。
pub const GRID_ROWS: usize = 600;
/// 空标记：原版 `memset(0xff, 600000)`（`观测`）。
pub const CELL_EMPTY: u8 = 0xff;

impl GraphwarObstacleData {
    /// 原版 `GraphwarObstacleData::new`（DLL `0x180103860`）：分配 600000 字节、填 `0xff`。
    pub fn new() -> Self {
        Self {
            cells: vec![CELL_EMPTY; GRID_COLS * GRID_ROWS],
        }
    }

    /// 原版 `is_obstacle` 的索引式（`观测`，arm64 `0x4254c4`–`0x425534`）。
    pub fn index_of(x: f64, y: f64) -> Option<usize> {
        let (px, py) = to_pixel(x, y);
        if (px as u32) < GRID_COLS as u32 && (py as u32) < GRID_ROWS as u32 {
            Some(py as usize * GRID_COLS + px as usize)
        } else {
            None
        }
    }

    /// Linux `0x3f11e0`。每一行先硬填闭区间，再只走左右两小段抗锯齿边缘。
    /// `0x9bb280 → 0x9302b0` 为 floor，`0x9bb288 → 0x930650` 为 ceil。
    /// 圆心完全在画布之外时硬填的两个端点也分别钳位，仍可能落下一个边界像素。
    pub fn draw_circle(mask: &mut [u8], x: f64, y: f64, radius: f64, fill: u8) {
        let (px, py) = to_pixel(x, y);
        let r = (radius * 1000.0 / 50.0) as i32;
        if r < 0 {
            return;
        }
        let inner_sq = r.wrapping_mul(r);
        let outer = r.wrapping_add(1);
        let outer_sq = outer.wrapping_mul(outer);
        let max_x = GRID_COLS as i32 - 1;
        // 0x3f12d0..0x3f12f6 跳过画布外行。收窄迭代范围，避免极大半径浪费空循环。
        let first = (-r).max(py.saturating_neg());
        let last = r.min((GRID_ROWS as i32 - 1).saturating_sub(py));
        for dy in first..=last {
            let row = py.saturating_add(dy);
            if (row as u32) >= GRID_ROWS as u32 {
                continue;
            }
            let base = row as usize * GRID_COLS;
            let dy_sq = dy.wrapping_mul(dy);
            let half = f64::from(inner_sq.wrapping_sub(dy_sq)).sqrt().floor() as i32;
            let edge = f64::from(outer_sq.wrapping_sub(dy_sq)).sqrt().ceil() as i32;
            let left = px.saturating_sub(half).clamp(0, max_x) as usize;
            let right = px.saturating_add(half).clamp(0, max_x) as usize;
            mask[base + left..=base + right].fill(fill);

            // 0x3f1460..0x3f14dc。向上取整后仍用距离平方剔除环外点。
            for dx in (-edge..-half).chain(half + 1..=edge) {
                let col = px.saturating_add(dx);
                if (col as u32) >= GRID_COLS as u32 {
                    continue;
                }
                let squared = dx.wrapping_mul(dx).wrapping_add(dy_sq);
                if squared > outer_sq {
                    continue;
                }
                let old = &mut mask[base + col as usize];
                let distance = (f64::from(squared).sqrt() - f64::from(r)).abs();
                *old = ((1.0 - distance) * f64::from(fill) + distance * f64::from(*old)) as u8;
            }
        }
    }

    /// Windows 0x180103750，Linux 内联到 0x3f1817。
    pub fn add_obstacle(&mut self, [x, y]: [f64; 2], radius: f64) {
        Self::draw_circle(&mut self.cells, x, y, radius, 0);
    }

    /// 观测，Windows 0x180103790。按 len 分配并复制整段数据给工作线程。
    /// 原版返回值为三字布局，具体源码类型（Vec 或其单字段包装）为推断。
    pub fn get_send_data(&self) -> Vec<u8> {
        self.cells.clone()
    }

    /// Windows 0x180103820，Linux 内联到 0x3f1baa。
    pub fn destroy_obstacle(&mut self, [x, y]: [f64; 2], radius: f64) {
        Self::draw_circle(&mut self.cells, x, y, radius, CELL_EMPTY);
    }
}

impl Default for GraphwarObstacleData {
    fn default() -> Self {
        Self::new()
    }
}

/// 原版 `GraphwarObstacleManager` —— **80 字节 / 5 个字段**（`观测`）。
#[repr(C)]
pub struct GraphwarObstacleManager {
    /// `+0x00`：指向自己的弱句柄（`new` 里克隆一份塞进 `tick_event` 的订阅闭包）。
    pub self_weak: Weak<RefCell<GraphwarObstacleManager>>,
    /// `+0x08`：事件队列（`add_obstacle` / `clear_obstacles` / `destroy_obstacle` /
    /// `queue_destroy_obstacle` 四个入口都往里 `add_event`）。
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    /// `+0x10`：容器弱句柄。
    pub container: Weak<RefCell<GraphwarModuleContainer>>,
    /// `+0x18`：网格（`Arc<Mutex<…>>`，读写网格时拿这把锁）。
    pub data: Arc<Mutex<GraphwarObstacleData>>,
    /// `+0x20`（48 B）：`tick → 该 tick 要销毁的圆`（`(x, y, r)` 三元组）。
    ///
    /// 键 4 字节、值 `Vec<[f64; 3]>`（元素 24 B）——`观测`：插入走 `RawVec::grow_one`、
    /// 析构按 `dealloc(ptr, 24 * cap)` 释放、`handle_tick_event` 用 tick 直接 `remove_entry`。
    pub pending_destroy: HashMap<u32, Vec<[f64; 3]>>,
}

/// 编译期硬闸：原版 `GraphwarObstacleManager` 是 **80 字节**。
const _: () = assert!(std::mem::size_of::<GraphwarObstacleManager>() == 80);
/// 编译期硬闸：内层 `GraphwarObstacleData` 是 **24 字节**（一个 `Vec<u8>` 的尺寸）。
const _: () = assert!(std::mem::size_of::<GraphwarObstacleData>() == 24);

impl GraphwarObstacleManager {
    /// 原版尺寸（80 B），给 `root_wiring` 的台账用。
    pub const SIZE: usize = std::mem::size_of::<GraphwarObstacleManager>();

    pub fn get_data(&self) -> Arc<Mutex<GraphwarObstacleData>> {
        Arc::clone(&self.data)
    }

    /// Linux 0x3f2360 → 0x523020 造 Rc，`0x3f23f0` 只订阅 tick_event。
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                container,
                data: Arc::new(Mutex::new(GraphwarObstacleData::new())),
                pending_destroy: HashMap::new(),
            })
        });
        let caller = manager.borrow().self_weak.clone();
        // 0x955198 + 0x20 → 0x3f2460 → 0x3d20c0 → 0x3f1d30。
        handler.subscribe_to_event("tick_event", Box::new(move |event| {
            WeakCaller::call(caller.clone(), Self::handle_tick_event, event);
        }));
        manager
    }

    /// macOS 2.0.60 x86_64 0x1959e0，arm64 0x99428。
    /// 首次生成障碍纹理前，在锁内复制整张掩膜。返回后可独立修改原网格。
    pub fn get_image(&self) -> Vec<u8> {
        self.data.lock().unwrap().cells.clone()
    }

    /// 0x3f1604 / 0x3f1645 从 RSI 指向的两个 f64 取坐标。数组与借用的源码区别为推断。
    /// Linux 0x3f15b0。越界分支保留 0x3f1669 的 true，界内有一字节非白即阻挡。
    pub fn is_obstacle(&self, [x, y]: [f64; 2]) -> bool {
        let data = self.data.lock().unwrap();
        match GraphwarObstacleData::index_of(x, y) {
            Some(index) => data.cells[index] != CELL_EMPTY,
            None => true,
        }
    }

    /// Linux 0x3f17a0，`0x3f1884` 发布原始坐标和半径。
    pub fn add_obstacle(&self, [x, y]: [f64; 2], radius: f64) {
        self.data.lock().unwrap().add_obstacle([x, y], radius);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::AddObstacle(ge::AddObstacleEvent {
                pos_x: x,
                pos_y: y,
                radius,
            }));
    }

    /// Linux 0x3f19a0。只清空现有网格，待销毁记录保留，`0x3f1a35` 时锁还在。
    pub fn clear_obstacles(&self) {
        let mut data = self.data.lock().unwrap();
        data.cells.fill(CELL_EMPTY);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}));
    }

    /// Linux 0x3f1b30，`0x3f1c17` 发布此次挖洞的实际半径。
    pub fn destroy_obstacle(&self, [x, y]: [f64; 2], radius: f64) {
        self.data.lock().unwrap().destroy_obstacle([x, y], radius);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent {
                pos_x: x,
                pos_y: y,
                radius,
            }));
    }

    /// Linux 0x3f1e50，arm64 0x425d30。先清图，再按随机流逐个生成并发布。
    /// 随机字源由调用者传入，便于重放原版 0x47f700 的返回值序列。
    pub fn generate_obstacles(&self, next: &mut dyn FnMut() -> u64, min_count: i32) {
        self.clear_obstacles();
        for obstacle in Self::scatter(next, min_count) {
            self.add_obstacle([obstacle.x, obstacle.y], obstacle.r);
        }
    }

    pub(crate) fn scatter<'a>(
        next: &'a mut dyn FnMut() -> u64,
        min_count: i32,
    ) -> impl Iterator<Item = crate::graphwar_level_generator::Obstacle> + 'a {
        use crate::_scaffold::rng::WordRng;
        use crate::graphwar_level_generator::Obstacle;
        use rand::Rng;
        use rand_distr::{Distribution, Normal};

        // Android 0x425d68 / 0x425db0 装入 [15, 7] 与 [2.6, 1.6]。
        // 0x425d80 与 0x425e4c 调同一 Normal::sample，随后按 x、y 取两个 f64。
        let mut rng = WordRng(next);
        let count = Normal::new(15.0_f64, 7.0).unwrap().sample(&mut rng) as i32;
        let radius = Normal::new(2.6_f64, 1.6).unwrap();
        (0..count.max(min_count)).map(move |_| {
            let r = radius.sample(&mut rng).max(0.8);
            let x = (2.0 * r + 25.0) * (2.0 * rng.gen::<f64>() - 1.0);
            let y = (2.0 * r + 15.0) * (2.0 * rng.gen::<f64>() - 1.0);
            Obstacle { x, y, r }
        })
    }

    /// Linux 0x3f20f0。调用方决定到期 tick，0x3f22c6 在插入后发布 tag 42。
    pub fn queue_destroy_obstacle(&mut self, [x, y]: [f64; 2], radius: f64, tick: u32) {
        self.pending_destroy
            .entry(tick)
            .or_default()
            .push([x, y, radius]);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::QueueDestroyObstacle(ge::QueueDestroyObstacleEvent {
                pos_x: x,
                pos_y: y,
                radius,
                tick,
            }));
    }

    /// Linux 0x3f1d30。0x3f1d80 按键移出整桶，0x3f1dc4 从每个元素 +16 取半径。
    pub fn handle_tick_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::Tick(ge::TickEvent { current_tick }) = event else {
            panic!("GraphwarObstacleManager expected TickEvent");
        };
        if let Some(circles) = self.pending_destroy.remove(current_tick) {
            for [x, y, radius] in circles {
                self.destroy_obstacle([x, y], radius);
            }
        }
    }

    /// Windows 0x180104450。按坐标与半径匹配所有桶，使用浮点相等。
    pub fn is_destruction_queued(&self, [x, y]: [f64; 2], radius: f64) -> bool {
        self.pending_destroy
            .values()
            .any(|entries| entries.contains(&[x, y, radius]))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::mem::{offset_of, size_of};

    /// 5 个字段偏移 + 总尺寸 == 原版（`观测`，三份构建逐偏移一致，见文件头表格）。
    #[test]
    fn layout_matches_the_original_80_bytes() {
        assert_eq!(size_of::<GraphwarObstacleManager>(), 80, "原版 80 字节");
        assert_eq!(offset_of!(GraphwarObstacleManager, self_weak), 0x00);
        assert_eq!(offset_of!(GraphwarObstacleManager, event_queue), 0x08);
        assert_eq!(offset_of!(GraphwarObstacleManager, container), 0x10);
        assert_eq!(offset_of!(GraphwarObstacleManager, data), 0x18);
        assert_eq!(offset_of!(GraphwarObstacleManager, pending_destroy), 0x20);
        // +0x20 + 48 = 0x50 = 80
        assert_eq!(size_of::<HashMap<u32, Vec<[f64; 3]>>>(), 48);
        assert_eq!(0x20 + size_of::<HashMap<u32, Vec<[f64; 3]>>>(), 80);
    }

    /// 内层 24 字节 = 一个 `Vec<u8>`（`观测`）；网格 1000×600 = 600000。
    #[test]
    fn inner_data_is_a_600000_byte_grid() {
        assert_eq!(size_of::<GraphwarObstacleData>(), 24);
        assert_eq!(offset_of!(GraphwarObstacleData, cells), 0);
        assert_eq!(size_of::<Vec<u8>>(), 24);
        assert_eq!(GRID_COLS * GRID_ROWS, 600_000);
        let d = GraphwarObstacleData::new();
        assert_eq!(d.cells.len(), 600_000);
        assert!(d.cells.iter().all(|b| *b == CELL_EMPTY));
        // 索引式：(0,0) 落在网格中心 ⇒ 500 + 1000*300
        assert_eq!(
            GraphwarObstacleData::index_of(0.0, 0.0),
            Some(300 * 1000 + 500)
        );
        assert_eq!(GraphwarObstacleData::index_of(-25.0, -15.0), Some(0));
        assert_eq!(GraphwarObstacleData::index_of(25.0, 15.0), None); // x=1000 越界
    }

    #[test]
    fn get_image_copies_only_live_cells_and_releases_the_lock() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let manager = GraphwarObstacleManager::new(&mut handler, queue, Weak::new());
        let manager = manager.borrow();
        for cells in [vec![], vec![0, 1, 2, 5, 255], (0..250).cycle().take(600_000).collect()] {
            manager.data.lock().unwrap().cells.clone_from(&cells);
            let snapshot = manager.get_image();
            let mut live = manager.data.try_lock().unwrap();
            if let Some(first) = live.cells.first_mut() {
                *first ^= 255;
            }
            assert_eq!(snapshot, cells);
        }
    }

    #[test]
    fn weak_subscription_does_not_retain_the_manager() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let m = GraphwarObstacleManager::new(&mut handler, queue.clone(), Weak::new());
        let weak = Rc::downgrade(&m);
        assert!(m.borrow().self_weak.ptr_eq(&weak));
        assert_eq!(handler.subscriber_count("tick_event"), 1);
        assert_eq!(GraphwarObstacleManager::SIZE, 80);
        m.borrow_mut().queue_destroy_obstacle([0.0, 0.0], 0.85, 12);
        drop(m);
        assert!(weak.upgrade().is_none());
        queue
            .borrow_mut()
            .add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: 12 }));
        assert_eq!(
            handler.process_observed(),
            vec![crate::events::Event::TickEvent]
        );
        assert!(queue.borrow().is_empty());
    }

    #[test]
    #[should_panic(expected = "expected TickEvent")]
    fn bad_dispatch_matches_explicit_panic_at_line_295() {
        let mut handler = GraphwarEventHandler::default();
        let m = GraphwarObstacleManager::new(&mut handler, Rc::default(), Weak::new());
        m.borrow_mut().handle_tick_event(&GraphwarEvent::TickRequest(ge::TickRequestEvent {}));
    }
}
