#!/usr/bin/env python3
"""Verify every class of the AutoProof base library and report results.

Verification of one class uses one core (z3 is single-threaded, Boogie is sequential),
so classes are verified by several workers in parallel. Each worker has its own project
directory and takes classes from a shared queue. Results are reported in the original
class order: the log, the GitHub step summary and the exit code.

Legacy classes get a shorter timeout: a timeout is enough to show they do not verify.
Slow classes are queued first, so that no worker is left alone with a long class at the end.

Exit code is 1 if a non-legacy class failed or had an error, or if a legacy class verified
(then it should be removed from LEGACY).
"""

import argparse
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

# Classes that are known not to verify: their failures do not fail the check
LEGACY = {
    "v_array.e", "v_array2.e", "v_doubly_linkable.e", "v_container.e",
    "v_linked_queue_iterator.e", "v_linked_stack_iterator.e", "v_arrayed_list_iterator.e",
    "v_doubly_linked_list_iterator.e", "v_linked_list_iterator.e", "v_hash_table_iterator.e",
    "v_iterator.e", "v_arrayed_list.e", "v_doubly_linked_list.e", "v_linked_list.e",
    "v_list.e", "v_hash_table.e", "v_hash_lock.e", "v_lock.e", "v_lock_string.e",
    "v_locker_string.e", "any.e", "arguments.e", "arguments_32.e", "array.e",
    "fibonacci.e", "primes.e", "simple_array.e", "simple_list.e", "std_files.e",
    "v_special.e", "v_string.e", "mml_map.e", "mml_pair.e", "mml_relation.e",
    "mml_sequence.e",
}

# Approximate verification time in seconds (CI run on 4 vCPU), used to queue slow classes
# first. Classes not listed are fast and keep alphabetical order.
EXPECTED_SECONDS = {
    "v_hash_table_iterator.e": 120, "v_linked_list.e": 120, "v_hash_table.e": 120,
    "v_doubly_linked_list.e": 114, "v_hash_set_iterator.e": 63, "v_arrayed_list.e": 52,
    "v_set.e": 42, "v_linked_list_iterator.e": 41, "v_doubly_linked_list_iterator.e": 39,
    "v_array.e": 35, "v_hash_set.e": 31, "v_arrayed_list_iterator.e": 28,
    "v_linked_queue_iterator.e": 25, "v_linked_stack_iterator.e": 24,
}

SUCCEEDED, FAILED, ERROR, TIMEOUT, EXECUTION_ERROR = (
    "succeeded", "failed", "error", "timeout", "execution error")

CELL = {
    SUCCEEDED: ":white_check_mark:",
    FAILED: ":x:",
    ERROR: "Error",
    TIMEOUT: ":alarm_clock:",
    EXECUTION_ERROR: "Execution error",
}


class Result:
    def __init__(self, path, status, seconds, worker, ap_output, boogie_output):
        self.path = path
        self.status = status
        self.seconds = seconds
        self.worker = worker
        self.ap_output = ap_output
        self.boogie_output = boogie_output

    @property
    def name(self):
        return self.path.name

    @property
    def is_legacy(self):
        return self.name in LEGACY


def classify(timed_out, ap_output):
    if timed_out:
        return TIMEOUT
    if "AutoProof error." in ap_output:
        return ERROR
    if "Verification failed" in ap_output:
        return FAILED
    if "Successfully verified" in ap_output:
        return SUCCEEDED
    return EXECUTION_ERROR


def run_in_own_session(command, cwd, output_file, timeout):
    """Run `command` writing its output to `output_file`; return True if it timed out.

    The command runs in its own session: Boogie and z3 started by ecb stay in it,
    so all of them can be killed without touching other workers or E2B tests.
    """
    with open(output_file, "wb") as out:
        proc = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT,
                                start_new_session=True)
        try:
            proc.wait(timeout=timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            timed_out = True
    # Killing ecb does not kill Boogie and z3; they would slow down the next classes
    subprocess.run(["pkill", "-KILL", "-s", str(proc.pid)])
    return timed_out


def read_text(path):
    try:
        return path.read_text(errors="replace")
    except FileNotFoundError:
        return ""


def worker(number, args, classes, results):
    project = Path(f"base2test_{number}").resolve()
    project.mkdir(exist_ok=True)
    ec = [args.ec, "-config", args.config, "-project_path", str(project)]
    proofs = project / "EIFGENs" / "base-safe-scoop" / "Proofs"
    ap_file = project / "ap.txt"

    run_in_own_session(ec, project, project / "compile.txt", None)

    while True:
        try:
            index, path = classes.get_nowait()
        except queue.Empty:
            return
        for f in proofs.glob("*"):
            f.unlink()
        start = time.monotonic()
        timeout = args.legacy_timeout if path.name in LEGACY else args.timeout
        timed_out = run_in_own_session(ec + ["-autoproof", str(path)], project, ap_file,
                                       timeout)
        seconds = round(time.monotonic() - start)
        ap_output = read_text(ap_file)
        results[index] = Result(path, classify(timed_out, ap_output), seconds, number,
                                ap_output, read_text(proofs / "output0.txt"))
        print(f"[worker {number}] {path.name}: {results[index].status} in {seconds}s",
              flush=True)


def details(summary, text):
    return f"<td><details><summary>{summary}</summary>\n\n```\n{text}```\n\n</details></td>"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ec", required=True, help="AutoProof compiler (ecb)")
    parser.add_argument("--config", required=True, help="ECF of the base library")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=120, help="seconds per class")
    parser.add_argument("--legacy-timeout", type=int, default=30,
                        help="seconds per legacy class")
    args = parser.parse_args()

    base_dir = Path(args.config).resolve().parent
    paths = sorted(base_dir.rglob("*.e"))
    def expected_seconds(path):
        timeout = args.legacy_timeout if path.name in LEGACY else args.timeout
        return min(EXPECTED_SECONDS.get(path.name, 0), timeout)

    classes = queue.Queue()
    for item in sorted(enumerate(paths), key=lambda item: -expected_seconds(item[1])):
        classes.put(item)
    results = [None] * len(paths)

    print(f"::group::Verify {len(paths)} classes with {args.workers} workers", flush=True)
    threads = [threading.Thread(target=worker, args=(n, args, classes, results))
               for n in range(1, args.workers + 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for n in range(1, args.workers + 1):
        print(f"--- compile, worker {n}")
        print(read_text(Path(f"base2test_{n}") / "compile.txt"))
    print("::endgroup::", flush=True)

    # A missing result means a worker died before finishing the class
    for i, path in enumerate(paths):
        if results[i] is None:
            results[i] = Result(path, EXECUTION_ERROR, 0, 0, "No result\n", "")

    rows = []
    counts = {(status, legacy): 0 for status in CELL for legacy in (False, True)}
    for r in results:
        counts[(r.status, r.is_legacy)] += 1
        print(f"::group::{r.name}")
        print(r.ap_output)
        print(f"status={r.status} worker={r.worker} time={r.seconds}s")
        print("::endgroup::", flush=True)
        rows.append("<tr>"
                    f"<td>{r.name}</td>"
                    f"<td>{CELL[r.status]}</td>"
                    f"<td>{'' if r.is_legacy else ':white_check_mark:'}</td>"
                    f"<td>{r.seconds}</td>"
                    + details("AP output", r.ap_output)
                    + details("Boogie output", r.boogie_output)
                    + "</tr>")

    def count(*statuses):
        return (sum(counts[(s, False)] for s in statuses),
                sum(counts[(s, True)] for s in statuses))

    succeeded = count(SUCCEEDED)
    failed = count(FAILED)
    timed_out = count(TIMEOUT)
    errors = count(ERROR, EXECUTION_ERROR)
    print(f"Total: {len(results)}, succeeded: {succeeded[0]}, failed: {failed[0]}, "
          f"error: {errors[0]}, timeout: {timed_out[0]} (legacy: succeeded {succeeded[1]}, "
          f"failed {failed[1]}, error {errors[1]}, timeout {timed_out[1]})")

    summary = "\n".join([
        "# Verify AP Base",
        "",
        f"**Total**: {len(results)}",
        f"* :white_check_mark: verified {succeeded[0]} (+{succeeded[1]} legacy)",
        f"* :x: not verified {failed[0]} (+{failed[1]} legacy)",
        f"* :alarm_clock: timed out {timed_out[0]} (+{timed_out[1]} legacy)",
        f"* Error {errors[0]} (+{errors[1]} legacy)",
        "<table><tr><th>Class</th><th>Verified?</th><th>Not ignored (not legacy)?</th>"
        "<th>Time (sec)</th><th>AP output</th><th>Boogie output</th></tr>",
        *rows,
        "</table>",
        "",
    ])
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a") as f:
            f.write(summary)

    exit_code = 0
    bad = [r.name for r in results
           if not r.is_legacy and r.status in (FAILED, ERROR, EXECUTION_ERROR)]
    if bad:
        print("Failed or errored classes:\n" + "\n".join(bad))
        exit_code = 1
    verified_legacy = [r.name for r in results if r.is_legacy and r.status == SUCCEEDED]
    if verified_legacy:
        print("Legacy files verified. Remove them from legacy list!\n"
              + "\n".join(verified_legacy))
        exit_code = 1
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
