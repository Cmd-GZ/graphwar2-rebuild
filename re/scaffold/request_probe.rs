//! Diagnostic receipts for synchronous, append-only client requests.
use crate::graphwar_backend::GraphwarBackend;
use crate::graphwar_event::Event;
use crate::graphwar_game_client::GraphwarGameClient;

impl GraphwarBackend {
    fn observe_request(&mut self, expected: Event, send: impl FnOnce(&mut Self)) -> bool {
        let queue = self.client.as_ref().map(|client| client.event_queue.clone());
        // A caller may hold the queue while a request has no eligible player or connection.
        // Let the real operation decide whether it needs an exclusive borrow.
        let before = queue.as_ref().and_then(|queue| {
            let q = queue.try_borrow().ok()?;
            Some((q.len(), q.staged_len()))
        });
        send(self);
        let (Some(queue), Some((main, staged))) = (queue, before) else {
            return false;
        };
        let q = queue.borrow();
        q.queue
            .range(main..)
            .chain(&q.staged[staged..])
            .any(|e| e.event() == expected)
    }

    fn observe_client_request(
        &mut self,
        expected: Event,
        send: impl FnOnce(&mut GraphwarGameClient),
    ) -> bool {
        self.observe_request(expected, |backend| {
            if let Some(client) = &mut backend.client {
                send(client);
            }
        })
    }

    pub(crate) fn probe_function_update(&mut self, expr: &str) -> bool {
        self.observe_client_request(Event::FunctionUpdateRequest, |c| c.update_function(expr))
    }

    pub(crate) fn probe_function_fire(&mut self, expr: &str) -> bool {
        self.observe_client_request(Event::FunctionFireRequest, |c| c.fire_function(expr))
    }

    pub(crate) fn probe_add_bot(&mut self, level: u32) -> bool {
        self.observe_request(Event::NewBotRequest, |backend| {
            backend.request_add_bot(level)
        })
    }

    pub(crate) fn probe_chat(&mut self, message: impl ToString) -> bool {
        self.observe_client_request(Event::ChatMessageRequest, |c| {
            c.send_chat_message(message.to_string())
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::graphwar_event::{self as ge, GraphwarEvent};
    use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
    use crate::graphwar_turn_manager::GraphwarTurnManager;

    #[test]
    fn update_only_does_not_confirm_fire_even_with_a_pending_fire() {
        for staged in [false, true] {
            let mut backend = GraphwarBackend::default();
            let client = backend.client.insert(GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None));
            client
                .get_module::<GraphwarLocalPlayerManager>()
                .borrow_mut()
                .player_ids
                .push(7);
            client
                .get_module::<GraphwarTurnManager>()
                .borrow()
                .data
                .lock()
                .unwrap()
                .rotation.ids
                .push(7);
            let queue = client.event_queue.clone();
            let fire =
                GraphwarEvent::FunctionFireRequest(ge::FunctionFireRequestEvent { player_id: 7 });
            {
                let mut q = queue.borrow_mut();
                q.clear();
                q.set_buffering(staged);
                q.add_event(fire.clone());
            }
            // Simulate the first pass succeeding and the second finding no player.
            assert!(!backend
                .observe_client_request(Event::FunctionFireRequest, |c| c.update_function("x")));
            let q = queue.borrow();
            let expected = [
                fire,
                GraphwarEvent::FunctionUpdateRequest(ge::FunctionUpdateRequestEvent {
                    player_id: 7,
                    function: "x".into(),
                }),
            ];
            if staged {
                assert!(q.queue.is_empty());
                assert_eq!(q.staged, expected);
            } else {
                assert!(q.staged.is_empty());
                assert!(q.queue.iter().eq(expected.iter()));
            }
        }
    }
}
