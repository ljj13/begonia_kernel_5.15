#!/usr/bin/env python3
"""Offline audit of vendored .bin.ihex files against nvt_fw_parse() (read-only).
Decoded bytes exist only in this process memory; nothing is written as firmware.
"""
import hashlib, pathlib, struct, sys
ROOT = pathlib.Path('/home/Fog/projects/begonia-gki-5.15/sources/ref')
NAMES = ['novatek_nt36672a_g7_fw01.bin.ihex','novatek_nt36672a_g7_fw02.bin.ihex','novatek_nt36672a_g7_mp01.bin.ihex','novatek_nt36672a_g7_mp02.bin.ihex','novatek_ts_fw.bin.ihex','novatek_ts_mp.bin.ihex']
TREES = ['begonia-dev_14.0','xiaomi-begonia-dev_aosp-13','xiaomi-begonia-dev_fifteen']

def decode(text):
    mem = {}
    base = 0
    seen_eof = False
    rec_types = {}
    lines = text.splitlines()
    for ln, line in enumerate(lines, 1):
        if not line.startswith(':'):
            raise ValueError(f'line {ln}: no colon')
        raw = bytes.fromhex(line[1:])
        if len(raw) < 5 or raw[0] + 5 != len(raw):
            raise ValueError(f'line {ln}: length')
        if sum(raw) & 0xff:
            raise ValueError(f'line {ln}: checksum')
        n, addr, typ = raw[0], (raw[1] << 8) | raw[2], raw[3]
        data = raw[4:4+n]
        rec_types[typ] = rec_types.get(typ, 0) + 1
        if typ == 0:
            if addr + n > 0x10000:
                raise ValueError('record wrap')
            for i, b in enumerate(data):
                a = base + addr + i
                if a in mem:
                    raise ValueError(f'line {ln}: duplicate byte 0x{a:x}')
                mem[a] = b
        elif typ == 1:
            if addr != 0 or n != 0 or line is not lines[-1]:
                raise ValueError('bad EOF')
            seen_eof = True
        elif typ == 2:
            base = int.from_bytes(data, 'big') << 4
        elif typ == 4:
            base = int.from_bytes(data, 'big') << 16
        else:
            raise ValueError(f'unsupported record type {typ}')
    if not seen_eof:
        raise ValueError('no EOF')
    if not mem:
        return b'', rec_types
    lo, hi = min(mem), max(mem)
    gaps = [a for a in range(lo, hi + 1) if a not in mem]
    if lo or gaps:
        raise ValueError(f'noncontiguous: lo=0x{lo:x} gaps={len(gaps)} first={gaps[:4]}')
    return bytes(mem[a] for a in range(hi + 1)), rec_types

def u32(data, off):
    return struct.unpack_from('<I', data, off)[0] if off + 4 <= len(data) else None

def parse(data):
    fwsize = len(data)
    out = {'size': fwsize, 'fwsize': fwsize}
    if fwsize < 0x40 or fwsize > 16 * 1024 * 1024:
        return {'result': -22, 'why': 'size'}
    h = u32(data, 0)
    out['header_end'] = h
    if h < 0x30 or h > fwsize:
        return {'result': -22, 'why': 'header_end'}
    info = 0
    p = 0x30
    while p < h:
        info += 1
        if info > 40:
            return {'result': -22, 'why': 'info count'}
        p += 0x10
    ovly_info = (data[0x28] & 0x10) >> 4
    ovly = (data[0x28] & 0xf) if ovly_info else 0
    nr = 2 + ovly + info
    out.update(dict(header= data[:0x30].hex(), info=info, ovly_info=ovly_info, ovly=ovly, nr=nr, byte28=hex(data[0x28])))
    sector_size = 0x1000
    total = fwsize // sector_size
    found = False
    for sector in range(total, 0, -1):
        pos = sector * sector_size - 3
        if data[pos:pos+3] in (b'NVT', b'MOD'):
            out.update(need_write_size=sector*sector_size, marker=data[pos:pos+3].decode(), marker_off=pos)
            found = True
            break
    out['last_bytes'] = data[-16:].hex()
    if not found:
        out.update(result=-22, why='no NVT/MOD sector-end marker')
        return out
    nws = out['need_write_size']
    if nws <= sector_size:
        out.update(result=-22, why='too short for version sector')
        return out
    ver = nws - sector_size
    out['ver_off'] = ver
    out['version_bytes'] = data[ver:ver+2].hex()
    out['version_sector_head'] = data[ver:ver+32].hex()
    if ver + 1 >= fwsize or data[ver] + data[ver+1] != 0xff:
        out.update(result=-61, why='bad version marker (errno ENOEXEC=61)')
        return out
    parts = []
    dlm_bin_addr = 0
    for lst in range(nr):
        if lst < 2:
            bin_addr, sram, size, crc = u32(data, lst*12), u32(data, 4+lst*12), u32(data, 8+lst*12), u32(data, 0x18+lst*4)
            name = ['ILM','DLM'][lst]
            if lst == 0:
                dlm_bin_addr = 0
        elif lst < 2 + info:
            dpos = 0x30 + 0x10 * (lst - 2)
            if dpos > fwsize or fwsize - dpos < 16:
                out.update(result=-22, why=f'header bounds list {lst}')
                return out
            sram, size, bin_addr, crc = struct.unpack_from('<IIII', data, dpos)
            name = 'Header' if (not bin_addr and size) else f'Info-{lst-2}'
        else:
            dpos = dlm_bin_addr + 0x10 * (lst - 2 - info)
            if dpos > fwsize or fwsize - dpos < 16:
                out.update(result=-22, why=f'header bounds list {lst}')
                return out
            sram, size, bin_addr, crc = struct.unpack_from('<IIII', data, dpos)
            name = f'Overlay-{lst-2-info}'
        if lst == 1:
            dlm_bin_addr = bin_addr
        part = dict(list=lst, name=name, sram=hex(sram), bin=hex(bin_addr), size=size, size_hex=hex(size), crc=hex(crc))
        parts.append(part)
        if not size:
            continue
        if bin_addr >= fwsize or size >= fwsize - bin_addr:
            out.update(result=-22, why=f'partition range {name} bin={hex(bin_addr)} size={hex(size)} fwsize={hex(fwsize)}', parts=parts)
            return out
    out.update(result=0, parts=parts, dlm_bin_addr=hex(dlm_bin_addr))
    return out

seen_raw = {}
for tree in TREES:
    for name in NAMES:
        f = ROOT / tree / 'firmware' / name
        raw_text = f.read_bytes()
        digest = hashlib.sha256(raw_text).hexdigest()
        print(f'FILE {tree}/{name} bytes={len(raw_text)} sha256={digest}')
        try:
            dec, types = decode(raw_text.decode('ascii'))
        except Exception as e:
            print(f'  IHEX INVALID: {e}')
            continue
        h = hashlib.sha256(dec).hexdigest()
        print(f'  IHEX records={types} decoded_len={len(dec)} raw_sha256={h}')
        if tree == TREES[0]:
            res = parse(dec)
            print('  PARSER', res)
            printable = ''.join(chr(b) if 32 <= b < 127 else '.' for b in dec)
            import re
            hits = sorted(set(x.group().decode() for x in re.finditer(rb'[ -~]{6,}', dec)))
            print('  ASCII strings sample:', hits[:30])
            # small raw header dump only, no decoded firmware file created
            print('  raw header 0x0..0x40:', ' '.join(f'{b:02x}' for b in dec[:0x40]))
        if h in seen_raw:
            print(f'  SAME DECODED AS {seen_raw[h]}')
        else:
            seen_raw[h] = name
