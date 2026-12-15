// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
use crate::graphwar_color_manager::{GraphwarColor, TEAM1_COLORS, TEAM2_COLORS, TEAM_POOL_LEN};
use crate::graphwar_tick_handler::{NANOS_PER_SECOND, NANOS_PER_TICK};

#[godot_api(secondary)]
impl GraphwarPlane {
    #[func]
    pub fn axis_drawer(&self) -> Gd<AxisDrawer> {
        self.axis_drawer.clone()
    }

    #[func]
    pub fn effect_drawer(&self) -> Gd<EffectDrawer> {
        self.effect_drawer.clone()
    }

    /// 兼容已导出的诊断入口。原版调用者直接调用 `clear_state`。
    #[func]
    pub fn clear_live_state(&mut self) {
        self.clear_state();
    }

    /// 返回指定玩家在主曲线绘制层中已落点的数量。
    #[func]
    pub fn curve_point_count(&self, player_id: i64) -> i64 {
        self.point_count(player_id).max(0)
    }

    #[func]
    pub fn curve_points(&self, player_id: i64) -> PackedVector2Array {
        i32::try_from(player_id).ok()
            .and_then(|id| self.function_drawer.line(id))
            .map(|line| line.get_points())
            .unwrap_or_default()
    }

    /// 棋盘坐标 → 像素（`graphwar_plane::to_pixel`：`x*1000/50 + 500`、`y*1000/50 + 300`）。
    #[func]
    fn to_pixel(&self, x: f64, y: f64) -> Vector2i {
        let (px, py) = gp::to_pixel(x, y);
        Vector2i::new(px, py)
    }

    /// 收一个脏矩形：`obstacle_partial_update_event` 的纯数据版。
    ///
    /// 返回 `PackedInt32Array[min_x, min_y, max_x, max_y]`（**角点**，不是 `Rect2i`）。
    ///
    /// ⚠️ 坏 tag 原版是 **`panic!()`**；本类**先拦**并返回空数组（panic 穿过 FFI 会 abort
    /// 整个进程）——这是一处**故意**与原版不同的行为，见文件头对照表。
    #[func]
    fn on_obstacle_partial_update(
        &mut self,
        tag: i64,
        x: f64,
        y: f64,
        size: f64,
    ) -> PackedInt32Array {
        let tag = tag.clamp(0, u32::MAX as i64) as u32;
        if !gp::is_partial_update_tag(tag) {
            godot_warn!(
                "GraphwarPlane::on_obstacle_partial_update 坏 tag {tag}（原版在这里 panic!）"
            );
            return PackedInt32Array::new();
        }
        pixels_of(self.plane.on_obstacle_partial_update(tag, x, y, size))
    }

    /// 脏矩形队列现在有几个。
    #[func]
    fn partial_update_count(&self) -> i64 {
        self.plane.partial_updates.len() as i64
    }

    /// 把本类的**虚拟时钟**摆到 `get_fractional_tick() == tick` 的那一刻（**我方接线口**）。
    ///
    /// 实机直接读取当前客户端的时钟。这里用于单节点探针和指定亚帧的回放截图。
    ///
    /// ```text
    /// n   = trunc(tick)                     ; ⇒ tick_source.current_tick（原版 M+0x40）
    /// sub = tick - n                        ; ⇒ 累加器之外的那点时间
    /// accum = n × 16_666_666 ns             ; ⇒ 原版 M+0x10/+0x18（`tick()` 每次加的量）
    /// now   = accum + round(sub × 0.016666666 × 1e9)   ; ⇒ 写进原版 M+0x20/+0x28
    /// ```
    ///
    /// 因为 [`GraphwarTickHandler::get_fractional_tick`] 就是
    /// `tick + ((now-base)-accum) / 0.016666666`，所以**整数 tick 读回来逐位相等**
    /// （`now - accum == 0` ⇒ 小数部分恰好 0.0）——验收脚本按整数 tick 断言不会因浮点抖动变红。
    ///
    /// 返回读回的 `get_fractional_tick()`。
    ///
    #[func]
    fn set_fractional_tick(&mut self, tick: f64) -> f64 {
        self.probe_time = true;
        let t = if tick.is_finite() { tick.max(0.0) } else { 0.0 };
        let n = t.trunc();
        let sub = t - n;
        let n_u32 = n.min(u32::MAX as f64) as u32;
        self.tick_source.current_tick = n_u32;
        self.tick_source.elapsed = std::time::Duration::from_nanos(n_u32 as u64 * NANOS_PER_TICK as u64);
        let sub_nanos = (sub * crate::graphwar_tick_handler::tick_seconds()
            * NANOS_PER_SECOND as f64)
            .round()
            .max(0.0) as u64;
        self.tick_source.set_elapsed_time(
            self.tick_source.elapsed + std::time::Duration::from_nanos(sub_nanos),
        );
        self.frame_sub_nanos = 0; // 轴被拨过 ⇒ 帧内余数作废（否则会多补/少补一个 tick）
        self.fractional_tick()
    }

    /// 现在的 tick = **原版 `GraphwarTickHandler::get_fractional_tick`（`0x519530`）的读数**。
    #[func]
    fn fractional_tick(&self) -> f64 {
        self.frame_ticks().1
    }

    /// **每帧推进时钟**（原版 `GraphwarGameClient::process` 每帧一次的那条驱动链）。
    ///
    /// 原版调用链（`观测`，地址口径 ELF vaddr）：
    ///
    /// ```text
    /// GraphwarGameClient::{0x515dc0, 0x516fd0}   per-frame（process / drive_frame）
    ///   → 槽 0x9bc468 → 0x518400   (graphwar_game_client.rs:132)
    ///     → 槽 0x9baf38 → 0x518240 (graphwar_game_client.rs:139)
    ///       → 0x519840 GraphwarTickHandler::tick   ; accum += 16_666_666 ns; tick += 1
    /// ```
    ///
    /// `tick()` 是**定步**的：每 `16_666_666 ns` 一个 tick（`0x51986c` 的 `add eax,0xfe502a`，
    /// `docs/06-verification.md` (6-63) 的真机读数也是 60.00 tick/s）。所以这里按帧间隔 `delta` 攒纳秒，
    /// 攒够一个 tick 就叫一次 [`GraphwarTickHandler::tick`]（一帧最多补
    /// [`GraphwarPlane::MAX_CATCHUP_TICKS`] 个，防长卡顿后一次追几千个 tick）。
    ///
    /// 不变量与 [`GraphwarPlane::set_fractional_tick`] 一致：
    /// `get_fractional_tick() == current_tick + (now-base-accum)/tick_seconds`，
    /// 且 `now-base = accum + 帧内余数` ⇒ 整数 tick 读数稳定、小数部分是真实的帧内相位。
    ///
    /// 返回推进后的 `get_fractional_tick()`。
    ///
    /// ⚠️ 本方法**不**喂点、不重画：喂点仍是原版那条路（`draw` 尾部 → [`feed_functions`]），
    /// 由 GDScript 侧每帧调 `queue_redraw`（`docs/06-verification.md` (6-137)）。
    #[func]
    fn drive_frame(&mut self, delta: f64) -> f64 {
        /// 一帧最多补几个 tick（10 s @ 60 Hz）：长卡顿后不让一帧追几千个。
        const MAX_CATCHUP_TICKS: u32 = 600;
        let (n, acc) = ticks_for_frame(self.frame_sub_nanos, delta, MAX_CATCHUP_TICKS);
        for _ in 0..n {
            self.tick_source.tick();
        }
        self.frame_sub_nanos = acc;
        self.frame_drive_total += 1;
        self.frame_tick_total += n as i64;
        // 时钟的 `now` 跟着累加器走（与 `set_fractional_tick` 同一条不变量）。
        self.tick_source.set_elapsed_time(
            self.tick_source.elapsed + std::time::Duration::from_nanos(self.frame_sub_nanos),
        );
        // 原版 `0x518400` 每 tick 之后**立刻**泵一次事件（`0x51849f call rbp`，
        // `rbp = [GOT 0x9baef8] = 0x3d3630`，`panic::Location` = `graphwar_event_handler.rs:467`），
        // `tick()` 推进发件箱的 `TickEvent`（每 tick 一条）与 `TickRequest`（每 60 tick 一条）
        // 就是被那一泵取走的。改前这里 `outbox.clear()` 直接丢 ⇒ 与 0x518400 不符，
        // 而且**逼出了第二台同源时钟**（`GwFlowClock` 自己再握一台 handler 复现 `%60` 节奏）。
        // 现在：drain 成计数，由 [`GraphwarPlane::take_tick_requests`] 交给唯一那台时钟的消费者
        // （`play_screen.gd::_online_poll_tick`）。**不丢事件**、也不让它无限长。
        self.frame_tick_requests = 0;
        for e in self.tick_source.take_outbox() {
            match e {
                crate::events::Event::TickRequest => {
                    self.frame_tick_requests += 1;
                    self.tick_requests_total += 1;
                }
                crate::events::Event::TickEvent => self.tick_events_total += 1,
                _ => {}
            }
        }
        self.fractional_tick()
    }

    /// 取走本帧的 `TickRequest` 条数（`drive_frame` 之后调；取走后清零）。
    ///
    /// 这是"**一台时钟**"的接口：节奏判据（`0x519840` 的 `current_tick % 60 == 0`）只在
    /// 平面这台 `GraphwarTickHandler` 里算，联机侧只是消费者。
    #[func]
    fn take_tick_requests(&mut self) -> i64 {
        let n = self.frame_tick_requests;
        self.frame_tick_requests = 0;
        n
    }

    /// 累计发出过几条 `TickRequest`（自检/取证用；与 `take_tick_requests()` 的总和一致）。
    #[func]
    fn tick_requests_total(&self) -> i64 {
        self.tick_requests_total
    }

    /// 累计发件箱里出现过几条 `TickEvent`（每 tick 一条；自检/取证用）。
    #[func]
    fn tick_events_total(&self) -> i64 {
        self.tick_events_total
    }

    /// 连上服务器那一下：`GraphwarTickHandler::handle_connected_to_server_event`
    /// （x86 **`0x519630`**，**不看**载荷，直接发一条 `TickRequest`），并立刻取走。
    ///
    /// 这就是联机开局"连上就发一条 `TickRequest`"的**唯一**来源（改前在 `GwFlowClock` 里
    /// 又抄了一份同源逻辑 ⇒ 两台时钟）。返回 `1`（条数，写成计数是为了与
    /// [`GraphwarPlane::take_tick_requests`] 同一形态）。
    #[func]
    fn tick_connected(&mut self) -> i64 {
        self.tick_source.handle_connected_to_server_event();
        // 新的联机会话开始 ⇒ **有意**丢掉上一局还没被取走的计数（否则会把旧局的 `TickRequest`
        // 当成新局的发出去）。连接这一下的那条由返回值给出、**不留在** `frame_tick_requests` 里，
        // 免得下一次 `take_tick_requests()` 把它再发一遍。
        self.frame_tick_requests = 0;
        for e in self.tick_source.take_outbox() {
            if matches!(e, crate::events::Event::TickRequest) {
                self.frame_tick_requests += 1;
                self.tick_requests_total += 1;
            } else if matches!(e, crate::events::Event::TickEvent) {
                self.tick_events_total += 1;
            }
        }
        let n = self.frame_tick_requests;
        self.frame_tick_requests = 0;
        n
    }

    /// 累计调过几次 [`GraphwarPlane::drive_frame`]（**我方计数**，验收用）。
    #[func]
    fn frame_drive_total(&self) -> i64 {
        self.frame_drive_total
    }

    /// 累计被 [`GraphwarPlane::drive_frame`] 推进过几个 tick（**我方计数**，验收用）。
    #[func]
    fn frame_tick_total(&self) -> i64 {
        self.frame_tick_total
    }

    /// 原版 `draw` 里那个 u32 tick（`0x4b6317` 的 `mov 0x58(%rbp),%ebx` = `M+0x40`）。
    #[func]
    fn integer_tick_now(&self) -> i64 {
        self.tick_source.current_tick as i64
    }

    /// 累计调过几次 `update_transform`（原版 `0x4b6147`）。
    #[func]
    fn transform_total(&self) -> i64 {
        self.transform_total
    }

    /// 上一次 `update_transform` 的实参：`{x, y, s, flip}`（**我方计数**，验收用）。
    #[func]
    fn last_transform(&self) -> VarDictionary {
        let (x, y, s, flip) = self.last_transform;
        let mut d = VarDictionary::new();
        d.set("x", x);
        d.set("y", y);
        d.set("s", s);
        d.set("flip", flip);
        d.set("flip_y", self.flip_y);
        let (sx, sy) = board_scale_xy(s as f32, flip, self.flip_y);
        d.set("scale_x", sx as f64);
        d.set("scale_y", sy as f64);
        d
    }

    /// `get_team_overview`（`0x4be6e0`）→ `flip`：把纯函数 [`flip_from_overview_bits`] 暴露出来，
    /// 好让 GDScript 侧按反汇编真值表对拍（`0x4b600d`–`0x4b6029`）。
    #[func]
    fn flip_from_overview_bits(&self, flags: i64) -> bool {
        flip_from_overview_bits(flags as u32)
    }

    /// 队色池（**逐位**）：`init_team_colors`（x86 `0x465070` / arm64 `0x49c660`）里的两张 6 色表。
    ///
    /// 原版是 `HashMap<u8, Vec<GraphwarColor>>`（键 = 队号 0/1）；本方法按队号取那一池，
    /// 返回 6 个 `Color`（`GraphwarColor` 三字节 = r,g,b，alpha 恒 1）。
    /// 表本体在 [`crate::graphwar_color_manager`]（`TEAM1_COLORS` / `TEAM2_COLORS`）。
    #[func]
    fn team_color_pool(&self, team: i64) -> PackedColorArray {
        let pool: &[GraphwarColor; TEAM_POOL_LEN] = match team {
            0 => &TEAM1_COLORS,
            1 => &TEAM2_COLORS,
            _ => return PackedColorArray::new(), // 原版没有这个队 ⇒ `add_team_color` 走随机兜底
        };
        let mut out = PackedColorArray::new();
        for c in pool {
            let (r, g, b) = c.triple();
            out.push(Color::from_rgba(
                r as f32 / 255.0,
                g as f32 / 255.0,
                b as f32 / 255.0,
                1.0,
            ));
        }
        out
    }

    /// 注入一条函数的采样点。
    ///
    /// 探针可直接注入点、起飞 tick 和线色。实机由函数表与颜色表提供。
    /// [`crate::graphwar_draw_util::GraphwarDrawUtil`] 只计算视角相关的四个布尔值。
    ///
    /// * `points`：**扁平 f64 数组** `[x0, y0, x1, y1, …]`。原版的点是 `(f64, f64)`（16 B/点，
    ///   `x` 在 `+0`、`y` 在 `+8`）——用 f64 而不是 `PackedVector2Array` 是为了不在入口就掉精度；
    ///   奇数长度时**丢掉最后一个**。
    /// * `active_tick`：起飞 tick（原版 value+0x74 的 u32）。
    /// * `color`：`0x00BBGGRR`，只在第一次建 `Line2D` 时用（同 `FunctionDrawer::update_function`）。
    ///
    /// 返回存下来的点数；`player_id` 超出 i32 ⇒ `-1`。
    ///
    /// 同一 id 重复注入 ⇒ **覆盖**点数组。已经画出去的点不会缩回去（`update_function` 的
    /// "变短不加点"，`0x498d5a`）——要让曲线从 0 重来，得先让它离开活跃窗口（或重建节点）。
    #[func]
    fn set_function_points(
        &mut self,
        player_id: i64,
        points: PackedFloat64Array,
        active_tick: i64,
        color: i64,
    ) -> i64 {
        let Ok(id) = i32::try_from(player_id) else {
            godot_warn!("GraphwarPlane::set_function_points player_id {player_id} 超出 i32");
            return -1;
        };
        let flat = points.as_slice();
        let mut pts: Vec<(f64, f64)> = Vec::with_capacity(flat.len() / 2);
        let mut i = 0;
        while i + 1 < flat.len() {
            pts.push((flat[i], flat[i + 1]));
            i += 2;
        }
        let len = pts.len() as i64;
        self.probe_functions.get_or_insert_with(Default::default).insert(
            id,
            FunctionEntry {
                points: pts,
                active_tick,
                color: (color as u32) & 0x00ff_ffff,
                active_tick_writes: 0,
            },
        );
        len
    }

    /// 原版 `GraphwarFunctionManager::set_function_active_tick`（x86 **`0x456b80`**）：
    /// 写起飞 tick（`FunctionState.value+0x74`）并发一条 `FunctionActive`(36)。
    ///
    /// 为什么单独一个入口：原版就是**两个独立的 setter**（`set_function_points` `0x456810`
    /// / `set_function_active_tick` `0x456b80`）⇒ 到达顺序无关。联机上 `FunctionPoints`
    /// 先到、`FunctionActive` 后到是常态（`fixtures/frame_match_events.txt` [phase2] 就是这个顺序）。
    ///
    /// tag 证据（load 码）：`0x456cd3 lea rax,[r9+0x25]`（`r9 = 0x7fff…ffff`）⇒ `0x8000…0024` = 36；
    /// 投递 `0x456ce1 call [0x9bac80]` → `0x3d3530 add_event`。
    ///
    /// 返回值：改到了几条（0 = 这个 id 还没有点序列 / 1 = 改了一条）。
    #[func]
    fn set_function_active_tick(&mut self, player_id: i64, active_tick: i64) -> i64 {
        // 0x456b80 — 写 value+0x74 后 add_event(tag 36 FunctionActive)
        let Ok(id) = i32::try_from(player_id) else {
            godot_warn!("GraphwarPlane::set_function_active_tick player_id {player_id} 超出 i32");
            return -1;
        };
        match self.probe_functions.as_mut().and_then(|table| table.get_mut(&id)) {
            Some(entry) => {
                entry.active_tick = active_tick.max(0);
                entry.active_tick_writes += 1;
                1
            }
            None => 0,
        }
    }

    /// 清掉所有函数（下次 `draw` 会把对应的 `Line2D` 也删掉）。
    ///
    /// 返回清掉几条。
    #[func]
    fn clear_function_points(&mut self) -> i64 {
        let Some(table) = self.probe_functions.as_mut() else {
            return 0;
        };
        let n = table.len() as i64;
        table.clear();
        n
    }

    #[func]
    fn active_function_ids(&self) -> PackedInt32Array {
        PackedInt32Array::from(self.visible_ids(self.frame_ticks().0).as_slice())
    }

    /// 存着几条函数。
    #[func]
    fn function_count(&self) -> i64 {
        if let Some(manager) = self.function_manager() {
            let functions = manager.borrow();
            let data = functions.data.lock().expect("function data mutex poisoned");
            return data.functions.values().filter(|e| e.points.is_some()).count() as i64;
        }
        self.probe_functions.as_ref().map_or(0, |table| table.len() as i64)
    }

    /// 某条函数现在存了几个点（没有这个 id ⇒ `-1`）。
    #[func]
    fn function_point_count(&self, player_id: i64) -> i64 {
        if let Some(manager) = self.function_manager() {
            let functions = manager.borrow();
            let data = functions.data.lock().expect("function data mutex poisoned");
            return u32::try_from(player_id).ok()
                .and_then(|id| data.get_function_points(id))
                .map_or(-1, |points| points.len() as i64);
        }
        i32::try_from(player_id)
            .ok()
            .and_then(|id| self.probe_functions.as_ref()?.get(&id))
            .map(|e| e.points.len() as i64)
            .unwrap_or(-1)
    }

    /// 累计调了几次 `FunctionDrawer::update_function`（**我方计数**）。
    #[func]
    fn function_write_total(&self) -> i64 {
        self.function_write_total
    }

    /// 累计调了几次 `FunctionDrawer::update_function_fade`（`0x4b6a0e`；**我方计数**）。
    #[func]
    fn function_fade_total(&self) -> i64 {
        self.function_fade_total
    }

    /// 上一次交给 `update_function_fade` 的 alpha（= `get_function_fade_on_tick` 的返回值）。
    #[func]
    fn last_fade_alpha(&self) -> f64 {
        self.last_fade_alpha
    }

    /// 某条函数的 `active_tick` 被 `set_function_active_tick` 改过几次（**我方计数**：
    /// 验收用它证"起飞 tick 真的来自 `FunctionActive` 事件"，而不是恒 0）。
    #[func]
    fn function_active_tick_writes(&self, player_id: i64) -> i64 {
        i32::try_from(player_id)
            .ok()
            .and_then(|id| self.probe_functions.as_ref()?.get(&id))
            .map(|e| e.active_tick_writes as i64)
            .unwrap_or(-1)
    }

    /// 某条函数当前的起飞 tick（原版 `value+0x74`；没有这个 id ⇒ `-1`）。
    #[func]
    fn function_active_tick_of(&self, player_id: i64) -> i64 {
        if let Some(manager) = self.function_manager() {
            return u32::try_from(player_id).ok()
                .and_then(|id| manager.borrow().get_function_active_tick(id))
                .map_or(-1, i64::from);
        }
        i32::try_from(player_id)
            .ok()
            .and_then(|id| self.probe_functions.as_ref()?.get(&id))
            .map(|e| e.active_tick)
            .unwrap_or(-1)
    }

    /// 累计追加了几个点（**我方计数**，应与 `FunctionDrawer::add_point_total()` 相等）。
    #[func]
    pub(crate) fn function_point_total(&self) -> i64 {
        self.function_point_total
    }

    /// 累计因为"不在场"而删掉几条线（`0x4b6418`）。
    #[func]
    fn removed_function_total(&self) -> i64 {
        self.removed_function_total
    }

    /// 因为"有曲线正在揭示"而请求重画的次数（`_process`）。
    #[func]
    fn reveal_redraw_count(&self) -> i64 {
        self.reveal_redraws
    }

    /// 冲刷脏矩形队列，返回冲掉几个（`_process` 每帧也会自动冲一次）。
    #[func]
    fn drain_partial_updates(&mut self) -> i64 {
        let n = self.plane.partial_updates.len() as i64;
        self.plane.partial_updates.clear();
        self.flushed_total += n;
        n
    }

    /// 实机经客户端订阅的三个障碍事件名，顺序见 `0x4b7a70`。
    #[func]
    fn ready_event_names(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for (name, _slot) in gp::READY_EVENTS {
            out.push(&GString::from(name));
        }
        out
    }

    /// `_draw` 被引擎调用过几次。
    #[func]
    fn draw_call_count(&self) -> i64 {
        self.draw_calls
    }

    /// 累计发出过几条 `draw_rect`。
    #[func]
    fn drawn_rect_total(&self) -> i64 {
        self.rect_total
    }

    /// `_process` 被引擎调用过几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        self.process_calls
    }

    /// 实际调用障碍绘制器的累计次数。
    #[func]
    fn obstacle_update_total(&self) -> i64 {
        self.obstacle_update_total
    }

    /// `_ready` 被引擎调用过几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.ready_calls
    }

    /// `on_resized` 被调到过几次。
    #[func]
    fn resized_call_count(&self) -> i64 {
        self.resized_calls
    }

    /// 累计从脏矩形队列里冲掉过几个框。
    #[func]
    fn flushed_total(&self) -> i64 {
        self.flushed_total
    }

    /// 因为脏矩形而请求重画的次数。
    #[func]
    fn dirty_redraw_count(&self) -> i64 {
        self.dirty_redraws
    }

    #[func(rename = feed_functions)]
    fn inspect_feed_functions(&mut self) -> i64 {
        self.feed_functions()
    }

    #[func(rename = mount_live_drawers)]
    fn inspect_mount_live_drawers(&mut self) -> bool {
        self.mount_live_drawers()
    }

    #[func(rename = entity_drawer)]
    fn inspect_entity_drawer(&self) -> Gd<EntityDrawer> {
        self.entity_drawer()
    }

    #[func(rename = set_axis_mode)]
    fn inspect_set_axis_mode(&mut self, mode: i64) {
        self.set_axis_mode(mode)
    }

    #[func(rename = feed_and_sync_transform)]
    fn inspect_feed_and_sync_transform(&mut self) -> i64 {
        self.feed_and_sync_transform()
    }

    #[func(rename = live_drawers_ready)]
    fn inspect_live_drawers_ready(&self) -> bool {
        self.live_drawers_ready()
    }
}
