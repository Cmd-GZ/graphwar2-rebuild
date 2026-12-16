// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
#[derive(Default)]
struct AnimationDiagnostics {
    probe_elapsed: Option<f64>,
    elapsed: f64,
    last_center: Vector2,
    last_angle: f64,
    draw_calls: i64,
    arc_total: i64,
    finished_count: i64,
}

#[godot_api(secondary)]
impl GraphwarLongPressAnimation {
    /// 脚本验收入口，按钮直接传第二个 Instant。
    #[func]
    fn press(&mut self) {
        self.begin_press(Instant::now());
        self.base_mut().queue_redraw();
    }

    /// 显式设置过模拟时间后，直至再次按下都只采样该时间。活体按钮不调用。
    #[func]
    fn advance(&mut self, delta: f64) {
        if self.started.is_some() {
            self.diagnostics.elapsed += delta.max(0.0);
            self.diagnostics.probe_elapsed = Some(self.diagnostics.elapsed);
            self.diagnostics.last_angle = lpa::spin_angle(self.diagnostics.elapsed);
            self.base_mut().queue_redraw();
        }
    }

    #[func]
    fn is_running(&self) -> bool {
        self.started.is_some()
    }

    #[func]
    fn elapsed(&self) -> f64 {
        self.diagnostics.elapsed
    }

    /// 最近一次算出来的角度（弧度）；未启动时是 `0.0`。
    #[func]
    fn angle(&self) -> f64 {
        self.diagnostics.last_angle
    }

    /// 动画时长（秒）= `SPIN_LIMIT / SPIN_RATE` = `2π / 4π` = `0.5`。
    #[func]
    fn spin_duration_secs(&self) -> f64 {
        lpa::SPIN_DURATION_SECS
    }

    /// `_draw` 被引擎调用过几次。
    #[func]
    fn draw_call_count(&self) -> i64 {
        self.diagnostics.draw_calls
    }

    /// 场景验收读回最近一次送给 draw_arc 的中心。
    #[func]
    fn last_center(&self) -> Vector2 {
        self.diagnostics.last_center
    }

    /// 累计发出过几条 `draw_arc`。
    #[func]
    fn arc_total(&self) -> i64 {
        self.diagnostics.arc_total
    }

    /// 动画**自己**结束过几次（`angle > 2π` 那条分支）。
    #[func]
    fn finished_count(&self) -> i64 {
        self.diagnostics.finished_count
    }

    #[func(rename = release)]
    fn inspect_release(&mut self) {
        self.release()
    }
}
