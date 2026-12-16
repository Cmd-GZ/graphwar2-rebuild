// gdext requires these exported diagnostics in the same module as the derive.
// The gameplay path never queries the counters or constructs a list to count lines.
#[godot_api(secondary)]
impl AxisDrawer {
    /// 枚举法数线。与 `_draw` 共用图元生成逻辑，只有诊断路径收集列表。
    #[func]
    fn axis_line_count(&self) -> i64 {
        crate::_scaffold::axis_drawer_class::line_primitive_count(self.axis_mode) as i64
    }

    /// 公式法数线：`axis_drawer::line_count`（闭式公式，用来对拍枚举法）。
    #[func]
    fn axis_line_count_formula(&self) -> i64 {
        super::line_count(AxisMode::from_raw(self.axis_mode)) as i64
    }

    /// `_draw` 被引擎调用过几次。
    #[func]
    fn draw_call_count(&self) -> i64 {
        self.draw_call_count
    }

    /// 累计发出了多少条 `draw_line`。
    #[func]
    fn drawn_line_total(&self) -> i64 {
        self.drawn_line_total
    }
}
