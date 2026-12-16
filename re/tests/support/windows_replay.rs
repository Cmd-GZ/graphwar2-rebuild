//! Project replay inputs through the Windows x64 2.0.60 offline client.
//! One client and its module reference stay alive for this opt-in test process.
//! No original Rust values or allocations are dropped by the reconstruction.
use std::mem::{self, MaybeUninit};
use std::{ptr, slice};

#[path = "windows_image.rs"]
mod windows_image;
#[path = "windows_x87.rs"]
mod windows_x87;

/// Optional local comparison across Windows runtimes. Only the original
/// vectors, before substituting any control endpoint, go into the trace.
pub(super) struct Trace {
    _guard: Option<windows_x87::Precision>,
    word: u16,
    file: Option<std::fs::File>,
}

impl Trace {
    pub(super) fn new() -> Self {
        let guard = std::env::var_os("GW2_WINDOWS_POINT_CW").map(|value| {
            windows_x87::Precision::select(match value.to_str() {
                Some("027f") => 0x027f,
                Some("037f") => 0x037f,
                _ => panic!("GW2_WINDOWS_POINT_CW must be 027f or 037f"),
            })
        });
        let word = windows_x87::x87_control_word();
        eprintln!("replay x87 control word {word:04x}");
        let file = std::env::var_os("GW2_WINDOWS_POINT_TRACE")
            .map(|path| std::fs::File::create_new(path).expect("need a fresh local trace path"));
        Self {
            _guard: guard,
            word,
            file,
        }
    }

    pub(super) fn observe(&mut self, replay: &str, index: usize, sid: u32, data: &[u8]) {
        use std::io::Write;
        assert_eq!(windows_x87::x87_control_word(), self.word);
        if let Some(file) = &mut self.file {
            let word = self.word;
            let n = data.len() / 16;
            writeln!(file, "{replay} {index} {sid} {word:04x} {n}").unwrap();
            file.write_all(data).unwrap();
        }
    }
}

const HIGH: usize = 1 << 63;
type Storage = [MaybeUninit<usize>; 9];

pub(super) struct Client {
    base: *const u8,
    client: Box<Storage>,
    table: *const usize,
}

impl Client {
    pub(super) fn new() -> Self {
        let base = windows_image::image();
        let mut client = Box::new([MaybeUninit::uninit(); 9]);
        // SAFETY: Win64 return buffer, offline constructor, no transport or
        // concurrent worker. The two tag bytes match the call at 0x12ef6a.
        let table = unsafe {
            let new: unsafe extern "C" fn(*mut Storage, *const u64, *const u8) =
                mem::transmute(base.add(0x1325d0));
            let get: unsafe extern "C" fn(*const MaybeUninit<usize>) -> *const usize =
                mem::transmute(base.add(0x53700));
            let addr = [1u64, 0, 1 << 24, 0];
            new(&mut *client, addr.as_ptr(), ptr::null());
            let queue = client[0].assume_init() as *const usize;
            assert_eq!(client[1].assume_init(), queue as usize);
            assert_eq!(queue.read(), 24);
            assert_eq!((client[8].assume_init() as *const usize).read(), 1);
            let functions = get(&client[8]);
            assert!(!functions.is_null());
            assert_eq!(functions.read(), 2);
            assert_eq!(functions.add(3).read(), functions as usize);
            // Arc at +48, two pointer-sized counters and padded mutex.
            (functions.add(6).read() as *const usize).add(3)
        };
        Self {
            base,
            client,
            table,
        }
    }

    fn decode(&self, text: &str, tag: usize) -> Storage {
        let mut event = [MaybeUninit::uninit(); 9];
        // SAFETY: the original decoder borrows the string only for this call.
        unsafe {
            let decode: unsafe extern "C" fn(*mut Storage, *const u8, usize) =
                mem::transmute(self.base.add(0x1a78c0));
            decode(&mut event, text.as_ptr(), text.len());
            assert_eq!(event[0].assume_init(), HIGH | tag);
        }
        event
    }

    fn send(&mut self, mut event: Storage) {
        // SAFETY: inject moves the original event once. process_events drains
        // both queues synchronously before the next read of the function table.
        unsafe {
            let inject: unsafe extern "C" fn(*mut Storage, *mut Storage) =
                mem::transmute(self.base.add(0x130fc0));
            let pump: unsafe extern "C" fn(*mut Storage) = mem::transmute(self.base.add(0x1314c0));
            inject(&mut *self.client, &mut event);
            pump(&mut *self.client);
            let queue = self.client[0].assume_init() as *const usize;
            assert_eq!(queue.add(6).read(), 0);
            assert_eq!(queue.add(9).read(), 0);
        }
    }

    fn points(&self, sid: u32) -> Option<Vec<u8>> {
        // SAFETY: no dispatch during this snapshot. The x64 PE uses a byte
        // lock and a poison flag (0xd9505). Inspect occupied 120-byte buckets
        // (0xd95b7) and copy the initialized part of the selected Vec only.
        unsafe {
            assert_eq!(self.table.sub(1).cast::<u16>().read(), 0);
            let ctrl = self.table.read() as *const u8;
            let mask = self.table.add(1).read();
            assert!(mask < 65536);
            for (i, &b) in slice::from_raw_parts(ctrl, mask + 1).iter().enumerate() {
                if b >= 128 {
                    continue;
                }
                let item = ctrl.sub(120 * (i + 1));
                if item.cast::<u32>().read() != sid {
                    continue;
                }
                let header = item.add(80).cast::<usize>();
                let cap = header.read();
                if cap == HIGH {
                    return None;
                }
                let len = header.add(2).read();
                assert!(len <= cap && len <= 20001);
                let data = header.add(1).read() as *const u8;
                return Some(slice::from_raw_parts(data, len * 16).to_vec());
            }
        }
        panic!("missing original function for {sid}");
    }

    pub(super) fn setup(&mut self, [team, mode, info]: [&str; 3], sid: u32) {
        for (text, tag) in [(team, 24), (mode, 46), (info, 35)] {
            self.send(self.decode(text, tag));
        }
        assert!(self.points(sid).is_none());
    }

    pub(super) fn project(
        &mut self,
        raw: &str,
        sid: u32,
        end: f64,
        control: Option<f64>,
    ) -> Vec<u8> {
        let mut event = self.decode(raw, 37);
        // SAFETY: checked FunctionPoints variant. Respect the padding following owner_id.
        unsafe {
            assert_eq!(event.as_ptr().add(4).cast::<u32>().read(), sid);
            assert_eq!(event[3].assume_init() as u64, end.to_bits());
        }
        if let Some(literal) = control {
            event[3].write(literal.to_bits() as usize);
        }
        self.send(event);
        self.points(sid).unwrap()
    }
}
