"""Generate nine binding alternatives for the four incoming string notifications."""

import argparse
from pathlib import Path

METHODS = {
    "NameInfo": ("name", "Name", "set_name"),
    "SkinGraphicsInfo": ("graphics_str", "Graphics", "set_skin_graphics"),
    "HatGraphicsInfo": ("graphics_str", "Graphics", "set_hat_graphics"),
    "FaceGraphicsInfo": ("graphics_str", "Graphics", "set_face_graphics"),
}
KINDS = (
    "pattern",
    "strong",
    "loan",
    "key",
    "fields",
    "late",
    "local",
    "manager",
    "move",
)


def branch(event, kind):
    field, owner, setter = METHODS[event]
    call = f"manager!(modules, Graphwar{owner}Manager)"
    destruct = f"ge::{event}Event {{ entity_id, {field} }}"
    patt = "e"
    key, value = "e.entity_id", f"e.{field}"
    body = []
    receiver = call + "\n                    .borrow_mut()\n                    "
    if kind in ("strong", "loan", "late", "manager"):
        body.append(f"let manager = {call};")
        receiver = "manager.borrow_mut()"
    if kind in ("loan", "late"):
        body.append("let mut manager = manager.borrow_mut();")
        receiver = "manager"
    if kind in ("pattern", "manager", "fields", "late", "local"):
        key, value = "entity_id", field
        if kind in ("pattern", "manager"):
            patt = destruct
        elif kind == "fields":
            body += ["let entity_id = e.entity_id;", f"let {field} = e.{field};"]
        else:
            body.append(f"let {destruct} = e;")
    elif kind == "key":
        patt = f"e @ ge::{event}Event {{ entity_id, .. }}"
        key = "entity_id"
    elif kind == "move":
        body.append(f"let value = e.{field};")
        value = "value"
    elif kind not in ("plain", "strong", "loan"):
        raise ValueError(kind)
    body.append(f"{receiver}.{setter}({key}, {value});")
    statements = "\n                ".join(body)
    return f"GraphwarEvent::{event}({patt}) => {{\n                {statements}\n            }}"


def alternatives(source):
    result = {"plain": source}
    for kind in KINDS:
        trial = source
        for event in METHODS:
            old = branch(event, "plain")
            if trial.count(old) != 1:
                raise ValueError(f"expected one unmodified {event} arm")
            trial = trial.replace(old, branch(event, kind))
        if trial in result.values():
            raise ValueError(f"duplicate {kind}")
        result[kind] = trial
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    items = alternatives(args.source.read_text(encoding="utf-8"))
    args.out.mkdir()
    for kind, text in items.items():
        (args.out / f"{kind}.rs").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
