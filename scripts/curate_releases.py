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
    """Read the exact tag used by the installer, without importing its build code.

    Curation must never pin an old version (as happened with Beta 4 after
    Beta 7 shipped). A malformed or ambiguous source version fails CLOSED.
    """
    filename = Path(__file__).with_name("build_installer.py")
    tree = ast.parse(filename.read_text(encoding="utf-8"), filename=str(filename))
    values = [
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "RELEASE_TAG"
                for target in node.targets)
    ]
    if (len(values) != 1 or not isinstance(values[0], str)
            or not re.fullmatch(r"v2\.0\.0-beta\.[1-9][0-9]*", values[0])):
        raise RuntimeError("Curation requires exactly one numeric installer RELEASE_TAG")
    return values[0]


TAG = _installer_release_tag()
BETA_NUMBER = TAG.rsplit(".", 1)[-1]
TITLE = f"AudiobookQC 2.0 Beta {BETA_NUMBER} — macOS, Windows и Linux"
REQUIRED = (
    "AQC-Setup.exe", "AQC-Setup.exe.sha256",
    "AQC-Model.zip", "AQC-Model.zip.sha256",
    "AudiobookQC-Mac.dmg", "AudiobookQC-Mac.dmg.sha256",
)
# These are obsolete pre-release artifacts only. Never touch stable, unfamiliar,
# draft, or future named releases (even if their name happens to mention AQC).
OBSOLETE = re.compile(
    r"^(?:v1\.0\.0-rc(?:\.[A-Za-z0-9.-]+)?|"
    r"v1\.1\.0-rc(?:\.[A-Za-z0-9.-]+)?|"
    r"v2\.0\.0-beta\.(?:[1-9][0-9]*|[0-9a-f]{40}))$"
)
NOTES = f"""# AudiobookQC 2.0 Beta {BETA_NUMBER} — проверка озвучки аудиокниг

Бесплатная локальная предварительная версия. Сравнивает аудио с рукописью,
выделяет значимые оговорки и пропуски и создаёт отчёт Word с таймкодами.

### Скачать

- **Mac M1/M2/M3/M4 (Apple Silicon):** `AudiobookQC-Mac.dmg`. Открой DMG,
  перетащи приложение в «Программы». Модели уже внутри.
- **Windows 10/11 x64:** `AQC-Setup.exe`. Установщик сам скачает и проверит
  `AQC-Model.zip` из ЭТОГО релиза. Скачивать ZIP вручную не нужно.
- Файлы `.sha256` нужны для проверки целостности, не для установки.
- Если присутствуют Mac Intel или Linux с пометкой `PREVIEW`, это
  экспериментальные пакеты, не подтверждённые на компьютере пользователя.

### Важно

Beta — не подтверждённая полностью точная программа. Whisper и GigaAM
могут ошибаться; найденные места нужно прослушивать. Проверка ударений
экспериментальная и показывает неподтверждённые подсказки, а не диагноз
дикторской ошибки. Точность/полнота на записи отца не измерены.
Mac-приложение может быть без Apple Developer ID/нотариализации; не
отключай системную защиту целиком.

Исходный код и отчёты остаются у пользователя; облачная отправка аудио
не требуется после установки.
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
            release.get("prerelease") is not True or
            release.get("draft") is not False or
            not release.get("published_at")):
        raise RuntimeError(f"The exact current tested public {TAG} release is not ready")
    assets = release.get("assets", [])
    names = [a.get("name") for a in assets]
    if len(names) != len(set(names)):
        raise RuntimeError("Duplicate release asset names")
    by_name = {a["name"]: a for a in assets}
    for name in REQUIRED:
        item = by_name.get(name)
        if not item or item.get("state") != "uploaded":
            raise RuntimeError(f"Missing fully uploaded release asset: {name}")
        size, digest = item.get("size", 0), item.get("digest")
        if (not isinstance(size, int) or
                not 0 < size < 2 * 1024**3 or
                not isinstance(digest, str) or
                not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)):
            raise RuntimeError(f"Missing trustworthy size/hash metadata: {name}")
        if name.endswith(".sha256") and size > 1024:
            raise RuntimeError(f"Unexpected checksum file size: {name}")
    # Deliberately do not claim acoustic precision from presence of assets.


def removable_releases(releases: list[dict], protected_id: int) -> list[dict]:
    selected = []
    for item in releases:
        tag = item.get("tag_name", "")
        if (item.get("id") != protected_id
                and item.get("draft") is False
                and item.get("prerelease") is True
                and isinstance(tag, str) and OBSOLETE.fullmatch(tag)\n                and (not re.fullmatch(r"v2\\.0\\.0-beta\\.[1-9][0-9]*", tag)\n                     or int(tag.rsplit(".", 1)[-1]) < int(BETA_NUMBER))):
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
