"""Verify the published release tag is taken from the Windows installer.

One authoritative version: RELEASE_TAG in scripts/build_installer.py.
GitHub Actions must resolve the tag from this exact source at release time,
not carry a second hardcoded version that can silently get out of sync.

Does not import heavy packages, require network access, or contact GitHub.
"""
from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
TAG_EXPRESSION = '${{ steps.release_version.outputs.tag }}'


def check(root: Path = ROOT) -> str:
    installer = root / 'scripts/build_installer.py'
    workflow = root / '.github/workflows/build.yml'
    if not installer.is_file() or not workflow.is_file():
        raise FileNotFoundError('Missing installer script or .github/workflows/build.yml; check hidden .github folder on upload')
    source = ast.parse(installer.read_text(encoding='utf-8'))
    tags = [ast.literal_eval(node.value) for node in source.body
            if isinstance(node, ast.Assign)
            and any(isinstance(x, ast.Name) and x.id == 'RELEASE_TAG' for x in node.targets)]
    if len(tags) != 1 or not isinstance(tags[0], str) or not re.fullmatch(r'v\d+\.\d+\.\d+(?:-[a-zA-Z0-9.]+)?', tags[0]):
        raise ValueError('Missing or invalid RELEASE_TAG in Windows installer')
    # The source default is retained for old release reproducibility. Fresh
    # CI runs supply a unique, source-commit-specific tag to both build and
    # publication jobs. Never silently publish a new installer as RC2.
    selected_tag = os.environ.get('AQC_RELEASE_TAG') or tags[0]
    if not re.fullmatch(r'v\d+\.\d+\.\d+(?:-[a-zA-Z0-9.]+)?', selected_tag):
        raise ValueError(f'Invalid AQC_RELEASE_TAG override: {selected_tag!r}')
    text = workflow.read_text(encoding='utf-8')
    if re.search(r'^\s+tag_name:', text, flags=re.M):
        raise ValueError('Core build must not publish incomplete releases')
    if '\n  release:' in text:
        raise ValueError('Core build must not contain a standalone release job')
    tags_in_build = re.findall(r'^\s+AQC_RELEASE_TAG:\s*(\S+)\s*$', text, flags=re.M)
    if tags_in_build != [tags[0]]:
        raise ValueError('Release tag in build must match the installer source')
    publisher = root / '.github/workflows/publish-all-platforms.yml'
    if not publisher.is_file():
        raise FileNotFoundError('Missing canonical all-platform publisher workflow')
    pub = publisher.read_text(encoding='utf-8')
    pub_tags = re.findall(r'^\s+AQC_RELEASE_TAG:\s*(\S+)\s*$', pub, flags=re.M)
    if (pub_tags != [tags[0]] or
            'AudiobookQC-Mac-Intel-PREVIEW.dmg' not in pub or
            'AQC-Linux-ARM64-PREVIEW' not in pub):
        raise ValueError('Canonical publisher must use the exact source tag and full OS matrix')
    print('AQC_RELEASE_CONTRACT_OK', selected_tag, flush=True)
    return selected_tag


def main() -> None:
    args = argparse.ArgumentParser(description='Audit release tag and optional GitHub Actions output')
    args.add_argument('--github-output', action='store_true', help='Write verified tag into GITHUB_OUTPUT for the release job')
    parsed = args.parse_args()
    tag = check()
    if parsed.github_output:
        out = os.environ.get('GITHUB_OUTPUT')
        if not out:
            raise RuntimeError('GITHUB_OUTPUT unavailable: only use --github-output in a GitHub Actions step')
        with Path(out).open('a', encoding='utf-8') as stream:
            stream.write(f'tag={tag}\n')


if __name__ == '__main__':
    main()
, pub, flags=re.M)
    if (pub_tags != [tags[0]] or
            'AudiobookQC-Mac-Intel-PREVIEW.dmg' not in pub or
            'AQC-Linux-ARM64-PREVIEW' not in pub):
        raise ValueError('Canonical publisher must use the exact source tag and full OS matrix')
    print('AQC_RELEASE_CONTRACT_OK', selected_tag, flush=True)
    return selected_tag


def main() -> None:
    args = argparse.ArgumentParser(description='Audit release tag and optional GitHub Actions output')
    args.add_argument('--github-output', action='store_true', help='Write verified tag into GITHUB_OUTPUT for the release job')
    parsed = args.parse_args()
    tag = check()
    if parsed.github_output:
        out = os.environ.get('GITHUB_OUTPUT')
        if not out:
            raise RuntimeError('GITHUB_OUTPUT unavailable: only use --github-output in a GitHub Actions step')
        with Path(out).open('a', encoding='utf-8') as stream:
            stream.write(f'tag={tag}\n')


if __name__ == '__main__':
    main()
