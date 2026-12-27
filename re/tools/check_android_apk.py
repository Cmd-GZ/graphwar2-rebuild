#!/usr/bin/env python3
"""Check an ARM64 smoke APK and aapt2's dump of its manifest, without installing it.

Signature, page alignment and launch checks are separate. The negative control
deliberately omits INTERNET to exercise startup without network permission.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

PACKAGE = "org.gw2rebuild.smoke"
GODOT_ACTIVITY = "com.godot.game.GodotApp"
ABI = "arm64-v8a"
EXTENSION = f"lib/{ABI}/libgw2_rebuild.so"
ENGINE = f"lib/{ABI}/libgodot_android.so"
INTERNET = "android.permission.INTERNET"
PRIVATE = PACKAGE + ".DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION"
ANDROID = "http://schemas.android.com/apk/res/android"
NONE = 0xFFFFFFFF
# These are framework resource IDs, not indexes in the XML string pool.
IDS = {
    "icon": 0x01010002,
    "name": 0x01010003,
    "permission": 0x01010006,
    "protectionLevel": 0x01010009,
    "enabled": 0x0101000E,
    "debuggable": 0x0101000F,
    "exported": 0x01010010,
    "versionCode": 0x0101021B,
    "versionName": 0x0101021C,
    "targetActivity": 0x01010202,
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def pool(chunk, header):
    """Read just the unstyled AXML string pool used by a packaged manifest."""
    n, styles, flags, start, end = struct.unpack_from("<5I", chunk, 8)
    require(header == 28 and styles == end == 0, "unexpected string pool")
    require(
        0 < n <= 65536 and header + 4 * n <= start < len(chunk), "bad string offsets"
    )

    def length(pos, unit):
        fmt, bit = ("<B", 128) if unit == 1 else ("<H", 32768)
        (value,) = struct.unpack_from(fmt, chunk, pos)
        pos += unit
        if value & bit:
            (tail,) = struct.unpack_from(fmt, chunk, pos)
            value = ((value ^ bit) << (8 * unit)) + tail
            pos += unit
        return value, pos

    unit = 1 if flags & 0x100 else 2
    values = []
    for offset in struct.unpack_from(f"<{n}I", chunk, header):
        units, pos = length(start + offset, unit)
        size = units * 2
        if unit == 1:
            size, pos = length(pos, 1)
        require(
            chunk[pos + size : pos + size + unit] == bytes(unit), "truncated string"
        )
        value = chunk[pos : pos + size].decode("utf-8" if unit == 1 else "utf-16-le")
        require(
            "\0" not in value and len(value.encode("utf-16-le")) == 2 * units,
            "bad string",
        )
        values.append(value)
    return values


def manifest(blob):
    """Parse binary XML, requiring typed attributes and matching framework IDs."""
    require(
        struct.unpack_from("<HHI", blob) == (3, 8, len(blob)),
        "expected Android binary XML",
    )
    root = strings = ids = None
    stack, namespaces = [], []
    offset = 8
    while offset < len(blob):
        kind, header, size = struct.unpack_from("<HHI", blob, offset)
        require(8 <= header <= size <= len(blob) - offset, "bad binary XML chunk")
        chunk = blob[offset : offset + size]
        offset += size
        if kind == 1:
            require(strings is None, "duplicate string pool")
            strings = pool(chunk, header)
            continue
        require(strings, "missing string pool")
        if kind == 0x0180:
            require(
                ids is None and root is None and header == 8 and size % 4 == 0,
                "bad resource map",
            )
            ids = struct.unpack_from(f"<{(size - 8) // 4}I", chunk, 8)
            require(len(ids) <= len(strings), "oversized resource map")
            continue
        require(ids and header == 16, "missing resource map or XML node")
        ns, key = struct.unpack_from("<II", chunk, 16)
        if kind in (0x0100, 0x0101):
            require(size == 24 and key < len(strings), "bad namespace")
            if kind == 0x0100:
                namespaces.append((ns, key))
            else:
                require(
                    namespaces and namespaces.pop() == (ns, key), "namespace mismatch"
                )
            continue
        require(ns == NONE, "unexpected element namespace")
        name = strings[key]
        if kind == 0x0103:
            require(
                size == 24 and stack and stack.pop().tag == name, "mismatched end tag"
            )
            continue
        require(kind == 0x0102, f"unsupported XML node {kind:#x}")
        first, stride, count = struct.unpack_from("<HHH", chunk, 24)
        require(
            first == stride == 20 and 36 + count * stride == size, "bad attribute block"
        )
        element = ET.Element(name)
        for i in range(count):
            ns, key, raw, length, zero, typ, value = struct.unpack_from(
                "<IIIHBBI", chunk, 36 + stride * i
            )
            require(length == 8 and not zero, "bad typed value")
            attr = strings[key]
            rid = ids[key] if key < len(ids) else 0
            if ns != NONE and strings[ns] == ANDROID:
                if attr in IDS or rid in IDS.values():
                    require(IDS.get(attr) == rid, f"mismatched framework ID for {attr}")
                attr = "android:" + attr
            else:
                require(
                    rid not in IDS.values(), f"misplaced framework attribute {attr}"
                )
                require(":" not in attr, "unexpected attribute prefix")
                if ns != NONE:
                    attr = f"{{{strings[ns]}}}{attr}"
            require(attr not in element.attrib, f"duplicate {attr}")
            if typ == 3:
                value = strings[value]
                require(
                    raw == NONE or strings[raw] == value,
                    "raw string disagrees with typed value",
                )
            elif typ == 0x12:
                value = bool(value)
            elif typ == 1:
                value = ("resource", value)
            elif typ not in (0x10, 0x11):
                raise ValueError(f"unhandled manifest type {typ:#x}")
            element.set(attr, value)
        if stack:
            stack[-1].append(element)
        else:
            require(root is None and name == "manifest", "expected one manifest")
            root = element
        stack.append(element)
    require(root is not None and not stack and not namespaces, "incomplete manifest")
    return root


def xmltree(text):
    """Read the current aapt2 dump xmltree layout for an independent check."""
    root, stack = None, []
    for line in text.splitlines():
        token = line.lstrip(" ")
        indent = len(line) - len(token)
        if not token or token.startswith(f"N: android={ANDROID} "):
            continue
        if token.startswith("E: "):
            while stack and stack[-1][0] >= indent:
                stack.pop()
            element = ET.Element(token.split()[1])
            if stack:
                stack[-1][1].append(element)
            else:
                require(
                    root is None and element.tag == "manifest",
                    "unexpected xmltree root",
                )
                root = element
            stack.append((indent, element))
            continue
        require(
            token.startswith("A: ") and stack and indent > stack[-1][0],
            "invalid xmltree node",
        )
        element = stack[-1][1]
        key, sep, raw = token[3:].partition("=")
        require(sep, "invalid xmltree attribute")
        if key.startswith(ANDROID + ":"):
            name, _, suffix = key.removeprefix(ANDROID + ":").partition("(")
            if name in IDS:
                require(
                    suffix == f"0x{IDS[name]:08x})",
                    f"wrong xmltree framework ID for {name}",
                )
            key = "android:" + name
        else:
            require(":" not in key, "unexpected xmltree namespace")
        require(key not in element.attrib, "duplicate xmltree attribute")
        if raw.startswith('"'):
            value, end = json.JSONDecoder().raw_decode(raw)
            tail = raw[end:]
            if tail:
                require(
                    tail.startswith(" (Raw: ")
                    and tail.endswith(")")
                    and json.loads(tail[7:-1]) == value,
                    "invalid raw attribute",
                )
        elif raw in ("true", "false"):
            value = raw == "true"
        elif re.fullmatch(r"[0-9]+|0x[\da-fA-F]+", raw):
            value = int(raw, 0)
        elif re.fullmatch(r"@0x[0-9a-fA-F]+", raw):
            value = ("resource", int(raw[1:], 16))
        else:
            raise ValueError("unhandled xmltree attribute type")
        element.set(key, value)
    require(root is not None, "missing xmltree manifest")
    return root


def component(name):
    require(
        isinstance(name, str) and re.fullmatch(r"\.?[\w$]+(?:\.[\w$]+)*", name),
        "invalid activity",
    )
    if name.startswith("."):
        return PACKAGE + name
    return name if "." in name else PACKAGE + "." + name


def permissions(doc, internet):
    # A permission guarding a receiver does not request it for the app.
    # The smoke template needs an unconditional, top-level uses-permission.
    requested = set()
    declared = False
    for node in doc.iter():
        if node.tag.startswith("uses-permission"):
            require(
                node in doc
                and node.tag == "uses-permission"
                and not len(node)
                and set(node.attrib) == {"android:name"},
                "unexpected or conditional permission",
            )
            name = node.get("android:name")
            require(
                name in (PRIVATE, INTERNET) and name not in requested,
                f"unexpected permission {name!r}",
            )
            requested.add(name)
        elif node.tag == "permission":
            require(
                node in doc
                and not declared
                and node.get("android:name") == PRIVATE
                and node.get("android:protectionLevel") == 2,
                "expected local signature permission",
            )
            declared = True
    require(declared == (PRIVATE in requested), "unpaired receiver permission")
    require((INTERNET in requested) == internet, "unexpected INTERNET permission state")
    return sorted(requested)


def inspect_manifest(doc, version_code, version_name, *, internet=True):
    require(doc.get("package") == PACKAGE, f"expected only {PACKAGE}")
    require(
        not {"split", "android:sharedUserId", "android:versionCodeMajor"}
        & doc.attrib.keys(),
        "unexpected split or shared ID",
    )
    code = doc.get("android:versionCode")
    require(
        type(code) is int and code == version_code > 0,
        f"unexpected version code {code!r}",
    )
    require(
        version_name and doc.get("android:versionName") == version_name,
        "wrong version name",
    )
    requested = permissions(doc, internet)
    require(len(doc.findall("application")) == 1, "expected one application")
    app = doc.find("application")
    require(
        app.get("android:debuggable") is True
        and app.get("android:enabled", True) is True,
        "expected enabled debug application",
    )
    declared, launchers = {}, []
    for activity in app:
        if activity.tag not in ("activity", "activity-alias"):
            continue
        name = component(activity.get("android:name"))
        require(name not in declared, "duplicate activity or alias")
        target = name
        if activity.tag == "activity-alias":
            target = component(activity.get("android:targetActivity"))
            require(
                target in declared and declared[target].tag == "activity",
                "alias must point to a previously declared real activity",
            )
        else:
            require(
                "android:targetActivity" not in activity.attrib,
                "target on direct activity",
            )
        declared[name] = activity
        for f in activity.findall("intent-filter"):
            actions = [e.get("android:name") for e in f.findall("action")]
            categories = [e.get("android:name") for e in f.findall("category")]
            if (
                "android.intent.action.MAIN" not in actions
                or "android.intent.category.LAUNCHER" not in categories
            ):
                continue
            require(
                not f.findall("data")
                and activity.get("android:enabled", True) is True
                and activity.get("android:exported") is True,
                "disabled or restricted launcher",
            )
            require(
                declared[target].get("android:enabled", True) is True,
                "disabled launcher target",
            )
            require(
                all(
                    "android:permission" not in e.attrib
                    for e in (app, activity, declared[target])
                ),
                "permission-gated launcher",
            )
            launchers.append((name, target))
    require(len(launchers) == 1, "expected exactly one MAIN/LAUNCHER activity or alias")
    name, target = launchers[0]
    return dict(
        package=PACKAGE,
        version_code=code,
        version_name=version_name,
        activity=name,
        target_activity=target,
        permissions=requested,
    )


def structure(doc):
    # Preorder plus child counts preserves nesting. Keep bool and int distinct.
    return [
        (e.tag, len(e), {k: (type(v), v) for k, v in e.items()}) for e in doc.iter()
    ]


def inspect(
    apk,
    sha256,
    version_code,
    version_name,
    *,
    tree=None,
    expected_target=GODOT_ACTIVITY,
    internet=True,
):
    """Require the text of aapt2 dump xmltree APK --file AndroidManifest.xml."""
    require(isinstance(tree, str) and tree.strip(), "missing aapt2 manifest dump")
    require(re.fullmatch("[0-9a-f]{64}", sha256), "expected pre-export SHA-256")
    with ZipFile(apk) as z:
        seen, libraries = set(), []
        for entry in z.infolist():
            name = entry.filename
            require(
                name == entry.orig_filename
                and "\\" not in name
                and all(
                    p not in ("", ".", "..") for p in name.removesuffix("/").split("/")
                ),
                "ambiguous ZIP entry",
            )
            require(name.casefold() not in seen, f"duplicate ZIP entry {name!r}")
            seen.add(name.casefold())
            if entry.is_dir():
                continue
            if name.casefold().startswith("lib/") or name.lower().endswith(".so"):
                require(
                    name in (EXTENSION, ENGINE, f"lib/{ABI}/libc++_shared.so"),
                    f"unexpected ABI or library location {name!r}",
                )
                libraries.append(name)
        names = set(z.namelist())
        for key in ("AndroidManifest.xml", "classes.dex", EXTENSION, ENGINE):
            require(key in names, f"missing {key}")
        require(
            z.getinfo("AndroidManifest.xml").file_size <= 4 << 20, "oversize manifest"
        )
        doc = manifest(z.read("AndroidManifest.xml"))
        result = inspect_manifest(doc, version_code, version_name, internet=internet)
        require(
            result["target_activity"] == expected_target, "unexpected launcher target"
        )
        require(
            structure(xmltree(tree)) == structure(doc),
            "aapt2 disagrees with binary manifest",
        )
        with z.open("classes.dex") as stream:
            require(
                re.fullmatch(rb"dex\n[0-9]{3}\0", stream.read(8)), "invalid DEX header"
            )
        for lib in libraries:
            with z.open(lib) as stream:
                header = stream.read(64)
                require(
                    len(header) == 64
                    and header[:7] == b"\x7fELF\x02\x01\x01"
                    and struct.unpack_from("<HH", header, 16) == (3, 183),
                    f"not an ARM64 ELF shared object {lib!r}",
                )
                digest = hashlib.sha256(header)
                for block in iter(lambda: stream.read(1 << 20), b""):
                    digest.update(block)
                require(
                    (digest.hexdigest() == sha256) == (lib == EXTENSION),
                    f"extension digest or placement {lib!r}",
                )
    return dict(
        **result,
        abi=ABI,
        libraries=sorted(libraries),
        extension_sha256=sha256,
        aapt2="matched",
        signature="unchecked",
        launch="not run",
        original_comparison="not run",
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument(
        "--sha256", required=True, help="SHA-256 of the extension before export"
    )
    cli.add_argument("--version-code", type=int, required=True)
    cli.add_argument("--version-name", required=True)
    cli.add_argument(
        "--xmltree",
        type=Path,
        required=True,
        help="aapt2 dump xmltree output for AndroidManifest.xml",
    )
    cli.add_argument(
        "--no-internet",
        action="store_true",
        help="check the negative control without INTERNET",
    )
    cli.add_argument("apk", type=Path)
    args = cli.parse_args()
    try:
        tree = args.xmltree.read_text(encoding="utf-8")
        report = inspect(
            args.apk,
            args.sha256,
            args.version_code,
            args.version_name,
            tree=tree,
            internet=not args.no_internet,
        )
    except (
        OSError,
        ValueError,
        IndexError,
        BadZipFile,
        struct.error,
        RuntimeError,
    ) as exc:
        cli.exit(1, f"APK content check failed: {exc}\n")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
