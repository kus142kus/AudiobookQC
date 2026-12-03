"""Conservative, explicit pruning of OLD GitHub Actions run history.

Use --apply only from the opt-in maintenance workflow, after a verified public
release exists. Dry-run is the default. GitHub permanently loses old run logs
and their artifacts; this NEVER touches release assets, commits, PRs or tags.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import defaultdict
import json
import os
import re
import subprocess
import time

RELEASE_SOURCE_RUNS = frozenset({
    47080594094,  # Native Mac M4 and Windows for Beta 2
    47080594078,  # Matched Intel/Linux preview bundle
    47084457694,  # Core release publisher
    47084457677,  # Optional-platform publisher for the same source
    47084967388,  # Successful release-page curation
    47085769303,  # Successful merged-branch cleanup
})
KEEP_NEWEST = 65
KEEP_PER_WORKFLOW_SUCCESS = 2
KEEP_PER_WORKFLOW_FAILURE = 2
MAX_DELETE = 500
PROTECTED_STATUSES = frozenset({"queued", "waiting", "pending", "requested", "in_progress"})
RESULTS = frozenset({"success", "failure", "cancelled", "timed_out", "action_required",
                     "startup_failure", "stale", "skipped", "neutral"})


def gh(repo: str, suffix: str, method: str = "GET"):
    p = subprocess.run(
        ["gh", "api", "-X", method, f"repos/{repo}/{suffix}"],
        capture_output=True, text=True, timeout=90, encoding="utf-8"
    )
    if p.returncode:
        raise RuntimeError(f"GitHub API {method} {suffix}: {p.stderr[-1200:]}")
    return json.loads(p.stdout) if p.stdout.strip() else None


def all_runs(repo: str) -> list[dict]:
    found = []
    ids = set()
    for page in range(1, 21):
        data = gh(repo, f"actions/runs?per_page=100&page={page}")
        if not isinstance(data, dict) or not isinstance(data.get("workflow_runs"), list):
            raise RuntimeError("Cannot verify full GitHub Actions history")
        for run in data["workflow_runs"]:
            if run.get("id") in ids:
                raise RuntimeError("Duplicate run ID; refusing historical pruning")
            ids.add(run["id"])
            found.append(run)
        if len(data["workflow_runs"]) < 100:
            # GitHub may update the total between pages. We require at least
            # the full snapshot at the start; missing pages => NO deletions.
            if len(found) < int(data.get("total_count", 0)):
                raise RuntimeError("Incomplete Actions history; refusing cleanup")
            return found
    raise RuntimeError("Actions run pagination limit exceeded; refuse cleanup")


def classify(runs: list[dict]) -> tuple[list[dict], list[dict]]:
    """Most recent 65 + pinned releases + 2 successes/failures per workflow."""
    if len(runs) != len({r.get("id") for r in runs}):
        raise RuntimeError("Duplicate Actions run IDs")
    ordered = sorted(runs, key=lambda x: (str(x.get("created_at", "")),
                                           int(x.get("id", 0))), reverse=True)
    kept = set(int(x["id"]) for x in ordered[:KEEP_NEWEST])
    kept.update(RELEASE_SOURCE_RUNS)
    by_workflow = defaultdict(lambda: {"success": 0, "failure": 0})
    for run in ordered:
        rid = int(run["id"])
        workflow = str(run.get("workflow_id") or run.get("name") or "")
        status = str(run.get("status", ""))
        result = run.get("conclusion")
        if status != "completed" or result not in RESULTS or result is None:
            kept.add(rid)
            continue
        if result == "success":
            label = "success"
        elif result in ("failure", "cancelled", "timed_out", "startup_failure"):
            label = "failure"
        else:
            label = None
        if label:
            n = by_workflow[workflow][label]
            if n < (KEEP_PER_WORKFLOW_SUCCESS if label == "success"
                    else KEEP_PER_WORKFLOW_FAILURE):
                kept.add(rid)
            by_workflow[workflow][label] = n + 1
    preserve, remove = [], []
    for run in ordered:
        rid = int(run["id"])
        if rid in kept:
            preserve.append(run)
        else:
            if run.get("status") != "completed":
                raise RuntimeError("Non-completed workflow would be deleted")
            remove.append(run)
    if len(remove) > MAX_DELETE:
        raise RuntimeError("Unexpected deletion volume; stop for manual review")
    return preserve, remove


def clean(repo: str, *, apply: bool = False):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("Invalid repository")
    data = gh(repo, "releases/tags/v2.0.0-beta.4")
    if (data.get("draft") is not False or
            data.get("tag_name") != "v2.0.0-beta.4" or
            data.get("prerelease") is not True):
        raise RuntimeError("Verified public Beta 2 must exist before pruning logs")
    required = ("AQC-Setup.exe", "AQC-Model.zip", "AudiobookQC-Mac.dmg")
    files = {a["name"]: a for a in data.get("assets", [])}
    for name in required:
        for n in (name, name + ".sha256"):
            a = files.get(n)
            if (not a or a.get("state") != "uploaded"
                    or not re.fullmatch(r"sha256:[0-9a-f]{64}", a.get("digest") or "")):
                raise RuntimeError("Missing or unverifiable current release asset " + n)
    source = gh(repo, "commits/main")["sha"]
    runs = all_runs(repo)
    preserve, remove = classify(runs)
    print("AQC_ACTIONS_HISTORY", "total", len(runs),
          "keep", len(preserve), "old_completed_to_delete", len(remove), flush=True)
    print("AQC_KEEP_PINNED", sorted(RELEASE_SOURCE_RUNS & {r["id"] for r in preserve}), flush=True)
    print("AQC_PRUNE_RANGE", [r["id"] for r in remove[:10]], flush=True)
    if not apply:
        print("DRY_RUN_NO_DELETION", flush=True)
        return len(preserve), 0
    if not remove:
        return len(preserve), 0
    if gh(repo, "commits/main")["sha"] != source:
        raise RuntimeError("Main branch changed between snapshot and deletion")
    # Issue action itself is running: not completed, classified as protected.
    failures = []
    done = 0

    def delete_one(run):
        rid = int(run["id"])
        if rid in RELEASE_SOURCE_RUNS or run.get("status") != "completed":
            raise RuntimeError(f"Safety violation, attempted delete {rid}")
        for attempt in range(3):
            try:
                gh(repo, f"actions/runs/{rid}", method="DELETE")
                return rid
            except RuntimeError as err:
                if attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))
        raise RuntimeError("Unexpected deletion control path")

    # A small pool avoids resource pressure on GitHub and shortens wall time.
    with ThreadPoolExecutor(max_workers=4) as executor:
        tasks = [executor.submit(delete_one, run) for run in remove]
        for task in as_completed(tasks):
            try:
                task.result()
                done += 1
                if done % 30 == 0:
                    print("DELETED_OLD_ACTIONS_RUNS", done, flush=True)
            except Exception as exc:
                failures.append(str(exc))
    if failures:
        raise RuntimeError(f"Actions deletion incomplete, removed={done}, "
                           f"failed={len(failures)}, errors={failures[:3]!r}")
    final = all_runs(repo)
    old_ids = {x["id"] for x in remove}
    still_there = old_ids & {x["id"] for x in final}
    if still_there:
        raise RuntimeError(f"Old runs remain unexpectedly: {len(still_there)}")
    if gh(repo, "releases/tags/v2.0.0-beta.4").get("draft") is not False:
        raise RuntimeError("Release status changed after cleanup")
    print("AQC_ACTIONS_HISTORY_CLEAN", "deleted", done,
          "remaining", len(final), flush=True)
    return len(final), done


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY",
                                                  "kus142kus/AudiobookQC"))
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()
    clean(args.repo, apply=args.apply)
