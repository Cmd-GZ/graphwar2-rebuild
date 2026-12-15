// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
use crate::graphwar_event as ge;
use crate::graphwar_life_manager::MISSING_STATE;
use crate::graphwar_plane_pos_manager::PosDef;
use crate::graphwar_turn_manager::{Team, TurnMode};

#[godot_api(secondary)]
impl EntityDrawer {
    /// 给一个实体建 **4 个子节点**（3 个 `Sprite2D` + 1 个 `RichTextLabel`）并摆好位置。
    ///
    /// 幂等：同一个 `id` 再调一次不会重复建节点（原版也是"懒建 + 复用"，见
    /// `entity_drawer::get_entity_*_sprite`），只会用新的坐标重摆。
    ///
    /// 返回：这个实体现在有**几个子节点**（恒 `4`，即 `ENTITY_CHILD_NODES.len()`）。
    #[func]
    fn spawn_entity(&mut self, id: i64, x: f64, y: f64) -> i64 {
        if u32::try_from(id).is_err() {
            return 0;
        }
        let board = BoardVec2::new(x, y);
        self.entities
            .entry(id)
            .and_modify(|existing| existing.board = board)
            .or_insert_with(|| EntityDisplay {
                ring_color: None,
                look: EntityLook::default_look(),
                board,
                name: GString::new(),
                dead_ticks: None,
            });
        self.relayout();
        4
    }

    /// 移除三张精灵表和标签表中存在的句柄。原版 retain 逐 id 查询位置
    /// （0x444468、0x444658 → 0x3c62b0），queue_free 在帧末释放节点。
    #[func]
    fn remove_entity(&mut self, id: i64) -> bool {
        let Ok(key) = u32::try_from(id) else {
            return false;
        };
        if self.entities.remove(&id).is_none() {
            return false;
        }
        for table in &mut self.sprites {
            if let Some(mut sprite) = table.remove(&key) {
                sprite.queue_free();
            }
        }
        if let Some(mut label) = self.name_labels.remove(&key) {
            label.queue_free();
        }
        if self.prep.remove(&id).is_some() {
            self.base_mut().queue_redraw();
        }
        true
    }

    /// 当前持有几个实体。
    #[func]
    fn entity_count(&self) -> i64 {
        if let Some(backend) = self.backend.as_ref().and_then(|weak| weak.upgrade()) {
            return backend.borrow().client.as_ref().map_or(0, |client| {
                client.get_module::<GraphwarPlanePosManager>().borrow().get_all_positions().len() as i64
            });
        }
        self.entities.len() as i64
    }

    /// 独立检查显式给名字，文本变化后立即重排。
    #[func]
    fn set_entity_name(&mut self, id: i64, name: GString) {
        let Some(entity) = self.entities.get_mut(&id) else {
            return;
        };
        entity.name = name.clone();
        if let Some(mut label) = self.get_entity_name_label(id) {
            label.set_text(&name);
        }
        self.relayout();
    }

    /// 独立检查的队色设置。实机由 0x4baa8c 对应的 push_color 传入。
    #[func]
    fn set_entity_name_color(&mut self, id: i64, color: Color) {
        let Some(entity) = self.entities.get_mut(&id) else {
            return;
        };
        entity.ring_color = Some(entity_drawer::Color::new(color.r, color.g, color.b, 1.0));
        if let Some(mut label) = self.get_entity_name_label(id) {
            label.add_theme_color_override(&StringName::from("default_color"), color);
        }
    }

    /// 设置"死了多少刻"（`None` 等价 = 还活着），返回这一帧的名字标签不透明度。
    ///
    /// 算术是 `entity_drawer::death_alpha`（`1 + ticks/(−60)`，封底 0；`ticks >= 60` ⇒ 0）。
    /// 负的 `ticks` 表示"复活"。
    #[func]
    fn set_entity_dead_ticks(&mut self, id: i64, ticks: i64) -> f64 {
        let dead_ticks = if ticks < 0 { None } else { Some(ticks as u32) };
        {
            let Some(entity) = self.entities.get_mut(&id) else {
                return 1.0;
            };
            entity.dead_ticks = dead_ticks;
        }
        self.relayout();
        match dead_ticks {
            None => 1.0,
            Some(t) => entity_drawer::death_alpha(t),
        }
    }

    /// `_ready` 被引擎调用过几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.ready_calls
    }

    /// 往位置表写一格：`set_position(id, (x, y, radius))`（原版 x86 `0x3c64c0`）。
    ///
    /// 三份 f64 的语义与线格式 `PosInfo` 的 `pos_x` / `pos_y` / `radius` 对齐
    /// （`PosDef` 见 `graphwar_plane_pos_manager` 模块 §四）。
    /// 副作用与原版一致：**同时发一条 `PosInfo`(tag 26)** 到本表的事件队列
    /// （[`Self::pos_event_count`] 数得到）。
    ///
    /// 返回 `false` = `id` 超出 `u32`（原版的键就是 `u32`）。
    #[func]
    fn pos_set_position(&mut self, id: i64, x: f64, y: f64, radius: f64) -> bool {
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        let pos = PosDef { pos_x: x, pos_y: y, radius };
        self.pos_manager.borrow().set_position(id, pos);
        self.base_mut().queue_redraw();
        true
    }

    /// 从位置表删一格：`handle_entity_removed_event`（原版 x86 `0x3c6b40`，只认 tag 14）。
    ///
    /// 返回"原来有没有"（原版这条路径**不发事件**）。
    #[func]
    fn pos_remove(&mut self, id: i64) -> bool {
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        let removed = self.pos_manager.borrow().get_position(id).is_some();
        self.pos_manager.borrow_mut().handle_entity_removed_event(
            &crate::graphwar_event::GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: id }),
        );
        if removed {
            self.base_mut().queue_redraw();
        }
        removed
    }

    /// 位置表里有几个实体（= `get_all_positions().len()`）。
    #[func]
    fn pos_count(&self) -> i64 {
        self.pos_manager.borrow().get_all_positions().len() as i64
    }

    /// `get_all_positions()` 的**原序**（散列序，`未知`）—— 只用于**观测**"原版那个顺序"，
    /// 绘制顺序**不许**依赖它。
    #[func]
    fn pos_ids_raw(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        for id in self.pos_manager.borrow().get_all_positions() {
            out.push(id as i64);
        }
        out
    }

    /// [`GraphwarPlanePosManager::get_all_positions_sorted`]：id 升序，用于诊断。实机 _draw 读取原表顺序。
    #[func]
    fn pos_ids_sorted(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        for id in self.pos_manager.borrow().get_all_positions_sorted() {
            out.push(id as i64);
        }
        out
    }

    /// 表里某个 id 的三份 f64：`[pos_x, pos_y, radius]`；没有这一格 ⇒ 空数组。
    #[func]
    fn pos_get_position(&self, id: i64) -> PackedFloat64Array {
        let mut out = PackedFloat64Array::new();
        let Ok(id) = u32::try_from(id) else {
            return out;
        };
        if let Some(pos) = self.pos_manager.borrow().get_position(id) {
            for v in [pos.pos_x, pos.pos_y, pos.radius] {
                out.push(v);
            }
        }
        out
    }

    /// 最近一次 `_draw` **实际画的实体 id 顺序**（观测点：排序有没有生效）。
    #[func]
    fn pos_drawn_ids(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        for id in &self.last_drawn_ids {
            out.push(*id);
        }
        out
    }

    /// 位置表那条事件队列里积了几条（`set_position` 每条 +1，tag 26 `PosInfo`）。
    #[func]
    fn pos_event_count(&self) -> i64 {
        self.pos_manager.borrow().event_queue.borrow().len() as i64
    }

    // -----------------------------------------------------------------------
    // 门控（任务 46）：`get_alive`(0x454950) + `is_on_turn`(0x462b50) 的真查询
    // -----------------------------------------------------------------------
    //
    // 原版 `EntityDrawer::draw` 的循环体（x86 `0x4b3130`–`0x4b34c3`）：
    //
    // ```text
    // 0x4b3199  call 0x454950      ; get_alive(id)  → 状态字节（1 活 / 0 死 / 2 查不到）
    // 0x4b319e  mov  r14d, eax
    // 0x4b31ac  call 0x462b50      ; is_on_turn(id) → bool
    // 0x4b31b1  mov  ebx, eax
    // 0x4b32e2  test r14b, r14b    ; 门 1：== 0（死）⇒ 跳过（**2 "查不到" 也算过**）
    // 0x4b34c3  test bl, bl        ; 门 2：false ⇒ 跳过
    // ```
    //
    // 两个 manager 原版从 `[root+0x1668] → backend+0x238 → get_module` 取
    // （Life `0x46c2c0` / Turn `0x46b740`）；本层经 `KernelBus` 的容器取回**同一类型**的那一份
    // （[`Self::gate_attach`]）。**拿不到**（没装通道 / 容器里没有）⇒ `gate_managers = None`
    // ⇒ `_draw` 的门回落 `prep` 成员近似 —— 上一轮的行为一条没删。
    //
    // 开发自测显式写入管理器，实际对局由客户端事件分派更新。
    /// 从 `KernelBus` 的容器里**按类型取回** `LifeManager` + `TurnManager`（= 原版 `draw` 里
    /// 那两次 `get_module`，x86 `0x46c2c0` / `0x46b740`），缓存到本类。
    ///
    /// 返回 `false` = **拿不到**（通道没装，或容器里缺其中一份）⇒ 门回落 `prep`。
    /// 原版每帧在 `draw` 里现取；本层缓存一次（`Rc` 共享，取回的是同一份 manager）。
    #[func]
    fn gate_attach(&mut self) -> bool {
        let Some(bus) = crate::_scaffold::root_wiring::kernel_bus() else {
            return false;
        };
        let (life, turn) = {
            let bus = bus.borrow();
            (bus.wiring().life_manager(), bus.wiring().turn_manager())
        };
        match (life, turn) {
            (Some(life), Some(turn)) => {
                self.gate_managers = Some(GateManagers { life, turn });
                true
            }
            _ => false,
        }
    }

    /// 丢掉缓存的 manager（模拟"拿不到 manager"），返回原来有没有。
    ///
    /// 之后 `_draw` 的门回落 `prep`（验收脚本用它断言回落分支）。
    #[func]
    fn gate_detach(&mut self) -> bool {
        self.gate_managers.take().is_some()
    }

    /// 有没有 attach 到两份 manager。
    #[func]
    fn gate_available(&self) -> bool {
        self.gate_managers.is_some()
    }

    /// 开关当前值（= 导出属性 `gate_query_enabled`）。
    #[func]
    fn gate_enabled(&self) -> bool {
        self.gate_query_enabled
    }

    /// 改开关，返回改完的值。`false` ⇒ 即使 attach 过也一律走 `prep` 近似。
    #[func]
    fn gate_set_enabled(&mut self, on: bool) -> bool {
        self.gate_query_enabled = on;
        self.base_mut().queue_redraw();
        on
    }

    /// 最近一次 `_draw` 的门数据源：`"managers"`（真查询）/ `"prep"`（回落/近似）。
    #[func]
    fn gate_source(&self) -> GString {
        GString::from(self.gate_source)
    }

    /// 累计"用真查询判过的 id"次数（观测点：>0 才证明门真的走了 manager）。
    #[func]
    fn gate_queried(&self) -> i64 {
        self.gate_queried
    }

    /// `LifeManager::get_alive`（x86 `0x454950`）的**原始状态字节**：`1` 活 / `0` 死 /
    /// `2` 查不到（`MISSING_STATE`）。拿不到 manager ⇒ `-1`。
    #[func]
    fn gate_alive(&self, id: i64) -> i64 {
        let Some(gate) = &self.gate_managers else {
            return -1;
        };
        let Ok(id) = u32::try_from(id) else {
            return -1;
        };
        i64::from(gate.life.borrow().get_alive(id).map_or(MISSING_STATE, u8::from))
    }

    /// `TurnManager::is_on_turn`（x86 `0x462b50`）= `id ∈ 当前士兵 ∪ 本回合玩家`。
    #[func]
    fn gate_on_turn(&self, id: i64) -> bool {
        match &self.gate_managers {
            Some(gate) => gate.turn.borrow().is_on_turn(id),
            None => false,
        }
    }

    /// `GraphwarTurnData::get_current_turn_players`（x86 `0x4627c0`）。
    ///
    /// 按 `TurnData[+0x58]` 分两支（任务 50）：同时回合 = 玩家表全部键；顺序回合 = 当前玩家一个
    /// （出场序表 `[+0x8]/[+0x10]` 的第 `[+0x18]` 个）。顺序支缺状态时见
    /// [`TurnManager::sequential_fallback`]（默认回落 = 旧行为）。
    #[func]
    fn gate_current_players(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        if let Some(gate) = &self.gate_managers {
            for id in gate.turn.borrow().get_current_turn_players() {
                out.push(id);
            }
        }
        out
    }

    /// `GraphwarTurnData::get_current_turn_soldiers`（x86 `0x4628d0`）。
    ///
    /// 同时回合 = 每玩家 `soldiers[cursor]`；顺序回合 = **当前玩家**的 `soldiers[cursor]`
    /// （`0x4629de`–`0x462ab4`；该玩家不在玩家表里 ⇒ 空集，不换人）。
    #[func]
    fn gate_current_soldiers(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        if let Some(gate) = &self.gate_managers {
            for id in gate.turn.borrow().get_current_turn_soldiers() {
                out.push(id);
            }
        }
        out
    }

    /// `GraphwarTurnManager::get_turn_mode`（x86 `0x462c10`）：`TurnData[+0x58]` 那个字节。
    ///
    /// `0` = 顺序回合、`1` = 同时回合（判别值与名字见 `graphwar_turn_manager` 模块文档 §7.1）。
    /// 拿不到 manager ⇒ `-1`。
    #[func]
    fn gate_turn_mode(&self) -> i64 {
        match &self.gate_managers {
            Some(gate) => i64::from(gate.turn.borrow().get_turn_mode().byte()),
            None => -1,
        }
    }

    /// **验收用的生产者**：真调 `GraphwarTurnManager::set_turn_mode`（x86 `0x462d20`）。
    ///
    /// 只收 `0` / `1`（严格版；二进制本身不校验，非 0 一律当同时回合）。原版这条写操作在
    /// 远端事件处理器（`TurnModeInfo`，`0x3e41ae`）、游戏服（`0x4500c0`）与 `game_state_manager`
    /// 的两态翻转（`0x476730`）里；本层还没有那些模块。
    #[func]
    fn gate_set_turn_mode(&mut self, mode: i64) -> bool {
        let Some(gate) = self.gate_managers.clone() else {
            return false;
        };
        let Ok(byte) = u8::try_from(mode) else {
            return false;
        };
        let Some(mode) = TurnMode::from_known_byte(byte) else {
            return false;
        };
        gate.turn.borrow_mut().set_turn_mode(mode);
        self.base_mut().queue_redraw();
        true
    }

    /// **验收用的生产者**：真调 `GraphwarTurnData::set_turn`（x86 `0x4638f0`）——
    /// 公告"这个玩家现在用这个士兵"，同时把**当前玩家游标**移到它身上。
    ///
    /// `soldier_id == 0` ⇒ 删掉该玩家的整条记录（`0x463a8b`），出场序表不动。
    #[func]
    fn gate_announce_turn(&mut self, player_id: i64, soldier_id: i64) -> bool {
        let Some(gate) = self.gate_managers.clone() else {
            return false;
        };
        gate.turn.borrow_mut().set_turn(player_id, soldier_id);
        self.base_mut().queue_redraw();
        true
    }

    /// 玩家**出场序表**（`TurnData[+0x8]/[+0x10]`，只由 `set_turn` 追加）。
    #[func]
    fn gate_turn_order(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        if let Some(gate) = &self.gate_managers {
            for id in gate.turn.borrow().turn_order() {
                out.push(*id);
            }
        }
        out
    }

    /// 当前玩家游标指向谁（`TurnData[+0x18]` 那一格）；`-1` = 没有（序表空 / 拿不到 manager）。
    #[func]
    fn gate_current_player(&self) -> i64 {
        match &self.gate_managers {
            Some(gate) => gate.turn.borrow().current_player().unwrap_or(-1),
            None => -1,
        }
    }

    /// 顺序支需要的状态齐不齐（模式 = 顺序 **且** 游标指得到一个玩家）。
    /// `false` + 顺序模式 ⇒ 走回落开关那条路。
    #[func]
    fn gate_sequential_state(&self) -> bool {
        match &self.gate_managers {
            Some(gate) => gate.turn.borrow().sequential_state_available(),
            None => false,
        }
    }

    /// 回落开关当前值（`TurnManager::sequential_fallback`，默认 `true`）。
    #[func]
    fn gate_sequential_fallback(&self) -> bool {
        match &self.gate_managers {
            Some(gate) => gate.turn.borrow().sequential_fallback(),
            None => false,
        }
    }

    /// 改回落开关，返回改完的值。`false` ⇒ 顺序支缺状态时按二进制返回**空集**。
    #[func]
    fn gate_set_sequential_fallback(&mut self, on: bool) -> bool {
        let Some(gate) = self.gate_managers.clone() else {
            return false;
        };
        let on = gate.turn.borrow_mut().set_sequential_fallback(on);
        self.base_mut().queue_redraw();
        on
    }

    /// **验收用的生产者**：真调 `GraphwarLifeManager::set_alive`（x86 `0x454b40`）。
    ///
    /// 原版这条写操作在远端事件处理器里（`life_info_event` 那条链）；本层还没有那个模块。
    /// 拿不到 manager ⇒ `false`。
    #[func]
    fn gate_set_alive(&mut self, id: i64, alive: bool) -> bool {
        let Some(gate) = self.gate_managers.clone() else {
            return false;
        };
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        gate.life.borrow_mut().set_alive(id, alive, None);
        self.base_mut().queue_redraw();
        true
    }

    /// **验收用的生产者**：在那个 `TurnManager` 上登记一个玩家（`player_id` + 轮转士兵表）。
    ///
    /// 游标从 0 起（[`crate::graphwar_turn_manager::PlayerTurns::new`] 的口径）。
    #[func]
    fn gate_set_turn(&mut self, player_id: i64, soldiers: PackedInt64Array) -> bool {
        let Some(gate) = self.gate_managers.clone() else {
            return false;
        };
        let ids: Vec<i64> = (0..soldiers.len()).map(|i| soldiers[i]).collect();
        gate.turn.borrow_mut().add_player(player_id, Team::One, ids);
        self.base_mut().queue_redraw();
        true
    }

    /// **验收用的生产者**：推进该玩家的游标到**下一个活着的士兵**（= `next_turn` `0x463da0`
    /// 的轮转那一半，存活谓词就是 `life_manager` 状态字节 `& 1`，`0x463fbb`）。
    ///
    /// 返回新的"当前士兵"，`-1` = 拿不到 manager / 没有该玩家。
    #[func]
    fn gate_advance_turn(&mut self, player_id: i64) -> i64 {
        let Some(gate) = self.gate_managers.clone() else {
            return -1;
        };
        let life = Rc::clone(&gate.life);
        // `TurnManager::next_shooter` 收的是**状态字节**（`& 1` 判活由它内部做，
        // 与 `0x463fbb` 的 `test $0x1` 同一个谓词）；越界 id 按"查不到"（2）处理。
        let next = gate.turn.borrow_mut().next_shooter(player_id, |soldier_id| {
            match u32::try_from(soldier_id) {
                Ok(id) => life.borrow().get_alive(id).map_or(MISSING_STATE, u8::from),
                Err(_) => MISSING_STATE,
            }
        });
        self.base_mut().queue_redraw();
        next.unwrap_or(-1)
    }

    /// 独立检查显式指定棋盘坐标、半径和小数 tick，保留手动设置的闭合起点。
    #[func]
    fn set_ring(&mut self, id: i64, x: f64, y: f64, pos_radius: f64, v: f64) {
        // 更新时**保留**已有的 base：原版 `map[i]` 是"该士兵的起始量"，不随每帧调用而变。
        let base = self.prep.get(&id).and_then(|p| p.base);
        self.prep.insert(
            id,
            PrepRing {
                board: BoardVec2::new(x, y),
                pos_radius,
                v,
                base,
            },
        );
        self.base_mut().queue_redraw();
    }

    /// 对应 `0x4b34e0`–`0x4b34e6` 的**查表命中**：哈希表里有这具士兵的起始量
    /// ⇒ `H = min(π/6 + (V − base)/60, 1.0733774899765125)`。
    ///
    /// 没标成准备态（没调过 [`Self::set_ring`]）时返回 `false` 且什么也不做。
    #[func]
    fn set_ring_base(&mut self, id: i64, base: f64) -> bool {
        let ok = match self.prep.get_mut(&id) {
            Some(prep) => {
                prep.base = Some(base);
                true
            }
            None => false,
        };
        if ok {
            self.base_mut().queue_redraw();
        }
        ok
    }

    /// 对应 `0x4b34e6 je 0x4b35b4`：**查不到** ⇒ `H` 恒为 `π/6`（60° 单段）。
    #[func]
    fn clear_ring_base(&mut self, id: i64) -> bool {
        let ok = match self.prep.get_mut(&id) {
            Some(prep) => {
                prep.base = None;
                true
            }
            None => false,
        };
        if ok {
            self.base_mut().queue_redraw();
        }
        ok
    }

    /// 删除独立节点的准备圈输入，返回删除前是否存在。
    #[func]
    fn clear_ring(&mut self, id: i64) -> bool {
        let removed = self.prep.remove(&id).is_some();
        if removed {
            self.base_mut().queue_redraw();
        }
        removed
    }

    /// 现在有几具士兵处于准备态（`_draw` 只画这些）。
    #[func]
    fn ring_count(&self) -> i64 {
        if let Some(backend) = &self.backend {
            let Some(backend) = backend.upgrade() else { return 0 };
            let backend = backend.borrow();
            let Some(client) = &backend.client else { return 0 };
            let modules = client.modules.borrow();
            let pos = modules.get_module::<GraphwarPlanePosManager>().unwrap();
            let turns = modules.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>().unwrap();
            let life = modules.get_module::<LifeState>().unwrap();
            let ids = pos.borrow().get_all_positions();
            return ids.into_iter().filter(|&id| {
                life.borrow().get_alive(id) != Some(false) && turns.borrow().is_on_turn(id)
            }).count() as i64;
        }
        self.prep.len() as i64
    }

    /// `_draw` 被引擎调用过几次（观测点）。
    #[func]
    fn draw_call_count(&self) -> i64 {
        self.draw_calls
    }

    /// 累计发出过几条 `draw_arc`（观测点）。
    #[func]
    fn drawn_arc_total(&self) -> i64 {
        self.arc_total
    }

    /// 累计发出过几个 `draw_polygon`（箭头，观测点）。
    #[func]
    fn drawn_polygon_total(&self) -> i64 {
        self.polygon_total
    }

    /// 最近一次 `_draw` 发了几条弧（一具准备态士兵恒 `3`）。
    #[func]
    fn last_arc_count(&self) -> i64 {
        self.last_arcs.len() as i64
    }

    /// 最近一次 `_draw` 用的 `draw_set_transform` 实参 `[pos.x, pos.y, scale.x, scale.y]`
    /// （`rotation` 恒 0 ⇒ 不返回；还没画过 ⇒ 四个 0）。
    ///
    /// 期望值 = [`ring_transform`]：`pos = size × 0.5`、`scale = (mirror ? -k : k, -k)`、
    /// `k = size.x / 50`。
    #[func]
    fn last_transform(&self) -> PackedFloat64Array {
        let mut out = PackedFloat64Array::new();
        for v in self.last_transform {
            out.push(v);
        }
        out
    }

    /// 最近一次 `_draw` 的第 `index` 条弧的**全部实参**，按 `draw_arc` 的形参序：
    ///
    /// ```text
    /// [cx, cy, radius, start_angle, end_angle, point_count, width, antialiased, r, g, b, a]
    /// ```
    ///
    /// 都是 **f32 加宽成 f64**的值 = 引擎真正收到的数。⚠️ 单位是**棋盘单位**（不是画布像素）：
    /// 原版把投影交给 `draw_set_transform`（见 [`ring_transform`]），所以 `cx/cy` 就是
    /// `PosInfo` 的 x/y 原值、`radius = pos_radius × 1.5`、`width = 0.3`。越界返回空数组。
    #[func]
    fn last_arc(&self, index: i64) -> PackedFloat64Array {
        let mut out = PackedFloat64Array::new();
        let Ok(index) = usize::try_from(index) else {
            return out;
        };
        let Some(a) = self.last_arcs.get(index) else {
            return out;
        };
        for v in [
            a.center.0 as f64,
            a.center.1 as f64,
            a.radius as f64,
            a.start_angle as f64,
            a.end_angle as f64,
            a.point_count as f64,
            a.width as f64,
            if a.antialiased { 1.0 } else { 0.0 },
            a.color.0 as f64,
            a.color.1 as f64,
            a.color.2 as f64,
            a.color.3 as f64,
        ] {
            out.push(v);
        }
        out
    }

    /// 最近一次 `_draw` 的第 `index` 个箭头多边形的顶点（**画布像素**）。
    ///
    /// 3 个顶点，按原版 push 顺序：尖端（半径 `r` 上）、底边（半径 `r+0.5`、`θ−6°`）、
    /// 底边（`θ+6°`）。越界返回空数组。
    #[func]
    fn last_polygon(&self, index: i64) -> PackedVector2Array {
        let mut out = PackedVector2Array::new();
        let Ok(index) = usize::try_from(index) else {
            return out;
        };
        let Some(points) = self.last_polys.get(index) else {
            return out;
        };
        for p in points {
            out.push(*p);
        }
        out
    }

    /// `_process` 被引擎调用过几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        self.process_calls
    }

    /// `on_resized` 被引擎调用过几次（`resized` 信号真的连上了吗）。
    #[func]
    fn resized_call_count(&self) -> i64 {
        self.resized_calls
    }

    /// 换一个实体的外观（三张贴图的名字），返回 `false` = 没有这个实体。
    ///
    /// **这是我方接线**：原版没有这个 `#[func]`。原版的名字**不在** `EntityDrawer` 的任何字段里——
    /// `get_entity_{skin,face,hat}_sprite` 缓存未命中时才 `get_module::<GraphwarGraphicsManager>`
    /// 再查那三张表（`+0x18/+0x48/+0x78`，键 = 实体 id），见 `docs/16-client.md` §46.3。
    /// 实机每层精灵第一次创建时读取名字。此接口用于独立预览，允许直接换图。
    ///
    /// 名字就是 `GraphwarTextureLoader` 三张表的键：皮肤 23 个、脸 17 个、帽子 28 个
    /// （`src/graphwar_texture_loader.rs` 的 `SKINS` / `FACES` / `HATS`）。靶子用
    /// `("target", "no_face", "no_hat")`——`res://skins/target.svg` 就在皮肤表里。
    #[func]
    fn set_entity_look(&mut self, id: i64, skin: GString, face: GString, hat: GString) -> bool {
        self.apply_look(
            id,
            EntityLook {
                skin: skin.to_string(),
                face: face.to_string(),
                hat: hat.to_string(),
            },
        )
    }

    /// 某个实体当前的三条外观名：`[skin, face, hat]`；没有这个实体 ⇒ 空数组。
    #[func]
    fn entity_look(&self, id: i64) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        if let Some(backend) = self.backend.as_ref().and_then(|weak| weak.upgrade()) {
            use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
            let backend = backend.borrow();
            let Some(client) = backend.client.as_ref() else { return out };
            let Ok(key) = u32::try_from(id) else { return out };
            if client.get_module::<GraphwarPlanePosManager>().borrow().get_position(key).is_none() {
                return out;
            }
            let graphics = client.get_module::<GraphwarGraphicsManager>();
            let graphics = graphics.borrow();
            for table in [&graphics.skins, &graphics.faces, &graphics.hats] {
                out.push(&GString::from(table.get(&key).map_or("", String::as_str)));
            }
            return out;
        }
        let Some(entity) = self.entities.get(&id) else {
            return out;
        };
        out.push(&GString::from(entity.look.skin.as_str()));
        out.push(&GString::from(entity.look.face.as_str()));
        out.push(&GString::from(entity.look.hat.as_str()));
        out
    }

    /// 某个实体第 `layer` 层（0 皮肤 / 1 脸 / 2 帽子）贴图的 `resource_path`。
    ///
    /// 真贴图 ⇒ `res://assets/skins/yellow.ctex` 这种；**纯色兜底 ⇒ 空串**
    /// （`ImageTexture::create_from_image` 造出来的资源没有路径）。验收脚本就靠这一条
    /// 区分"真贴图"与"退化"。
    #[func]
    fn sprite_texture_path(&self, id: i64, layer: i64) -> GString {
        let empty = GString::new();
        let Ok(key) = u32::try_from(id) else {
            return empty;
        };
        let Some(sprite) = usize::try_from(layer)
            .ok()
            .and_then(|i| self.sprites.get(i))
            .and_then(|table| table.get(&key))
        else {
            return empty;
        };
        sprite
            .get_texture()
            .map(|texture| texture.get_path())
            .unwrap_or(empty)
    }

    /// 贴图统计：`[从磁盘加载成功数, 退化纯色数, 缺失名字数]`（观测点）。
    #[func]
    fn texture_stats(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        out.push(self.loaded_textures);
        out.push(self.fallback_textures);
        out.push(self.missing_assets.len() as i64);
        out
    }

    /// 缺哪些资产（`"skins/yellow"` 这种，去重、保序）。空 = 全部命中。
    #[func]
    fn missing_assets(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for missing in &self.missing_assets {
            out.push(&GString::from(missing.as_str()));
        }
        out
    }

    /// 资产目录就绪吗（`<assets_root>/MANIFEST.tsv` 在不在）。
    ///
    /// 判据与 `client/src/ui/assets.gd` 的 `GwAssets::available()` 一致：以清单文件为准，
    /// "解了一半的目录不算就绪"。`assets_root` 为空串 ⇒ `false`。
    #[func]
    fn assets_available(&self) -> bool {
        if self.assets_root.is_empty() {
            return false;
        }
        let manifest = format!("{}/{}", self.assets_root, ASSETS_MANIFEST);
        FileAccess::file_exists(&GString::from(manifest.as_str()))
    }

    /// 订阅那 6 条事件（= 原版 `ready` 里的 6 次 `GraphwarBackend::subscribe_to_event`）。
    ///
    /// 返回真的订上去几条（原版 = 6）。第一次调用会**装**一条内核事件通道
    /// （[`crate::_scaffold::root_wiring::install_kernel_bus`]，幂等）。
    #[func]
    fn kernel_subscribe(&mut self) -> i64 {
        let bus = crate::_scaffold::root_wiring::install_kernel_bus();
        let mut bus = bus.borrow_mut();
        let mut n = 0;
        for name in entity_drawer::READY_EVENTS {
            if bus.subscribe(name) {
                n += 1;
            }
        }
        self.kernel_subscriptions = n;
        n
    }

    /// 往位置表里写一格：真调 `GraphwarPlanePosManager::set_position`（x86 `0x3c64c0`）。
    ///
    /// **这是给验收脚本用的生产端入口**（原版这条调用在 `graphwar_remote_event_handler`
    /// x86 `0x3e2830` 的 `0x3e3347`，本 crate 还没有那个模块）。返回 `false` = 通道没装。
    #[func]
    fn kernel_push_position(&mut self, id: i64, x: f64, y: f64, radius: f64) -> bool {
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        match crate::_scaffold::root_wiring::kernel_bus() {
            Some(bus) => bus.borrow().set_position(id, [x, y, radius]),
            None => false,
        }
    }

    /// 往外观表里写一格：真调 `GraphwarGraphicsManager::set_{skin,face,hat}_graphics`。
    ///
    /// `layer`：0 皮肤 / 1 脸 / 2 帽子（对应三张表 `+0x18` / `+0x48` / `+0x78`）。
    /// **验收用的生产端入口**（原版调用点在远端事件处理器与 game_state_manager，见 §46.3）。
    #[func]
    fn kernel_push_graphics(&mut self, id: i64, layer: i64, name: GString) -> bool {
        let Ok(id) = u32::try_from(id) else {
            return false;
        };
        let kind = match layer {
            0 => crate::graphwar_graphics_manager::GraphicsKind::Skin,
            1 => crate::graphwar_graphics_manager::GraphicsKind::Face,
            2 => crate::graphwar_graphics_manager::GraphicsKind::Hat,
            _ => return false,
        };
        match crate::_scaffold::root_wiring::kernel_bus() {
            Some(bus) => bus.borrow().set_graphics(kind, id, &name.to_string()),
            None => false,
        }
    }

    /// **一帧的通道处理**：先投递（只置脏），脏了就回表里拉（位置 + 外观）。
    ///
    /// 返回这一次投递给本类的订阅事件条数（`-1` = 通道没装）。
    /// 拉的动作与返回值分开记（[`Self::kernel_pulled`] / [`Self::ring_count`]），
    /// 因为原版这两步在**不同函数**里（`process_events` 置脏、`process`/`draw` 拉）。
    #[func]
    fn kernel_pump(&mut self) -> i64 {
        let Some(bus) = crate::_scaffold::root_wiring::kernel_bus() else {
            return -1;
        };

        // ① 投递：原版 `GraphwarEventHandler::process_events`（arm64 `0x486970`）→ 六条闭包
        let delivered = {
            let mut bus = bus.borrow_mut();
            bus.pump()
        };
        let mut mine = 0i64;
        for event in &delivered {
            let tag = event.wire_tag();
            self.kernel_last_tags.push(i64::from(tag));
            if Self::is_kernel_event(tag) {
                mine += 1;
            }
        }
        // 观测口只留最近 64 条（长会话里别无限长）
        if self.kernel_last_tags.len() > 64 {
            let drop = self.kernel_last_tags.len() - 64;
            self.kernel_last_tags.drain(..drop);
        }
        self.kernel_pumps += 1;
        self.kernel_events += mine;
        if mine > 0 {
            // 原版闭包唯一的一句：`self[+0x108] = 1`
            self.kernel_dirty = true;
        }

        // ② 拉位置表（原版 `draw` 0x4b2e32/0x4b314b、`process` 0x4b4f24/0x4b5004）
        //
        // ⚠️ **每次都拉**，不是"脏了才拉"：原版 `draw` 里 `get_all_positions` / `get_position`
        // 是无条件调用的（`0x4b2e32` / `0x4b314b` 在直线代码上，前面没有拿 `+0x108` 做分支）；
        // `+0x108` 那个脏标志在 `process` 里只管"要不要建新实体节点"那一段（`0x4b5044`）。
        let positions = bus.borrow().positions();
        let clock = bus.borrow().fractional_tick();
        let mut live: Vec<i64> = Vec::with_capacity(positions.len());
        for (id, pos) in positions {
            let id = i64::from(id);
            live.push(id);
            // `map[i]`（`base`）照旧由 `set_ring_base` 那条路给，拉的时候**保留**（独立检查）
            let base = self.prep.get(&id).and_then(|p| p.base);
            self.prep.insert(
                id,
                PrepRing {
                    board: BoardVec2::new(pos[0], pos[1]),
                    pos_radius: pos[2],
                    v: clock,
                    base,
                },
            );
        }
        // 表里没有的 ⇒ 不再画。原版 `draw` 遍历的就是这张表的**全部键**（`get_all_positions`）。
        self.prep.retain(|id, _| live.contains(id));
        self.kernel_pulled += live.len() as i64;

        // ③ 拉外观表（原版 `get_entity_{skin,face,hat}_sprite` 里那三次 `get_module` + 内联查表）
        let skins = bus.borrow().graphics(crate::graphwar_graphics_manager::GraphicsKind::Skin);
        let faces = bus.borrow().graphics(crate::graphwar_graphics_manager::GraphicsKind::Face);
        let hats = bus.borrow().graphics(crate::graphwar_graphics_manager::GraphicsKind::Hat);
        let mut looks: BTreeMap<i64, EntityLook> = BTreeMap::new();
        for (id, name) in skins {
            looks.entry(i64::from(id)).or_insert_with(EntityLook::default_look).skin = name;
        }
        for (id, name) in faces {
            looks.entry(i64::from(id)).or_insert_with(EntityLook::default_look).face = name;
        }
        for (id, name) in hats {
            looks.entry(i64::from(id)).or_insert_with(EntityLook::default_look).hat = name;
        }
        for (id, look) in looks {
            let changed = self.entities.get(&id).is_some_and(|entity| entity.look != look);
            if changed {
                self.apply_look(id, look);
                self.kernel_graphics_applied += 1;
            }
        }

        // ④ 每帧末尾清脏（原版 `process` x86 `0x4b5409` `mov byte [rbx+0x108],0`）——
        //    标志只活到"这一帧处理完"，所以 `kernel_dirty()` 读的是"上一次 pump 之后有没有新事件"。
        self.kernel_dirty = false;
        self.kernel_pulls += 1;
        self.base_mut().queue_redraw();
        mine
    }

    /// 摆虚拟时钟（`V` = 原版 `draw` 里 `0x4b2e10 call 0x519530` 那个读数）。
    ///
    /// **我方接线口**（同 `crate::graphwar_plane` 的 `set_fractional_tick`）：
    /// 容器里那个 `GraphwarTickHandler` 的基准是 `(0, 0)`，真读数会是 epoch 量级；
    /// 验收要可复现的角度就必须能把时钟摆到指定读数。`NaN` = 恢复读 tick handler。
    #[func]
    fn kernel_set_clock(&mut self, tick: f64) -> bool {
        let Some(bus) = crate::_scaffold::root_wiring::kernel_bus() else {
            return false;
        };
        bus.borrow_mut()
            .set_clock(if tick.is_nan() { None } else { Some(tick) });
        true
    }

    /// 时钟读数来自哪儿（`"override"` / `"tick_handler"` / `"none"`）。
    #[func]
    fn kernel_clock_source(&mut self) -> GString {
        match crate::_scaffold::root_wiring::kernel_bus() {
            Some(bus) => {
                let source = bus.borrow().clock_source();
                GString::from(source)
            }
            None => GString::from("none"),
        }
    }

    /// 原版的"脏"标志 `+0x108`（六条订阅闭包唯一会写的那一格）。
    #[func]
    fn kernel_dirty(&self) -> bool {
        self.kernel_dirty
    }

    /// `kernel_subscribe()` 真的订上去几条（原版 = 6）。
    #[func]
    fn kernel_subscriptions(&self) -> i64 {
        self.kernel_subscriptions
    }

    /// `kernel_pump()` 被调过几次。
    #[func]
    fn kernel_pumps(&self) -> i64 {
        self.kernel_pumps
    }

    /// 累计**投递给本类**的订阅事件条数。
    #[func]
    fn kernel_events(&self) -> i64 {
        self.kernel_events
    }

    /// 累计"因为脏了而回表里拉"的次数。
    #[func]
    fn kernel_pulls(&self) -> i64 {
        self.kernel_pulls
    }

    /// 累计从位置表里拉到的条目数（每次拉累加这个 ID 的总条数）。
    #[func]
    fn kernel_pulled(&self) -> i64 {
        self.kernel_pulled
    }

    /// 累计因为外观表变了而重贴图的实体数。
    #[func]
    fn kernel_graphics_applied(&self) -> i64 {
        self.kernel_graphics_applied
    }

    /// 最近若干次投递的事件判别值（按投递顺序，最多保留 64 条）。
    #[func]
    fn kernel_last_tags(&self) -> PackedInt64Array {
        let mut out = PackedInt64Array::new();
        for tag in self.kernel_last_tags.iter().rev().take(64).rev() {
            out.push(*tag);
        }
        out
    }

    #[func(rename = relayout)]
    fn inspect_relayout(&mut self) {
        self.relayout()
    }
}
