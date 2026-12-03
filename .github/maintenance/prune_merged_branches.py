"""Conservatively delete only branches whose EXACT tip is a merged PR head.

Usage:
    python .github/maintenance/prune_merged_branches.py         # read-only
    python .github/maintenance/prune_merged_branches.py --apply # delete

Never delete a live/unmerged source branch, a protected branch, or a branch
with new commits since the PR was merged. PRs and their history remain on
GitHub after a source branch is removed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from dataclasses import dataclass

SHA = re.compile(r"^[0-9a-f]{40}$")
BRANCH = re.compile(r"^[A-Za-z0-9._/-]+$")
SAFE_PREFIXES = ("ci/", "feat/", "feature/", "fix/", "release/", "test/",
                 "maintenance/")
PROTECTED = frozenset({"main", "master", "develop", "development", "staging"})


def gh(repo: str, suffix: str, method: str = "GET"):
    argv = ["gh", "api", "-X", method, f"repos/{repo}/{suffix}"]
    p = subprocess.run(argv, capture_output=True, text=True, timeout=90,
                       encoding="utf-8", check=True)
    return json.loads(p.stdout) if p.stdout.strip() else None


def pages(repo: str, resource: str) -> list:
    rows: list = []
    for page in range(1, 12):
        batch = gh(repo, f"{resource}{'&' if '?' in resource else '?'}per_page=100&page={page}")
        if not isinstance(batch, list):
            raise RuntimeError(f"Unexpected pagination response: {resource}")
        rows.extend(batch)
        if len(batch) < 100:
            return rows
    raise RuntimeError(f"Pagination exhausted: {resource}; no deletion permitted")


@dataclass(frozen=True)
class PruneTarget:
    name: str
    sha: str
    pr: int


def choose(branches: list[dict], prs: list[dict], repo: str) -> list[PruneTarget]:
    merged: dict[tuple[str, str], list[int]] = {}
    open_branches: set[str] = set()
    for pr in prs:
        head = pr.get("head") or {}
        source = head.get("repo") or {}
        if source.get("full_name") != repo:
            continue
        name, sha = head.get("ref"), head.get("sha")
        if not isinstance(name, str) or not isinstance(sha, str):
            continue
        if pr.get("state") == "open":
            open_branches.add(name)
        elif (pr.get("merged_at") and
              (pr.get("base") or {}).get("ref") == "main" and
              SHA.fullmatch(sha)):
            merged.setdefault((name, sha), []).append(int(pr["number"]))
    result = []
    for branch in branches:
        name = branch.get("name")
        sha = (branch.get("commit") or {}).get("sha")
        if (not isinstance(name, str) or not BRANCH.fullmatch(name)
                or name in PROTECTED or not name.startswith(SAFE_PREFIXES)
                or ".." in name or "//" in name or name.endswith(("/", ".lock"))
                or branch.get("protected") is not False
                or name in open_branches or not isinstance(sha, str)
                or not SHA.fullmatch(sha)):
            continue
        numbers = merged.get((name, sha), [])
        if len(numbers) != 1:
            continue
        result.append(PruneTarget(name, sha, numbers[0]))
    return sorted(result, key=lambda x: (x.pr, x.name))


def prune(repo: str, *, apply: bool = False) -> list[PruneTarget]:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("Invalid repository")
    main_sha = (gh(repo, "branches/main").get("commit") or {}).get("sha")
    if not isinstance(main_sha, str) or not SHA.fullmatch(main_sha):
        raise RuntimeError("Cannot verify current default branch SHA")
    branches = pages(repo, "branches")
    prs = pages(repo, "pulls?state=all")
    targets = choose(branches, prs, repo)
    print("MERGED_BRANCH_PRUNE_PLAN", len(targets),
          [f"{t.name} (#{t.pr})" for t in targets], flush=True)
    if not apply:
        print("DRY_RUN_NO_DELETION", flush=True)
        return targets
    for target in targets:
        if (gh(repo, "branches/main").get("commit") or {}).get("sha") != main_sha:
            raise RuntimeError("Main branch changed during cleanup: stop")
        # Fail closed if branch was advanced or marked protected after listing.
        current = gh(repo, f"branches/{target.name}")
        if (current.get("name") != target.name
                or (current.get("commit") or {}).get("sha") != target.sha
                or current.get("protected") is not False):
            raise RuntimeError(f"Source branch changed since validation: {target.name}")
        # A new open PR created after the initial snapshot must not lose its
        # branch. Recheck per branch before deletion.
        still_open = pages(repo, "pulls?state=open")
        if any((pr.get("head") or {}).get("ref") == target.name and
               ((pr.get("head") or {}).get("repo") or {}).get("full_name") == repo
               for pr in still_open):
            raise RuntimeError(f"New open PR uses branch: {target.name}")
        gh(repo, f"git/refs/heads/{target.name}", method="DELETE")
        print("DELETED_MERGED_BRANCH", target.name, "PR", target.pr, flush=True)
    remaining = pages(repo, "branches")
    names = {b["name"] for b in remaining}
    if any(t.name in names for t in targets):
        raise RuntimeError("Some merged branches remain after deletion")
    if "main" not in names:
        raise RuntimeError("Default branch was unexpectedly lost")
    print("AQC_MERGED_BRANCHES_CLEAN", len(targets), flush=True)
    return targets


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=os.environ.get(
        "GITHUB_REPOSITORY", "kus142kus/AudiobookQC"))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    prune(args.repo, apply=args.apply)
