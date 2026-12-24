# P3-C.24 E3 collector offline analysis

- Run: `D:\Project\REDMI\__wsl\p34\p3c24\real\expE3`
- Collector: begonia-usbdiag-collector 1.3.0 (collect-live)
- Window: 2026-12-24T15:47:18.979Z .. 2026-12-24T16:00:19.081Z exit=reconnect_window_expired
- Manifest classification: `verified_session` device_session=True

## Sessions
- accepted sessions: **21**; rejected attempts: **35**
- sum frames_received: 1203 (manifest accepted_lines=1203)
- active duration: sum **202.702 s**, max session 9.842 s, min 9.239 s, avg 9.652 s
- max kernel uptime observed in event payloads: **23.544 s** (23544.0 ms)
- CRC errors 1, bad frames 1, dropped frames 11; rx_bytes 403052, tx_bytes 2289
- PING sent 0, PONG ok 0, RTT samples 0
- close_reasons: {'serial_error_disconnected': 21}; disconnect_classes: {'device_reboot': 21}

## Commands
- total command slots: 336; summary: {'response': 252, 'sent_true': 273, 'received_true': 252, 'cancelled_disconnect': 21, 'not_sent': 63, 'not_sent_true': 63}
  - BATTERY: {'response': 21}
  - BOOT_STAGE: {'response': 21}
  - DRIVER_STATUS: {'cancelled_disconnect': 21}
  - ERROR: {'not_sent': 21}
  - HEARTBEAT: {'response': 21}
  - REBOOT_REASON: {'not_sent': 21}
  - REGULATOR: {'response': 21}
  - RTC: {'response': 21}
  - SUMMARY: {'not_sent': 21}
  - THERMAL: {'response': 21}
  - TOUCH: {'response': 21}
  - UFS: {'response': 21}
  - UPTIME: {'response': 21}
  - USB: {'response': 21}
  - VERSION: {'response': 21}
  - WATCHDOG: {'response': 21}

## Events
```
BAD_FRAME      1
BATTERY        21
BOOT_STAGE     21
HEARTBEAT      229
HELLO          21
KLOG           565
KLOG_END       6
LOG            60
REGULATOR      21
REPORT_BEGIN   6
RTC            21
SCREEN         42
STATUS         42
THERMAL        21
TOUCH          21
UFS            21
UPTIME         21
USB            21
VERSION        21
WATCHDOG       21
```
- events observed before accepted HELLO (preamble replay counted): 29 {'HEARTBEAT': 29}

## TOUCH
- x21: `driver: none driver_bound: yes (rc=0) input_registered: yes handler: registered (rc=0) connected=yes firmware: not requested yet touch: UP points=0 events=0 down=0 up=0 position: none trail:`

## Battery (first/last sample)
- battery_first: host_time=2026-12-24T15:47:59.787Z
- battery_last: host_time=2026-12-24T15:58:15.577Z

## Per-session table
| # | start_utc | active_s | frames | max_uptime_s | commands sent/ok/timeout/notsent | close |
|---|---|---|---|---|---|---|
| 3 | 2026-12-24T15:47:53.117Z | 9.506 | 32 | 19.034 | 13/12/0/3 | serial_error_disconnected |
| 7 | 2026-12-24T15:48:28.282Z | 9.746 | 30 | 23.363 | 13/12/0/3 | serial_error_disconnected |
| 10 | 2026-12-24T15:49:00.153Z | 9.732 | 30 | 19.369 | 13/12/0/3 | serial_error_disconnected |
| 13 | 2026-12-24T15:49:32.140Z | 9.617 | 28 | 19.366 | 13/12/0/3 | serial_error_disconnected |
| 14 | 2026-12-24T15:49:57.481Z | 9.482 | 130 | 13.117 | 13/12/0/3 | serial_error_disconnected |
| 15 | 2026-12-24T15:50:22.663Z | 9.529 | 120 | 13.104 | 13/12/0/3 | serial_error_disconnected |
| 18 | 2026-12-24T15:50:54.316Z | 9.797 | 28 | 19.619 | 13/12/0/3 | serial_error_disconnected |
| 22 | 2026-12-24T15:51:29.719Z | 9.416 | 28 | 23.376 | 13/12/0/3 | serial_error_disconnected |
| 25 | 2026-12-24T15:52:01.444Z | 9.809 | 28 | 19.365 | 13/12/0/3 | serial_error_disconnected |
| 28 | 2026-12-24T15:52:33.437Z | 9.802 | 28 | 19.369 | 13/12/0/3 | serial_error_disconnected |
| 31 | 2026-12-24T15:53:05.288Z | 9.842 | 28 | 19.372 | 13/12/0/3 | serial_error_disconnected |
| 32 | 2026-12-24T15:53:30.751Z | 9.239 | 131 | 13.116 | 13/12/0/3 | serial_error_disconnected |
| 35 | 2026-12-24T15:54:02.266Z | 9.468 | 28 | 19.349 | 13/12/0/3 | serial_error_disconnected |
| 39 | 2026-12-24T15:54:37.359Z | 9.775 | 29 | 23.544 | 13/12/0/3 | serial_error_disconnected |
| 42 | 2026-12-24T15:55:09.073Z | 9.812 | 29 | 19.87 | 13/12/0/3 | serial_error_disconnected |
| 46 | 2026-12-24T15:55:44.442Z | 9.751 | 29 | 23.381 | 13/12/0/3 | serial_error_disconnected |
| 47 | 2026-12-24T15:56:09.932Z | 9.52 | 130 | 13.117 | 13/12/0/3 | serial_error_disconnected |
| 51 | 2026-12-24T15:56:45.323Z | 9.469 | 28 | 23.359 | 13/12/0/3 | serial_error_disconnected |
| 54 | 2026-12-24T15:57:17.346Z | 9.797 | 28 | 19.386 | 13/12/0/3 | serial_error_disconnected |
| 55 | 2026-12-24T15:57:42.861Z | 9.795 | 130 | 13.1 | 13/12/0/3 | serial_error_disconnected |
| 56 | 2026-12-24T15:58:08.800Z | 9.798 | 131 | 14.121 | 13/12/0/3 | serial_error_disconnected |
