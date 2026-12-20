//! OS clock and deterministic single-thread driver for game_server_thread.
//! These controls belong to the host. The server still decides when to poll,
//! advance the tick, process the queue and wait.

use crate::graphwar_game_server::GameServerData;
use crate::graphwar_tick_handler::{GraphwarTickHandler, NANOS_PER_TICK};
use std::time::Duration;

#[cfg(not(feature = "player-build"))]
use crate::graphwar_game_server::{game_server_thread, GraphwarGameServer, ServerThreadConfig};

#[cfg(not(feature = "player-build"))]
impl GraphwarGameServer {
    pub fn start_with_config(&mut self, config: ServerThreadConfig) {
        self.start_on(move |channels| {
            game_server_thread(config, channels);
        });
    }
}

#[cfg(not(feature = "player-build"))]
impl crate::graphwar_backend::GraphwarBackend {
    pub fn start_server_with_config(&mut self, port: Option<u16>, config: ServerThreadConfig) {
        let mut server = GraphwarGameServer::new(port, false);
        server.start_with_config(config);
        self.server = Some(server);
    }
}

pub trait ServerClock {
    fn before_poll(&mut self, _data: &mut GameServerData) {}
    fn before_wait(&mut self, _clock: &mut GraphwarTickHandler) {}
    fn sleep(&mut self, duration: Duration);
    fn after_poll(
        &mut self,
        _data: &GameServerData,
        _commands: &[String],
        _ticks: u32,
        _periodic: u32,
    ) {
    }
}

pub(crate) struct ThreadClock {
    pub virtual_clock: bool,
    pub sleep_limit: Option<Duration>,
    pub wait_for_commands: bool,
}

impl ServerClock for ThreadClock {
    fn before_poll(&mut self, data: &mut GameServerData) {
        if self.virtual_clock {
            let tick = data
                .modules
                .borrow()
                .get_module::<GraphwarTickHandler>()
                .unwrap();
            let mut tick = tick.borrow_mut();
            // Alternate a due poll and an idle poll. Counter resets never rewind
            // the monotonic clock. Advance past the exact deadline by one ns.
            let ahead = if self.wait_for_commands {
                0
            } else {
                NANOS_PER_TICK
            };
            let instant = tick.elapsed + Duration::from_nanos(u64::from(ahead) + 1);
            tick.set_elapsed_time(instant);
            self.wait_for_commands = !self.wait_for_commands;
        }
    }

    fn sleep(&mut self, duration: Duration) {
        if !self.virtual_clock {
            std::thread::sleep(self.sleep_limit.map_or(duration, |cap| duration.min(cap)));
        }
    }
}
