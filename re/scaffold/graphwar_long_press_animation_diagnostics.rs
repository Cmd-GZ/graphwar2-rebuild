// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
use std::cell::RefCell;
use std::collections::HashMap;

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

thread_local! {
    static LPA_DIAG: RefCell<HashMap<usize, AnimationDiagnostics>> = RefCell::new(HashMap::new());
}

impl Drop for GraphwarLongPressAnimation {
    fn drop(&mut self) {
        let key = self.diag_key();
        let _ = LPA_DIAG.try_with(|map| {
            map.borrow_mut().remove(&key);
        });
    }
}

impl GraphwarLongPressAnimation {
    fn diag_key(&self) -> usize {
        self as *const Self as usize
    }

    fn diag_inc_draw_calls(&self) {
        let key = self.diag_key();
        LPA_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().draw_calls += 1;
        });
    }

    fn diag_probe_elapsed(&self) -> Option<f64> {
        let key = self.diag_key();
        LPA_DIAG.with(|map| map.borrow().get(&key).and_then(|d| d.probe_elapsed))
    }

    fn diag_record_frame(&self, center: Vector2, secs: u64, nanos: u32) {
        let elapsed = lpa::elapsed_secs(SpinState::started(0, 0), secs, nanos);
        let angle = lpa::spin_angle(elapsed);
        let key = self.diag_key();
        LPA_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.last_center = center;
            diag.elapsed = elapsed;
            diag.last_angle = angle;
        });
    }

    fn diag_add_arcs(&self, count: i64) {
        let key = self.diag_key();
        LPA_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().arc_total += count;
        });
    }

    fn diag_inc_finished(&self) {
        let key = self.diag_key();
        LPA_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().finished_count += 1;
        });
    }

    fn diag_reset_press(&self) {
        let key = self.diag_key();
        LPA_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.probe_elapsed = None;
            diag.elapsed = 0.0;
            diag.last_angle = 0.0;
        });
    }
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
            let key = self.diag_key();
            LPA_DIAG.with(|map| {
                let mut map = map.borrow_mut();
                let diag = map.entry(key).or_default();
                diag.elapsed += delta.max(0.0);
                diag.probe_elapsed = Some(diag.elapsed);
                diag.last_angle = lpa::spin_angle(diag.elapsed);
            });
            self.base_mut().queue_redraw();
        }
    }

    #[func]
    fn is_running(&self) -> bool {
        self.started.is_some()
    }

    #[func]
    fn elapsed(&self) -> f64 {
        let key = self.diag_key();
        LPA_DIAG.with(|map| map.borrow().get(&key).map_or(0.0, |d| d.elapsed))
    }

    /// 最近一次算出来的角度（弧度）；未启动时是 `0.0`。
    #[func]
    fn angle(&self) -> f64 {
        let key = self.diag_key();
        LPA_DIAG.with(|map| map.borrow().get(&key).map_or(0.0, |d| d.last_angle))
    }

    /// 动画时长（秒）= `SPIN_LIMIT / SPIN_RATE` = `2π / 4π` = `0.5`。
    #[func]
    fn spin_duration_secs(&self) -> f64 {
        lpa::SPIN_DURATION_SECS
    }

    /// `_draw` 被引擎调用过几次。
    #[func]
    fn draw_call_count(&self) -> i64 {
        let key = self.diag_key();
        LPA_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.draw_calls))
    }

    /// 场景验收读回最近一次送给 draw_arc 的中心。
    #[func]
    fn last_center(&self) -> Vector2 {
        let key = self.diag_key();
        LPA_DIAG.with(|map| map.borrow().get(&key).map_or(Vector2::ZERO, |d| d.last_center))
    }

    /// 累计发出过几条 `draw_arc`。
    #[func]
    fn arc_total(&self) -> i64 {
        let key = self.diag_key();
        LPA_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.arc_total))
    }

    /// 动画**自己**结束过几次（`angle > 2π` 那条分支）。
    #[func]
    fn finished_count(&self) -> i64 {
        let key = self.diag_key();
        LPA_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.finished_count))
    }

    #[func(rename = release)]
    fn inspect_release(&mut self) {
        self.release()
    }
}
