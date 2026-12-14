"""Safely curate the public AudiobookQC release page after a FULL verified build.

No deletion is permitted until the new short-tagged Mac+Windows release is
published, matches the current main SHA, and contains all six checksum-bearing
assets. Run locally without --apply for a read-only preview.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path
import re
import subprocess


def _installer_release_tag() -> str:
    """Only allow the source-pinned stable version to authorize beta deletion."""
    filename = Path(__file__).with_name("build_installer.py")
    tree = ast.parse(filename.read_text(encoding="utf-8"), filename=str(filename))
    values = [
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "RELEASE_TAG"
                for target in node.targets)
    ]
    if len(values) != 1 or values[0] != "v2.0.0":
        raise RuntimeError("Stable curation requires a single v2.0.0 installer release tag")
    return values[0]


TAG = _installer_release_tag()
TITLE = "AudiobookQC 2.0.0 — Windows, macOS и Linux"
REQUIRED = (
    "AQC-Setup.exe", "AQC-Setup.exe.sha256",
    "AQC-Model.zip", "AQC-Model.zip.sha256",
    "AudiobookQC-Mac.dmg", "AudiobookQC-Mac.dmg.sha256",
    "AudiobookQC-Mac-Intel.dmg", "AudiobookQC-Mac-Intel.dmg.sha256",
)
# Never remove stable releases, drafts, or an unknown release family.
OBSOLETE = re.compile(
    r"^(?:v1\.0\.0-rc(?:\.[A-Za-z0-9.-]+)?|"
    r"v1\.1\.0-rc(?:\.[A-Za-z0-9.-]+)?|"
    r"v2\.0\.0-beta\.(?:[1-9][0-9]*|[0-9a-f]{40}))$"
)
NOTES = """# AudiobookQC 2.0.0 — офлайн-проверка озвучки аудиокниг

Полный релиз для Windows x64, macOS Apple Silicon и Intel, Linux x64 и ARM64.
Пакеты собраны и проверены на нативных машинах GitHub Actions с одинаковым
исходным коммитом. Результаты распознавания не являются доказанными ошибками:
каждое замечание нужно прослушивать. Независимый замер точности на всех реальных
аудиокнигах и тесты на компьютерах всех пользователей не выполнены.

### Установочные файлы
- **Windows x64:** AQC-Setup.exe. Во время установки с проверкой SHA-256
  автоматически загружается AQC-Model.zip из этого же релиза.
- **Mac Apple Silicon:** AudiobookQC-Mac.dmg.
- **Mac Intel:** AudiobookQC-Mac-Intel.dmg.
- **Ubuntu/Debian x64 или ARM64:** соответствующий
  AudiobookQC-Linux-*-Setup.deb. При первом запуске потребуется загрузка
  проверенного архива с моделями (~3 ГБ).
- **Другие дистрибутивы Linux:** соответствующий
  AudiobookQC-Linux-*-INSTALL.sh, который проверяет хэши загружаемых частей.
- **Windows ARM64:** нативного дистрибутива нет. Запуск x64 установщика через
  эмуляцию не означает полноценную поддержку приложения.

Mac DMG может не иметь Apple Developer ID и нотариализации. Не отключайте
системную защиту ради установки; проверяйте источник и целостность скачивания.
"""



def gh_api(repo: str, suffix: str, *, method: str = "GET",
           fields: dict[str, str] | None = None):
    command = ["gh", "api", "-X", method, f"repos/{repo}/{suffix}"]
    for key, value in (fields or {}).items():
        command.extend(["-f", f"{key}={value}"])
    result = subprocess.run(command, capture_output=True, text=True,
                            encoding="utf-8", check=True, timeout=90)
    return json.loads(result.stdout) if result.stdout.strip() else None


def validate_live_release(release: dict, sha: str) -> None:
    if (release.get("tag_name") != TAG or
            release.get("target_commitish") != sha or
            release.get("prerelease") is not False or
            release.get("draft") is not False or
            not release.get("published_at")):
        raise RuntimeError("Exact stable public release is not ready")
    assets = release.get("assets", [])
    names = [a.get("name") for a in assets]
    if len(names) != len(set(names)):
        raise RuntimeError("Duplicate release asset names")
    by_name = {a["name"]: a for a in assets}
    def healthy(name: str) -> bool:
        a = by_name.get(name)
        return bool(a and a.get("state") == "uploaded"
                    and isinstance(a.get("size"), int)
                    and 0 < a["size"] < 2 * 1024**3
                    and re.fullmatch(r"sha256:[0-9a-f]{64}",
                                     a.get("digest") or ""))
    expected = list(REQUIRED)
    for arch in ("x64", "ARM64"):
        prefix = f"AudiobookQC-Linux-{arch}"
        parts = sorted(n for n in names if isinstance(n, str) and
                       re.fullmatch(re.escape(prefix)+r"\.tar\.gz\.part[0-9]{2}",n))
        if not parts or len(parts) > 40 or parts != [
                prefix+f".tar.gz.part{i:02d}" for i in range(1,len(parts)+1)]:
            raise RuntimeError("Missing or incomplete Linux archive: "+arch)
        for name in parts+[prefix+"-INSTALL.sh",prefix+"-Setup.deb"]:
            expected.extend((name,name+".sha256"))
    for name in expected:
        if not healthy(name):
            raise RuntimeError("Missing fully uploaded stable release asset: "+name)



def removable_releases(releases: list[dict], protected_id: int) -> list[dict]:
    selected = []
    for item in releases:
        tag = item.get("tag_name", "")
        if (item.get("id") != protected_id
                and item.get("draft") is False
                and item.get("prerelease") is True
                and isinstance(tag, str) and OBSOLETE.fullmatch(tag)
):
            selected.append(item)
    return selected


def curate(repo: str, sha: str, apply: bool = False) -> list[str]:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("Invalid repository")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Expected complete source commit SHA")
    current = gh_api(repo, "commits/main")
    if current.get("sha") != sha:
        raise RuntimeError("Current main changed since release verification")
    current_release = gh_api(repo, f"releases/tags/{TAG}")
    validate_live_release(current_release, sha)
    releases = gh_api(repo, "releases?per_page=100")
    if not isinstance(releases, list) or len(releases) >= 100:
        raise RuntimeError("Release listing is incomplete; refusing mass cleanup")
    old = removable_releases(releases, current_release["id"])
    print("PROTECTED_RELEASE", TAG, sha, "id=", current_release["id"], flush=True)
    print("OBSOLETE_RELEASES", len(old),
          [r["tag_name"] for r in old], flush=True)
    if not apply:
        print("DRY_RUN_NO_DELETION", flush=True)
        return [r["tag_name"] for r in old]
    # Keep the new public release intact first; never overwrite any binary.
    gh_api(repo, f"releases/{current_release['id']}", method="PATCH",
           fields={"name": TITLE, "body": NOTES})
    revised = gh_api(repo, f"releases/{current_release['id']}")
    validate_live_release(revised, sha)
    if revised.get("name") != TITLE:
        raise RuntimeError("Could not verify friendly release title")
    # A concurrency group serializes this with identical curation jobs.
    for item in old:
        # Revalidate that main still matches before each destructive mutation.
        if gh_api(repo, "commits/main").get("sha") != sha:
            raise RuntimeError("Main branch moved during cleanup; stopping")
        old_release = gh_api(repo, f"releases/{item['id']}")
        if (old_release.get("tag_name") != item["tag_name"] or
                old_release.get("draft") is not False or
                old_release.get("prerelease") is not True or
                not OBSOLETE.fullmatch(item["tag_name"])):
            raise RuntimeError("Historic release changed during deletion")
        gh_api(repo, f"releases/{item['id']}", method="DELETE")
        # Remove dangling 40-character tags so GitHub Tags are uncluttered.
        # Old installs pinned to the deleted version are intentionally no
        # longer supported; the newly verified released version is the replacement.
        gh_api(repo, f"git/refs/tags/{item['tag_name']}", method="DELETE")
        print("DELETED_OBSOLETE", item["tag_name"], flush=True)
    final = gh_api(repo, "releases?per_page=100")
    remaining = removable_releases(final, current_release["id"])
    if remaining:
        raise RuntimeError("Old prereleases still listed: " +
                           ", ".join(r["tag_name"] for r in remaining))
    validate_live_release(gh_api(repo, f"releases/tags/{TAG}"), sha)
    print("AQC_RELEASE_PAGE_CLEAN_AND_SHORT_TAG_VERIFIED", flush=True)
    return [r["tag_name"] for r in old]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=os.environ.get(
        "GITHUB_REPOSITORY", "kus142kus/AudiobookQC"))
    parser.add_argument("--sha", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    curate(args.repo, args.sha, apply=args.apply)
