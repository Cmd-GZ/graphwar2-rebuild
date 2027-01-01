// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
#[godot_api]
impl GraphwarLanVBox {
    pub fn show_global(&self) -> bool {
        self.show_global
    }

    #[func]
    fn get_show_global(&self) -> bool {
        self.show_global()
    }

    #[func]
    fn set_show_global(&mut self, global: bool) {
        self.set_room_source(global);
    }

    #[func]
    fn source_name(&self) -> GString {
        GString::from(if self.show_global { "Broker" } else { "Lan" })
    }

    #[func]
    fn row_count(&self) -> i64 {
        self.rows.len() as i64
    }

    /// 离线检查只允许在尚未挂到树上的列表和根节点间注入数据。
    #[func]
    fn probe_rooms(&mut self, root: Gd<GraphwarRootNode>, rows: GString) -> i64 {
        if self.base().is_inside_tree() || root.is_inside_tree() {
            return -1;
        }
        crate::_scaffold::lan_vbox_probe::project(self, root, &rows.to_string())
            .then_some(self.row_count())
            .unwrap_or(-1)
    }

    #[func]
    fn drain_join_requests(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for address in self.receiver.try_iter() {
            out.push(&GString::from(address.to_string().as_str()));
        }
        out
    }

    #[func(rename = set_room_source)]
    fn inspect_set_room_source(&mut self, global: bool) -> bool {
        self.set_room_source(global)
    }
}

impl GraphwarLanVBox {
    pub fn clear_live_rows(&mut self) {
        self.retain_rooms(|_| false);
    }

    pub(crate) fn retain_rooms(&mut self, present: impl Fn(&SocketAddr) -> bool) {
        self.rows.retain(|addr, row| {
            if present(addr) {
                true
            } else {
                row.clone().queue_free();
                false
            }
        });
    }
}
