#!/usr/bin/env python3
"""Check the Linux replay layout setters, including the first missing control."""
import argparse

from play_subscription_oracle import DI, SI, DX, MissingNode, Play


NAMES = ["LeftButtonGrid", "RightButtonGrid", "FireContainer",
         "LeftReplaysButtonsGrid", "RightReplaysButtonsGrid"]


class Layout(Play):
    def __init__(self):
        super().__init__()
        self.hook(0x3ab190, self.node)
        self.trace(0x4068f0, self.operation)
        self.hook(0x4066c0, lambda uc: self.operation(uc, 0x4066c0))
        self.hook(self.rq(0x9ba978), self.visible)

    def operation(self, uc, pc):
        method = self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()
        if pc == 0x4068f0:
            assert method == "clone" and uc.reg_read(DI) == self.screen + 24 + 0x18
        else:
            assert method == "upcast_ref"
        self.startup.append(method)

    def visible(self, uc):
        self.startup.append((self.rq(uc.reg_read(DI)), uc.reg_read(SI) & 255))

    def switch(self, addr, missing=None):
        self.missing = missing
        self.startup = []
        self.nodes = []
        try:
            self.invoke_sparse(addr, self.screen + 24)
        except MissingNode as error:
            return error.args
        return self.startup, 0, 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    panel = Layout()
    for addr, enable, offset in [(0x3d9b50, True, 0), (0x3d9e40, False, 14)]:
        events = []
        locations = [(591, 113), (593, 114), (595, 112), (598, 121), (600, 122)]
        for i, (name, (line, column)) in enumerate(zip(NAMES, locations, strict=True)):
            events.extend(["clone", name])
            actual = panel.switch(addr, name)
            assert actual == (events, line + offset, column), (hex(addr), name, actual)
            events.extend(["upcast_ref", (101 + i, int(enable == (i >= 3)))])
        assert panel.switch(addr) == (events, 0, 0)
    print("Replay layout: both directions, 10 required lookups and prior writes matched")


if __name__ == "__main__":
    main()
