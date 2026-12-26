"""P3-C.30 bounded periodic detail sampling (pure host timing/accounting).

No device I/O lives here.  SessionWriter/collect_live drive this scheduler with
the same injected monotonic clock as CommandQueue.  A completed detail sample is
judged against the P.329 telemetry for that attempt; an END frame alone is not
success.  See _scratch/p330_collector_contract.md for the published contract.
"""
from __future__ import annotations

import collections
import copy
import datetime as dt
import time

from p329_detail import DETAIL_COMMANDS

PERIODIC_SCHEMA = "begonia-usbdiag-periodic-detail/1"
DEFAULT_STALE_AFTER_PERIODS = 2.5
DETAIL_PERIOD_OPTIONS = collections.OrderedDict([
    ("WDT_DETAIL", "detail_wdt_period"),
    ("TOUCH_DETAIL", "detail_touch_period"),
    ("BATTERY_DETAIL", "detail_battery_period"),
    ("VBIF", "detail_vbif_period"),
    ("MT6360", "detail_mt6360_period"),
    ("REGULATOR_DETAIL", "detail_regulator_period"),
    ("ANDROID_OBS", "detail_android_obs_period"),
])
DEFAULT_DETAIL_PERIODS = {
    "WDT_DETAIL": 5.0, "TOUCH_DETAIL": 2.0, "BATTERY_DETAIL": 10.0,
    "VBIF": 10.0, "MT6360": 10.0, "REGULATOR_DETAIL": 30.0,
    "ANDROID_OBS": 15.0,
}
PERIODIC_AUTO_PRESETS = frozenset(("full", "staged", "all", "detail"))


def _utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def periodic_auto_applies(plan):
    """auto=on only for production queued full-family presets with details."""
    if not isinstance(plan, dict) or plan.get("mode") != "queued":
        return False, "auto_requires_queued_preset"
    preset = str(plan.get("preset") or "").strip().lower()
    names = [p.strip() for p in preset.split(",") if p.strip()]
    if not names or any(n not in PERIODIC_AUTO_PRESETS for n in names):
        return False, "auto_preset_not_full_family"
    if not any(str(c).upper() in DETAIL_COMMANDS for c in plan.get("commands") or []):
        return False, "auto_no_detail_commands"
    return True, "auto_full_family_preset"


def make_periodic_config(mode="auto", plan=None, periods=None,
                         stale_after_periods=DEFAULT_STALE_AFTER_PERIODS,
                         present=None):
    """Validate CLI/API inputs and choose the per-session enable decision."""
    mode = str(mode if mode is not None else "auto").lower()
    if mode not in ("auto", "on", "off"):
        raise ValueError("--detail-periodic must be auto, on or off")
    stale = float(stale_after_periods)
    if not (stale > 0.0 and stale < float("inf")):
        raise ValueError("--detail-stale-after-periods must be > 0")
    supplied = periods or {}
    resolved = {}
    for cmd in DETAIL_COMMANDS:
        key = DETAIL_PERIOD_OPTIONS.get(cmd, cmd)
        val = supplied.get(cmd, supplied.get(key, DEFAULT_DETAIL_PERIODS.get(cmd, 10.0)))
        val = float(val)
        if not (val > 0.0 and val < float("inf")):
            raise ValueError("detail period for %s must be finite and > 0" % cmd)
        resolved[cmd] = val
    if present is not None:
        seen = set(str(c).upper() for c in present)
    else:
        seen = set(str(c).upper() for c in ((plan or {}).get("commands") or []))
    if mode == "off":
        enabled, reason = False, "disabled_by_cli"
    elif mode == "on":
        enabled = bool(seen.intersection(DETAIL_COMMANDS))
        reason = "explicit_on" if enabled else "on_but_no_detail_commands_planned"
    else:
        enabled, reason = periodic_auto_applies(plan)
    return {"mode": mode, "enabled": enabled, "reason": reason, "periods": resolved,
            "stale_after_periods": stale, "present": [c for c in DETAIL_COMMANDS if c in seen]}


def _valid_sample(rec):
    if not isinstance(rec, dict):
        return False
    validity = rec.get("validity") if isinstance(rec.get("validity"), dict) else {}
    return bool(rec.get("state") in ("complete", "empty") and rec.get("assembled") is True
                and validity.get("valid") is True and rec.get("raw_sha256") is not None)


def _capture_signature(rec):
    """Identity of a reassembled capture, used to reject an old END-only reply."""
    if not isinstance(rec, dict):
        return None
    return (rec.get("raw_sha256"), rec.get("raw_length"), rec.get("state"),
            rec.get("host_first_rx_utc"), rec.get("host_last_rx_utc"),
            rec.get("device_timestamp_ms"), rec.get("started_ms"), rec.get("ended_ms"))


def _success_snapshot(rec, *, kind, round_no, sample_seq, attempt_seq,
                      receive_mono_s, receive_utc):
    validity = rec.get("validity") or {}
    chunks = rec.get("chunks") or {}
    return {
        "kind": kind, "round": round_no, "sample_seq": sample_seq, "attempt_seq": attempt_seq,
        "host_receive_mono_s": receive_mono_s, "host_receive_utc": receive_utc,
        "host_first_rx_utc": rec.get("host_first_rx_utc"),
        "host_last_rx_utc": rec.get("host_last_rx_utc"),
        "device_timestamp_ms": rec.get("device_timestamp_ms"),
        "started_ms": rec.get("started_ms"), "ended_ms": rec.get("ended_ms"),
        "timestamp_unit": rec.get("timestamp_unit"), "timestamp_clock": rec.get("timestamp_clock"),
        "source": rec.get("source"), "present": rec.get("present"), "errno": rec.get("errno"),
        "validity": {"flag": validity.get("flag"), "valid": validity.get("valid"),
                     "capture_complete": validity.get("capture_complete"),
                     "raw_bytes_complete": bool(validity.get("raw_bytes_complete")),
                     "device_complete": validity.get("device_complete")},
        "state": rec.get("state"), "complete": bool(rec.get("complete")),
        "assembled": bool(rec.get("assembled")),
        "raw": rec.get("raw"), "raw_sha256": rec.get("raw_sha256"),
        "raw_length": rec.get("raw_length", 0), "decoded": copy.deepcopy(rec.get("decoded")),
        "chunks": {k: chunks.get(k) for k in (
            "declared_total", "received", "valid", "missing_count", "declared_bytes",
            "assembled_bytes", "crc32_declared", "crc32_computed", "whole_crc_ok")},
        "errors": list(rec.get("errors") or []), "warnings": list(rec.get("warnings") or []),
        "simulated": bool(rec.get("simulated")),
    }


class PeriodicDetailScheduler:
    SCHEMA = PERIODIC_SCHEMA

    def __init__(self, config, started_mono, started_utc=None):
        cfg = dict(config or {})
        self.mode = cfg.get("mode", "off")
        self.enabled = bool(cfg.get("enabled"))
        self.reason = cfg.get("reason", "disabled")
        self.started_mono = float(started_mono)
        self.started_utc = started_utc or _utc_now()
        self.stale_after_periods = float(cfg.get("stale_after_periods", DEFAULT_STALE_AFTER_PERIODS))
        self.started = {}
        self.finished = False
        self.finished_mono = None
        self.finished_utc = None
        self.finish_reason = None
        self._finishing = False
        self._next_round = 1
        self._bound_queue = None
        self._global_counts = collections.Counter()
        periods = cfg.get("periods") or DEFAULT_DETAIL_PERIODS
        present = set(cfg.get("present") or (cfg.get("periods") or {}).keys())
        for key in DETAIL_COMMANDS:
            period = float(periods.get(key, DEFAULT_DETAIL_PERIODS.get(key, 10.0)))
            enabled = bool(self.enabled and key in present)
            self.started[key] = {
                "key": key, "command": key, "interface": key, "enabled": enabled,
                "period_s": period, "stale_after_s": round(period * self.stale_after_periods, 6),
                "state": "waiting" if enabled else "disabled", "next_due_mono_s": None,
                "last_attempt_mono_s": None, "last_attempt_utc": None,
                "last_attempt_result": None, "last_attempt_success": None,
                "last_attempt": None, "last_success_mono_s": None, "last_success_utc": None,
                "last_success": None, "age_s": None,
                "fresh_until_mono_s": None, "invalidated_mono_s": None,
                "invalidation_reason": None, "_terminal_failure_reason": None,
                "sample_seq": 0, "attempt_seq": 0, "queued_count": 0,
                "attempt_count": 0, "success_count": 0, "failure_count": 0,
                "timeout_count": 0, "unsupported_count": 0, "write_failed_count": 0,
                "invalid_sample_count": 0, "cancelled_count": 0,
                "stale_capture_count": 0,
                "deferred_count": 0, "coalesced_count": 0,
                "_initial_item": None, "_initial_seen": False, "_initial_done": False,
                "_pending": None, "_wait_reason": None, "_initial_lookup_done": False,
            }

    def _bind(self, queue):
        if self._bound_queue is queue:
            return
        self._bound_queue = queue
        self._global_counts["bound"] += 1
        for s in self.started.values():
            if s["_initial_lookup_done"]:
                continue
            s["_initial_lookup_done"] = True
            if not s["enabled"]:
                continue
            for item in queue.items:
                if not item.get("periodic") and item.get("command") == s["command"]:
                    s["_initial_item"] = item
                    break
            if s["_initial_item"] is None:
                # Explicit partial plan: no first-run item exists, schedule from accept.
                s["next_due_mono_s"] = self.started_mono + s["period_s"]

    @staticmethod
    def _record_send(s, item):
        s["attempt_seq"] += 1
        s["attempt_count"] += 1
        return item.get("sent_mono_s")

    def _terminal(self, s, item, now, telemetry, kind, round_no, sample_seq, baseline=None):
        cmd = s["command"]
        if not item.get("sent"):
            # A periodic item was cancelled before reaching the wire. It is a
            # bounded scheduling loss, not an attempted/sent sample.
            s["failure_count"] += 1
            s["cancelled_count"] += 1
            if item.get("result") == "write_failed":
                s["attempt_seq"] += 1
                s["attempt_count"] += 1
                s["cancelled_count"] -= 1
                s["write_failed_count"] += 1
            s["last_attempt_result"] = item.get("result")
            s["last_attempt_success"] = False
            s["last_attempt_mono_s"] = round(float(now), 6)
            s["last_attempt_utc"] = _utc_now()
            s["last_attempt"] = {
                "kind": kind, "round": round_no, "attempt_seq": s["attempt_seq"],
                "sent_mono_s": item.get("sent_mono_s"), "sent_utc": item.get("sent_utc"),
                "resolved_mono_s": round(float(now), 6), "resolved_utc": s["last_attempt_utc"],
                "result": item.get("result"), "success": False, "sample_state": None,
                "failure_reason": item.get("result") or "cancelled_before_send",
                "raw_sha256": None, "validity": None, "errno": None, "present": None,
                "device_timestamp_ms": None, "host_first_rx_utc": None, "host_last_rx_utc": None,
            }
            return
        recs = telemetry.get("interfaces", {}) if isinstance(telemetry, dict) else {}
        rec = recs.get(cmd) if isinstance(recs, dict) else None
        result = str(item.get("result") or "unknown")
        protocol_ok = result == "response"
        capture_valid = bool(rec is not None and _valid_sample(rec))
        # Only a protocol response can be a new capture. A write failure,
        # timeout, cancellation, or unsupported reply must never be labelled
        # "stale capture" merely because the previous valid record remains.
        stale_capture = bool(protocol_ok and capture_valid and baseline is not None
                             and _capture_signature(rec) == baseline)
        success = bool(protocol_ok and capture_valid and not stale_capture)
        validity = (rec or {}).get("validity") if isinstance(rec, dict) else None
        validity_flag = validity.get("flag") if isinstance(validity, dict) else None
        failure_reason = None
        if stale_capture:
            s["stale_capture_count"] += 1
        if not success:
            failure_reason = str((rec or {}).get("state") or result) if protocol_ok else result
            if stale_capture:
                failure_reason = "stale_capture_from_previous_attempt"
            if s["last_success_mono_s"] is not None:
                s["_terminal_failure_reason"] = failure_reason
            s["failure_count"] += 1
            if result == "timeout":
                s["timeout_count"] += 1
            elif result == "unsupported":
                s["unsupported_count"] += 1
            elif result == "write_failed":
                s["write_failed_count"] += 1
            elif result.startswith("cancelled_") or result == "not_sent" or result.startswith("no_response"):
                s["cancelled_count"] += 1
            elif protocol_ok and not stale_capture:
                s["invalid_sample_count"] += 1
        resolved_mono = item.get("received_mono_s") if protocol_ok and item.get("received_mono_s") is not None else now
        resolved_mono = round(float(resolved_mono), 6)
        resolved_utc = item.get("received_utc") if protocol_ok and item.get("received_utc") else _utc_now()
        s["last_attempt_mono_s"] = resolved_mono
        s["last_attempt_utc"] = resolved_utc
        s["last_attempt_result"] = result
        s["last_attempt_success"] = success
        s["last_attempt"] = {
            "kind": kind, "round": round_no, "attempt_seq": s["attempt_seq"],
            "sent_mono_s": item.get("sent_mono_s"), "sent_utc": item.get("sent_utc"),
            "resolved_mono_s": resolved_mono, "resolved_utc": resolved_utc,
            "result": result, "success": success,
            "sample_state": (rec or {}).get("state") if isinstance(rec, dict) else None,
            "failure_reason": failure_reason,
            "raw_sha256": (rec or {}).get("raw_sha256") if isinstance(rec, dict) else None,
            "validity": validity_flag,
            "errno": (rec or {}).get("errno") if isinstance(rec, dict) else None,
            "present": (rec or {}).get("present") if isinstance(rec, dict) else None,
            "device_timestamp_ms": (rec or {}).get("device_timestamp_ms") if isinstance(rec, dict) else None,
            "host_first_rx_utc": (rec or {}).get("host_first_rx_utc") if isinstance(rec, dict) else None,
            "host_last_rx_utc": (rec or {}).get("host_last_rx_utc") if isinstance(rec, dict) else None,
        }
        if success:
            s["success_count"] += 1
            s["last_success_mono_s"] = resolved_mono
            s["last_success_utc"] = resolved_utc
            s["fresh_until_mono_s"] = round(resolved_mono + s["stale_after_s"], 6)
            s["invalidated_mono_s"] = None
            s["invalidation_reason"] = None
            s["_terminal_failure_reason"] = None
            s["last_success"] = _success_snapshot(
                rec, kind=kind, round_no=round_no, sample_seq=sample_seq,
                attempt_seq=s["attempt_seq"], receive_mono_s=resolved_mono, receive_utc=resolved_utc)
        # Completion-relative cadence: a slow command/timeout never accumulates
        # catch-up tickets. Full periods spent in an attempt are coalesced.
        elapsed = max(0.0, resolved_mono - float(item.get("sent_mono_s") or resolved_mono))
        missed = int(elapsed / s["period_s"]) if kind == "periodic" else 0
        if missed > 0:
            s["coalesced_count"] += missed
            self._global_counts["coalesced"] += missed
        if self.enabled and not self.finished:
            s["next_due_mono_s"] = round(resolved_mono + s["period_s"], 6)

    def _observe(self, queue, now, telemetry):
        for s in self.started.values():
            if not s["enabled"]:
                continue
            initial = s["_initial_item"]
            if initial is not None and not s["_initial_done"]:
                if initial.get("sent") and not s["_initial_seen"]:
                    s["_initial_seen"] = True
                    s["_initial_sent_mono_s"] = self._record_send(s, initial)
                if initial.get("result") in ("response", "timeout", "unsupported", "write_failed",
                                             "cancelled_disconnect", "cancelled_host_stopped",
                                             "cancelled_session_end", "not_sent", "no_response_before_close"):
                    s["_initial_done"] = True
                    s["_initial_sent_mono_s"] = initial.get("sent_mono_s") if initial.get("sent") else now
                    self._terminal(s, initial, now, telemetry, "initial", None, s["sample_seq"])
            p = s["_pending"]
            if p is not None:
                item = p["item"]
                if item.get("sent") and not p["seen_sent"]:
                    p["seen_sent"] = True
                    p["sent_mono_s"] = self._record_send(s, item)
                    if p["kind"] == "periodic":
                        s["state"] = "in_flight"
                if item.get("result") in ("response", "timeout", "unsupported", "write_failed",
                                           "cancelled_disconnect", "cancelled_host_stopped",
                                           "cancelled_session_end", "not_sent", "no_response_before_close"):
                    self._terminal(s, item, now, telemetry, p["kind"], p["round"], p["sample_seq"],
                                   baseline=p.get("baseline"))
                    s["_pending"] = None
                    if self.enabled and not self.finished:
                        s["state"] = "waiting"

    def _defer(self, s, reason):
        if s["_wait_reason"] != reason:
            s["_wait_reason"] = reason
            s["deferred_count"] += 1

    def tick(self, now, queue, telemetry=None, keepalive=None):
        """Observe completions, enforce gates, offer at most one periodic item."""
        if self.finished:
            return None
        now = float(now)
        self._bind(queue)
        self._observe(queue, now, telemetry or {})
        if not self.enabled or getattr(queue, "finished", False):
            return None
        due = [s for s in self.started.values() if s["enabled"] and s["_pending"] is None
               and not (s["_initial_item"] is not None and not s["_initial_done"])
               and s["next_due_mono_s"] is not None and s["next_due_mono_s"] <= now + 1e-9]
        if not due:
            return None
        # A periodic item itself is pending: due peers wait, never queue behind it.
        if any(s["_pending"] is not None for s in self.started.values()):
            for s in due:
                self._defer(s, "one_periodic_pending")
                s["state"] = "backpressured"
            return None
        # Never compete with the initial sweep or any other queued/in-flight command.
        if getattr(queue, "in_flight", None) is not None or any(
                it.get("result") == "queued" for it in queue.items):
            for s in due:
                self._defer(s, "queue_busy")
                s["state"] = "backpressured"
            return None
        # Keepalive priority: do not launch a large export while a PONG is
        # pending, nor preempt a PING that is already due at this timestamp.
        if keepalive is not None and getattr(keepalive, "enabled", False) and getattr(keepalive, "started", None) is not None:
            if (getattr(keepalive, "pending_ping_at", None) is not None
                    or (getattr(keepalive, "next_ping_at", None) is not None
                        and keepalive.next_ping_at <= now + 1e-9)):
                for s in due:
                    self._defer(s, "keepalive_priority")
                    s["state"] = "backpressured"
                return None
        chosen = sorted(due, key=lambda s: s["next_due_mono_s"])[0]
        for s in due:
            if s is not chosen:
                self._defer(s, "waiting_for_sampling_turn")
        round_no = self._next_round
        self._next_round += 1
        seq = chosen["sample_seq"] + 1
        item = queue.append_periodic(chosen["command"], round_no=round_no, period_s=chosen["period_s"])
        chosen["sample_seq"] = seq
        chosen["queued_count"] += 1
        chosen["next_due_mono_s"] = None
        chosen["_wait_reason"] = None
        chosen["state"] = "queued"
        chosen["_pending"] = {"kind": "periodic", "round": round_no, "sample_seq": seq,
                              "item": item, "seen_sent": False,
                              "baseline": _capture_signature(
                                  ((telemetry or {}).get("interfaces") or {}).get(chosen["command"])
                                  if isinstance(telemetry, dict) else None)}
        self._global_counts["periodic_enqueued"] += 1
        return item

    def finish(self, now, queue=None, telemetry=None, reason="session_end"):
        if self.finished:
            return None
        now = float(now)
        self._finishing = True
        if queue is not None:
            self._bind(queue)
            self._observe(queue, now, telemetry or {})
        self.finished = True
        self.finished_mono = round(now, 6)
        self.finished_utc = _utc_now()
        self.finish_reason = str(reason or "session_end")
        for s in self.started.values():
            if s["last_success_mono_s"] is None:
                continue
            failed_reason = s.get("_terminal_failure_reason")
            if failed_reason:
                # The last complete capture is retained as evidence, but this
                # failed terminal attempt invalidates it as a current sample.
                s["invalidated_mono_s"] = self.finished_mono
                s["invalidation_reason"] = "terminal_attempt_failed:" + str(failed_reason)
            else:
                s["invalidated_mono_s"] = self.finished_mono
                s["invalidation_reason"] = "session_finished:" + self.finish_reason
        self._global_counts["finished"] += 1
        return None

    def _freshness(self, s, age):
        if not s["enabled"]:
            return "session_closed" if self.finished else "disabled"
        if self.finished:
            return "session_closed"
        if s["last_success_mono_s"] is None:
            return "awaiting_first_success"
        return "fresh" if age is not None and age <= s["stale_after_s"] + 1e-9 else "stale"

    def status(self, now=None):
        as_of = self.finished_mono if self.finished and self.finished_mono is not None else (
            self.started_mono if now is None else float(now))
        as_of = round(float(as_of), 6)
        sources = {}
        totals = collections.Counter()
        for key in DETAIL_COMMANDS:
            raw = self.started[key]
            s = {k: copy.deepcopy(v) for k, v in raw.items() if not k.startswith("_")}
            last = raw["last_success_mono_s"]
            age = None if last is None else round(max(0.0, as_of - float(last)), 6)
            s["age_s"] = age
            if self.finished:
                state = "finished"
            elif not raw["enabled"]:
                state = "disabled"
            else:
                state = raw["state"]
                if raw["_initial_item"] is not None and not raw["_initial_done"]:
                    state = "in_flight" if raw["_initial_seen"] else "pending_initial"
                elif raw["_pending"] is not None:
                    state = "in_flight" if raw["_pending"]["seen_sent"] else "queued"
            s["state"] = state
            if self.finished:
                s["next_due_mono_s"] = None
            freshness = self._freshness(raw, age)
            if (not self.finished and freshness == "stale"
                    and raw["invalidated_mono_s"] is None
                    and raw["fresh_until_mono_s"] is not None):
                # Natural expiry is an observation, not a scheduler action.
                s["invalidated_mono_s"] = raw["fresh_until_mono_s"]
                s["invalidation_reason"] = "freshness_window_elapsed"
            s["freshness"] = freshness
            s["current"] = bool(raw["enabled"] and not self.finished and freshness == "fresh")
            sources[key] = s
            for field in ("queued_count", "attempt_count", "success_count", "failure_count",
                          "timeout_count", "unsupported_count", "write_failed_count",
                          "invalid_sample_count", "stale_capture_count", "cancelled_count",
                          "deferred_count", "coalesced_count"):
                totals[field] += int(raw[field])
        b = sources.get("BATTERY_DETAIL") or {}
        v = sources.get("VBIF") or {}
        bs, vs = b.get("last_success"), v.get("last_success")
        hb = bs.get("raw_sha256") if isinstance(bs, dict) else None
        hv = vs.get("raw_sha256") if isinstance(vs, dict) else None
        both = bool(hb is not None and hv is not None)
        return {
            "schema": self.SCHEMA, "enabled": self.enabled, "mode": self.mode,
            "reason": self.reason, "started_mono_s": round(self.started_mono, 6),
            "started_utc": self.started_utc, "finished": self.finished,
            "finished_mono_s": self.finished_mono, "finished_utc": self.finished_utc,
            "finish_reason": self.finish_reason,
            "as_of_mono_s": as_of, "as_of_utc": self.finished_utc if self.finished and self.finished_utc else _utc_now(),
            "stale_after_periods": self.stale_after_periods,
            "sources": sources,
            "battery_diag_consistency": {
                "group": "battery_diag", "members": ["BATTERY_DETAIL", "VBIF"],
                "mode": "independent_periodic_samples", "same_capture_guaranteed": False,
                "both_last_success": both, "latest_raw_sha256_equal": (hb == hv) if both else None,
                "same_snapshot_observed": bool(both and hb == hv),
                "battery_last_success_mono_s": b.get("last_success_mono_s"),
                "vbif_last_success_mono_s": v.get("last_success_mono_s"),
                "note": ("Independent commands at independent host times; equal last validated raw SHA-256 "
                         "is reported but does not by itself prove the device read the source once. "
                         "Compare host/device timestamps and raw_sha256 explicitly."),
            },
            "policy": {
                "max_in_flight": 1, "max_pending_per_source": 1, "no_catch_up": True,
                "one_new_item_per_tick": True, "cadence": "previous attempt resolution + period",
                "priority": ["HELLO", "HEARTBEAT", "PING", "PONG"],
                "initial_sweep": "preserved; periodic starts only after full initial queue drains",
                "age_basis": "host monotonic receive time of END for last validated sample",
            },
            "counts": dict(sorted(totals.items())),
        }
