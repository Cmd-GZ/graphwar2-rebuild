// gdext requires these exported diagnostics in the same module as the derive.
// The gameplay path never queries the counters or constructs a list to count lines.
use std::cell::RefCell;
use std::collections::HashMap;

#[derive(Default)]
struct AxisDiagnostics {
    draw_call_count: i64,
    drawn_line_total: i64,
}

thread_local! {
    static AXIS_DIAG: RefCell<HashMap<usize, AxisDiagnostics>> = RefCell::new(HashMap::new());
}

impl Drop for AxisDrawer {
    fn drop(&mut self) {
        let key = self.diag_key();
        let _ = AXIS_DIAG.try_with(|map| {
            map.borrow_mut().remove(&key);
        });
    }
}

impl AxisDrawer {
    fn diag_key(&self) -> usize {
        self as *const Self as usize
    }

    fn diag_record_draw_call(&self) {
        let key = self.diag_key();
        AXIS_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().draw_call_count += 1;
        });
    }

    fn diag_record_draw_line(&self) {
        let key = self.diag_key();
        AXIS_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().drawn_line_total += 1;
        });
    }
}

#[godot_api(secondary)]
impl AxisDrawer {
    /// 枚举法数线。与 `_draw` 共用图元生成逻辑，只有诊断路径收集列表。
    #[func]
    fn axis_line_count(&self) -> i64 {
        crate::_scaffold::axis_drawer_class::line_primitive_count(self.axis_mode) as i64
    }

    /// 公式法数线：`crate::_scaffold::axis_drawer_model::line_count`（闭式公式，用来对拍枚举法）。
    #[func]
    fn axis_line_count_formula(&self) -> i64 {
        crate::_scaffold::axis_drawer_model::line_count(AxisMode::from_raw(self.axis_mode)) as i64
    }

    /// `_draw` 被引擎调用过几次。
    #[func]
    fn draw_call_count(&self) -> i64 {
        let key = self.diag_key();
        AXIS_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map_or(0, |diag| diag.draw_call_count)
        })
    }

    /// 累计发出了多少条 `draw_line`。
    #[func]
    fn drawn_line_total(&self) -> i64 {
        let key = self.diag_key();
        AXIS_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map_or(0, |diag| diag.drawn_line_total)
        })
    }
}
