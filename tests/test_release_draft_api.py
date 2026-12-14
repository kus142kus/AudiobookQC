"""Regression: GitHub drafts must be located by release ID, not REST /tags/URL."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import release_draft_api as api

SHA = 'f1ee88d1899b0c050eb09ee2b511507c790c9e6e'
TAG = 'v1.1.0-rc.' + SHA
REPO = 'kus142kus/AudiobookQC'


def sample(draft=True):
    return {'id': 42, 'tag_name': TAG, 'target_commitish': SHA,
            'draft': draft, 'prerelease': True, 'assets': []}


class DraftRESTTests(unittest.TestCase):
    def test_stable_tag_is_not_prerelease(self):
        self.assertFalse(api.is_prerelease('v2.0.0'))
        self.assertTrue(api.is_prerelease('v2.0.0-beta.15'))
        stable={**sample(), 'tag_name':'v2.0.0','prerelease':False}
        api.validate_release(stable,'v2.0.0',SHA)
        with self.assertRaisesRegex(ValueError,'mismatch'):
            api.validate_release({**stable,'prerelease':True},'v2.0.0',SHA)

    def test_find_draft_via_list_and_id_without_tag_lookup(self):
        calls = []
        def fake(endpoint, **kwargs):
            calls.append(endpoint)
            if endpoint.endswith('/releases?per_page=100'):
                return [sample()]
            if endpoint.endswith('/releases/42'):
                return sample()
            raise AssertionError('Forbidden endpoint: '+endpoint)
        with patch.object(api,'cli_api',side_effect=fake):
            actual = api.get_release(REPO,TAG,SHA)
        self.assertEqual(actual['id'],42)
        self.assertNotIn('/releases/tags/',str(calls))

    def test_fresh_draft_invisible_in_release_list_is_found_by_numeric_id(self):
        # Actual GitHub regression, 2026-12-02: ensure created draft
        # 466608049, immediately after which GET /releases?per_page=100
        # did NOT include the draft even after bounded retries. Numeric GET
        # worked. All subsequent operations must use the created ID.
        calls=[]
        def fake(endpoint, *, fields=None, method=None):
            calls.append((endpoint,method))
            if endpoint.endswith('/releases?per_page=100'):
                return []  # draft invisible even to the authenticated caller
            if endpoint.endswith('/releases') and method=='POST':
                return sample()
            if endpoint.endswith('/releases/42'):
                return sample()
            raise AssertionError('Unexpected URL: '+endpoint)
        with patch.object(api,'cli_api',side_effect=fake):
            created=api.get_release(REPO,TAG,SHA,create=True)
            fetched=api.get_release(REPO,TAG,SHA,release_id=created['id'])
        self.assertEqual(fetched['id'],42)
        self.assertEqual(sum('releases?per_page' in p for p,_ in calls),1)
        self.assertIn(('repos/'+REPO+'/releases/42',None),calls)

    def test_numeric_id_never_accepts_another_tag_or_source_commit(self):
        with patch.object(api,'cli_api',return_value=sample()):
            with self.assertRaisesRegex(ValueError,'mismatch'):
                api.get_release(REPO,'v2.0.0-beta.'+SHA,SHA,release_id=42)
            with self.assertRaisesRegex(ValueError,'mismatch'):
                api.get_release(REPO,TAG,'e'*40,release_id=42)
            for value in (0,-1,'42',True):
                with self.assertRaisesRegex(ValueError,'Invalid numeric'):
                    api.get_release(REPO,TAG,SHA,release_id=value)

    def test_cli_writes_numeric_id_file_then_reads_it_without_list_lookup(self):
        import sys
        calls=[]
        def fake(endpoint, *, fields=None, method=None):
            calls.append(endpoint)
            if endpoint.endswith('/releases?per_page=100'): return []
            if endpoint.endswith('/releases') and method=='POST': return sample()
            if endpoint.endswith('/releases/42'): return sample()
            raise AssertionError(endpoint)
        with tempfile.TemporaryDirectory() as td, patch.object(api,'cli_api',side_effect=fake):
            id_file=Path(td)/'id.txt'
            base=['tool','ensure','--repo',REPO,'--tag',TAG,'--sha',SHA,'--id-file',str(id_file)]
            with patch.object(sys,'argv',base): api.main()
            self.assertEqual(id_file.read_text(),'42\n')
            with patch.object(sys,'argv',[*base[:1],'find',*base[2:]]): api.main()
            self.assertEqual(sum('releases?per_page' in p for p in calls),1)
            id_file.write_text('other release')
            with patch.object(sys,'argv',[*base[:1],'find',*base[2:]]):
                with self.assertRaisesRegex(ValueError,'Invalid cached release ID'):
                    api.main()

    def test_existing_asset_must_match_server_sha_and_size(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            assets = []
            for name in api.CORE:
                payload = (name+'-real-content').encode()
                sidecar=(hashlib.sha256(payload).hexdigest()+'  '+name+'\n').encode()
                for fn, data in ((name,payload),(name+'.sha256',sidecar)):
                    (root/fn).write_bytes(data)
                    assets.append({'name':fn,'size':len(data),
                                   'state':'uploaded',
                                   'digest':'sha256:'+hashlib.sha256(data).hexdigest()})
            release=sample()
            release['assets']=assets
            api.verify_core(release,local=root)
            assets[0]['digest']='sha256:'+'0'*64
            with self.assertRaisesRegex(ValueError,'SHA256'):
                api.verify_core(release,local=root)

    def test_preexisting_draft_published_by_id_without_tag_url(self):
        release=sample()
        assets=[]
        for name in api.CORE:
            for fn in (name,name+'.sha256'):
                assets.append({'name':fn,'size':4,'state':'uploaded',
                               'digest':'sha256:'+'a'*64})
        release['assets']=assets
        published=dict(release,draft=False)
        calls=[]
        def fake(endpoint, *, fields=None, method=None):
            calls.append((endpoint,fields,method))
            if endpoint.endswith('/releases/42') and method=='PATCH':
                self.assertIn('draft=false',fields)
                return published
            if endpoint.endswith('/releases/42'):
                return release
            raise AssertionError(endpoint)
        with patch.object(api,'cli_api',side_effect=fake):
            result=api.publish_by_id(REPO,release)
        self.assertIs(result,published)
        self.assertFalse(any('/releases/tags/' in c[0] for c in calls))

    def test_rejects_cross_commit_release(self):
        bad=sample()
        with self.assertRaisesRegex(ValueError,'mismatch'):
            api.validate_release(bad,TAG,'e'*40)

    def test_new_large_asset_uses_constant_memory_streaming_POST(self):
        # A tiny fixture is enough to check the curl transfer mode that was
        # exhausting runner RAM when uploading 1.5-2 GiB images and chunks.
        from unittest.mock import MagicMock
        import json
        with tempfile.TemporaryDirectory() as td:
            file = Path(td)/'AudiobookQC-Mac-Intel-PREVIEW.dmg'
            file.write_bytes(b'header-with-content-and-test-trailer')
            release = sample()
            payload = {'name':file.name, 'state':'uploaded',
                       'size':file.stat().st_size,
                       'digest':'sha256:'+api.sha256(file)}
            completed = MagicMock(returncode=0, stdout=json.dumps(payload),
                                  stderr='')
            with (patch.dict('os.environ',{'GH_TOKEN':'test-fake-only'}),
                  patch.object(api.subprocess,'run',return_value=completed) as execute):
                api.upload_file(REPO,release,file)
            argv=execute.call_args.args[0]
            self.assertIn('--upload-file',argv)
            self.assertEqual(argv[argv.index('--upload-file')+1],str(file))
            self.assertIn('-X',argv)
            self.assertEqual(argv[argv.index('-X')+1],'POST')
            self.assertNotIn('--data-binary',argv)
            self.assertNotIn('--data',argv)
            self.assertTrue(execute.call_args.kwargs['capture_output'])

    def test_upload_existing_file_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            file=Path(td)/'AQC-Setup.exe'
            file.write_bytes(b'validated setup content')
            r=sample()
            r['assets']=[{'name':file.name,'size':file.stat().st_size,
                          'state':'uploaded','digest':'sha256:'+api.sha256(file)}]
            with patch.object(api,'subprocess') as sub:
                api.upload_file(REPO,r,file)
                sub.run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
