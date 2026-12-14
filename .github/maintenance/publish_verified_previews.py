"""Attach verified optional-platform packages to the CURRENT public beta.

This never creates/releases/deletes a release or changes tested core binaries.
Linux application tarballs are reproduced byte-for-byte from a successful
native CI run, split for GitHub's 2GiB limit and SHA-pinned. Optional .deb
launchers are small bootstrap packages; they download and verify those exact
chunks at first launch. Mac Intel is included ONLY after its full native test.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from scripts.curate_releases import TAG

REPO = "kus142kus/AudiobookQC"
# The source is not known before PR is merged. Both values are verified
# AGAINST the live public release and native preview job, never trusted alone.
PREVIEW_RUN = int(os.environ.get("AQC_PREVIEW_RUN_ID", "0") or "0")
RELEASE_SHA = os.environ.get("AQC_EXPECTED_SOURCE_SHA", "")
REQUIRED_CORE = (
    "AQC-Setup.exe","AQC-Setup.exe.sha256",
    "AQC-Model.zip","AQC-Model.zip.sha256",
    "AudiobookQC-Mac.dmg","AudiobookQC-Mac.dmg.sha256",
)
PLATFORMS = {
    "linux-x64": ("Preview Linux-x64","AQC-Linux-x64-PREVIEW",
                  "AudiobookQC-Linux-x64-PREVIEW.tar.gz","amd64"),
    "linux-arm64": ("Preview Linux-ARM64","AQC-Linux-ARM64-PREVIEW",
                    "AudiobookQC-Linux-ARM64-PREVIEW.tar.gz","arm64"),
    "mac-intel": ("Experimental macOS Intel (safetensors, NOT stable)",
                  "AQC-Mac-Intel-PREVIEW","AudiobookQC-Mac-Intel-PREVIEW.dmg",""),
}


def sh(*args, capture=True, timeout=3600):
    p=subprocess.run([str(x) for x in args],check=False,
                     stdout=subprocess.PIPE if capture else None,
                     stderr=subprocess.PIPE if capture else None,
                     text=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError(f"Command failed {args[:4]!r}: {(p.stderr or '')[-1500:]}")
    return p.stdout if capture else ""


def api(endpoint):
    return json.loads(sh("gh","api",f"repos/{REPO}/{endpoint}",timeout=90))


def hash_of(path: Path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def verified_release():
    global RELEASE_SHA
    release=api("releases/tags/"+TAG)
    source=release.get("target_commitish")
    if (release.get("tag_name")!=TAG or release.get("draft") is not False
            or release.get("prerelease") is not True
            or not isinstance(source,str) or not re.fullmatch(r"[0-9a-f]{40}",source)
            or (RELEASE_SHA and source!=RELEASE_SHA)):
        raise RuntimeError("Not the exact verified public release "+TAG+"")
    # New optional installers must come from the SAME successful source as
    # published Mac/Windows; another main update is not silently accepted.
    RELEASE_SHA=source
    names={a["name"]:a for a in release.get("assets",[])}
    if len(names)!=len(release.get("assets",[])):
        raise RuntimeError("Duplicate release asset names")
    for n in REQUIRED_CORE:
        a=names.get(n)
        if (not a or a.get("state")!="uploaded" or not 0<a.get("size",0)<2*1024**3
                or not re.fullmatch(r"sha256:[0-9a-f]{64}",a.get("digest") or "")):
            raise RuntimeError("Missing or corrupt core asset: "+n)
    return release


def already_complete(release: dict, platform: str) -> bool:
    """Never re-download/alter a verified published platform on repeated events.

    Both an owner issue and the late macOS Intel workflow_run may trigger this
    publisher. Rebuilding the tiny Debian .deb changes creation metadata and
    would otherwise make a needless second publication report a hash conflict.
    An incomplete upload is NOT considered complete and must be resumed.
    """
    if platform not in PLATFORMS:
        return False
    names = {a.get("name"): a for a in release.get("assets", [])}
    def healthy(name: str) -> bool:
        a = names.get(name)
        return bool(a and a.get("state") == "uploaded"
                    and isinstance(a.get("size"), int)
                    and 0 < a["size"] < 2 * 1024**3
                    and re.fullmatch(r"sha256:[0-9a-f]{64}",
                                     a.get("digest") or ""))
    if platform == "mac-intel":
        pair = "AudiobookQC-Mac-Intel-PREVIEW.dmg"
        return healthy(pair) and healthy(pair + ".sha256")
    archive = PLATFORMS[platform][2]
    base = archive.removesuffix(".tar.gz")
    parts = sorted(n for n in names
                   if isinstance(n, str) and
                   re.fullmatch(re.escape(archive) + r"\.part[0-9]{2}", n))
    if not parts or len(parts) > 40:
        return False
    expected = [archive + f".part{i:02d}" for i in range(1,len(parts)+1)]
    if parts != expected:
        return False
    primary = parts + [base + "-INSTALL.sh", base + "-Setup.deb"]
    return all(healthy(n) and healthy(n + ".sha256") for n in primary)


def find_preview_run() -> int:
    global PREVIEW_RUN
    if PREVIEW_RUN:
        return PREVIEW_RUN
    # Either the verified core publisher or the preview may finish last.
    # Discover an EXACT-SHA successful preview, never reuse Beta 2 artifacts.
    recent=api("actions/workflows/platform-matrix-preview.yml/runs"
               "?branch=main&status=success&per_page=30")
    matches=[r for r in recent.get("workflow_runs",[])
             if r.get("head_sha")==RELEASE_SHA
             and r.get("head_branch")=="main"
             and r.get("conclusion")=="success"]
    if not matches:
        print("PREVIEW_NOT_FINISHED_FOR_THIS_SOURCE",RELEASE_SHA[:12],flush=True)
        return 0
    PREVIEW_RUN=int(matches[0]["id"])
    return PREVIEW_RUN


def verify_preview(platform: str) -> bool:
    job_name=PLATFORMS[platform][0]
    if not find_preview_run():
        return False
    run=api(f"actions/runs/{PREVIEW_RUN}")
    if run.get("head_sha")!=RELEASE_SHA:
        raise RuntimeError("Preview does not match public release binary source")
    jobs=api(f"actions/runs/{PREVIEW_RUN}/jobs?per_page=100").get("jobs",[])
    chosen=[job for job in jobs if job.get("name")==job_name]
    if len(chosen)!=1:
        raise RuntimeError("Preview job was not uniquely identified: "+job_name)
    j=chosen[0]
    if j.get("conclusion")!="success":
        print("PLATFORM_NOT_VERIFIED_SKIP",platform,j.get("status"),j.get("conclusion"),flush=True)
        return False
    artifacts=api(f"actions/runs/{PREVIEW_RUN}/artifacts?per_page=100").get("artifacts",[])
    name=PLATFORMS[platform][1]
    matches=[a for a in artifacts if a.get("name")==name and not a.get("expired")]
    if len(matches)!=1:
        raise RuntimeError("Passed preview has no unique downloadable artifact: "+name)
    return True


def verify_asset(path: Path):
    path=Path(path)
    side=path.with_name(path.name+".sha256")
    if not path.is_file() or not side.is_file():
        raise FileNotFoundError("Tested build asset or checksum missing: "+str(path))
    expected=hash_of(path)+"  "+path.name+"\n"
    if side.read_text(encoding="ascii")!=expected:
        raise RuntimeError("Original native CI SHA256 does not match: "+path.name)
    if not 0<path.stat().st_size<2**31 and not path.name.endswith(".tar.gz"):
        raise RuntimeError("Invalid asset size")
    return side


def create_linux_launcher(installer: Path, binary_tar: Path, tag: str):
    """Add a menu entry while keeping the underlying tested program unchanged."""
    from scripts.release_chunks import sidecar
    old=installer.read_text(encoding="utf-8")
    marker='echo "AudiobookQC installed in ~/.local/opt/AudiobookQC"'
    if old.count(marker)!=1:
        raise RuntimeError("Unexpected Linux installer format")
    # Release-specific marker makes .deb upgrades re-download instead of
    # silently running a previous version from an old local app folder.
    signature=tag+":"+hash_of(binary_tar)
    lines=[
        'printf "%s\\n" "'+signature+'" > "$HOME/.local/opt/AudiobookQC/.aqc-release-id"',
        'mkdir -p "$HOME/.local/share/applications"',
        'cat > "$HOME/.local/share/applications/audiobookqc-preview.desktop" <<DESKTOP',
        '[Desktop Entry]',
        'Type=Application',
        'Name=AudiobookQC',
        'Comment=Локальная проверка озвучки аудиокниг',
        'Exec="$HOME/.local/opt/AudiobookQC/AudiobookQC"',
        'Terminal=false',
        'Categories=AudioVideo;Audio;',
        'DESKTOP',
        'chmod 644 "$HOME/.local/share/applications/audiobookqc-preview.desktop"',
        'command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$HOME/.local/share/applications" || true',
        'echo "AudiobookQC: теперь запускайте приложение из меню программ."',
    ]
    installer.write_text(old.replace(marker,marker+"\n"+"\n".join(lines)),
                         encoding="utf-8")
    if os.name != "nt":
        sh("bash","-n",installer)
    sidecar(installer)
    return signature


def create_deb(installer: Path, platform: str, signature: str) -> tuple[Path,Path]:
    """Tiny Debian/Ubuntu GUI-installable bootstrap package (models not bundled).

    Install once from the Software Center. At first launch the same checksummed
    GitHub Linux installer downloads the verified multi-part offline app
    without root privileges, then launches AudiobookQC.
    """
    from scripts.release_chunks import sidecar
    arch=PLATFORMS[platform][3]
    assert arch in ("amd64","arm64")
    root=installer.parent/("deb-"+arch)
    control=root/"DEBIAN/control"
    control.parent.mkdir(parents=True,exist_ok=True)
    control.write_text(
        "Package: audiobookqc-preview\n"
        f"Version: 2.0.0~beta{TAG.rsplit('.',1)[-1]}\n"
        "Section: sound\n"
        "Priority: optional\n"
        f"Architecture: {arch}\n"
        "Maintainer: AudiobookQC <noreply@github.com>\n"
        "Depends: bash, curl, coreutils, tar, ca-certificates\n"
        "Description: AudiobookQC offline audiobook narration verification\n"
        " First-run downloader verifies the official release SHA256.\n",
        encoding="utf-8")
    exe=root/"usr/bin/audiobookqc-preview"
    exe.parent.mkdir(parents=True,exist_ok=True)
    installer_digest=hash_of(installer)
    script=f"""#!/usr/bin/env bash
set -euo pipefail
folder="$HOME/.local/opt/AudiobookQC"
marker="$folder/.aqc-release-id"
expected="{signature}"
if [[ ! -x "$folder/AudiobookQC" ]] || [[ ! -f "$marker" ]] || [[ "$(cat "$marker")" != "$expected" ]]; then
  echo "AudiobookQC: проверенная загрузка приложения при первом запуске (~3 ГБ)."
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  url="https://github.com/{REPO}/releases/download/{TAG}/{installer.name}"
  curl --fail --location --retry 3 --connect-timeout 30 -o "$tmp/install.sh" "$url"
  printf '%s  %s\\n' "{installer_digest}" "$tmp/install.sh" | sha256sum -c --status || {{
    echo "Проверка безопасности загрузки не пройдена" >&2
    read -r -p "Нажмите Enter, чтобы закрыть..." || true
    exit 1
  }}
  bash "$tmp/install.sh" || {{
    echo "Не удалось установить приложение" >&2
    read -r -p "Нажмите Enter, чтобы закрыть..." || true
    exit 1
  }}
fi
exec "$folder/AudiobookQC" "$@"
"""
    exe.write_text(script,encoding="utf-8")
    exe.chmod(0o755)
    if os.name != "nt":
        sh("bash","-n",exe)
    desktop=root/"usr/share/applications/audiobookqc-preview.desktop"
    desktop.parent.mkdir(parents=True,exist_ok=True)
    desktop.write_text(
        f"[Desktop Entry]\nType=Application\nName=AudiobookQC (Beta {TAG.rsplit('.',1)[-1]})\n"
        "Comment=Проверка озвучки аудиокниг; первая загрузка занимает несколько минут\n"
        "Exec=/usr/bin/audiobookqc-preview\nIcon=multimedia-player\n"
        "Terminal=true\nCategories=AudioVideo;Audio;\nStartupNotify=true\n",
        encoding="utf-8")
    deb=installer.parent/f"AudiobookQC-Linux-{PLATFORMS[platform][2].split('-')[2]}-PREVIEW-Setup.deb"
    sh("dpkg-deb","--build","--root-owner-group",root,deb,timeout=300)
    sh("dpkg-deb","--info",deb)
    assert 0<deb.stat().st_size<2**31
    return deb,sidecar(deb)


def upload(repo_release: dict, files: list[Path]):
    if not files:
        return
    from scripts.release_draft_api import upload_file,cli_api,validate_release
    current=repo_release
    for p in files:
        upload_file(REPO,current,p)
        current=cli_api(f"repos/{REPO}/releases/{current['id']}")
        validate_release(current,TAG,RELEASE_SHA)
        if current.get("draft"):
            raise RuntimeError("Unexpected release draft state after publishing preview")


def publish(platform: str):
    if platform not in PLATFORMS:
        raise ValueError("Invalid preview platform")
    try:
        verified=verified_release()
    except RuntimeError as err:
        # A preview can finish before the core publisher exposes its draft.
        # This is expected, not a red/false-success release publication.
        if "404" in str(err) or "Not Found" in str(err):
            print("CORE_RELEASE_NOT_YET_PUBLIC_SKIP",TAG,flush=True)
            return "not-ready"
        raise
    if already_complete(verified,platform):
        print("AQC_OPTIONAL_PLATFORM_ALREADY_PUBLIC",platform,flush=True)
        return "already-published"
    if not verify_preview(platform):
        return "not-ready"
    artifact=PLATFORMS[platform][1]
    name=PLATFORMS[platform][2]
    with tempfile.TemporaryDirectory(prefix="aqc-tested-preview-") as directory:
        folder=Path(directory)
        space=sh("df","-Pk",folder)
        print("PREVIEW_FREE_SPACE",space[-250:],flush=True)
        sh("gh","run","download",str(PREVIEW_RUN),"-R",REPO,
           "-n",artifact,"-D",folder,timeout=2400)
        orig=folder/name
        side=verify_asset(orig)
        files=[]
        if platform.startswith("linux-"):
            from scripts.release_chunks import prepare
            generated=prepare(orig,TAG,REPO)
            installer=next(p for p in generated if p.name.endswith("-INSTALL.sh"))
            signature=create_linux_launcher(installer,orig,TAG)
            deb,debside=create_deb(installer,platform,signature)
            files=list(generated)+[deb,debside]
        else:
            files=[orig,side]
        # Check public core still intact before any upload, not just at start.
        verified=verified_release()
        upload(verified,files)
        latest=verified_release()
        names={a["name"] for a in latest.get("assets",[])}
        if not {p.name for p in files}.issubset(names):
            raise RuntimeError("GitHub release is missing uploaded preview files")
    print("AQC_OPTIONAL_PLATFORM_PUBLISHED_AND_HASHED",platform,len(files),flush=True)
    return "published"


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--platform",required=True,choices=sorted(PLATFORMS))
    args=parser.parse_args()
    publish(args.platform)
