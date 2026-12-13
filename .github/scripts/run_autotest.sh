#!/usr/bin/env bash
# Run AutoTest with the ec command line given as arguments, e.g.
#   run_autotest.sh ec -config autoproof.ecf -target batch
# `ec -tests` of stock EiffelStudio 24.05 sometimes deadlocks (multithreading bugs
# in its run-time), so a run that stops printing is killed and run again, only for
# the tests that have no result yet.
# `ec -tests` takes no filter, so the reruns use the testing menu of `ec -loop`:
# `e <filter>`, where `-<regex>` excludes tests. A test matches `CLASS\Wfeature$`.
# Fails on a failing or unresolved test, or when tests still hang after all attempts.

attempts=5
# A full run takes 1-2 min and prints a line per finished test; a hung ec prints
# nothing more, so restart after this many seconds without new output.
idle_timeout=${AUTOTEST_IDLE_TIMEOUT:-90}
log=autotest.log
all_log=autotest-all.log
: > "$all_log"

summary() {
	{
		echo "# AutoTest"
		echo
		echo "$1"
		echo
		echo '```'
		grep -E "^Attempt|^Executing|: (FAIL|unresolved)" "$all_log"
		echo '```'
	} >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
}

fail() {
	echo "::error title=AutoTest::$1"
	summary "$1"
	exit 1
}

total=     # number of tests, known from the first run without filter that started executing
passed=()  # "CLASS\Wfeature" of passed tests
start=$SECONDS
for attempt in $(seq $attempts); do
	echo "::group::Attempt $attempt"
	echo "Attempt $attempt" >> "$all_log"
	: > "$log"
	# Without job control `setsid` does not fork: $! is the session of ec and of all processes it starts.
	if [ -z "$total" ] || [ ${#passed[@]} -eq 0 ]; then
		setsid "$@" -batch -tests < /dev/null > "$log" 2>&1 &
	else
		filter="-($(IFS='|'; echo "${passed[*]}"))\$"
		echo "Rerunning tests without a result, filter: $filter"
		setsid "$@" -loop > "$log" 2>&1 <<< $'t\ne '"$filter"$'\nQ' &
	fi
	pid=$!
	tail -n +1 -f --pid=$pid "$log" &
	tail_pid=$!
	hung=0
	size=0
	last_output=$SECONDS
	while kill -0 $pid 2> /dev/null; do
		sleep 2
		new_size=$(stat -c %s "$log")
		if [ "$new_size" != "$size" ]; then
			size=$new_size
			last_output=$SECONDS
		elif (( SECONDS - last_output > idle_timeout )); then
			hung=1
			break
		fi
	done
	pkill -KILL -s $pid
	wait $pid
	rc=$?
	wait $tail_pid
	echo "::endgroup::"
	# -loop prints "Command => Executing N tests"
	grep -oE "Executing [0-9]+ tests|^[a-z_0-9]+ \([A-Z_0-9]+\): .*" "$log" >> "$all_log"

	if grep -qE "^[a-z_0-9]+ \([A-Z_0-9]+\): (FAIL|unresolved)" "$log"; then
		fail "Not all tests passed (attempt $attempt)"
	fi
	if [ -z "$total" ]; then
		total=$(sed -nE 's/^Executing ([0-9]+) tests$/\1/p' "$log")
	fi
	# "name (CLASS): pass" -> "CLASS\Wname"
	while read -r t; do
		passed+=("$t")
	done < <(sed -nE 's/^([a-z_0-9]+) \(([A-Z_0-9]+)\): pass$/\2\\W\1/p' "$log")

	if [ -n "$total" ] && (( ${#passed[@]} >= total )); then
		message="All $total tests passed in $((SECONDS - start)) s ($attempt attempts)"
		echo "$message"
		summary "$message"
		exit 0
	fi
	if [ $hung -eq 1 ]; then
		echo "::warning title=AutoTest::No output for $idle_timeout s in attempt $attempt, ${#passed[@]}/${total:-?} tests passed, restarting"
		continue
	fi
	fail "ec stopped before all tests passed (exit code $rc)"
done
fail "Tests still hang after $attempts attempts, ${#passed[@]}/${total:-?} passed"
