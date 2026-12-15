"""Exercise release automation for old, unfinished and completed source pairs.

Offline fake-gh integration: no tokens, network, large artifacts or user files.
"""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github/workflows/publish-all-platforms.yml'
SOURCE = '0123456789abcdef0123456789abcdef01234567'
OLDER = 'eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee'


def resolve_script():
    yaml_doc = yaml.load(WORKFLOW.read_text(encoding='utf-8'), Loader=yaml.BaseLoader)
    job = yaml_doc['jobs']['resolve']
    step = next(s for s in job['steps'] if s.get('id') == 'pair')
    code = step['run']
    return code.split("python - <<'PY'\n", 1)[1].rsplit('\nPY', 1)[0]


FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
args=sys.argv[1:]
assert args[0]=='api',args
url=args[1]
main=os.environ['FAKE_MAIN_SHA']
requested=os.environ['REQUEST_SHA']
case=os.environ['FAKE_CASE']
if url.endswith('/commits/main'):
    result={'sha':main}
elif url.endswith('/releases/tags/v2.0.0'):
    if case=='published':
        result={'tag_name':'v2.0.0','draft':False,'prerelease':False,
                'target_commitish':requested}
    else:
        print('HTTP 404 Not Found',file=sys.stderr)
        sys.exit(1)
elif 'actions/workflows/' in url and 'status=success' in url:
    workflow='build.yml' if '/build.yml/' in url else 'platform-matrix-preview.yml'
    if case=='matched':
        result={'workflow_runs':[{'id':41 if workflow=='build.yml' else 42,
                'head_sha':requested,'head_branch':'main','conclusion':'success'}]}
    else:
        result={'workflow_runs':[]}
elif url.endswith('/actions/runs/41/artifacts?per_page=100'):
    result={'artifacts':[{'name':x,'expired':False} for x in
       ('AQC-Setup','AQC-Model','AQC-Mac-M4')]}
elif url.endswith('/actions/runs/42/artifacts?per_page=100'):
    result={'artifacts':[{'name':x,'expired':False} for x in
       ('AQC-Linux-x64-PREVIEW','AQC-Linux-ARM64-PREVIEW',
        'AQC-Mac-Intel-PREVIEW')]}
else:
    raise RuntimeError('Unexpected mocked GitHub call: '+url)
print(json.dumps(result))
"""


class AutomaticReleaseRaceTests(unittest.TestCase):
    def execute(self, *, request, main, case):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gh = root / 'gh'
            gh.write_text(FAKE_GH, encoding='utf-8')
            gh.chmod(0o755)
            output = root / 'github_output'
            summary = root / 'summary'
            env = dict(os.environ, PATH=str(root)+os.pathsep+os.environ.get('PATH',''),
                       GH_REPO='kus142kus/AudiobookQC',
                       REQUEST_SHA=request, AUTO_MODE='true',
                       FAKE_MAIN_SHA=main, FAKE_CASE=case,
                       GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(summary))
            # On Windows, subprocess.resolve('gh') finds GitHub's installed
            # gh.exe, not a mock script named "gh" on PATH. Intercept inside
            # the child process and invoke the fixture using Python directly
            # on Windows, Linux and macOS. No GitHub token/network is needed.
            source = resolve_script()
            bootstrap = (
                "import subprocess, sys\n"
                "original_run = subprocess.run\n"
                f"mock_gh = {str(gh)!r}\n"
                "def injected_run(command, *args, **kwargs):\n"
                "    if isinstance(command, (list, tuple)) and command and command[0] == 'gh':\n"
                "        command = [sys.executable, mock_gh, *command[1:]]\n"
                "    return original_run(command, *args, **kwargs)\n"
                "subprocess.run = injected_run\n"
                f"exec(compile({source!r}, '<release-resolver>', 'exec'))\n"
            )
            result = subprocess.run([sys.executable, '-c', bootstrap],
                                    env=env,capture_output=True,text=True,timeout=12)
            return result, output.read_text() if output.exists() else ''

    def test_prior_success_is_skipped_without_a_red_failure(self):
        proc, output = self.execute(request=OLDER, main=SOURCE, case='matched')
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertIn('RELEASE_SKIPPED:',proc.stdout)
        self.assertIn('old workflow SHA',proc.stdout)
        self.assertEqual(output,'')

    def test_first_complete_platform_waits_without_failure(self):
        proc, output = self.execute(request=SOURCE, main=SOURCE, case='pending')
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertIn('waiting for both successful',proc.stdout)
        self.assertEqual(output,'')

    def test_second_complete_platform_publishes_only_same_sha_pair(self):
        proc, output = self.execute(request=SOURCE, main=SOURCE, case='matched')
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertIn('RELEASE_SOURCE_OK',proc.stdout)
        self.assertIn('source_sha='+SOURCE,output)
        self.assertIn('core_run_id=41',output)
        self.assertIn('preview_run_id=42',output)

    def test_published_stable_tag_is_immutable_on_new_main_commit(self):
        proc, output=self.execute(request=SOURCE,main=SOURCE,case='published')
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertIn('already public',proc.stdout)
        self.assertIn('bump RELEASE_TAG',proc.stdout)
        self.assertEqual(output,'')

    def test_publisher_runs_automatically_after_both_verified_build_types(self):
        doc=yaml.load(WORKFLOW.read_text(encoding='utf-8'), Loader=yaml.BaseLoader)
        self.assertIn('workflow_dispatch',doc['on'])
        self.assertIn('workflow_run',doc['on'])
        self.assertIn('AudiobookQC — build Windows and Apple Silicon', doc['on']['workflow_run']['workflows'])
        self.assertIn('Audiobook QC - additional platforms PREVIEW', doc['on']['workflow_run']['workflows'])
        for job in ('draft','upload','publish'):
            self.assertEqual(doc['jobs'][job]['if'],
                             "needs.resolve.outputs.source_sha != ''")


if __name__ == '__main__':
    unittest.main()
