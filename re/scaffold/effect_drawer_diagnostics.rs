// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
use std::collections::BTreeMap;

const MAX_PHASE_BYTE: i64 = (Phase::COUNT - 1) as i64;

/// Standalone scheduled single-particle entry used by diagnostic harnesses.
struct ScheduledEffect {
    id: i64,
    data: EffectParticle,
    announced: bool,
}

impl ScheduledEffect {
    fn visible_at(&self, tick: u32) -> bool {
        tick >= self.data.start_tick && self.data.is_alive_at(tick)
    }
}

fn shared_integer_tick() -> Option<u32> {
    let bus = crate::_scaffold::root_wiring::kernel_bus()?;
    let slot = bus.borrow().wiring().tick_handler()?;
    let tick = slot.borrow().current_tick;
    Some(tick)
}

struct EffectDiagnostics {
    actual_tick_steps: i64,
    flip_y: bool,
    spawned_counts: [i64; 4],
    effects: Vec<EffectData>,
    scheduled: Vec<ScheduledEffect>,
    local_effect_id: u32,
    shared_clock: bool,
    now_tick: u32,
    draw_calls: i64,
    process_calls: i64,
    ready_calls: i64,
    transform_total: i64,
    circle_total: i64,
    polygon_total: i64,
    line_total: i64,
}

impl Default for EffectDiagnostics {
    fn default() -> Self {
        Self {
            actual_tick_steps: 0,
            flip_y: false,
            spawned_counts: [0; 4],
            effects: Vec::new(),
            scheduled: Vec::new(),
            local_effect_id: u32::MAX,
            shared_clock: false,
            now_tick: 0,
            draw_calls: 0,
            process_calls: 0,
            ready_calls: 0,
            transform_total: 0,
            circle_total: 0,
            polygon_total: 0,
            line_total: 0,
        }
    }
}

thread_local! {
    static EFFECT_DIAG: RefCell<BTreeMap<usize, EffectDiagnostics>> =
        const { RefCell::new(BTreeMap::new()) };
}

impl Drop for EffectDrawer {
    fn drop(&mut self) {
        let key = self.diag_key();
        let _ = EFFECT_DIAG.try_with(|map| {
            map.borrow_mut().remove(&key);
        });
    }
}

impl EffectDrawer {
    fn live_backend(&self) -> Option<Rc<RefCell<GraphwarBackend>>> {
        let root = Self::live_root(self.base().clone().upcast())?;
        let backend = root.bind().get_graphwar_backend();
        Some(backend)
    }

    fn diag_key(&self) -> usize {
        self as *const Self as usize
    }

    fn diag_inc_ready_calls(&self) {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().ready_calls += 1;
        });
    }

    fn diag_inc_process_calls(&self) {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().process_calls += 1;
        });
    }

    fn diag_inc_draw_calls(&self) {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().draw_calls += 1;
        });
    }

    fn diag_inc_actual_tick_steps(&self) {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().actual_tick_steps += 1;
        });
    }

    fn diag_advance_scheduled(&self) -> Vec<i64> {
        Self::advance_scheduled_for(self.diag_key(), || self.now_tick() as u32)
    }

    fn advance_scheduled_for(key: usize, now: impl FnOnce() -> u32) -> Vec<i64> {
        EFFECT_DIAG.with(|map| {
            if map.borrow().get(&key).is_none_or(|d| d.scheduled.is_empty()) {
                return Vec::new();
            }
            // Reading the clock can re-enter the diagnostics table.
            let now = now();
            let mut map = map.borrow_mut();
            let Some(diag) = map.get_mut(&key) else {
                return Vec::new();
            };
            let started: Vec<i64> = diag
                .scheduled
                .iter_mut()
                .filter_map(|effect| {
                    if !effect.announced && effect.visible_at(now) {
                        effect.announced = true;
                        Some(effect.id)
                    } else {
                        None
                    }
                })
                .collect();
            diag.scheduled.retain(|effect| effect.data.is_alive_at(now));
            started
        })
    }

    fn diag_draw_standalone(
        &self,
        size: impl FnOnce() -> (f32, f32),
        mut emit: impl FnMut(Primitive),
    ) {
        let now = self.now_tick() as u32;
        let (w, h) = size();
        let t = crate::_scaffold::effect_drawer_model::draw_transform(w, h, self.diag_get_flip_y());
        emit(Primitive::SetTransform(t));
        Self::draw_groups(&self.groups, now, &mut emit);
        self.diag_emit_standalone(now, &mut emit);
    }

    fn diag_emit_standalone(&self, now: u32, emit: impl FnMut(Primitive)) {
        let mut primitives = Vec::new();
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| {
            let map = map.borrow();
            let Some(diag) = map.get(&key) else {
                return;
            };
            for group in &diag.effects {
                primitives.extend(group.primitives(now));
            }
            for effect in &diag.scheduled {
                if effect.visible_at(now) {
                    primitives.extend(primitive(
                        Vec2D::new(0.0, 0.0),
                        &effect.data,
                        now,
                    ));
                }
            }
        });
        primitives.into_iter().for_each(emit);
    }

    fn diag_add_draw_totals(&self, transform: i64, circle: i64, polygon: i64, line: i64) {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.transform_total += transform;
            diag.circle_total += circle;
            diag.polygon_total += polygon;
            diag.line_total += line;
        });
    }

    fn now_tick(&self) -> i64 {
        let key = self.diag_key();
        let (shared_clock, local_tick) = EFFECT_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map_or((false, 0), |d| (d.shared_clock, d.now_tick))
        });
        let now = if self.live_backend().is_some() {
            self.clock.as_ref().map(|t| t.borrow().current_tick())
        } else if shared_clock {
            shared_integer_tick()
        } else {
            None
        };
        i64::from(now.unwrap_or(local_tick))
    }

    /// Advances standalone drawer instances manually; disabled when attached to a live backend.
    fn step(&mut self, delta_seconds: f64) -> i64 {
        let key = self.diag_key();
        let shared_clock = EFFECT_DIAG.with(|map| {
            map.borrow().get(&key).is_some_and(|d| d.shared_clock)
        });
        if self.live_backend().is_some() || shared_clock {
            return self.now_tick();
        }
        let now = EFFECT_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.now_tick = diag
                .now_tick
                .saturating_add(crate::_scaffold::effect_drawer_model::ticks_for_delta(delta_seconds));
            let now = diag.now_tick;
            for group in &mut diag.effects {
                group.step_effect(now, delta_seconds, |_| false);
            }
            now
        });
        let obstacle = crate::_scaffold::root_wiring::kernel_bus()
            .and_then(|bus| bus.borrow().wiring().obstacle_manager());
        if let Some(obstacle) = obstacle {
            let obstacle = obstacle.borrow();
            for group in self.groups.values_mut() {
                EffectDrawer::step_effect(group, &obstacle, now, delta_seconds);
            }
        } else {
            for group in self.groups.values_mut() {
                group.step_effect(now, delta_seconds, |_| false);
            }
        }
        now as i64
    }

    fn visible_data_copy(&self, index: i64) -> Option<EffectParticle> {
        let index = usize::try_from(index).ok()?;
        let now = self.now_tick() as u32;
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| {
            let map = map.borrow();
            let diag = map.get(&key)?;
            diag.effects
                .iter()
                .filter_map(|group| group.particles.first())
                .chain(
                    diag.scheduled
                        .iter()
                        .filter(|e| e.visible_at(now))
                        .map(|e| &e.data),
                )
                .nth(index)
                .copied()
        })
    }
    fn diag_read_flip_y(&self) -> bool {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| map.borrow().get(&key).is_some_and(|d| d.flip_y))
    }

    fn diag_write_flip_y(&mut self, value: bool) {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().flip_y = value;
        });
    }
}

#[godot_api(secondary)]
impl EffectDrawer {

    /// Explicit local preview entry. Network/replay groups originate from the
    /// typed EffectInfo manager notification, not a phase/lifetime mapping.
    #[func]
    fn spawn_group(&mut self, x: f64, y: f64, kind: i64) -> i64 {
        let Some(kind) = u8::try_from(kind).ok().and_then(EffectType::from_code) else {
            return -1;
        };
        let key = self.diag_key();
        let id = EFFECT_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            let id = diag.local_effect_id;
            diag.local_effect_id = id.wrapping_sub(1);
            id
        });
        let tick = self.now_tick() as u32;
        self.groups.insert(
            id,
            EffectData::new(Vec2D::new(x, y), kind, tick, rand::random::<f64>),
        );
        self.base_mut().queue_redraw();
        i64::from(id)
    }

    #[func]
    fn group_ids(&self) -> PackedInt64Array {
        let mut ids = PackedInt64Array::new();
        for &id in self.groups.keys() {
            ids.push(i64::from(id));
        }
        ids
    }

    #[func]
    fn group_kind(&self, id: i64) -> i64 {
        let Ok(id) = u32::try_from(id) else { return -1 };
        let Some(group) = self.groups.get(&id) else {
            return -1;
        };
        // 诊断反查。原版 56 B 组不另存 kind，区分同为 64 个粒子的两组时
        // 同时考虑相位转换前后。
        let kind = match group.particles.first().map(|p| p.phase) {
            Some(Phase::Polygon | Phase::CircleSmall) => EffectType::Explosion,
            Some(Phase::CircleLargeA | Phase::CircleLargeB) => EffectType::Death,
            Some(Phase::LineA) => EffectType::Spark,
            Some(Phase::LineB | Phase::CircleDark) => EffectType::Ash,
            None => return -1,
        };
        i64::from(kind.code())
    }

    #[func]
    fn group_particle_count(&self, id: i64) -> i64 {
        u32::try_from(id)
            .ok()
            .and_then(|id| {
                self.groups
                    .get(&id)
                    .map(|group| group.particles.len() as i64)
            })
            .unwrap_or(-1)
    }

    #[func]
    fn group_particle_state(&self, id: i64, index: i64) -> PackedFloat64Array {
        let mut out = PackedFloat64Array::new();
        let (Ok(id), Ok(index)) = (u32::try_from(id), usize::try_from(index)) else {
            return out;
        };
        if let Some(particle) = self
            .groups
            .get(&id)
            .and_then(|group| group.particles.get(index))
        {
            for value in [
                particle.pos.x,
                particle.pos.y,
                particle.vel.x,
                particle.vel.y,
                f64::from(particle.start_tick),
                f64::from(particle.duration_ticks),
                particle.phase as u8 as f64,
            ] {
                out.push(value);
            }
        }
        out
    }

    #[func]
    fn actual_particle_tick_steps(&self) -> i64 {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.actual_tick_steps))
    }

    /// Authoritative sessions/replays read the installed shared counter. Legacy
    /// local/test spawn_effect callers retain their existing explicit clock API.
    #[func]
    fn use_shared_clock(&mut self, enabled: bool) {
        let shared = if enabled { shared_integer_tick() } else { None };
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.shared_clock = enabled;
            if let Some(tick) = shared {
                diag.now_tick = tick;
            }
        });
    }

    /// 只用于诊断单粒子的绝对起始时刻和信号。
    #[func]
    fn receive_at(
        &mut self,
        effect_id: i64,
        x: f64,
        y: f64,
        phase: i64,
        duration_ticks: i64,
        start_tick: i64,
    ) -> i64 {
        let (Some(phase), Ok(start_tick), Ok(duration_ticks)) = (
            u8::try_from(phase).ok().and_then(Phase::from_byte),
            u32::try_from(start_tick),
            u32::try_from(duration_ticks),
        ) else {
            return -1;
        };
        let key = self.diag_key();
        let len = EFFECT_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.scheduled.push(ScheduledEffect {
                id: effect_id,
                data: EffectParticle::new(Vec2D::new(x, y), start_tick, duration_ticks, phase),
                announced: false,
            });
            diag.scheduled.len() as i64
        });
        self.base_mut().queue_redraw();
        len
    }

    #[func]
    fn visible_effect_ids(&self) -> PackedInt64Array {
        let now = self.now_tick() as u32;
        let key = self.diag_key();
        let mut ids = PackedInt64Array::new();
        EFFECT_DIAG.with(|map| {
            if let Some(diag) = map.borrow().get(&key) {
                for effect in &diag.scheduled {
                    if effect.visible_at(now) {
                        ids.push(effect.id);
                    }
                }
            }
        });
        for &id in self.groups.keys() {
            ids.push(i64::from(id));
        }
        ids
    }

    #[func]
    fn active_group_capacity(&self) -> i64 {
        self.groups.capacity() as i64
    }

    #[func]
    fn scheduled_count(&self) -> i64 {
        let key = self.diag_key();
        let scheduled_len = EFFECT_DIAG.with(|map| {
            map.borrow().get(&key).map_or(0, |d| d.scheduled.len())
        });
        (scheduled_len + self.pending_effects.len()) as i64
    }

    /// 仅为诊断创建一个单粒子组。
    ///
    /// * `start_tick` 取**当前** tick（原版的起始 tick 从 tick 模块来，本类自己数）；
    /// * `phase` 取 `0..=6`（[`Phase::COUNT`]），越界返回 `-1` 且**不建**——原版跳表越界是
    ///   未定义行为，本类不猜分支。
    ///
    /// 返回建完之后 `effect_count()`。
    #[func]
    fn spawn_effect(&mut self, x: f64, y: f64, phase: i64, duration_ticks: i64) -> i64 {
        if !(0..=MAX_PHASE_BYTE).contains(&phase) {
            godot_warn!("EffectDrawer::spawn_effect 相位越界 {phase}（有效 0..=6）");
            return -1;
        }
        let Some(phase) = Phase::from_byte(phase as u8) else {
            return -1;
        };
        let duration_ticks = duration_ticks.clamp(0, u32::MAX as i64) as u32;
        let center = Vec2D::new(x, y);
        let key = self.diag_key();
        let len = EFFECT_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            let particle = EffectParticle::new(center, diag.now_tick, duration_ticks, phase);
            diag.effects.push(EffectData::single_particle(
                Vec2D::new(0.0, 0.0),
                particle,
                diag.now_tick,
                0,
                duration_ticks,
            ));
            diag.effects.len() as i64
        });
        self.base_mut().queue_redraw();
        len
    }

    /// 按原版协议特效名生成统一粒子组，同时维护按种类统计的计数。
    #[func]
    pub fn spawn_named_effect(&mut self, kind: GString, x: f64, y: f64) -> i64 {
        let code = match kind.to_string().as_str() {
            "ExplosionEffect" => 0usize,
            "DeathEffect" => 1usize,
            "SparkEffect" => 2usize,
            "AshEffect" => 3usize,
            _ => return -1,
        };
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().spawned_counts[code] += 1;
        });
        self.spawn_group(x, y, code as i64)
    }

    /// 返回本局按种类累计的特效生成次数快照。
    #[func]
    pub fn spawned_counts(&self) -> VarDictionary {
        let key = self.diag_key();
        let counts = EFFECT_DIAG.with(|map| {
            map.borrow().get(&key).map_or([0; 4], |d| d.spawned_counts)
        });
        let mut d = VarDictionary::new();
        let total: i64 = counts.iter().sum();
        d.set("total", total);
        d.set("ExplosionEffect", counts[0]);
        d.set("DeathEffect", counts[1]);
        d.set("SparkEffect", counts[2]);
        d.set("AshEffect", counts[3]);
        d
    }

    /// 清空所有特效元素。
    #[func]
    pub fn clear_effects(&mut self) {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| {
            if let Some(diag) = map.borrow_mut().get_mut(&key) {
                diag.effects.clear();
                diag.scheduled.clear();
                diag.spawned_counts = [0; 4];
            }
        });
        self.groups.clear();
        self.pending_effects.clear();
        self.base_mut().queue_redraw();
    }

    /// Drawable elements only; future authoritative births are scheduled, not visible.
    #[func]
    fn effect_count(&self) -> i64 {
        let key = self.diag_key();
        let effects_len = EFFECT_DIAG.with(|map| {
            map.borrow().get(&key).map_or(0, |d| d.effects.len() as i64)
        });
        effects_len + self.visible_effect_ids().len() as i64
    }

    /// 直接把当前 tick 设成某个值（验收脚本用它对齐期望值）。
    #[func]
    fn set_now_tick(&mut self, tick: i64) {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().now_tick =
                tick.clamp(0, u32::MAX as i64) as u32;
        });
        self.base_mut().queue_redraw();
    }

    /// 诊断单粒子逐个判活。活体组仅由 process 回收。
    #[func]
    fn retain_alive(&mut self) -> i64 {
        let now = self.now_tick() as u32;
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| {
            if let Some(diag) = map.borrow_mut().get_mut(&key) {
                diag.effects
                    .retain(|g| g.particles.first().is_some_and(|p| p.is_alive_at(now)));
                diag.scheduled.retain(|e| e.data.is_alive_at(now));
            }
        });
        if self.live_backend().is_none() {
            self.groups.retain(|_, group| group.is_retained_at(now));
        }
        let local_len = EFFECT_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map_or(0, |d| d.effects.len() + d.scheduled.len())
        });
        (local_len + self.groups.len()) as i64
    }

    /// 第 `index` 个元素现在的相位字节（越界返回 `-1`）。
    #[func]
    fn effect_phase(&self, index: i64) -> i64 {
        self.visible_data_copy(index)
            .map(|e| e.phase as i64)
            .unwrap_or(-1)
    }

    /// 独立诊断元素的透明度。以相同的图元生成器读取最终值。
    #[func]
    fn effect_alpha(&self, index: i64) -> f64 {
        let Some(e) = self.visible_data_copy(index) else {
            return -1.0;
        };
        let now = self.now_tick() as u32;
        match primitive(Vec2D::new(0.0, 0.0), &e, now) {
            Some(Primitive::Circle { color, .. } | Primitive::Line { color, .. }) => {
                f64::from(color.a)
            }
            Some(Primitive::Polygon { colors, .. }) => f64::from(colors[0].a),
            _ => 0.0,
        }
    }

    /// `_draw` 被引擎调用过几次。
    #[func]
    fn draw_call_count(&self) -> i64 {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.draw_calls))
    }

    /// `_process` 被引擎调用过几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.process_calls))
    }

    /// `_ready` 被引擎调用过几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.ready_calls))
    }

    /// 累计发出过几条 `draw_set_transform`。
    #[func]
    fn drawn_transform_total(&self) -> i64 {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.transform_total))
    }

    /// 累计发出过几个 `draw_circle`。
    #[func]
    fn drawn_circle_total(&self) -> i64 {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.circle_total))
    }

    /// 累计发出过几个 `draw_polygon`。
    #[func]
    fn drawn_polygon_total(&self) -> i64 {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.polygon_total))
    }

    /// 累计发出过几条 `draw_line`。
    #[func]
    fn drawn_line_total(&self) -> i64 {
        let key = self.diag_key();
        EFFECT_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.line_total))
    }

    #[func(rename = now_tick)]
    fn inspect_now_tick(&self) -> i64 {
        self.now_tick()
    }

    #[func(rename = step)]
    fn inspect_step(&mut self, delta_seconds: f64) -> i64 {
        self.step(delta_seconds)
    }
}
