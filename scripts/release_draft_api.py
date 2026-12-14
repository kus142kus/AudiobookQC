"""Safe GitHub Release REST client; drafts are addressed by numeric ID.

GitHub CLI 'gh release view TAG' may return HTTP 404 for a draft even when
'gh api repos/OWNER/REPO/releases/ID' returns that same draft. Never attempt
large transfers through the user's computer. This module runs in Actions.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import quote


CORE = ('AQC-Setup.exe', 'AQC-Model.zip', 'AudiobookQC-Mac.dmg')
REPO_RE = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')
TAG_RE = re.compile(r'^v[0-9][A-Za-z0-9._-]{1,120}$')
SHA_RE = re.compile(r'^[a-f0-9]{40}


def sha256(path: Path) -> str:
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def validate_release(release: dict, tag: str, commit_sha: str) -> None:
    if (release.get('tag_name') != tag or release.get('target_commitish') != commit_sha
            or release.get('prerelease') is not is_prerelease(tag)):
        raise ValueError('Release tag/source SHA/prerelease mismatch')
    if not isinstance(release.get('id'), int):
        raise ValueError('Release has no numeric ID')
    if release.get('draft') not in (True, False):
        raise ValueError('Missing draft flag')


def asset_map(release: dict) -> dict:
    entries = release.get('assets', [])
    if not isinstance(entries, list):
        raise ValueError('Malformed asset metadata')
    out = {}
    for item in entries:
        name = item.get('name')
        if not isinstance(name, str) or name in out:
            raise ValueError('Duplicate/invalid release asset name')
        out[name] = item
    return out


def asset_verified(item: dict, name: str, expected_digest: str | None = None) -> bool:
    digest = item.get('digest')
    return (item.get('name') == name and item.get('state') == 'uploaded'
            and isinstance(item.get('size'), int)
            and 0 < item['size'] < 2 * 1024**3
            and isinstance(digest, str)
            and re.fullmatch(r'sha256:[a-f0-9]{64}', digest) is not None
            and (expected_digest is None or digest == 'sha256:' + expected_digest))


def verify_core(release: dict, local: Path | None = None,
                known: dict[str, str] | None = None) -> None:
    found = asset_map(release)
    for name in CORE:
        for item_name in (name, name + '.sha256'):
            info = found.get(item_name)
            if info is None:
                raise ValueError('Required core asset missing: ' + item_name)
            expected = known.get(item_name) if known else None
            if local:
                path = Path(local) / item_name
                if not path.is_file() or path.stat().st_size != info['size']:
                    raise ValueError('Source asset differs in size: ' + item_name)
                expected = sha256(path)
            if not asset_verified(info, item_name, expected):
                raise ValueError('Asset SHA256 not verified: ' + item_name)


def cli_api(endpoint: str, *, fields: list[str] | None = None,
            method: str | None = None) -> dict | list:
    cmd = ['gh', 'api']
    if method:
        cmd.extend(['-X', method])
    cmd.append(endpoint)
    for field in fields or ():
        # REST expects JSON booleans for draft/prerelease, not form strings.
        cmd.extend(['-F' if field in ('draft=true', 'draft=false',
                                      'prerelease=true', 'prerelease=false')
                    else '-f', field])
    p = subprocess.run(cmd, check=True, capture_output=True, text=True)
    return json.loads(p.stdout)


def get_release(repo: str, tag: str, commit_sha: str, *,
                create: bool = False, notes: str = '',
                release_id: int | None = None) -> dict:
    if not REPO_RE.fullmatch(repo) or not TAG_RE.fullmatch(tag) or not SHA_RE.fullmatch(commit_sha):
        raise ValueError('Invalid repo, tag or commit SHA')
    # A freshly created GitHub draft can be missing from BOTH tag lookup and
    # list-releases even while its numeric GET succeeds. Carry the numeric
    # ID from ensure through ALL upload/publish jobs; validate immutable tag
    # and source SHA after every lookup rather than trusting an integer alone.
    if release_id is not None:
        if type(release_id) is not int or release_id <= 0:
            raise ValueError('Invalid numeric release ID')
        release = cli_api(f'repos/{repo}/releases/{release_id}')
        validate_release(release, tag, commit_sha)
        return release
    # Discovery is a fallback for existing PUBLIC releases; newly-created
    # drafts must use their exact ID and never depend on list visibility.
    selected = []
    for attempt in range(7):
        releases = cli_api(f'repos/{repo}/releases?per_page=100')
        selected = [r for r in releases if r.get('tag_name') == tag]
        if len(selected) > 1:
            raise ValueError('Ambiguous release tag')
        if selected:
            break
        if create:
            break
        if attempt < 6:
            time.sleep(2)
    if selected:
        release = cli_api(f'repos/{repo}/releases/{selected[0]["id"]}')
    elif create:
        release = cli_api(f'repos/{repo}/releases', method='POST', fields=[
            'tag_name=' + tag, 'target_commitish=' + commit_sha,
            'name=' + ('AudiobookQC ' + tag + (' (test release)' if is_prerelease(tag) else ' — Windows, macOS, Linux')),
            'body=' + notes,
            'draft=true', 'prerelease=' + str(is_prerelease(tag)).lower()
        ])
    else:
        raise ValueError('Release does not exist after bounded retries: ' + tag)
    validate_release(release, tag, commit_sha)
    return release


def upload_file(repo: str, release: dict, path: Path) -> None:
    path = Path(path)
    name = path.name
    if not path.is_file() or not 0 < path.stat().st_size < 2*1024**3:
        raise ValueError('Missing or oversized asset: ' + name)
    existing = asset_map(release).get(name)
    if existing is not None:
        if not asset_verified(existing, name, sha256(path)) or existing['size'] != path.stat().st_size:
            raise ValueError('Existing release asset differs; refusing overwrite: ' + name)
        print('REUSE_VERIFIED_ASSET', name, flush=True)
        return
    if not release['draft'] and name in CORE + tuple(n + '.sha256' for n in CORE):
        raise ValueError('Never add/replace core files on a published release')
    token = os.environ.get('GH_TOKEN')
    if not token:
        raise ValueError('GH_TOKEN is required to upload from GitHub Actions')
    address = ('https://uploads.github.com/repos/' + repo +
               f'/releases/{release["id"]}/assets?name=' + quote(name, safe=''))
    cmd = ['curl','--fail-with-body','--show-error','--silent',
           '--retry','3','--connect-timeout','30',
           '-X','POST', '-H','Authorization: Bearer ' + token,
           '-H','Accept: application/vnd.github+json',
           '-H','Content-Type: application/octet-stream',
           # curl --data-binary @file loads the entire 1.5-2 GiB file into RAM
           # (OOM on GitHub runners). -T streams it from disk; -X POST keeps
           # the exact GitHub Release Asset API method rather than PUT.
           '--upload-file',str(path),address]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f'Asset upload failed: {name}: {p.stderr[-1000:]}')
    item = json.loads(p.stdout)
    if not asset_verified(item, name, sha256(path)):
        raise ValueError('GitHub returned an unverified asset for: '+name)
    print('UPLOADED_AND_VERIFIED', name, flush=True)


def publish_by_id(repo: str, release: dict, *, local: Path | None = None,
                  known: dict[str, str] | None = None) -> dict:
    validate_release(release, release['tag_name'], release['target_commitish'])
    fresh = cli_api(f'repos/{repo}/releases/{release["id"]}')
    validate_release(fresh, release['tag_name'], release['target_commitish'])
    verify_core(fresh, local=local, known=known)
    if fresh['draft'] is False:
        print('ALREADY_PUBLIC_AND_VERIFIED', fresh['tag_name'], flush=True)
        return fresh
    updated = cli_api(f'repos/{repo}/releases/{fresh["id"]}', method='PATCH',
                      fields=['draft=false', 'prerelease=' + str(is_prerelease(fresh['tag_name'])).lower()])
    validate_release(updated, release['tag_name'], release['target_commitish'])
    if updated['draft']:
        raise RuntimeError('Release remained a draft after API publication')
    print('PUBLIC_RELEASE_VERIFIED', updated['tag_name'], flush=True)
    return updated


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('find','ensure','upload','verify','publish'))
    parser.add_argument('--repo', default=os.environ.get('GITHUB_REPOSITORY'))
    parser.add_argument('--tag', required=True)
    parser.add_argument('--sha', required=True)
    parser.add_argument('--file', action='append', type=Path)
    parser.add_argument('--local', type=Path)
    parser.add_argument('--known', type=Path)
    parser.add_argument('--notes', default='')
    parser.add_argument('--release-id', type=int, default=None)
    parser.add_argument('--id-file', type=Path, default=None)
    args = parser.parse_args()
    known = json.loads(args.known.read_text()) if args.known else None
    release_id = args.release_id
    if args.id_file and args.id_file.exists():
        from_file = args.id_file.read_text(encoding='ascii').strip()
        if not re.fullmatch(r'[1-9][0-9]{0,18}', from_file):
            raise ValueError('Invalid cached release ID')
        if release_id is not None and release_id != int(from_file):
            raise ValueError('Conflicting numeric release IDs')
        release_id = int(from_file)
    release = get_release(args.repo,args.tag,args.sha,
                          create=args.action == 'ensure',notes=args.notes,
                          release_id=release_id)
    if args.id_file:
        args.id_file.parent.mkdir(parents=True, exist_ok=True)
        args.id_file.write_text(str(release['id'])+'\n',encoding='ascii')
    if args.action == 'upload':
        for path in args.file or []:
            upload_file(args.repo,release,path)
            release=cli_api(f'repos/{args.repo}/releases/{release["id"]}')
    elif args.action == 'verify':
        verify_core(release,local=args.local,known=known)
    elif args.action == 'publish':
        release=publish_by_id(args.repo,release,local=args.local,known=known)
    print('RELEASE_ID',release['id'],'DRAFT',release['draft'],flush=True)


if __name__ == '__main__':
    main()
)


def is_prerelease(tag: str) -> bool:
    return '-' in tag


def sha256(path: Path) -> str:
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def validate_release(release: dict, tag: str, commit_sha: str) -> None:
    if (release.get('tag_name') != tag or release.get('target_commitish') != commit_sha
            or release.get('prerelease') is not True):
        raise ValueError('Release tag/source SHA/prerelease mismatch')
    if not isinstance(release.get('id'), int):
        raise ValueError('Release has no numeric ID')
    if release.get('draft') not in (True, False):
        raise ValueError('Missing draft flag')


def asset_map(release: dict) -> dict:
    entries = release.get('assets', [])
    if not isinstance(entries, list):
        raise ValueError('Malformed asset metadata')
    out = {}
    for item in entries:
        name = item.get('name')
        if not isinstance(name, str) or name in out:
            raise ValueError('Duplicate/invalid release asset name')
        out[name] = item
    return out


def asset_verified(item: dict, name: str, expected_digest: str | None = None) -> bool:
    digest = item.get('digest')
    return (item.get('name') == name and item.get('state') == 'uploaded'
            and isinstance(item.get('size'), int)
            and 0 < item['size'] < 2 * 1024**3
            and isinstance(digest, str)
            and re.fullmatch(r'sha256:[a-f0-9]{64}', digest) is not None
            and (expected_digest is None or digest == 'sha256:' + expected_digest))


def verify_core(release: dict, local: Path | None = None,
                known: dict[str, str] | None = None) -> None:
    found = asset_map(release)
    for name in CORE:
        for item_name in (name, name + '.sha256'):
            info = found.get(item_name)
            if info is None:
                raise ValueError('Required core asset missing: ' + item_name)
            expected = known.get(item_name) if known else None
            if local:
                path = Path(local) / item_name
                if not path.is_file() or path.stat().st_size != info['size']:
                    raise ValueError('Source asset differs in size: ' + item_name)
                expected = sha256(path)
            if not asset_verified(info, item_name, expected):
                raise ValueError('Asset SHA256 not verified: ' + item_name)


def cli_api(endpoint: str, *, fields: list[str] | None = None,
            method: str | None = None) -> dict | list:
    cmd = ['gh', 'api']
    if method:
        cmd.extend(['-X', method])
    cmd.append(endpoint)
    for field in fields or ():
        # REST expects JSON booleans for draft/prerelease, not form strings.
        cmd.extend(['-F' if field in ('draft=true', 'draft=false',
                                      'prerelease=true', 'prerelease=false')
                    else '-f', field])
    p = subprocess.run(cmd, check=True, capture_output=True, text=True)
    return json.loads(p.stdout)


def get_release(repo: str, tag: str, commit_sha: str, *,
                create: bool = False, notes: str = '',
                release_id: int | None = None) -> dict:
    if not REPO_RE.fullmatch(repo) or not TAG_RE.fullmatch(tag) or not SHA_RE.fullmatch(commit_sha):
        raise ValueError('Invalid repo, tag or commit SHA')
    # A freshly created GitHub draft can be missing from BOTH tag lookup and
    # list-releases even while its numeric GET succeeds. Carry the numeric
    # ID from ensure through ALL upload/publish jobs; validate immutable tag
    # and source SHA after every lookup rather than trusting an integer alone.
    if release_id is not None:
        if type(release_id) is not int or release_id <= 0:
            raise ValueError('Invalid numeric release ID')
        release = cli_api(f'repos/{repo}/releases/{release_id}')
        validate_release(release, tag, commit_sha)
        return release
    # Discovery is a fallback for existing PUBLIC releases; newly-created
    # drafts must use their exact ID and never depend on list visibility.
    selected = []
    for attempt in range(7):
        releases = cli_api(f'repos/{repo}/releases?per_page=100')
        selected = [r for r in releases if r.get('tag_name') == tag]
        if len(selected) > 1:
            raise ValueError('Ambiguous release tag')
        if selected:
            break
        if create:
            break
        if attempt < 6:
            time.sleep(2)
    if selected:
        release = cli_api(f'repos/{repo}/releases/{selected[0]["id"]}')
    elif create:
        release = cli_api(f'repos/{repo}/releases', method='POST', fields=[
            'tag_name=' + tag, 'target_commitish=' + commit_sha,
            'name=' + ('AudiobookQC 2.0 Beta 4 — Mac (M1–M4) / Windows x64'
                      if tag == 'v2.0.0-beta.4' else 'AudiobookQC ' + tag + ' (test release)'),
            'body=' + notes,
            'draft=true', 'prerelease=true'
        ])
    else:
        raise ValueError('Release does not exist after bounded retries: ' + tag)
    validate_release(release, tag, commit_sha)
    return release


def upload_file(repo: str, release: dict, path: Path) -> None:
    path = Path(path)
    name = path.name
    if not path.is_file() or not 0 < path.stat().st_size < 2*1024**3:
        raise ValueError('Missing or oversized asset: ' + name)
    existing = asset_map(release).get(name)
    if existing is not None:
        if not asset_verified(existing, name, sha256(path)) or existing['size'] != path.stat().st_size:
            raise ValueError('Existing release asset differs; refusing overwrite: ' + name)
        print('REUSE_VERIFIED_ASSET', name, flush=True)
        return
    if not release['draft'] and name in CORE + tuple(n + '.sha256' for n in CORE):
        raise ValueError('Never add/replace core files on a published release')
    token = os.environ.get('GH_TOKEN')
    if not token:
        raise ValueError('GH_TOKEN is required to upload from GitHub Actions')
    address = ('https://uploads.github.com/repos/' + repo +
               f'/releases/{release["id"]}/assets?name=' + quote(name, safe=''))
    cmd = ['curl','--fail-with-body','--show-error','--silent',
           '--retry','3','--connect-timeout','30',
           '-X','POST', '-H','Authorization: Bearer ' + token,
           '-H','Accept: application/vnd.github+json',
           '-H','Content-Type: application/octet-stream',
           # curl --data-binary @file loads the entire 1.5-2 GiB file into RAM
           # (OOM on GitHub runners). -T streams it from disk; -X POST keeps
           # the exact GitHub Release Asset API method rather than PUT.
           '--upload-file',str(path),address]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f'Asset upload failed: {name}: {p.stderr[-1000:]}')
    item = json.loads(p.stdout)
    if not asset_verified(item, name, sha256(path)):
        raise ValueError('GitHub returned an unverified asset for: '+name)
    print('UPLOADED_AND_VERIFIED', name, flush=True)


def publish_by_id(repo: str, release: dict, *, local: Path | None = None,
                  known: dict[str, str] | None = None) -> dict:
    validate_release(release, release['tag_name'], release['target_commitish'])
    fresh = cli_api(f'repos/{repo}/releases/{release["id"]}')
    validate_release(fresh, release['tag_name'], release['target_commitish'])
    verify_core(fresh, local=local, known=known)
    if fresh['draft'] is False:
        print('ALREADY_PUBLIC_AND_VERIFIED', fresh['tag_name'], flush=True)
        return fresh
    updated = cli_api(f'repos/{repo}/releases/{fresh["id"]}', method='PATCH',
                      fields=['draft=false', 'prerelease=true'])
    validate_release(updated, release['tag_name'], release['target_commitish'])
    if updated['draft']:
        raise RuntimeError('Release remained a draft after API publication')
    print('PUBLIC_RELEASE_VERIFIED', updated['tag_name'], flush=True)
    return updated


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('find','ensure','upload','verify','publish'))
    parser.add_argument('--repo', default=os.environ.get('GITHUB_REPOSITORY'))
    parser.add_argument('--tag', required=True)
    parser.add_argument('--sha', required=True)
    parser.add_argument('--file', action='append', type=Path)
    parser.add_argument('--local', type=Path)
    parser.add_argument('--known', type=Path)
    parser.add_argument('--notes', default='')
    parser.add_argument('--release-id', type=int, default=None)
    parser.add_argument('--id-file', type=Path, default=None)
    args = parser.parse_args()
    known = json.loads(args.known.read_text()) if args.known else None
    release_id = args.release_id
    if args.id_file and args.id_file.exists():
        from_file = args.id_file.read_text(encoding='ascii').strip()
        if not re.fullmatch(r'[1-9][0-9]{0,18}', from_file):
            raise ValueError('Invalid cached release ID')
        if release_id is not None and release_id != int(from_file):
            raise ValueError('Conflicting numeric release IDs')
        release_id = int(from_file)
    release = get_release(args.repo,args.tag,args.sha,
                          create=args.action == 'ensure',notes=args.notes,
                          release_id=release_id)
    if args.id_file:
        args.id_file.parent.mkdir(parents=True, exist_ok=True)
        args.id_file.write_text(str(release['id'])+'\n',encoding='ascii')
    if args.action == 'upload':
        for path in args.file or []:
            upload_file(args.repo,release,path)
            release=cli_api(f'repos/{args.repo}/releases/{release["id"]}')
    elif args.action == 'verify':
        verify_core(release,local=args.local,known=known)
    elif args.action == 'publish':
        release=publish_by_id(args.repo,release,local=args.local,known=known)
    print('RELEASE_ID',release['id'],'DRAFT',release['draft'],flush=True)


if __name__ == '__main__':
    main()
