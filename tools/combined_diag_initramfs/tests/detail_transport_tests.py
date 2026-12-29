#!/usr/bin/env python3
"""QEMU-user tests for P3-C.29 lossless detail exports and v30.2 timeouts.

Exercises the real compiled init.sim only, against throw-away roots.  All new
commands are sent in both protocol v2 and wrapped protocol v3.  Tests validate
wire grammar, exact raw reassembly/CRC, decoded offsets, absence, empty,
oversize truncation and legacy regressions are covered by the other runners.
"""
import argparse
import base64
import json
import math
import re
import shutil
import sys
import tempfile
import time
import zlib
from pathlib import Path

import protocol_tests as legacy


class Fail(AssertionError):
    pass


def check(cond, msg):
    if not cond:
        raise Fail(msg)


CMDS = ("WDT_DETAIL", "REGULATOR_DETAIL", "BATTERY_DETAIL", "MT6360",
        "VBIF", "TOUCH_DETAIL", "ANDROID_OBS")
SUFFIXES = ("META", "CHUNK", "DECODED", "END")


def reg_fixture():
    lines = [
        "begonia-regulator-diag v1 readonly=1 source=live_regulator_core "
        "registered=301 legacy_registered_events=0 "
        "legacy_initial_consumer_supplies=0 legacy_always_on=0",
        "audit enabled=1 audit_mode=1 skipped=0 disabled=0 failed=0 examined=301 "
        "legacy_always_on=0 cleanup_pending=0 cleanup_started=0 "
        "cleanup_completed=0 scheduled_ms=0 started_ms=10 completed_ms=20 "
        "last_name=mt6360_lodo0 last_action=enable last_rc=0",
        "notice legacy_always_on is a legacy count, not an audit result",
        "key_rails vs1=ENABLED vs1_rc=1 vs2=UNAVAILABLE vs2_rc=-1 "
        "vcore=UNKNOWN vcore_rc=-95",
    ]
    for i in range(44):
        lines.append(
            "regulator index=%d name=mt6360_lodo%03d enabled=1 state=ENABLED "
            "enabled_rc=0 use_count=%d open_count=0 bypass_count=0 "
            "constraints=present boot_on=0 always_on=0 valid_ops_mask=0x3 "
            "supply_regulator=vsys supply_lookup=ok relations=1 external=0 "
            "internal=1 audit_state=ENABLED audit_reason=ok audit_enabled=1"
            % (i, i, i % 7))
        lines.append(
            "relation regulator=mt6360_lodo%03d supply=vsys device=consumer%03d "
            "kind=internal_supply enable_count=1" % (i, i))
    lines.extend([
        "relation_truncated regulator=mt6360_lodo000 shown=1 total=2",
        "note_crlf=punct%value~ok\tTAB end",
        "END",
    ])
    # CRLF on one line exercises byte-exact transfer beyond the legacy filter.
    text = "\n".join(lines) + "\n"
    return text.replace("TAB end\n", "TAB end\r\n").encode()


def touch_fixture(steps):
    out = [
        "begonia_touch_diag v1 readonly=1 source=live_driver",
        "driver: novatek",
        "driver_bound=1 rc=0 input_registered=1 handler=begonia_touch",
        "firmware=nt36672c board=begonia",
        "reset_gpio claimed=1 irq_gpio claimed=1",
        "power pinctrl_active=1 pinctrl_suspend=0 vddi=ENABLED avdd=ENABLED",
        "chip_id raw=0x000000000000 valid=1 attempts=1 rc=0 id_gate=open",
        "diagnostic=1 driver_registration=ok ownership=kernel",
        "transport=spi probe=ok pipeline_error=0",
    ]
    for i in range(18):
        stage = "T%02d" % i
        status, err, at, first, reason = steps[i]
        out.append("ladder %s: step_%02d status=%s errno=%s at_ns=%s "
                   "first_ns=%s reason=%s" %
                   (stage, i, status, err, at, first, reason))
    out.extend([
        "ladder_clock monotonic_ns=123456789 period_ns=50",
        "spi valid=1 controller_bus=1 chip_select=0 mode=0 "
        "max_frequency=1000000 bits_per_word=8 node=spi0 child=goodix,gt9886 "
        "controller=mediatek,mt6785-spi compatible=novatek,nt36672c "
        "name=nt36672c unit=0",
        "pinctrl acquired=1 active=1 suspend=0",
        "regulators vddi_present=1 vddi_enabled=1 vddi_microvolts=1800000 "
        "vddi_rc=0 avdd_present=1 avdd_enabled=1 avdd_microvolts=3000000 "
        "avdd_rc=0",
        "reset_gpio claimed=1 value=1; irq=claimed",
        "chip raw=000000000000 valid=1 trim=0x5a id_gate=open attempts=1 rc=0",
        "firmware_select mode=request_firmware request_ok=1",
        "events frames=17 touches=9 errors=0 crc_errors=0 short_reads=0 "
        "timeouts=0 transfers=17",
        "last_frame raw=" + "aa55" * 33 + " decode_ok=1",
        "last_coords x=640 y=1200 points=1",
        "crc_note info=protocol_crc_validated",
        "note=mixed % punctuation ~ stays literal",
    ])
    return ("\n".join(out) + "\n").encode()


WDT = (
    "begonia-wdt-diag v1 readonly=1 source=mtk_wdt_driver binding=registered "
    "registered_count=1 state=CONFIGURED active=1 timeout_s=real "
    "timeout_source=watchdog_device pretimeout_s=0 timeleft=real "
    "timeleft_source=watchdog_ops_get_timeleft count=real "
    "count_source=begonia_boot_state last_ping=real\n"
    "begonia-wdt-values v1 readonly=1 registered_count=1 timeout_s=30 "
    "timeleft_s=7 pings=42 hw_running=1 active=1 pretimeout_s=0 "
    "last_ping_ms=123456\n").encode()

WDT_UNKNOWN = (
    "begonia-wdt-diag v1 readonly=1 source=mtk_wdt_driver binding=unavailable "
    "registered_count=0 timeout=unknown timeout_reason=not_registered "
    "timeleft=unknown timeleft_reason=not_registered count=unknown "
    "count_reason=not_registered last_ping=unknown\n"
    "begonia-wdt-values v1 readonly=1 registered_count=0 timeout_s=UNKNOWN "
    "timeleft_s=UNKNOWN pings=UNKNOWN hw_running=UNKNOWN active=UNKNOWN\n"
).encode()

BATTERY = (
    "begonia-battery-diag v1 readonly=1 source=live_adc\n"
    "raw_adc3_word=0x1234 adc3=2918 bat_temp_rdy=1 bat_temp_ms=123456 "
    "bat_temp_tenths_nominal=250 bat_temp_quality=measured_auxadc\n"
    "vbif_raw_word=0x0abc vbif_rdy=1 vbif_raw=0xabc vbif_ms=123456 "
    "vbif_sample_age_ms=12 vbif_state=VALID vbif_read_errno=0\n"
    "vbif_mv_nominal=2800 "
    "vbif_nominal_quality=nominal_fixed_2800mV_model_not_a_reading\n"
    "vbif_mv_measured=2742 vbif_measured_status=MEASURED_VALID "
    "vbif_measured_errno=0 "
    "vbif_measurement_quality=measured_vendor_ratio_conversion_no_per_die_calibration\n"
    "vbif_formula=((raw*num*1800)/den)>>12_mV vbif_ratio_num=1 "
    "vbif_ratio_den=1 vbif_ratio_source=efuse "
    "vbif_calibration=none_vendor_ratio_only "
    "vbif_calibration_status=not_factory_calibrated\n"
    "bat_temp_diag_raw_word=0x0321 bat_temp_diag_rdy=1 "
    "bat_temp_diag_raw=0x321 bat_temp_diag_ms=123457 "
    "bat_temp_diag_sample_age_ms=11 bat_temp_diag_state=VALID "
    "bat_temp_diag_errno=0\n"
    "ntc_pullup_ohm=100000 ntc_formula=Rpu*Vadc/(Vbif28_measured-Vadc)\n"
    "ntc_resistance_ohm_measured=47000 temp_tenths_measured=250 "
    "temp_millidegC_measured=25000 ntc_measured_status=MEASURED_VALID "
    "calibration_source=vendor_ratio_model\n"
).encode()

BATTERY_UNAVAILABLE = (
    "begonia-battery-diag v1 readonly=1 source=live_adc\n"
    "raw_adc3_word=0x0 adc3=0 bat_temp_rdy=0\n"
    "vbif_raw_word=0x0000 vbif_rdy=0 vbif_raw=0x000 vbif_state=INVALID "
    "vbif_read_errno=-11 vbif_mv_nominal=2800 "
    "vbif_mv_measured=UNAVAILABLE vbif_measured_status=INVALID "
    "vbif_measured_errno=-11\n"
    "vbif_calibration=none_vendor_ratio_only "
    "vbif_calibration_status=not_factory_calibrated\n"
    "ntc_resistance_ohm_measured=UNAVAILABLE temp_tenths_measured=UNAVAILABLE "
    "ntc_measured_status=UNAVAILABLE ntc_measured_errno=-11\n"
    "gate_status=NOT_ENABLED\n"
).encode()

MT6360 = (
    "driver=begonia_mt6360_vbus version=3\n"
    "state=READY adapter_bus=5 adapter_present=1 adapter_nr=5 "
    "adapter_name=i2c5 adapter_of=/adapter\n"
    "adapter_of_node=/adapter adapter_identity_proven=1 "
    "adapter_identity_method=of_node_compatible_reg_phandle "
    "adapter_bus_nr_role=display_only\n"
    "adapter_reg_base=0x11016000 adapter_controller_phandle=0x0 "
    "adapter_parent_of_node_phandle=0x0 adapter_parent_phandle_value=1\n"
    "attach_attempts=1 last_error=0 client_present=1 "
    "source=mt6360_pmu@i2c-5:0x34 mt6360_addr=0x34 read_only=1 "
    "register_writes=0 bus_scans=0 power_supply=registered\n"
    "chip_id_reg=0x0300 chip_id_raw=0x51 mt6360_status=IDENTIFIED "
    "mt6360_status_errno=0 chip_id_vendor_valid=1 chip_id_revision=1\n"
    "vbus_status_reg=0x03e7 vbus_status_raw=0x13 vbus_present=1 "
    "vbus_source=0x3e7.bit4_chrdet_ext fod_stat=0x10 charger_online=1 "
    "charger_online_source=0x3e7.bit4_chrdet_ext\n"
    "usb_status1=0x00 usb_type_code=0 usb_type=SDP "
    "usb_status_source=0x3e8\n"
).encode()

ANDROID_OBS = (
    "# begonia_android_obs v1 (P7 kernel observation)\n"
    "# semantics: read-only snapshot\n"
    "META\tformat_version\t1\n"
    "META\tboot_id\tboot-abc123\n"
    "META\tpersist\tnot_enabled\n"
    "#AOBS\tSCHEMA\t1\n"
    "#AOBS\tSTAGE\tSTAGE\tearly\tmarker=yes\tsource=kernel\texecuted=1\n"
    "#AOBS\tLIFE\t100\t200\t3\tMM_EVENT\tSTAGE\tSTARTED\t1\t1\t0\tinit\tname\n"
    "#AOBS\tREC\t1\t123\tKIND\tSTAGE\tSTATE\t100\t100\tcomm process\t"
    "name=value % raw\t0x1\t0\tfnv1a=deadbeef\n"
    "#AOBS\tREAD_COMPLETE\tring_stored=1\tlife_used=1\twindow_overwritten=0\n"
).encode()


def pct_decode(s):
    out = bytearray()
    i = 0
    b = s.encode("ascii")
    while i < len(b):
        if b[i] == 37:
            check(i + 2 < len(b), "short percent escape %r" % s)
            out.append(int(b[i + 1:i + 3], 16))
            i += 3
        else:
            out.append(b[i])
            i += 1
    return bytes(out)


def classify(value_bytes):
    v = value_bytes.decode("utf-8")
    if v == "":
        return "EMPTY"
    up = v.upper()
    if up == "UNKNOWN" or up.startswith("UNKNOWN:"):
        return "UNKNOWN"
    if up in ("UNAVAILABLE", "NOT_ENABLED", "NOT_READ"):
        return up
    return "AVAILABLE"


def parse_fields(body):
    out = {}
    for tok in body.split(" "):
        check(tok and "=" in tok, "malformed detail field %r" % tok)
        k, v = tok.split("=", 1)
        check(k not in out, "duplicate detail field %r" % k)
        out[k] = v
    return out


def split_groups(lines):
    groups = {}
    for line in lines:
        check(line.isascii() and all(32 <= ord(c) < 127 for c in line),
              "non-printable wire characters %r" % line[:80])
        check(len(line) + 1 <= 6144, "inner line too long for B3: %d" % len(line))
        typ, sep, body = line.partition(" ")
        if not sep:
            continue
        for cmd in CMDS:
            for suffix in SUFFIXES:
                if typ == cmd + "_" + suffix:
                    f = parse_fields(body)
                    check(f.get("proto") in ("2", "3") and
                          f.get("readonly") == "1", "proto/readonly missing")
                    xfer = int(f["xfer"])
                    key = (cmd, xfer)
                    if suffix == "META":
                        check(key not in groups, "duplicate META %r" % (key,))
                    groups.setdefault(key, []).append((suffix, f))
    return groups


def validate_group(items, cmd, expected_raw=None):
    """Check complete grammar + raw integrity; return (raw, meta, end, dec)."""
    kinds = [x[0] for x in items]
    check(kinds[0] == "META" and kinds[-1] == "END",
          "%s bad boundaries %r" % (cmd, kinds[:4]))
    n_chunk = kinds.count("CHUNK")
    n_dec = kinds.count("DECODED")
    check(kinds == ["META"] + ["CHUNK"] * n_chunk +
          ["DECODED"] * n_dec + ["END"], "%s bad phase order" % cmd)
    check(kinds.count("META") == 1 and kinds.count("END") == 1,
          "%s duplicate meta/end" % cmd)
    meta, end = items[0][1], items[-1][1]
    proto = meta["proto"]
    check(end["proto"] == proto, "proto changed")
    check(meta["encoding"] == "base64" and
          meta["decoded_encoding"] == "percent" and
          meta["timestamp_unit"] == "ms" and
          meta["timestamp_clock"] == "CLOCK_MONOTONIC" and
          meta["chunk_size"] == "2048", "meta constants changed")
    chunks = items[1:1 + n_chunk]
    seqs = [int(f["seq"]) for _, f in chunks]
    check(seqs == list(range(n_chunk)), "%s chunk seq %r" % (cmd, seqs[:10]))
    total_len = int(meta["total_len"])
    total_crc = int(meta["total_crc32"], 16)
    check(n_chunk == (total_len + 2047) // 2048 == int(meta["chunks"]),
          "%s chunk count inconsistent" % cmd)
    raw = bytearray()
    for i, (_, f) in enumerate(chunks):
        check(f["proto"] == proto and f["readonly"] == "1" and
              f["encoding"] == "base64", "chunk constants changed")
        check(int(f["seq"]) == i and int(f["count"]) == n_chunk and
              int(f["offset"]) == i * 2048, "chunk layout changed")
        check(f["total_len"] == meta["total_len"] and
              f["total_crc32"] == meta["total_crc32"], "chunk totals differ")
        data = base64.b64decode(f["data"], validate=True)
        check(len(data) == int(f["len"]) and 1 <= len(data) <= 2048,
              "chunk len mismatch")
        if i < n_chunk - 1:
            check(len(data) == 2048, "short non-final chunk")
        check(zlib.crc32(data) & 0xffffffff == int(f["crc32"], 16),
              "%s chunk %d CRC mismatch" % (cmd, i))
        raw.extend(data)
    raw = bytes(raw)
    check(len(raw) == total_len and zlib.crc32(raw) & 0xffffffff == total_crc,
          "%s reassembled length/total CRC mismatch" % cmd)
    if expected_raw is not None:
        check(raw == expected_raw,
              "%s raw mismatch got %d expected %d bytes" %
              (cmd, len(raw), len(expected_raw)))
    for f in (meta, end):
        for k in ("xfer", "source", "present", "errno", "started_ms",
                  "ended_ms", "validity", "capture_complete", "truncated",
                  "total_len", "total_crc32"):
            check(f.get(k) == meta.get(k), "%s meta/end %s differs" % (cmd, k))
        check(int(f["started_ms"]) <= int(f["ended_ms"]) and
              int(f["started_ms"]) > 0, "bad monotonic timestamps")
    check(end["chunks"] == str(n_chunk) and
          end["chunks_sent"] == str(n_chunk), "end chunks sent mismatch")
    cap_complete = int(meta["capture_complete"])
    clean = cap_complete and not int(meta["truncated"]) and proto == meta["proto"]
    check(end["complete"] == ("1" if clean else "0"),
          "%s complete=%s capture=%s truncated=%s" %
          (cmd, end["complete"], cap_complete, meta["truncated"]))
    v = meta["validity"]
    check(v in ("VALID", "EMPTY", "TRUNCATED", "READ_ERROR", "ABSENT"),
          "unknown validity %r" % v)
    if v == "VALID":
        check(total_len > 0 and cap_complete == 1 and meta["present"] == "1",
              "VALID shape wrong")
    elif v == "EMPTY":
        check(total_len == 0 and cap_complete == 1 and meta["present"] == "1" and
              total_crc == 0, "EMPTY shape wrong")
    elif v == "ABSENT":
        check(total_len == 0 and cap_complete == 0 and meta["present"] == "0" and
              int(meta["errno"]) < 0, "ABSENT shape wrong")
    elif v == "TRUNCATED":
        check(total_len == 262144 and int(meta["truncated"]) == 1 and
              cap_complete == 0 and meta["present"] == "1" and
              meta["errno"] == "0", "TRUNCATED shape wrong")
    else:
        check(cap_complete == 0 and meta["present"] == "1" and
              int(meta["errno"]) < 0, "READ_ERROR shape wrong")
    dec = []
    for i, (_, f) in enumerate(items[1 + n_chunk:-1]):
        check(f["proto"] == proto and f["readonly"] == "1" and
              f["seq"] == str(i), "decoded sequence mismatch")
        kind = f["kind"]
        off = int(f["offset"])
        line_no = int(f["line"])
        check(line_no == raw[:off].count(b"\n") + 1,
              "%s decoded line mismatch offset=%d" % (cmd, off))
        if kind == "KV":
            key = pct_decode(f["key"])
            val = pct_decode(f["value"])
            token = key + b"=" + val
            check(raw[off:off + len(token)] == token,
                  "%s decoded KV does not point at literal raw token: %r" %
                  (cmd, f["key"]))
            after = off + len(token)
            check(after == len(raw) or raw[after] in b" \t\r\n",
                  "decoded KV boundary not whitespace")
            check(f["availability"] == classify(val),
                  "%s availability mismatch %r %r" %
                  (cmd, val, f["availability"]))
            dec.append((kind, key.decode("utf-8"), val.decode("utf-8"),
                        f["availability"]))
        elif kind == "LADDER_STEP":
            line_end = raw.find(b"\n", off)
            if line_end < 0:
                line_end = len(raw)
            line = raw[off:line_end].decode("utf-8")
            m = re.match(r"^ladder (T\d\d): (\S+) status=(\S+) errno=(\S+) "
                         r"at_ns=(\S+) first_ns=(\S+) reason=(\S+)$", line)
            check(m is not None and f["stage"] == m.group(1),
                  "bad ladder raw/record %r" % line)
            expect = dict(name=m.group(2), status=m.group(3), errno=m.group(4),
                          at_ns=m.group(5), first_ns=m.group(6), reason=m.group(7))
            for k, want in expect.items():
                check(pct_decode(f[k]).decode("utf-8") == want,
                      "ladder %s %s mismatch" % (f["stage"], k))
            dec.append((kind, f["stage"], expect))
        elif kind == "TAB":
            line_end = raw.find(b"\n", off)
            if line_end < 0:
                line_end = len(raw)
            cells = raw[off:line_end].split(b"\t")
            check(int(f["cells"]) == len(cells), "TAB cell count mismatch")
            got = [pct_decode(f["cell%d" % j]).decode("utf-8")
                   for j in range(len(cells))]
            check(got == [c.decode("utf-8") for c in cells],
                  "TAB cell literal mismatch")
            dec.append((kind, got))
        else:
            raise Fail("unknown decoded kind %r" % kind)
    check(end["decoded_records"] == str(n_dec),
          "%s decoded record count mismatch" % cmd)
    check("decoded_skipped" in end and end["decoded_skipped"].isdigit(),
          "decoded_skipped missing")
    return raw, meta, end, dec


def group_by_cmd(groups, cmd):
    found = [(key, items) for key, items in groups.items() if key[0] == cmd]
    check(len(found) == 1, "%s expected one transfer, got %d" % (cmd, len(found)))
    return found[0][1]


def run_session(qemu, init, base, proto, fixtures, commands, mode="rich"):
    # B3 now budgets 1024 B/15 ms over the first 512 KiB. Double-base64
    # encoding 256 KiB alone takes >=6.82 s, before headers and metadata.
    deadline = 12 if proto == 3 else 5
    root = legacy.make_root(
        base, legacy.BASE_CMD +
        "usbdiag.timeout=%d usbdiag.host_timeout=%d usbdiag.proto=%d" %
        (deadline, deadline * 2, proto),
        rich=True)
    for rel, data in fixtures.items():
        legacy.write(root / rel, data, binary=True)
    hostin = base / "hostin"
    legacy.write(hostin, "\n".join(commands) + "\n")
    sim = legacy.Sim(qemu, init, root, hostin=hostin)
    last = commands[-1]
    if last == "DETAIL_COMMANDS":
        if proto == 2:
            pred = lambda: "DETAIL_COMMANDS proto=2 " in legacy.acm_text(root)
        else:
            pred = lambda: "|DETAIL_COMMANDS|" in legacy.acm_text(root)
    elif proto == 2:
        pred = lambda: (last + "_END ") in legacy.acm_text(root)
    else:
        pred = lambda: ("|" + last + "_END|") in legacy.acm_text(root)
    sim.wait_for(pred, deadline - .5, "%s proto%d END" % (last, proto))
    sim.ok(timeout=deadline + 7)
    raw = legacy.acm_text(root)
    if proto == 2:
        lines = raw.splitlines()
    else:
        outer = legacy._decode_b3(raw)
        seqs = [x[0] for x in outer]
        check(seqs and seqs == list(range(seqs[0], seqs[0] + len(seqs))),
              "outer B3 sequence gap")
        lines = []
        for _, typ, text, _, _ in outer:
            if typ.endswith(tuple("_" + s for s in SUFFIXES)):
                check(text.endswith("\n") and text.count("\n") == 1,
                      "detail B3 payload is not one exact inner line")
                lines.append(text[:-1])
    groups = split_groups(lines)
    return raw, groups, root


def test_rich_both(qemu, init, work, proto):
    name = "rich_detail_proto%d" % proto
    base = work / name
    reg = reg_fixture()
    check(len(reg) > 16384, "regulator fixture must exceed 16 KiB")
    steps = [
        ("PASS", "0", "100", "100", "ok"),
        ("FAIL", "-22", "200", "100", "probe_failed"),
        ("SKIP", "-95", "300", "100", "no_ops"),
        ("RUNNING", "0", "400", "100", "in_progress"),
        ("UNKNOWN", "-5", "500", "100", "io_error"),
    ] + [("PASS", "0", str((i + 1) * 1000), "100", "ok") for i in range(5, 18)]
    touch = touch_fixture(steps)
    fixtures = {
        "proc/begonia_wdt_diag": WDT,
        "proc/begonia_regulator_diag": reg,
        "sys/kernel/begonia_power/battery_diag": BATTERY,
        "proc/begonia_mt6360_diag": MT6360,
        "proc/begonia_touch_diag": touch,
        "proc/begonia_android_obs": ANDROID_OBS,
    }
    raw, groups, root = run_session(
        qemu, init, base, proto, fixtures, list(CMDS) + ["DETAIL_COMMANDS"])
    check(len(groups) == len(CMDS), "unexpected transfer groups %r" %
          sorted(groups))
    results = {}
    for cmd in CMDS:
        expected = {"WDT_DETAIL": WDT, "REGULATOR_DETAIL": reg,
                    "BATTERY_DETAIL": BATTERY, "MT6360": MT6360,
                    "VBIF": BATTERY, "TOUCH_DETAIL": touch,
                    "ANDROID_OBS": ANDROID_OBS}[cmd]
        got, meta, end, dec = validate_group(group_by_cmd(groups, cmd),
                                              cmd, expected)
        check(meta["proto"] == str(proto), "wrong proto %r" % meta["proto"])
        check(meta["source"].endswith("/" + {
            "WDT_DETAIL": "proc/begonia_wdt_diag",
            "REGULATOR_DETAIL": "proc/begonia_regulator_diag",
            "BATTERY_DETAIL": "sys/kernel/begonia_power/battery_diag",
            "MT6360": "proc/begonia_mt6360_diag",
            "VBIF": "sys/kernel/begonia_power/battery_diag",
            "TOUCH_DETAIL": "proc/begonia_touch_diag",
            "ANDROID_OBS": "proc/begonia_android_obs"}[cmd]),
            "%s wrong source %r" % (cmd, meta["source"]))
        check(meta["fallback_used"] == "0" and meta["present"] == "1" and
              meta["errno"] == "0", "%s basic META mismatch" % cmd)
        check(end["decoded_skipped"] == "0", "%s unexpected decoded skips %r" %
              (cmd, end["decoded_skipped"]))
        results[cmd] = (got, meta, end, dec)
        if cmd == "REGULATOR_DETAIL":
            check(len(got) > 16384 and int(meta["chunks"]) > 8,
                  "long regulator was not really chunked")
        if cmd in ("BATTERY_DETAIL", "VBIF"):
            got_map = {(k, v): a for kind, k, v, a in dec if kind == "KV"}
            for k, v in (("vbif_raw", "0xabc"), ("vbif_rdy", "1"),
                         ("vbif_state", "VALID"), ("vbif_read_errno", "0"),
                         ("vbif_mv_nominal", "2800"),
                         ("vbif_mv_measured", "2742"),
                         ("vbif_measured_errno", "0"),
                         ("vbif_ratio_source", "efuse"),
                         ("ntc_resistance_ohm_measured", "47000"),
                         ("temp_millidegC_measured", "25000"),
                         ("adc3", "2918")):
                check(got_map.get((k, v)) == "AVAILABLE",
                      "%s decoded %s=%s missing/wrong availability" % (cmd, k, v))
            check(len(dec) > 25, "%s decoded too sparse" % cmd)
        if cmd == "WDT_DETAIL":
            km = {(k, v): a for kind, k, v, a in dec if kind == "KV"}
            check(km.get(("timeout_s", "30")) == "AVAILABLE" and
                  km.get(("last_ping_ms", "123456")) == "AVAILABLE" and
                  km.get(("pings", "42")) == "AVAILABLE" and
                  km.get(("pretimeout_s", "0")) == "AVAILABLE",
                  "WDT real timeouts/pings/zero not decoded literally")
        if cmd == "MT6360":
            km = {(k, v): a for kind, k, v, a in dec if kind == "KV"}
            for k, v in (("mt6360_status", "IDENTIFIED"),
                         ("chip_id_raw", "0x51"), ("chip_id_reg", "0x0300"),
                         ("vbus_status_raw", "0x13"), ("charger_online", "1"),
                         ("mt6360_status_errno", "0"),
                         ("mt6360_addr", "0x34")):
                check(km.get((k, v)) == "AVAILABLE",
                      "MT6360 identity/VBUS decode missing %s=%s" % (k, v))
        if cmd == "TOUCH_DETAIL":
            ladder = [d for d in dec if d[0] == "LADDER_STEP"]
            check([x[1] for x in ladder] == ["T%02d" % i for i in range(18)],
                  "touch T00..T17 decode incomplete/order wrong")
            for i, item in enumerate(ladder):
                status, err, at, first, reason = steps[i]
                e = item[2]
                check((e["status"], e["errno"], e["at_ns"], e["first_ns"],
                       e["reason"]) == (status, err, at, first, reason),
                      "touch step %d decoded wrong" % i)
                check(e["name"] == "step_%02d" % i, "touch ladder name wrong")
            kv = [d for d in dec if d[0] == "KV"]
            check(any(k == "frames" and v == "17" for _, k, v, _ in kv),
                  "non-ladder touch fields not decoded")
            check(len(kv) > 50, "touch generic fields too sparse: %d" % len(kv))
        if cmd == "ANDROID_OBS":
            tab = [d for d in dec if d[0] == "TAB"]
            check(len(tab) == 8 and all(d[0] == "TAB" for d in dec),
                  "Android OBS tab rows missing")
            check(tab[0][1][:3] == ["META", "format_version", "1"] and
                  tab[-1][1][:2] == ["#AOBS", "READ_COMPLETE"],
                  "Android OBS row ordering/content wrong")
            check(tab[6][1][9] == "comm process" and
                  tab[6][1][10] == "name=value % raw" and
                  "fnv1a=deadbeef" in tab[6][1],
                  "Android OBS mixed cell data not lossless")
    check(results["BATTERY_DETAIL"][0] == results["VBIF"][0],
          "VBIF/BATTERY real raw exports differ")
    wire_text = raw if proto == 2 else "".join(
        x[2] for x in legacy._decode_b3(raw))
    check("DETAIL_COMMANDS proto=%d readonly=1 commands=" % proto in wire_text and
          all(c in wire_text for c in CMDS),
          "capability command not additive/advertised")
    check("HELP proto=%d readonly=1 commands=PING,STATUS," % proto in raw,
          "legacy HELP changed") if "HELP" in raw else None
    return {"name": name, "transfers": len(results),
            "regulator_bytes": len(results["REGULATOR_DETAIL"][0]),
            "regulator_chunks": int(results["REGULATOR_DETAIL"][1]["chunks"]),
            "touch_decoded_steps": 18,
            "android_tab_rows": 8}


def test_absent_empty_fallback(qemu, init, work, proto):
    name = "absent_empty_fallback_proto%d" % proto
    base = work / name
    dbg = b"debugfs regulator_summary primary absent fallback real\nVS1 ENABLED\n"
    fixtures = {
        "proc/begonia_wdt_diag": WDT_UNKNOWN,
        "sys/kernel/begonia_power/battery_diag": BATTERY_UNAVAILABLE,
        "sys/kernel/debug/regulator/regulator_summary": dbg,
        "proc/begonia_touch_diag": b"",  # opened successfully, clean zero-byte EOF
    }
    raw, groups, root = run_session(qemu, init, base, proto, fixtures,
                                    list(CMDS))
    results = {}
    for cmd in CMDS:
        items = group_by_cmd(groups, cmd)
        if cmd == "REGULATOR_DETAIL":
            got, meta, end, dec = validate_group(items, cmd, dbg)
            check(meta["fallback_used"] == "1" and
                  meta["requested"].endswith("/proc/begonia_regulator_diag") and
                  meta["source"].endswith(
                      "/sys/kernel/debug/regulator/regulator_summary") and
                  meta["present"] == "1" and meta["errno"] == "0",
                  "REGULATOR_DETAIL fallback provenance wrong")
        elif cmd == "WDT_DETAIL":
            got, meta, end, dec = validate_group(items, cmd, WDT_UNKNOWN)
            km = {(k, v): a for kind, k, v, a in dec if kind == "KV"}
            check(km.get(("timeout_s", "UNKNOWN")) == "UNKNOWN" and
                  km.get(("registered_count", "0")) == "AVAILABLE",
                  "UNKNOWN vs real 0 conflated in WDT decode")
        elif cmd in ("BATTERY_DETAIL", "VBIF"):
            got, meta, end, dec = validate_group(items, cmd,
                                                  BATTERY_UNAVAILABLE)
            km = {(k, v): a for kind, k, v, a in dec if kind == "KV"}
            for k, v in (("vbif_mv_measured", "UNAVAILABLE"),
                         ("ntc_resistance_ohm_measured", "UNAVAILABLE"),
                         ("temp_tenths_measured", "UNAVAILABLE"),
                         ("gate_status", "NOT_ENABLED")):
                check(km.get((k, v)) == v,
                      "%s sentinel %s=%s not classified %s" % (cmd, k, v, v))
            check(km.get(("vbif_mv_nominal", "2800")) == "AVAILABLE" and
                  km.get(("vbif_read_errno", "-11")) == "AVAILABLE",
                  "literal nominal/negative errno availability wrong")
        elif cmd == "TOUCH_DETAIL":
            got, meta, end, dec = validate_group(items, cmd, b"")
            check(meta["present"] == "1" and meta["errno"] == "0" and
                  meta["validity"] == "EMPTY" and meta["capture_complete"] == "1" and
                  end["complete"] == "1" and meta["chunks"] == "0",
                  "empty source conflated with absent")
        else:
            got, meta, end, dec = validate_group(items, cmd, None)
            check(meta["present"] == "0" and meta["errno"] == "-2" and
                  meta["validity"] == "ABSENT" and meta["capture_complete"] == "0" and
                  end["complete"] == "0" and meta["chunks"] == "0" and
                  len(dec) == 0, "%s absence semantics wrong" % cmd)
        results[cmd] = (meta["present"], meta["errno"], meta["validity"],
                        meta["source"].rsplit("/", 1)[-1])
    return {"name": name, "absent": 4, "empty": 1, "fallback": 1,
            "unavailable_literals": "preserved"}


def test_truncated(qemu, init, work, proto):
    name = "oversize_truncated_proto%d" % proto
    base = work / name
    source = (b"X" * 1023 + b"\n") * 257  # 263168 bytes > 262144 cap
    check(len(source) > 262144, "oversize fixture too small")
    raw, groups, root = run_session(
        qemu, init, base, proto, {"proc/begonia_wdt_diag": source},
        ["WDT_DETAIL"])
    got, meta, end, dec = validate_group(group_by_cmd(groups, "WDT_DETAIL"),
                                         "WDT_DETAIL", source[:262144])
    check(len(got) == 262144 and len(groups[("WDT_DETAIL", int(meta["xfer"]))]) >
          1 + 128, "truncated export did not include chunks + end")
    check(meta["present"] == "1" and meta["errno"] == "0" and
          meta["validity"] == "TRUNCATED" and meta["capture_complete"] == "0" and
          meta["truncated"] == "1" and meta["chunks"] == "128" and
          end["complete"] == "0" and end["chunks_sent"] == "128",
          "oversize cap not explicit")
    return {"name": name, "raw_bytes": len(got), "chunks": 128,
            "truncated": True, "end_complete": False}


def test_timeout_defaults(qemu, init, work):
    name = "v302_generous_defaults"
    base = work / name
    root = legacy.make_root(base, "console=ttyS0 usbdiag.interval=5 "
                            "usbdiag.fulllog=0 usbdiag.action=poweroff", rich=True)
    sim = legacy.Sim(qemu, init, root)
    sim.wait_for(lambda: "STATUS proto=2" in legacy.acm_text(root), 1.4,
                 "initial status with defaults")
    time.sleep(1.1)
    check(sim.proc.poll() is None, "default init exited prematurely")
    k = legacy.klog(root)
    check("CONFIG timeout_s=1800 (0=disabled) interval_s=5 fulllog_s=0 "
          "(0=disabled) host_timeout_s=900 (0=disabled) action=poweroff" in k,
          "v30.2 default CONFIG not 1800/900")
    check("DIAG_READY proto=2 version=p3d6-usbdiag-2.0 readonly=1 "
          "boot_stage=configured host_timeout_s=900" in k,
          "DIAG_READY did not advertise host_timeout 900")
    check("TIMEOUT elapsed_ms=" not in k and "HOST_TIMEOUT " not in k,
          "default guards fired prematurely")
    sim.proc.terminate()
    out, err = sim.proc.communicate(timeout=5)
    check(sim.proc.returncode is not None and err == "",
          "could not stop default simulation cleanly: %r" % err[-200:])
    raw = legacy.acm_text(root)
    check("END proto=2 reason=boot_timeout" not in raw and
          "END proto=2 reason=host_inactivity_timeout" not in raw,
          "premature END emitted")
    return {"name": name, "default_timeout_s": 1800,
            "default_host_timeout_s": 900, "alive_after_s": round(
                time.monotonic() - sim.t0, 2)}


def test_timeout_override_precedence(qemu, init, work):
    name = "timeout_override_precedence"
    base = work / name
    root = legacy.make_root(
        base, "console=ttyS0 usbdiag.interval=5 usbdiag.fulllog=0 "
        "usbdiag.timeout=900 diag.host_timeout=20 usbdiag.host_timeout=1 "
        "diag.timeout=2 usbdiag.timeout=bad diag.host_timeout=0", rich=True)
    sim = legacy.Sim(qemu, init, root)
    rc, out, err = sim.finish(timeout=7)
    check(rc == 0 and err == "", "override sim failed rc=%s err=%r" %
          (rc, err[-200:]))
    k = legacy.klog(root)
    check("CONFIG timeout_s=2 (0=disabled) interval_s=5 fulllog_s=0 "
          "(0=disabled) host_timeout_s=0 (0=disabled) action=poweroff" in k,
          "last valid alias/value did not win (or invalid reset it)")
    check("detail=option=timeout value=bad; default_timeout_s=1800" in k,
          "invalid override did not report new default/retain prior")
    check("TIMEOUT elapsed_ms=" in k and "timeout_s=2 action=poweroff" in k and
          "HOST_TIMEOUT " not in k, "final timeout override/disabled host wrong")
    return {"name": name, "timeout_s": 2, "host_timeout_s": 0,
            "invalid_retains_prior": True}


def main():
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--qemu", default="qemu-aarch64-static")
    ap.add_argument("--init", default=str(here.parent / "init.sim"))
    ap.add_argument("--workdir")
    ap.add_argument("--out")
    args = ap.parse_args()
    temp = None
    if args.workdir:
        work = Path(args.workdir)
        if work.exists():
            shutil.rmtree(work)
        work.mkdir(parents=True)
    else:
        temp = tempfile.mkdtemp(prefix="usbdiag-p329-")
        work = Path(temp)
    passed, failed, results = 0, [], []
    tests = []
    for proto in (2, 3):
        tests.extend([
            ("rich_detail_proto%d" % proto,
             lambda p=proto: test_rich_both(args.qemu, args.init, work, p)),
            ("absent_empty_fallback_proto%d" % proto,
             lambda p=proto: test_absent_empty_fallback(
                 args.qemu, args.init, work, p)),
            ("oversize_truncated_proto%d" % proto,
             lambda p=proto: test_truncated(args.qemu, args.init, work, p)),
        ])
    tests.extend([
        ("v302_generous_defaults",
         lambda: test_timeout_defaults(args.qemu, args.init, work)),
        ("timeout_override_precedence",
         lambda: test_timeout_override_precedence(args.qemu, args.init, work)),
    ])
    try:
        for name, fn in tests:
            try:
                res = fn()
                results.append(res)
                passed += 1
                print("PASS %-38s %s" % (name, json.dumps(res, sort_keys=True)))
            except Exception as exc:
                failed.append({"name": name, "error": str(exc)})
                print("FAIL %-38s %s" % (name, exc))
    finally:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)
    summary = {"suite": "p3c29-detail-transport", "passed": passed,
               "failed": len(failed), "tests": results, "failures": failed}
    print(json.dumps(summary, sort_keys=True))
    if args.out:
        Path(args.out).write_text(json.dumps(summary, indent=2) + "\n")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
