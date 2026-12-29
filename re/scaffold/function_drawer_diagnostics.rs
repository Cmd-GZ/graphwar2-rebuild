impl FunctionDrawer {
    pub(crate) fn line(&self, id: u32) -> Option<&Gd<Line2D>> {
        self.lines.get(&id).map(|curve| &curve.line)
    }

    pub(crate) fn written(&self, id: u32) -> Option<usize> {
        self.lines.get(&id).map(|curve| curve.written)
    }

    pub(crate) fn appended_since(&self, id: u32, before: Option<usize>) -> usize {
        self.written(id)
            .unwrap_or(0)
            .saturating_sub(before.unwrap_or(0))
    }

    pub(crate) fn alpha(&self, id: u32) -> Option<f32> {
        self.lines.get(&id).map(|curve| curve.color.a)
    }

    pub(crate) fn line_count(&self) -> usize {
        self.lines.len()
    }
}
