//! GDExtension lifecycle shell for the new Rust host (not an original class).
use godot::classes::RefCounted;
use godot::prelude::*;
use super::host_server::HostServer;

#[derive(GodotClass)]
#[class(base=RefCounted)]
pub struct GwHostServer {
    base: Base<RefCounted>,
    server: Option<HostServer>,
    error: String,
}

#[godot_api]
impl IRefCounted for GwHostServer {
    fn init(base: Base<RefCounted>) -> Self {
        Self { base, server: None, error: String::new() }
    }
}

#[godot_api]
impl GwHostServer {
    #[func]
    fn start(&mut self, bind_addr: GString, port: i64) -> bool {
        self.stop();
        let Ok(port) = u16::try_from(port) else {
            self.error = "port must be between 0 and 65535".into();
            return false;
        };
        match HostServer::bind(&bind_addr.to_string(), port) {
            Ok(server) => { self.server = Some(server); self.error.clear(); true }
            Err(error) => { self.error = error.to_string(); false }
        }
    }

    /// Level is the original zero-based campaign index (0..20).
    #[func]
    fn start_campaign(&mut self, bind_addr: GString, port: i64, level: i64) -> bool {
        self.stop();
        let (Ok(port), Ok(level)) = (u16::try_from(port), usize::try_from(level)) else {
            self.error = "invalid campaign port or level".into();
            return false;
        };
        match HostServer::bind_campaign(&bind_addr.to_string(), port, level) {
            Ok(server) => { self.server = Some(server); self.error.clear(); true }
            Err(error) => { self.error = error.to_string(); false }
        }
    }

    #[func]
    fn campaign_status_json(&self) -> GString {
        GString::from(self.server.as_ref().map(|server| server.campaign_status_json())
            .unwrap_or_else(|| "{}".into()).as_str())
    }

    #[func]
    fn address(&self) -> GString {
        GString::from(self.server.as_ref().map(|server| server.address()).unwrap_or_default().as_str())
    }

    /// Read-only access to the actual running host clock.
    #[func]
    fn current_tick(&self) -> i64 {
        self.server.as_ref().map(HostServer::current_tick).unwrap_or(-1)
    }

    /// Observed enqueue tick of an actual LifeInfo(false); unknown/stopped is -1.
    #[func]
    fn life_commit_tick(&self, entity_id: i64) -> i64 {
        self.server.as_ref().map(|server| server.life_commit_tick(entity_id)).unwrap_or(-1)
    }

    #[func]
    fn room_info_json(&self) -> GString {
        GString::from(self.server.as_ref().map(|server| server.room_info_json()).unwrap_or_default().as_str())
    }

    #[func]
    fn process(&mut self, delta: f64) {
        if let Some(server) = self.server.as_mut() {
            if let Err(error) = server.process(delta) { self.error = error.to_string(); }
        }
    }

    #[func]
    fn last_error(&self) -> GString { GString::from(self.error.as_str()) }

    #[func]
    fn stop(&mut self) {
        if let Some(mut server) = self.server.take() { server.stop(); }
    }
}
