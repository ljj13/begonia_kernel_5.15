"""Terminal-frame boundary classification for host-initiated collection stops (P3-C.31).

This module is deliberately conservative and allocation-bounded.  It is called
ONLY for bytes left in SessionWriter._buf when no newline was observed by the
end of a session.  Newline-terminated frames always go through the strict
parser; this module can never excuse a CRC, length, encoding or type error in a
complete frame.  A plausible prefix is reported as probable truncation and is
never called a validated frame or decoded payload.
"""
from __future__ import annotations

import base64
import re

SCHEMA = "begonia-usbdiag-termination-classifier/1"
_HEADER_PREFIX = {
    1: re.compile(r"(?:|[3])"),                 # protocol
    2: re.compile(r"[0-9a-fA-F]*"),              # session id
    3: re.compile(r"[0-9]*"),                    # seq
    4: re.compile(r"[0-9]*"),                    # device milliseconds
    5: re.compile(r"(?:|[A-Z][A-Z0-9_]*)"),      # inner event type
    6: re.compile(r"[0-9]*"),                    # declared payload bytes
    7: re.compile(r"[0-9a-fA-F]{0,8}"),          # framed payload CRC32
}
_FULL = {
    1: re.compile(r"3"), 2: re.compile(r"[0-9a-fA-F]+"), 3: re.compile(r"[0-9]+"),
    4: re.compile(r"[0-9]+"), 5: re.compile(r"[A-Z][A-Z0-9_]*"),
    6: re.compile(r"[0-9]+"), 7: re.compile(r"[0-9a-fA-F]{8}"),
}
# Padding is legal only in the final base64 quantum.  A shorter-than-declared
# prefix has not reached that quantum; an '=' here means the line is malformed,
# not a defensible unfinished encoding of the declared payload.
_B64_PREFIX = re.compile(r"[A-Za-z0-9+/]*")


def classify_unterminated_b3_tail(line_bytes: bytes):
    """Return metadata for a probable truncated canonical B3 line, else None.

    ``None`` means the terminal bytes are not a defensible B3 prefix; for an
    accepted session the caller must leave them to the ordinary strict parser
    (where malformed BAD_FRAME accounting applies).  Checksum verification is
    explicitly not claimed for an incomplete frame.
    """
    if not isinstance(line_bytes, (bytes, bytearray)) or not line_bytes.startswith(b"B3|"):
        return None
    if b"\n" in line_bytes or b"\r" in line_bytes:
        return None
    try:
        text = bytes(line_bytes).decode("ascii")
    except UnicodeDecodeError:
        return None
    parts = text.split("|", 8)
    if len(parts) < 2 or len(parts) > 9:
        return None
    base = {
        "schema": SCHEMA, "boundary": True, "parser_outcome": "unterminated_probable_prefix",
        "counted_as_frame": False, "checksum_evaluated": False, "crc_ok": None,
        "observed_bytes": len(line_bytes), "note": (
            "EOF/terminal host boundary inside a canonical B3 line; no complete frame was "
            "available for strict CRC validation and no partial payload was retained or decoded."),
    }
    if len(parts) < 9:
        for idx in range(1, len(parts)):
            token = parts[idx]
            last = idx == len(parts) - 1
            if last:
                if _HEADER_PREFIX[idx].fullmatch(token) is None:
                    return None
            elif _FULL[idx].fullmatch(token) is None:
                return None
        base.update({
            "classification": "unterminated_b3_header",
            "reason": "line_ended_before_all_nine_pipe_fields",
            "fields_present": len(parts) - 1, "fields_expected": 8,
            "header_fields": parts[1:],
            "payload_declared_bytes": None, "payload_decoded_prefix_bytes": None,
            "base64_expected_chars": None, "base64_observed_chars": None,
        })
        return base
    _, proto, sid, seq, ts, typ, plen_s, crc, b64 = parts
    for idx, token in enumerate((proto, sid, seq, ts, typ, plen_s, crc), 1):
        if _FULL[idx].fullmatch(token) is None:
            return None
    plen = int(plen_s)
    expected_chars = 4 * ((plen + 2) // 3)
    actual_chars = len(b64)
    # Exactly the declared size (including padding) or larger is not a
    # truncated prefix.  The normal strict parser owns that decision/accounting.
    if actual_chars >= expected_chars or _B64_PREFIX.fullmatch(b64) is None:
        return None
    prefix_chars = (actual_chars // 4) * 4
    prefix = b64[:prefix_chars]
    if "=" in prefix:
        return None
    try:
        decoded = base64.b64decode(prefix.encode("ascii"), validate=True) if prefix else b""
    except Exception:
        return None
    if len(decoded) > plen:
        return None
    # The complete base64 quanta, if any, are decoded only to measure how much
    # prefix was visible.  They are NOT the declared payload and never enter
    # the detail tracker, an event's decoded data, or a successful sample.
    base.update({
        "classification": "unterminated_b3_payload_prefix",
        "reason": "base64_payload_shorter_than_declared_length",
        "proto": proto, "session_id": sid, "seq": seq, "device_timestamp_ms": ts,
        "frame_type": typ, "payload_declared_bytes": plen, "crc32_declared": crc.lower(),
        "base64_expected_chars": expected_chars, "base64_observed_chars": actual_chars,
        "payload_decoded_prefix_bytes": len(decoded), "prefix_complete_quanta_only": True,
    })
    return base
