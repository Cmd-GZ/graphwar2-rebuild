"""Optional GDB second -x script, run after provider_order.py in the same process."""


def controls(verify, groups, previous):
    import copy

    def trace(chosen, pattern, port=None):
        target = pattern.split()
        for _, _, peer, items in chosen:
            if port and (not peer or peer[1] != port):
                continue
            names = [e[0] for e in items]
            for i in range(len(items) - len(target) + 1):
                if names[i : i + len(target)] == target:
                    return items, i
        raise RuntimeError("control not exercised: " + pattern)

    def reject(pattern, fault, port=None):
        chosen = copy.deepcopy(groups)
        events, index = trace(chosen, pattern, port)
        fault(events, index)
        try:
            verify(chosen)
        except ValueError:
            return 1
        raise AssertionError("false acceptance: " + pattern)

    def swap(events, i):
        events[i], events[i + 1] = events[i + 1], events[i]

    def alias(events, i):
        # Both return and insertion refer back to the outgoing room name.
        _, ref, dest = events[i]
        events[i + 1] = ("copy", ref, dest)
        events[i + 2] = ("table", ref, dest)

    def normalized(events, i):
        _, arg = events[i]
        if previous:
            events[i] = ("print", ("192.0.2.1", 1070))
        else:
            bad = (arg[0], "New connection from 192.0.2.1:1070.")
            events[i : i + 2] = [("print", bad), ("drop", bad)]

    def premature(events, i):
        push, destroy, drop = events[i : i + 3]
        events[i : i + 3] = [destroy, drop, push]

    n = reject("print", normalized)
    n += reject("id new", swap)
    n += reject("map instant", swap)
    n += reject("version drop drop", swap)
    n += reject("drop drop read", swap)
    n += reject("read tag", lambda items, i: items.pop(i))
    n += reject("clone copy table", alias, 1070)
    n += reject("clone copy table", alias, 1071)
    n += reject("table destroy drop push", swap)
    n += reject("remove removed", swap)
    n += reject("remove destroy drop removed", swap)
    n += reject("tag destroy drop", lambda items, i: items.pop(i + 2))
    n += reject("utc format print drop", swap, 1072)
    if not previous:
        n += reject("drop id", swap)
        n += reject("parse", lambda items, i: items.pop(i))
        n += reject("push destroy drop", premature)
        n += reject("copy clone", swap)
    print("NEGATIVE", n, "rejected")


controls(globals()["verify"], globals()["groups"], globals()["previous"])
