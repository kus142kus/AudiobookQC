"""Test a real frozen AudiobookQC binary with bounded, file-backed GUI probes.

Never capture stdout/stderr with a subprocess pipe: native WebEngine helpers
can inherit handles and leave communicate() waiting after the parent exits.
Mac and Windows GUI probes receive one cold-start retry only if Python never
entered; a reported in-app failure remains fatal. Models are always checked.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path


MODEL_FLAGS = ("--test-whisper", "--test-gigaam", "--test-events")

# Frozen PyInstaller must re-route its resource-tracker subprocesses rather
# than accidentally sending -B -S -I -c through the main argparse parser.
# A model's own inference can return 0 even after that child died. Treat these
# markers as fatal for packaged-app verification, not harmless warnings.
_FROZEN_CHILD_FAILURE_MARKERS = (
    "resource_tracker: process died unexpectedly",
    "unrecognized arguments: -B -S -I -c",
)


def assert_no_frozen_child_failures(output: str) -> None:
    for marker in _FROZEN_CHILD_FAILURE_MARKERS:
        if marker in output:
            raise RuntimeError(
                "Frozen multiprocessing subprocess failed although the main "
                "inference returned success: " + marker
            )


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    """Stop a timed-out frozen GUI and its children on supported platforms."""
    if os.name == "nt":
        # Qt WebEngine and PyInstaller may leave helper processes running on
        # Windows.  Terminating only the main PID leaks them into the retry.
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           check=False, timeout=12)
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"AQC_WINDOWS_TASKKILL_WARNING: {exc}", flush=True)
        if proc.poll() is not None:
            return
    if os.name == "posix" and sys.platform != "darwin":
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except OSError as exc:
            print(f"AQC_PROBE_TERMINATE_WARNING: {exc}", flush=True)
    else:
        try:
            proc.terminate()
        except OSError:
            pass
    try:
        proc.wait(timeout=4)
    except subprocess.TimeoutExpired:
        if os.name == "posix" and sys.platform != "darwin":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        proc.kill()
        proc.wait(timeout=5)


def _mac_hang_diagnostics(pid: int, destination: Path) -> None:
    """Collect native stacks when permitted; lack of permission is not success."""
    if sys.platform != "darwin":
        return
    try:
        result = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "pid,ppid,state,etime,command"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=5, check=False,
        )
        print("AQC_MAC_PROCESS_STATE:\n" + result.stdout[-3000:], flush=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"AQC_MAC_PS_UNAVAILABLE: {exc}", flush=True)
    try:
        result = subprocess.run(
            ["/usr/bin/sample", str(pid), "2", "-file", str(destination)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=12, check=False,
        )
        if destination.is_file():
            sample = destination.read_text(encoding="utf-8", errors="replace")
            # Only the useful start of the stacks; GitHub logs have output limits.
            print("AQC_MAC_HANG_SAMPLE:\n" + sample[:9000], flush=True)
        else:
            print(f"AQC_MAC_SAMPLE_UNAVAILABLE rc={result.returncode}: {result.stdout[-1000:]}", flush=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"AQC_MAC_SAMPLE_UNAVAILABLE: {exc}", flush=True)


def _windows_hang_diagnostics(pid: int) -> None:
    """Report the frozen process state before killing a Windows GUI hang."""
    if os.name != "nt":
        return
    try:
        result = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "LIST"],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, timeout=10, check=False)
        print("AQC_WINDOWS_PROCESS_STATE:\n" + result.stdout[-3000:], flush=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"AQC_WINDOWS_TASKLIST_UNAVAILABLE: {exc}", flush=True)


def _one_attempt(executable: Path, flag: str, timeout: int, folder: Path, number: int) -> tuple[int | None, bool, str]:
    progress_file = folder / f"progress-{number}.txt"
    output_file = folder / f"output-{number}.txt"
    env = dict(os.environ)
    env.update({
        "AUDIOBOOK_QC_SMOKE_LOG": str(progress_file),
        "OMP_NUM_THREADS": "2", "MKL_NUM_THREADS": "2",
        "OPENBLAS_NUM_THREADS": "2", "TOKENIZERS_PARALLELISM": "false",
        "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
        "PYTHONUNBUFFERED": "1", "PYTHONFAULTHANDLER": "1",
    })
    print(f"AQC_PROBE_START {executable.name} {flag} attempt={number} timeout={timeout}s", flush=True)
    # IMPORTANT: use a file, never capture_output=True / PIPE.  Native macOS
    # WKWebView helpers may inherit pipe handles after the parent exits.
    with output_file.open("wb") as output:
        proc = subprocess.Popen(
            [str(executable), flag], env=env,
            stdout=output, stderr=subprocess.STDOUT,
            # Keep macOS GUI launch semantics identical to the proven build.
            start_new_session=(os.name == "posix" and sys.platform != "darwin"),
        )
        timed_out = False
        try:
            returncode = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            returncode = None
            print(f"AQC_PROBE_TIMEOUT {flag} attempt={number} pid={proc.pid}", flush=True)
            _mac_hang_diagnostics(proc.pid, folder / f"mac-sample-{number}.txt")
            _windows_hang_diagnostics(proc.pid)
            _terminate_process_tree(proc)
        finally:
            output.flush()
    progress = (progress_file.read_text(encoding="utf-8", errors="replace")
                if progress_file.exists() else "")
    output_text = output_file.read_text(encoding="utf-8", errors="replace")
    print("AQC_APP_STAGES:\n" + (progress[-12000:] or "No stage recorded (possibly bootloader, runtime hook, or GUI initialization)"), flush=True)
    if output_text:
        print("AQC_APP_OUTPUT:\n" + output_text[-6000:], flush=True)
    assert_no_frozen_child_failures(output_text)
    return returncode, timed_out, progress


def verify(executable: Path, flag: str, timeout: int) -> None:
    # Windows Qt WebEngine helpers can inherit stdout pipe handles.  Every OS
    # must use the same file-backed Popen/wait probe, never communicate/PIPE.
    # Retry a cold GUI launch once ONLY if Python emitted no entry marker.
    max_attempts = 2 if (sys.platform in ("win32", "darwin")
                         and flag == "--smoke-gui") else 1
    with tempfile.TemporaryDirectory(prefix="aqc-bundle-test-") as dirname:
        folder = Path(dirname)
        for attempt in range(1, max_attempts + 1):
            # The second attempt allows a slower first-run macOS security check.
            limit = max(timeout, 180) if attempt == 2 else timeout
            code, timed_out, progress = _one_attempt(executable, flag, limit, folder, attempt)
            if code == 0 and not timed_out:
                print(f"AQC_PROBE_OK {flag} attempt={attempt}", flush=True)
                return
            if timed_out and attempt < max_attempts and not progress.strip():
                print("AQC_FROZEN_PRE_ENTRY_TIMEOUT: one bounded fresh-process retry", flush=True)
                continue
            if timed_out:
                raise RuntimeError(f"{flag} exceeded {limit}s (attempt {attempt}/{max_attempts}); see native process diagnostics")
            raise RuntimeError(f"{flag} failed with exit code {code} (attempt {attempt}/{max_attempts})")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/check_bundle.py PATH_TO_FROZEN_EXECUTABLE")
    executable = Path(sys.argv[1]).resolve()
    if not executable.is_file():
        raise FileNotFoundError(f"Executable missing: {executable}")
    # GUI first: do not download models or announce success when a real GUI fails.
    for flag, timeout in (("--smoke-gui", 120),
                          ("--self-test", 180),
                          ("--test-whisper", 480),
                          ("--test-gigaam", 480),
                          ("--test-events", 180),
                          ("--test-project", 240)):
        verify(executable, flag, timeout)
    print("AUDIOBOOK_QC_NATIVE_DESKTOP_OK", flush=True)


if __name__ == "__main__":
    main()
