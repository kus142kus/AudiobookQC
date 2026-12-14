"""Build a tiny Debian/Ubuntu desktop bootstrapper for a hash-verified native release.

The installer contains NO speech models; first launch downloads release-pinned
chunks using the verified -INSTALL.sh and never executes unverified bytes.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import tempfile

from scripts.release_chunks import digest, sidecar, verify_existing


def make(source: Path, tag: str, repo: str, manifest: Path) -> tuple[Path, Path]:
    source = Path(source)
    if not re.fullmatch(r"AudiobookQC-Linux-(x64|ARM64)\.tar\.gz", source.name):
        raise ValueError("Expected stable Linux source archive")
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("Expected stable semantic release tag")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("Invalid repository")
    if not manifest.is_file():
        raise FileNotFoundError("Linux archive-part manifest missing")
    verify_existing(source)
    arch = "amd64" if "-x64." in source.name else "arm64"
    prefix = source.name.removesuffix(".tar.gz")
    installer = source.with_name(prefix + "-INSTALL.sh")
    check = installer.with_name(installer.name + ".sha256")
    if not installer.is_file() or not check.is_file():
        raise FileNotFoundError("Checksummed Linux shell installer missing")
    verify_existing(installer)
    installer_sha = digest(installer)
    signature = tag + ":" + digest(source)
    version = tag.removeprefix("v")
    with tempfile.TemporaryDirectory(prefix="aqc-linux-deb-") as directory:
        root = Path(directory)
        control = root / "DEBIAN/control"
        control.parent.mkdir(parents=True, exist_ok=True)
        control.write_text(
            "Package: audiobookqc\n"
            f"Version: {version}\n"
            "Section: sound\n"
            "Priority: optional\n"
            f"Architecture: {arch}\n"
            "Maintainer: AudiobookQC <noreply@github.com>\n"
            "Depends: bash, curl, coreutils, tar, ca-certificates\n"
            "Description: AudiobookQC local audiobook proofreading\n"
            " First launch downloads SHA256-verified offline models and application.\n",
            encoding="utf-8",
        )
        launcher = root / "usr/bin/audiobookqc"
        launcher.parent.mkdir(parents=True, exist_ok=True)
        launcher.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            'folder="$HOME/.local/opt/AudiobookQC"\n'
            'marker="$folder/.aqc-release-id"\n'
            f'expected="{signature}"\n'
            'if [[ ! -x "$folder/AudiobookQC" ]] || [[ ! -f "$marker" ]] || '
            '[[ "$(cat "$marker")" != "$expected" ]]; then\n'
            '  tmp="$(mktemp -d)"\n'
            '  trap \'rm -rf "$tmp"\' EXIT\n'
            f'  url="https://github.com/{repo}/releases/download/{tag}/{installer.name}"\n'
            '  echo "AudiobookQC: downloading verified offline desktop app and models (~3 GB)."\n'
            '  curl --fail --location --retry 3 --connect-timeout 30 -o "$tmp/install.sh" "$url"\n'
            f'  printf "%s  %s\\n" "{installer_sha}" "$tmp/install.sh" | sha256sum -c --status\n'
            '  bash "$tmp/install.sh"\n'
            '  mkdir -p "$folder"\n'
            '  printf "%s\\n" "$expected" > "$marker"\n'
            'fi\n'
            'exec "$folder/AudiobookQC" "$@"\n',
            encoding="utf-8",
        )
        launcher.chmod(0o755)
        subprocess.run(["bash", "-n", str(launcher)], check=True)
        desktop = root / "usr/share/applications/audiobookqc.desktop"
        desktop.parent.mkdir(parents=True, exist_ok=True)
        desktop.write_text(
            "[Desktop Entry]\nType=Application\nName=AudiobookQC\n"
            "Comment=Offline audiobook proofreading\n"
            "Exec=/usr/bin/audiobookqc\nIcon=multimedia-player\n"
            "Terminal=true\nCategories=AudioVideo;Audio;\nStartupNotify=true\n",
            encoding="utf-8",
        )
        package = source.with_name(prefix + "-Setup.deb")
        subprocess.run(
            ["dpkg-deb", "--build", "--root-owner-group", str(root), str(package)],
            check=True,
        )
        subprocess.run(["dpkg-deb", "--info", str(package)], check=True,
                       stdout=subprocess.DEVNULL)
    if not 0 < package.stat().st_size < 2 * 1024**3:
        raise ValueError("Invalid Debian package size")
    checksum = sidecar(package)
    with manifest.open("a", encoding="utf-8") as file:
        file.write(str(package) + "\n" + str(checksum) + "\n")
    print("AQC_STABLE_DEB_OK", arch, package.name, flush=True)
    return package, checksum


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    make(args.source, args.tag, args.repo, args.manifest)


if __name__ == "__main__":
    main()
