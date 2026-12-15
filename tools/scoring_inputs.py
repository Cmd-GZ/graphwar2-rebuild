"""Shared hashbrown and token inputs for the ELF and PE scoring oracles."""
import struct

HIGH = 1 << 63


class ScoringInputs:
    def table(self, obj, entries):
        """Build a legal hashbrown table with a fixed key and the original SipHash."""
        self.wr(obj, self.empty + struct.pack('<2Q', 12345, 67890))
        if not entries:
            return
        width = 16
        while len(entries) > width * 7 // 8:
            width *= 2
        key = self.alloc(4)
        stride = len(entries[0])
        ctrl = self.alloc(width * stride + width + 16) + width * stride
        group = bytearray([255] * width)
        for row in entries:
            assert len(row) == stride
            self.wr(key, row[:4])
            h = self.invoke(self.hash_key, obj + 32, key)
            i = h & (width - 1)
            while group[i] != 255:
                i = (i + 1) & (width - 1)
            group[i] = h >> 57
            self.wr(ctrl - (i + 1) * stride, row)
        self.wr(ctrl, bytes(group + group[:16]))
        self.wr(obj, struct.pack('<4Q', ctrl, width - 1, width * 7 // 8 - len(entries), len(entries)))

    def vector(self, length, payload):
        ptr = self.alloc(max(8, len(payload)))
        if payload:
            self.wr(ptr, payload)
        return struct.pack('<3Q', length, ptr, length)

    def tokens(self, tags):
        return self.vector(len(tags), b''.join(struct.pack('<Qd', *row) for row in tags))

    def ids(self, values):
        return self.vector(len(values), struct.pack(f'<{len(values)}I', *values))

    def state(self, owner, tags):
        # (u32, FunctionState): 8 + 24 + 3 * Option<Vec-like> + 2 * Option<u32>.
        return (struct.pack('<I4x', owner) + self.tokens(tags)
                + struct.pack('<Q16x', HIGH) * 3 + bytes(16))
