use crate::_scaffold::events::Event;
use crate::graphwar_tick_handler::GraphwarTickHandler;

#[test]
fn sixty_frames_emit_exactly_one_tick_request() {
    let mut h = GraphwarTickHandler::default();
    let mut carry = 0u64;
    let mut requests = 0;
    let mut events = 0;
    for _ in 0..60 {
        let (n, acc) = super::ticks_for_frame(carry, 1.0 / 60.0, 600);
        carry = acc;
        for _ in 0..n {
            h.tick();
        }
        for e in h.take_outbox() {
            match e {
                Event::TickRequest => requests += 1,
                Event::TickEvent => events += 1,
                _ => {}
            }
        }
    }
    assert_eq!(h.current_tick, 60);
    assert_eq!(requests, 1);
    assert_eq!(events, 60);
}

#[test]
fn per_frame_request_sequence_matches_the_old_second_clock() {
    let deltas = [
        1.0 / 60.0, 1.0 / 60.0, 0.5, 0.25, 1.0 / 144.0, 1.0 / 30.0, 2.0, 0.016, 0.017,
    ];
    let mut new_h = GraphwarTickHandler::default();
    let mut new_carry = 0u64;
    let mut new_plan = Vec::new();
    let mut old_h = GraphwarTickHandler::default();
    let mut old_carry = 0u64;
    let mut old_plan = Vec::new();
    for _ in 0..200 {
        for d in deltas {
            let (n, acc) = super::ticks_for_frame(new_carry, d, 600);
            new_carry = acc;
            let mut r = 0;
            for _ in 0..n {
                new_h.tick();
            }
            for e in new_h.take_outbox() {
                if matches!(e, Event::TickRequest) {
                    r += 1;
                }
            }
            new_plan.push(r);

            let m = crate::_scaffold::tick_probe::fold_dt_into_ticks(d, &mut old_carry);
            let mut r2 = 0;
            for _ in 0..m {
                old_h.tick();
            }
            for e in old_h.take_outbox() {
                if matches!(e, Event::TickRequest) {
                    r2 += 1;
                }
            }
            old_plan.push(r2);
        }
    }
    assert_eq!(new_plan, old_plan);
    assert_eq!(new_h.current_tick, old_h.current_tick);
    assert!(new_plan.iter().sum::<i64>() > 10);
}
