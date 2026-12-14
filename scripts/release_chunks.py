"""Prepare safe, checksum-pinned Linux GitHub Release parts.

GitHub Releases rejects a single asset >=2 GiB. Never alter the verified
original bundle; split its exact bytes and generate one simple setup script.
"""
from __future__ import annotations

import argparse
import hashlib
import posixpath
from pathlib import Path
import re
import tarfile


def digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b''):
            sha.update(chunk)
    return sha.hexdigest()


def sidecar(path: Path) -> Path:
    checksum = path.with_name(path.name + '.sha256')
    checksum.write_text(f'{digest(path)}  {path.name}\n', encoding='ascii')
    return checksum


def verify_existing(path: Path) -> None:
    checksum = path.with_name(path.name + '.sha256')
    data = checksum.read_text(encoding='ascii').strip().split()
    if len(data) != 2 or data[0] != digest(path) or data[1].lstrip('*') != path.name:
        raise ValueError(f'Original SHA256 mismatch: {path.name}')


def check_tar(path: Path) -> None:
    with tarfile.open(path, 'r:gz') as tar:
        seen_exe = False
        for member in tar:
            name = member.name
            while name.startswith('./'):
                name = name[2:]
            p = Path(name)
            if (not name or p.is_absolute() or '..' in p.parts
                    or p.parts[0] != 'AudiobookQC'):
                raise ValueError(f'Unsafe archive member: {member.name}')
            if member.issym() or member.islnk():
                # PyInstaller Linux bundles legitimately contain internal
                # symlinks. Allow those, but reject absolute/outside targets.
                target = (posixpath.normpath(posixpath.join(posixpath.dirname(name),
                          member.linkname)) if member.issym()
                          else posixpath.normpath(member.linkname))
                if not target.startswith('AudiobookQC/'):
                    raise ValueError(f'Unsafe link target: {member.name} -> {member.linkname}')
            if name == 'AudiobookQC/AudiobookQC' and member.isfile():
                seen_exe = True
        if not seen_exe:
            raise ValueError('Linux package has no frozen executable')


def prepare(source: Path, tag: str, repo: str, *,
            chunk_size: int = 1_500_000_000) -> list[Path]:
    source = Path(source)
    if not re.fullmatch(r'AudiobookQC-Linux-(?:x64|ARM64)(?:-PREVIEW)?\.tar\.gz', source.name):
        raise ValueError('Unexpected Linux preview filename')
    if not re.fullmatch(r'v[0-9A-Za-z._-]+', tag):
        raise ValueError('Unsafe release tag')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
        raise ValueError('Unsafe repository')
    if not (0 < chunk_size < 2 * 1024**3):
        raise ValueError('Unsafe chunk size')
    verify_existing(source)
    check_tar(source)
    results = []
    with source.open('rb') as inp:
        for number in range(1, 200):
            part = source.with_name(f'{source.name}.part{number:02d}')
            remaining = chunk_size
            with part.open('wb') as out:
                while remaining:
                    data = inp.read(min(8 * 1024 * 1024, remaining))
                    if not data:
                        break
                    out.write(data)
                    remaining -= len(data)
            if part.stat().st_size == 0:
                part.unlink()
                break
            results.extend((part, sidecar(part)))
        else:
            raise ValueError('Unexpected number of archive chunks')
    if not results:
        raise ValueError('Empty preview archive')
    names = [p for p in results if not p.name.endswith('.sha256')]
    base = f'https://github.com/{repo}/releases/download/{tag}'
    install = source.with_name(source.name.replace('.tar.gz', '-INSTALL.sh'))
    lines = [
        '#!/usr/bin/env bash',
        'set -euo pipefail',
        '# AudiobookQC: one installer, checksum verification for every downloaded part.',
        'for utility in curl sha256sum tar; do command -v "$utility" >/dev/null || '
            '{ echo "Missing required utility: $utility" >&2; exit 1; }; done',
        'tmp="$(mktemp -d)"',
        'trap \'rm -rf "$tmp"\' EXIT',
        'cd "$tmp"',
    ]
    for part in names:
        lines.extend((
            f'curl --fail --location --retry 3 -o "{part.name}" "{base}/{part.name}"',
            f'printf "%s  %s\\n" "{digest(part)}" "{part.name}" | sha256sum -c --status',
        ))
    lines.extend((
        'cat ' + ' '.join(f'"{p.name}"' for p in names) + f' > "{source.name}"',
        f'printf "%s  %s\\n" "{digest(source)}" "{source.name}" | sha256sum -c --status',
        'mkdir -p "$HOME/.local/opt"',
        f'tar -xzf "{source.name}" -C "$HOME/.local/opt"',
        'test -x "$HOME/.local/opt/AudiobookQC/AudiobookQC" '
            '|| { echo "Executable is missing" >&2; exit 1; }',
        'echo "AudiobookQC installed in ~/.local/opt/AudiobookQC"',
    ))
    install.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    install.chmod(0o755)
    results.extend((install, sidecar(install)))
    return results


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--source', required=True, type=Path)
    ap.add_argument('--tag', required=True)
    ap.add_argument('--repo', required=True)
    ap.add_argument('--manifest', required=True, type=Path)
    opts = ap.parse_args()
    files = prepare(opts.source, opts.tag, opts.repo)
    opts.manifest.write_text('\n'.join(str(p) for p in files) + '\n', encoding='utf-8')
    print('LINUX_RELEASE_PARTS_OK', len(files), opts.manifest)


if __name__ == '__main__':
    main()
