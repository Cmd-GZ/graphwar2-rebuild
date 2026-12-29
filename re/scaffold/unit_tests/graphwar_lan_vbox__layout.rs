use super::*;
use crate::_scaffold::re_meta::graphwar_lan_vbox::{
    BASE_OFFSET, INSTANCE_SIZE, RECEIVER_OFFSET, ROWS_OFFSET, ROW_BUCKET_BYTES, SENDER_OFFSET,
    SHOW_GLOBAL_OFFSET,
};
use std::mem::{offset_of, size_of};

#[test]
fn room_list_object_matches_the_live_offsets() {
    assert_eq!(offset_of!(GraphwarLanVBox, sender), SENDER_OFFSET);
    assert_eq!(offset_of!(GraphwarLanVBox, receiver), RECEIVER_OFFSET);
    assert_eq!(offset_of!(GraphwarLanVBox, base), BASE_OFFSET);
    let extra = size_of::<Gd<Node>>() - 16;
    if !cfg!(debug_assertions) {
        assert_eq!(extra, 0);
    }
    assert_eq!(size_of::<Base<VBoxContainer>>(), 24 + extra);
    assert_eq!(
        size_of::<(SocketAddr, Gd<Node>)>(),
        ROW_BUCKET_BYTES + extra
    );
    assert_eq!(offset_of!(GraphwarLanVBox, rows), ROWS_OFFSET + extra);
    assert_eq!(
        offset_of!(GraphwarLanVBox, show_global),
        SHOW_GLOBAL_OFFSET + extra
    );
    assert_eq!(size_of::<GraphwarLanVBox>(), INSTANCE_SIZE + extra);
}
