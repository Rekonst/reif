#!/usr/bin/env bash
# Run `ec ... -tests` (the arguments of this script), restarting it when it hangs:
# `ec -tests` of stock EiffelStudio 24.05 sometimes deadlocks.
# A run with failing or unresolved tests fails.

attempts=3
timeout=240 # seconds for one run
log=autotest.log

summary() {
	{
		echo "# AutoTest"
		echo
		echo "$1"
		echo
		echo '```'
		grep -E "tests total|: (FAIL|unresolved)" "$log"
		echo '```'
	} >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
}

fail() {
	echo "::error title=AutoTest::$1"
	summary "$1"
	exit 1
}

for attempt in $(seq $attempts); do
	echo "::group::Attempt $attempt"
	start=$SECONDS
	: > "$log"
	# Without job control `setsid` does not fork: $! is the session of ec and of all processes it starts.
	setsid "$@" > "$log" 2>&1 &
	pid=$!
	timeout $timeout tail -n +1 -f --pid=$pid "$log"
	hung=$?
	pkill -KILL -s $pid
	wait $pid
	rc=$?
	echo "::endgroup::"
	if grep -qE "^([1-9][0-9]*) tests total \(\1 executed, 0 failing, 0 unresolved\)" "$log"; then
		message="All tests passed in $((SECONDS - start)) s (attempt $attempt)"
		echo "$message"
		summary "$message"
		exit 0
	fi
	if [ $hung -eq 124 ]; then
		echo "::warning title=AutoTest::No result after $timeout s in attempt $attempt, restarting"
		continue
	fi
	fail "Not all tests passed (ec exit code $rc)"
done
fail "No result after $timeout s in $attempts attempts"
