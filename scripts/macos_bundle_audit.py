"""Verify a macOS .app advertises and contains *actual* Apple Silicon binaries.

This runs on the Mac CI runner after packaging; does not sign/notarize the app.
Checks Python extension libraries and framework executables, not just .dylib.
"""
from __future__ import annotations
import plistlib
import re
from pathlib import Path
import subprocess
import sys


def candidate_binaries(app: Path, executable: Path):
    found = {executable}
    for pattern in ('*.dylib', '*.so'):
        found.update(app.rglob(pattern))
    # Python 3.11 / Qt / native frameworks can contain extensionless Mach-O
    # binaries in Name.framework/Name, which *.dylib scanning would miss.
    for folder in app.rglob('*.framework'):
        found.add(folder / folder.name.removesuffix('.framework'))
        found.add(folder / 'Versions' / 'Current' / folder.name.removesuffix('.framework'))
    return sorted(f for f in found if f.is_file() and not f.is_symlink())



# The father has an Apple Silicon M4, but the latest host image may run
# macOS 26.  A program *built* on 26 is not automatically runnable on 15.
# Fail the release if any bundled arm64 binary raises its deployment minimum
# above macOS 15.0 (the OS originally shipped with M4 Macs).
MAX_SUPPORTED_MINIMUM = (15, 0)


def _version_tuple(raw: str) -> tuple[int, int]:
    parts = str(raw).split(".")
    if len(parts) < 1 or len(parts) > 3 or not all(p.isdigit() for p in parts):
        raise ValueError(f"Unknown macOS deployment target: {raw!r}")
    return int(parts[0]), int(parts[1]) if len(parts) > 1 else 0


def _min_deployment_versions(otool_output: str) -> list[tuple[int, int]]:
    """Parse LC_BUILD_VERSION or legacy LC_VERSION_MIN_MACOSX load commands."""
    found = []
    for block in re.split(r"(?m)^\\s*Load command \\d+\\s*$", otool_output):
        if re.search(r"\\bcmd\\s+LC_BUILD_VERSION\\b", block):
            match = re.search(r"\\bminos\\s+(\\d+(?:\\.\\d+){0,2})\\b", block)
        elif re.search(r"\\bcmd\\s+LC_VERSION_MIN_MACOSX\\b", block):
            match = re.search(r"\\bversion\\s+(\\d+(?:\\.\\d+){0,2})\\b", block)
        else:
            continue
        if not match:
            raise RuntimeError("Unable to read macOS min version from Mach-O load command")
        found.append(_version_tuple(match.group(1)))
    return found


def _require_macos15_compatibility(file: Path, arch: str) -> None:
    result = subprocess.run(["otool", "-arch", arch, "-l", str(file)],
                            text=True, capture_output=True, check=True, timeout=40)
    versions = _min_deployment_versions(result.stdout)
    if not versions:
        raise RuntimeError(f"No macOS deployment command in bundled binary: {file}")
    for minimum in versions:
        if minimum > MAX_SUPPORTED_MINIMUM:
            raise RuntimeError(f"Mac M4 compatibility failure: {file} requires "
                               f"macOS {minimum[0]}.{minimum[1]}, not macOS 15.0")



def audit(app: Path):
    app = Path(app)
    if not app.is_dir() or app.suffix != '.app':
        raise FileNotFoundError(f'Нет macOS APP: {app}')
    plistpath = app / 'Contents' / 'Info.plist'
    data = plistlib.loads(plistpath.read_bytes())
    advertised_minimum = data.get("LSMinimumSystemVersion")
    if advertised_minimum is not None and _version_tuple(advertised_minimum) > MAX_SUPPORTED_MINIMUM:
        raise RuntimeError(f"Mac bundle requires macOS {advertised_minimum}, not 15.0")
    name = data.get('CFBundleExecutable')
    if not name or '..' in name or '/' in name or '\\' in name:
        raise ValueError('Неверный CFBundleExecutable')
    executable = app / 'Contents' / 'MacOS' / name
    if not executable.is_file():
        raise FileNotFoundError(f'Отсутствует главный исполняемый файл: {executable}')
    checked = 0
    for file in candidate_binaries(app, executable):
        info = subprocess.run(['file', str(file)], text=True,
                              capture_output=True, check=True).stdout
        if 'Mach-O' not in info:
            continue
        archs = subprocess.run(['lipo', '-archs', str(file)], text=True,
                              capture_output=True, check=True).stdout.split()
        if not {'arm64', 'arm64e'}.intersection(archs):
            raise RuntimeError(f'Нет arm64 кода: {file.relative_to(app)} — {archs}')
        _require_macos15_compatibility(file, "arm64" if "arm64" in archs else "arm64e")
        checked += 1
    if checked == 0:
        raise RuntimeError('Не найдено ни одного Mach-O файла')
    print(f'AUDIOBOOK_QC_MAC_ARM64_BUNDLE_OK: {checked} binaries, executable {name}; MacOS deployment <= 15.0', flush=True)

if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python scripts/macos_bundle_audit.py dist/AudiobookQC.app')
    audit(Path(sys.argv[1]))
