"""Inspect offline FDT; no device, libfdt or shell required."""
import struct, sys
from pathlib import Path


def nodes(blob):
    magic, size, off, strings = struct.unpack_from('>4I', blob)
    assert magic == 0xd00dfeed and size <= len(blob)
    tree, stack = {}, []
    while off < size:
        token, = struct.unpack_from('>I', blob, off)
        off += 4
        if token == 1:
            end = blob.index(0, off)
            stack.append(blob[off:end].decode())
            tree['/'.join(stack)] = {}
            off = (end + 4) & ~3
        elif token == 2:
            stack.pop()
        elif token == 3:
            length, key = struct.unpack_from('>II', blob, off)
            off += 8
            name = blob[strings+key:blob.index(0, strings+key)].decode()
            tree['/'.join(stack)][name] = blob[off:off+length]
            off = (off + length + 3) & ~3
        elif token == 9:
            return tree
        else:
            assert token == 4
    raise ValueError('missing END')


if __name__ == '__main__':
    for f in sys.argv[1:]:
        tree = nodes(Path(f).read_bytes())
        for name, props in tree.items():
            if name == '/i2c5@11016000' or name.endswith('/subpmic@34') or ('i2c5' in name and 'pinmux' in props):
                print(name, {k: v if k in ('compatible','status','clock-names','pinctrl-names') else v.hex() for k,v in props.items()})
