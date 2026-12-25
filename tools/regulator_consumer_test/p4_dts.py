"""Minimal, dependency-free reader for dtc -I dtb -O dts decompiler output.

P4 regulator work only needs node paths and a handful of scalar/cell
properties.  This is deliberately not a general DTS preprocessor/parser.
"""

from __future__ import annotations

import re
import subprocess
from collections import OrderedDict


class Node:
    __slots__ = ("name", "path", "props", "children", "parent")

    def __init__(self, name, path, parent=None):
        self.name = name
        self.path = path
        self.props = OrderedDict()
        self.children = []
        self.parent = parent

    def prop(self, name, default=None):
        return self.props.get(name, default)

    def string(self, name, default=None):
        value = self.props.get(name)
        if value is None:
            return default
        return first_string(value)

    def phandle(self):
        value = self.props.get("phandle")
        if value is None:
            return None
        cells = cells_of(value)
        return cells[0] if len(cells) == 1 else None

    def descendants(self):
        for child in self.children:
            yield child
            yield from child.descendants()


_LABEL = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*:\s*")


def _uncomment(text):
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def parse_dts(text):
    root = Node("/", "/")
    stack = [root]
    closed = False
    for raw in _uncomment(text).splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("/memreserve/"):
            continue
        if line == "/dts-v1/;":
            continue
        if line == "};" or line == "} ;":
            if len(stack) == 1:
                # Closing the top-level '/' root is expected; anything after
                # it (other than top-level directives) is not.
                if closed:
                    raise ValueError("multiple root node closures")
                closed = True
                continue
            if closed:
                raise ValueError("unbalanced closing brace")
            stack.pop()
            continue
        if line.endswith("{"):
            decl = line[:-1].strip()
            if decl == "/" and len(stack) == 1 and not root.children and not root.props:
                continue
            decl = _LABEL.sub("", decl, count=1)
            if not decl or " " in decl or "\t" in decl:
                raise ValueError("unrecognised node declaration: %r" % line[:120])
            parent = stack[-1]
            path = ("/" + decl) if parent.path == "/" else (parent.path + "/" + decl)
            node = Node(decl, path, parent)
            parent.children.append(node)
            stack.append(node)
            continue
        if line.endswith(";"):
            body = line[:-1].strip()
            if closed:
                continue
            if stack is root and not root.children and "=" not in body:
                continue
            if not stack[1:] and not root.props and "=" not in body:
                # dtc may emit /dts-v1/; or /include/ only at top level
                continue
            if "=" in body:
                name, value = body.split("=", 1)
            else:
                name, value = body, True
            name = name.strip()
            if not name or any(c.isspace() for c in name):
                raise ValueError("unrecognised property line: %r" % line[:120])
            stack[-1].props[name] = value.strip() if isinstance(value, str) else value
            continue
        # dtc puts properties on single lines. Refuse to silently misparse.
        raise ValueError("unrecognised DTS line while under %s: %r" % (stack[-1].path, line[:120]))
    if len(stack) != 1:
        raise ValueError("unclosed node(s): " + ", ".join(n.path for n in stack[1:]))
    if not closed:
        raise ValueError("root node was never closed")
    return root


def cells_of(value):
    if not isinstance(value, str):
        return []
    out = []
    for group in re.findall(r"<([^>]*)>", value):
        for token in group.split():
            if token.startswith("&") or token.startswith("\""):
                raise ValueError("unexpected symbolic cell in decompiled value: %r" % value[:120])
            out.append(int(token, 0))
    return out


def first_string(value):
    if not isinstance(value, str):
        return value
    match = re.match(r'^\s*"((?:[^"\\]|\\.)*)"', value)
    if not match:
        return value
    return match.group(1).replace("\\0", "\x00")


def decompile(path, dtc="dtc"):
    proc = subprocess.run([dtc, "-I", "dtb", "-O", "dts", path], check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return proc.stdout.decode("utf-8")


def parse_dtb(path, dtc="dtc"):
    return parse_dts(decompile(path, dtc))


def walk(root):
    yield root
    yield from root.descendants()
