    use crate as gw2_rebuild;
    include!("../../tests/support/manager_sync.rs");

    #[test]
    fn replay_the_fifteen_linux_callbacks_in_both_observed_orders() {
        exercise(62, |client, order| {
            // Subscriber IDs increase in module registration order. Keep the real
            // hashtable and callbacks, changing only their test-time visitation order.
            let key = super::subscription_key("entity_removed_event").unwrap();
            let callbacks = client.event_handler.subscribers.get_mut(&key).unwrap();
            let mut slots: Vec<_> = order.iter().map(|v| v.as_u64().unwrap()).collect();
            slots.sort_unstable();
            assert_eq!(callbacks.len(), 15);
            assert_eq!(slots.len(), callbacks.len());
            let mut saved = callbacks
                .iter_mut()
                .map(|(&id, callback)| {
                    (
                        id,
                        std::mem::replace(callback, Box::new(|_| unreachable!())),
                    )
                })
                .collect::<Vec<_>>();
            saved.sort_unstable_by_key(|&(id, _)| id);
            let mut by_slot: std::collections::HashMap<_, _> = slots
                .into_iter()
                .zip(saved.into_iter().map(|(_, callback)| callback))
                .collect();
            for (target, slot) in callbacks.values_mut().zip(order) {
                *target = by_slot.remove(&slot.as_u64().unwrap()).unwrap();
            }
            assert!(by_slot.is_empty());
        });
    }
