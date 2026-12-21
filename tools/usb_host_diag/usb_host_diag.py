#!/usr/bin/env python3
"""Read-only Windows host-side USB diagnostic for the Begonia USB gadget.

Enumerates USB/CDC-ACM state (vid 18d1 pid d6d6), controller/hub problems,
COM ports, battery/power snapshot and recent related System event log entries.
It never writes to the device, driver stack, registry or event log.

Use --fixture to analyze a saved snapshot deterministically (offline tests).
Exit codes: 0 snapshot analyzed, 2 collector/argument failure.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

TARGET_VID = 0x18D1
TARGET_PID = 0xD6D6
TARGET_VID_PID = "VID_%04X&PID_%04X" % (TARGET_VID, TARGET_PID)
TARGET_ID_RE = re.compile(r"VID_[0-9A-F]{4}&PID_[0-9A-F]{4}", re.I)
TARGET_TOKEN_RE = re.compile(r"(?<![0-9A-F])" + re.escape(TARGET_VID_PID) + r"(?![0-9A-F])", re.I)
COM_RE = re.compile(r"\b(COM\d+)\b", re.I)

# Windows PowerShell 5.1 compatible, strictly read-only Get-* queries.
POWERSHELL_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
function T([string]$s) { return $(if ($s) { $s } else { '' }) }
$out = [ordered]@{}
$out.schema = 'begonia-usb-host-snapshot-v1'
$out.timestamp = (Get-Date).ToString('o')
$out.computer = [string]$env:COMPUTERNAME

$devices = @(Get-PnpDevice -PresentOnly | Where-Object {
    $_.InstanceId -match '^(USB|USBSTOR|VID_|HID\\|FTDIBUS)' -or
    $_.Class -eq 'USB' -or $_.Class -eq 'Ports' -or $_.Class -eq 'Modem'
} | Sort-Object InstanceId | ForEach-Object {
    [pscustomobject]@{
        status = [string]$_.Status
        class = [string]$_.Class
        friendly = [string]$_.FriendlyName
        instance = [string]$_.InstanceId
        problem = [int]$_.Problem
        service = [string]$_.Service
        parent = [string]$_.Parent
        present = [bool]$_.Present
    }
})
$out.devices = @($devices)

$out.serial_ports = @(Get-CimInstance Win32_SerialPort | ForEach-Object {
    [pscustomobject]@{
        device_id = [string]$_.DeviceID
        name = [string]$_.Name
        description = [string]$_.Description
        pnp_id = [string]$_.PNPDeviceID
        status = [string]$_.Status
    }
})
$out.usb_controllers = @(Get-CimInstance Win32_USBController | ForEach-Object {
    [pscustomobject]@{
        name = [string]$_.Name
        id = [string]$_.DeviceID
        status = [string]$_.Status
        error_code = [int]$_.ConfigManagerErrorCode
    }
})
$out.usb_hubs = @(Get-CimInstance Win32_USBHub | ForEach-Object {
    [pscustomobject]@{
        name = [string]$_.Name
        id = [string]$_.DeviceID
        status = [string]$_.Status
        error_code = [int]$_.ConfigManagerErrorCode
    }
})
$out.batteries = @(Get-CimInstance Win32_Battery | ForEach-Object {
    [pscustomobject]@{
        name = [string]$_.Name
        id = [string]$_.DeviceID
        battery_status = [int]$_.BatteryStatus
        charge_percent = $_.EstimatedChargeRemaining
        design_voltage_mv = $_.DesignVoltage
        status = [string]$_.Status
    }
})

$cut = (Get-Date).AddMinutes(-30)
$events = @()
try {
    $events = @(Get-WinEvent -FilterHashtable @{LogName = 'System'; StartTime = $cut; Level = 1,2,3} -MaxEvents 500 -ErrorAction Stop |
        Where-Object { $_.ProviderName -match 'USB|usb|Wpd|WUDF|Kernel-PnP|Pnp|ACPI|Battery|Power' } |
        Select-Object -First 80 | ForEach-Object {
            $first = ''
            if ($_.Message) { $first = (($_.Message -split "`r?`n") | Select-Object -First 1) }
            [pscustomobject]@{
                time = $_.TimeCreated.ToString('o')
                provider = [string]$_.ProviderName
                id = [int]$_.Id
                level = [string]$_.LevelDisplayName
                message = [string]$first
            }
        })
} catch { $events = @() }
$out.events = @($events)

$out | ConvertTo-Json -Depth 8 -Compress
"""


def as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def normalize_snapshot(raw):
    """Normalize PowerShell single-item array folding and key casing."""
    raw = raw or {}
    out = {
        'schema': str(raw.get('schema') or 'begonia-usb-host-snapshot-v0'),
        'timestamp': str(raw.get('timestamp') or ''),
        'computer': str(raw.get('computer') or ''),
    }
    for key in ('devices', 'serial_ports', 'usb_controllers', 'usb_hubs', 'batteries', 'events'):
        items = []
        for item in as_list(raw.get(key)):
            if isinstance(item, dict):
                items.append({str(k).lower(): v for k, v in item.items()})
        out[key] = items
    return out


def _text(item, *names):
    for name in names:
        v = item.get(name)
        if v is not None and str(v).strip():
            return str(v).strip()
    return ''


def _int(item, *names):
    for name in names:
        v = item.get(name)
        try:
            if v is not None and str(v).strip() != '':
                return int(v)
        except (TypeError, ValueError):
            pass
    return 0


def _is_target(instance_id):
    return bool(TARGET_TOKEN_RE.search(str(instance_id or '')))


def _extract_com(item):
    text = ' '.join(str(item.get(k) or '') for k in ('device_id', 'name', 'friendly', 'description'))
    m = COM_RE.search(text)
    return m.group(1).upper() if m else ''


def analyze_snapshot(raw_snapshot):
    snap = normalize_snapshot(raw_snapshot)
    devices = snap['devices']
    target_devices = [d for d in devices if _is_target(_text(d, 'instance', 'instanceid', 'pnp_id'))]
    target_com = []
    seen = set()
    for sp in snap['serial_ports']:
        pnp = _text(sp, 'pnp_id', 'pnpdeviceid', 'instance')
        if _is_target(pnp):
            com = _extract_com(sp)
            if com and com not in seen:
                seen.add(com)
                target_com.append(com)

    ports = [d for d in target_devices
             if _text(d, 'class').lower() in ('ports', 'modem') or _extract_com(d)]
    for d in ports:
        com = _extract_com(d)
        if com and com not in seen:
            seen.add(com)
            target_com.append(com)

    problems = []
    for d in target_devices:
        status = _text(d, 'status').upper()
        problem = _int(d, 'problem', 'problem_code')
        if (status and status not in ('OK', 'STARTED', 'UNKNOWN')) or problem not in (0,):
            problems.append({
                'instance': _text(d, 'instance', 'instanceid'),
                'status': status,
                'problem': problem,
                'class': _text(d, 'class'),
                'friendly': _text(d, 'friendly'),
            })

    controller_errors = []
    for c in snap['usb_controllers']:
        status = _text(c, 'status').upper()
        code = _int(c, 'error_code', 'configmanagererrorcode')
        if code not in (0,) or (status and status not in ('OK', 'UNKNOWN')):
            controller_errors.append({'name': _text(c, 'name'), 'id': _text(c, 'id'),
                                      'status': status, 'error_code': code})
    hub_errors = []
    for h in snap['usb_hubs']:
        status = _text(h, 'status').upper()
        code = _int(h, 'error_code', 'configmanagererrorcode')
        if code not in (0,) or (status and status not in ('OK', 'UNKNOWN')):
            hub_errors.append({'name': _text(h, 'name'), 'id': _text(h, 'id'),
                               'status': status, 'error_code': code})

    usb_events = []
    for e in snap['events']:
        provider = _text(e, 'provider')
        message = _text(e, 'message')
        if re.search(r'USB|usb|Wpd|WUDF|Kernel-PnP|Pnp|ACPI|Battery|Power', provider + ' ' + message):
            usb_events.append({
                'time': _text(e, 'time'),
                'provider': provider,
                'id': _int(e, 'id'),
                'level': _text(e, 'level'),
                'message': message[:240],
            })

    anomalies = []
    if not target_devices:
        anomalies.append({'code': 'TARGET_ABSENT',
                          'detail': 'no present USB device instance for %s' % TARGET_VID_PID})
    else:
        if problems:
            anomalies.append({'code': 'TARGET_DEVICE_PROBLEM',
                              'detail': 'target instance has non-OK status/problem code',
                              'items': problems})
        if not target_com:
            anomalies.append({'code': 'TARGET_NO_CDC_COM_PORT',
                              'detail': 'target USB device present but no CDC ACM COM port enumerated'})
        if len(target_com) > 1:
            anomalies.append({'code': 'MULTIPLE_TARGET_COM_PORTS',
                              'detail': 'more than one COM port matched target identity: %s' % ','.join(target_com)})
    if controller_errors:
        anomalies.append({'code': 'USB_CONTROLLER_PROBLEM', 'items': controller_errors})
    if hub_errors:
        anomalies.append({'code': 'USB_HUB_PROBLEM', 'items': hub_errors})
    if usb_events:
        anomalies.append({'code': 'RECENT_USB_SYSTEM_EVENTS',
                          'detail': '%d related System error/warning event(s) in the last 30 minutes' % len(usb_events)})

    if not target_devices:
        state = 'ABSENT'
    elif problems:
        state = 'ERROR'
    elif target_com:
        state = 'COM_READY'
    else:
        state = 'PRESENT_NO_COM'

    all_com = []
    for sp in snap['serial_ports']:
        com = _extract_com(sp)
        if com:
            all_com.append({'com': com, 'name': _text(sp, 'name', 'description'),
                            'pnp_id': _text(sp, 'pnp_id', 'pnpdeviceid'),
                            'target': _is_target(_text(sp, 'pnp_id', 'pnpdeviceid'))})
    for d in devices:
        com = _extract_com(d)
        if com and not any(x['com'] == com for x in all_com):
            all_com.append({'com': com, 'name': _text(d, 'friendly'),
                            'pnp_id': _text(d, 'instance', 'instanceid'),
                            'target': _is_target(_text(d, 'instance', 'instanceid'))})

    return {
        'tool': 'usb_host_diag',
        'schema': 'begonia-usb-host-report-v1',
        'generated_utc': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'snapshot_timestamp': snap['timestamp'],
        'computer': snap['computer'],
        'target': {
            'vid': '%04x' % TARGET_VID,
            'pid': '%04x' % TARGET_PID,
            'vid_pid': TARGET_VID_PID,
        },
        'state': state,
        'ok': state == 'COM_READY' and not anomalies,
        'target_devices': target_devices,
        'target_com_ports': target_com,
        'serial_ports': all_com,
        'usb_controllers': snap['usb_controllers'],
        'usb_hubs': snap['usb_hubs'],
        'batteries': snap['batteries'],
        'usb_events': usb_events,
        'anomalies': anomalies,
        'counts': {
            'present_devices': len(devices),
            'target_devices': len(target_devices),
            'target_com_ports': len(target_com),
            'usb_controllers': len(snap['usb_controllers']),
            'usb_hubs': len(snap['usb_hubs']),
            'usb_events': len(usb_events),
            'anomalies': len(anomalies),
        },
    }


def collect_windows_snapshot(timeout=45):
    if os.name != 'nt':
        raise RuntimeError('live collection is Windows-only; use --fixture on this host')
    cmd = ['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
           '-Command', POWERSHELL_SCRIPT]
    cp = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                        encoding='utf-8', errors='replace')
    if cp.returncode != 0:
        raise RuntimeError('PowerShell collector failed rc=%d: %s' %
                           (cp.returncode, (cp.stderr or cp.stdout).strip()[:500]))
    text = (cp.stdout or '').strip()
    if not text:
        raise RuntimeError('PowerShell collector returned no output')
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError('PowerShell collector returned invalid JSON: %s' % exc) from exc


def render_text(report):
    lines = []
    lines.append('USB host diagnostic (%s)' % report['state'])
    lines.append('target: %s (%s)' % (report['target']['vid_pid'], report['computer'] or 'local host'))
    lines.append('ok: %s' % ('yes' if report['ok'] else 'no'))
    lines.append('target devices: %d, target COM ports: %s' %
                 (len(report['target_devices']), ','.join(report['target_com_ports']) or 'none'))
    lines.append('all COM ports: %s' %
                 (', '.join('%s(%s)' % (p['com'], 'target' if p['target'] else (p['name'] or 'other'))
                            for p in report['serial_ports']) or 'none'))
    lines.append('present USB devices: %d, controllers: %d, hubs: %d, related events: %d' %
                 (report['counts']['present_devices'], report['counts']['usb_controllers'],
                  report['counts']['usb_hubs'], report['counts']['usb_events']))
    if report['anomalies']:
        lines.append('anomalies:')
        for a in report['anomalies']:
            detail = a.get('detail', '')
            if not detail and a.get('items'):
                detail = '%d item(s)' % len(a['items'])
            lines.append(' - %s: %s' % (a['code'], detail))
    else:
        lines.append('anomalies: none')
    return '\n'.join(lines) + '\n'


def main(argv=None):
    ap = argparse.ArgumentParser(description='Read-only Begonia USB host diagnostic')
    ap.add_argument('--fixture', help='analyze a saved PowerShell snapshot JSON instead of live collection')
    ap.add_argument('--output', help='write full JSON report to this path')
    ap.add_argument('--report', help='write human-readable report to this path')
    ap.add_argument('--timeout', type=int, default=45)
    args = ap.parse_args(argv)
    try:
        if args.fixture:
            with open(args.fixture, 'r', encoding='utf-8') as f:
                raw = json.load(f)
            if isinstance(raw, dict) and 'raw_snapshot' in raw:
                raw = raw['raw_snapshot']
        else:
            raw = collect_windows_snapshot(args.timeout)
        rep = analyze_snapshot(raw)
    except Exception as exc:
        print('usb_host_diag: ERROR: %s' % exc, file=sys.stderr)
        return 2
    text = render_text(rep)
    if args.output:
        with open(args.output, 'w', encoding='utf-8') as f:
            json.dump(rep, f, indent=2, sort_keys=True)
            f.write('\n')
    if args.report:
        with open(args.report, 'w', encoding='utf-8') as f:
            f.write(text)
    sys.stdout.write(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
