#!/bin/sh
# Run every scenario even after a failure, so a baseline run is useful evidence.
set -u
if [ "$#" -ne 2 ]; then
	echo "usage: $0 /absolute/path/to/test_lifecycle /absolute/path/to/result.log" >&2
	exit 2
fi
BIN=$1
LOG=$2
: >"$LOG" || exit 2
failed=0
checked=0
for scenario in \
	success_exit \
	try_get_fails \
	get_device_fails \
	new_client_failure_then_success \
	probe_defer_then_success \
	probe_power_supply_failure_then_success \
	adapter_unregister_live \
	explicit_unbind_then_exit \
	no_adapter_retry_cancel \
	external_del_before_probe_then_retry \
	external_del_after_probe_then_retry \
	unrelated_del_before_probe_not_suppressed \
	unrelated_del_after_probe_not_suppressed \
	reused_address_stale_del_before_probe_not_suppressed \
	adapter_del_before_idr_lookup_retry \
	adapter_del_during_creation_retry \
	adapter_del_after_probe_retry \
	init_add_driver_failure \
	init_proc_failure
do
	checked=$((checked + 1))
	echo "=== $scenario ===" >>"$LOG"
	"$BIN" "$scenario" >>"$LOG" 2>&1
	rc=$?
	echo "RUN_EXIT scenario=$scenario rc=$rc" | tee -a "$LOG"
	if [ "$rc" -ne 0 ]; then
		failed=$((failed + 1))
	fi
done
echo "SUMMARY scenarios=$checked failed=$failed passed=$((checked - failed))" |
	tee -a "$LOG"
test "$failed" -eq 0
