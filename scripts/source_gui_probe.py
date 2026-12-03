"""Bounded real source-GUI preflight for GitHub Windows and Mac runners.

A source --smoke-gui that never starts/terminates used to block a whole native
build for up to 120 minutes, leaving no actionable failure. This runner calls
the ACTUAL app, requires a real UI+bridge success marker AND exit code zero,
and kills helper subprocesses if its real native Qt/WKWebView hangs. No fake
UI or optional skip: an unresolved GUI hang blocks the release.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile

from scripts.check_bundle import _terminate_process_tree

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT_SECONDS = 120


def verify_source_gui(timeout: int = TIMEOUT_SECONDS) -> None:
    # On Windows a hung Qt WebEngine helper can retain an open stdout file
    # after we kill the parent. Cleanup must NOT hide the original fatal GUI
    # timeout behind WinError 32 for the report or CI failure reason.
    with tempfile.TemporaryDirectory(
        prefix="aqc-source-gui-", ignore_cleanup_errors=(os.name == "nt")
    ) as dirname:
        folder = Path(dirname)
        marker = folder / "progress.txt"
        output = folder / "output.txt"
        env = dict(os.environ, AUDIOBOOK_QC_SMOKE_LOG=str(marker),
                   AUDIOBOOK_QC_DATA_DIR=str(folder / "private"))
        cmd = [sys.executable, str(ROOT / "run.py"), "--smoke-gui"]
        opts = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
        if os.name != "nt":
            opts = {"start_new_session": True}
        with output.open("wb") as stream:
            proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=stream,
                                    stderr=subprocess.STDOUT, **opts)
            try:
                code = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                _terminate_process_tree(proc)
                stages = marker.read_text(encoding="utf-8", errors="replace") if marker.exists() else ""
                log = output.read_text(encoding="utf-8", errors="replace")
                raise RuntimeError(
                    "Source GUI timed out: actual Qt/WebKit app did not EXIT cleanly, "
                    "even if DOM/bridge success markers appeared. "
                    "No release may be published. Stages:\n" + stages[-3500:] +
                    "\nCaptured console:\n" + log[-3500:]
                ) from exc
        stages = marker.read_text(encoding="utf-8", errors="replace") if marker.exists() else ""
        log = output.read_text(encoding="utf-8", errors="replace")
        if code != 0 or "AQC_GUI_SMOKE_OK" not in stages:
            raise RuntimeError(
                f"Native GUI preflight failed: exit={code}, valid_dom_bridge=" +
                str("AQC_GUI_SMOKE_OK" in stages) +
                "\nStages:\n" + stages[-3500:] + "\nConsole:\n" + log[-3500:]
            )
        print("AUDIOBOOK_QC_NATIVE_SOURCE_GUI_BOUNDED_OK", flush=True)


if __name__ == "__main__":
    verify_source_gui()
