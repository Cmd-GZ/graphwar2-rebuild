// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
use crate::graphwar_effect_manager::EffectType;

#[godot_api(secondary)]
impl EffectDrawer {
    /// Explicit local preview entry. Network/replay groups originate from the
    /// typed EffectInfo manager notification, not a phase/lifetime mapping.
    #[func]
    fn spawn_group(&mut self, x: f64, y: f64, kind: i64) -> i64 {
        let Some(kind) = u8::try_from(kind).ok().and_then(EffectType::from_code) else {
            return -1;
        };
        let id = self.local_effect_id;
        self.local_effect_id = id.wrapping_sub(1);
        let tick = self.now_tick() as u32;
        let mut rng = rand::thread_rng();
        self.runtime.groups.insert(
            id,
            EffectGroup::new(Vec2D::new(x, y), kind, tick, || rng.gen::<f64>()),
        );
        self.base_mut().queue_redraw();
        i64::from(id)
    }

    #[func]
    fn group_ids(&self) -> PackedInt64Array {
        let mut ids = PackedInt64Array::new();
        for &id in self.runtime.groups.keys() {
            ids.push(i64::from(id));
        }
        ids
    }

    #[func]
    fn group_kind(&self, id: i64) -> i64 {
        let Ok(id) = u32::try_from(id) else { return -1 };
        let Some(group) = self.runtime.groups.get(&id) else {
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
                self.runtime
                    .groups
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
        let runtime = &self.runtime;
        if let Some(particle) = runtime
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
        self.actual_tick_steps
    }

    /// Authoritative sessions/replays read the installed shared counter. Legacy
    /// local/test spawn_effect callers retain their existing explicit clock API.
    #[func]
    fn use_shared_clock(&mut self, enabled: bool) {
        self.shared_clock = enabled;
        if enabled {
            if let Some(tick) = shared_integer_tick() {
                self.now_tick = tick;
            }
        }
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
        self.scheduled.push(ScheduledEffect {
            id: effect_id,
            data: Particle::new(Vec2D::new(x, y), start_tick, duration_ticks, phase),
            announced: false,
        });
        self.base_mut().queue_redraw();
        self.scheduled.len() as i64
    }

    #[func]
    fn visible_effect_ids(&self) -> PackedInt64Array {
        let now = self.now_tick() as u32;
        let mut ids = PackedInt64Array::new();
        for effect in &self.scheduled {
            if effect.visible_at(now) {
                ids.push(effect.id);
            }
        }
        for &id in self.runtime.groups.keys() {
            ids.push(i64::from(id));
        }
        ids
    }

    #[func]
    fn scheduled_count(&self) -> i64 {
        (self.scheduled.len() + self.pending_effects.len()) as i64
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
        let particle = Particle::new(center, self.now_tick, duration_ticks, phase);
        self.effects.push(EffectGroup::single_particle(
            Vec2D::ZERO,
            particle,
            self.now_tick,
            0,
            duration_ticks,
        ));
        self.base_mut().queue_redraw();
        self.effects.len() as i64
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
        self.spawned_counts[code] += 1;
        self.spawn_group(x, y, code as i64)
    }

    /// 返回本局按种类累计的特效生成次数快照。
    #[func]
    pub fn spawned_counts(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        let total: i64 = self.spawned_counts.iter().sum();
        d.set("total", total);
        d.set("ExplosionEffect", self.spawned_counts[0]);
        d.set("DeathEffect", self.spawned_counts[1]);
        d.set("SparkEffect", self.spawned_counts[2]);
        d.set("AshEffect", self.spawned_counts[3]);
        d
    }

    /// 清空所有特效元素。
    #[func]
    pub fn clear_effects(&mut self) {
        self.effects.clear();
        self.scheduled.clear();
        self.runtime.groups.clear();
        self.pending_effects.clear();
        self.spawned_counts = [0; 4];
        self.base_mut().queue_redraw();
    }

    /// Drawable elements only; future authoritative births are scheduled, not visible.
    #[func]
    fn effect_count(&self) -> i64 {
        self.effects.len() as i64 + self.visible_effect_ids().len() as i64
    }

    /// 直接把当前 tick 设成某个值（验收脚本用它对齐期望值）。
    #[func]
    fn set_now_tick(&mut self, tick: i64) {
        self.now_tick = tick.clamp(0, u32::MAX as i64) as u32;
        self.base_mut().queue_redraw();
    }

    /// 诊断单粒子逐个判活。活体组仅由 process 回收。
    #[func]
    fn retain_alive(&mut self) -> i64 {
        let now = self.now_tick() as u32;
        self.effects
            .retain(|g| g.particles.first().is_some_and(|p| p.is_alive_at(now)));
        self.scheduled.retain(|e| e.data.is_alive_at(now));
        if self.backend.is_none() {
            self.process_groups();
        }
        (self.effects.len() + self.scheduled.len() + self.runtime.groups.len()) as i64
    }

    /// 第 `index` 个元素现在的相位字节（越界返回 `-1`）。
    #[func]
    fn effect_phase(&self, index: i64) -> i64 {
        self.visible_data(index)
            .map(|e| e.phase as i64)
            .unwrap_or(-1)
    }

    /// 独立诊断元素的透明度。以相同的图元生成器读取最终值。
    #[func]
    fn effect_alpha(&self, index: i64) -> f64 {
        let Some(e) = self.visible_data(index) else {
            return -1.0;
        };
        let now = self.now_tick() as u32;
        match effect_drawer::particles::primitive(Vec2D::ZERO, e, now) {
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
        self.draw_calls
    }

    /// `_process` 被引擎调用过几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        self.process_calls
    }

    /// `_ready` 被引擎调用过几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        self.ready_calls
    }

    /// 累计发出过几条 `draw_set_transform`。
    #[func]
    fn drawn_transform_total(&self) -> i64 {
        self.transform_total
    }

    /// 累计发出过几个 `draw_circle`。
    #[func]
    fn drawn_circle_total(&self) -> i64 {
        self.circle_total
    }

    /// 累计发出过几个 `draw_polygon`。
    #[func]
    fn drawn_polygon_total(&self) -> i64 {
        self.polygon_total
    }

    /// 累计发出过几条 `draw_line`。
    #[func]
    fn drawn_line_total(&self) -> i64 {
        self.line_total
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
