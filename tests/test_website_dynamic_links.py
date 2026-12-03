"""The public download page may link only to verified short-tag Beta assets."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
PAGE=ROOT/'docs/index.html'
TAG='v2.0.0-beta.1'


class WebsiteDownloadTests(unittest.TestCase):
    def script(self):
        html=PAGE.read_text(encoding='utf-8')
        matches=re.findall(r'<script>(.*?)</script>',html,flags=re.S)
        self.assertEqual(len(matches),1)
        return matches[0]

    def test_release_selection_checks_all_matching_assets(self):
        js=self.script()
        self.assertIn("releases?per_page=30",js)
        self.assertIn("AQC-Model.zip",js)
        self.assertIn("validAsset(",js)
        self.assertIn("release.draft",js)
        self.assertIn("model.name+'.sha256'",js)
        self.assertIn("const expectedTag='"+TAG+"'",js)
        self.assertIn("r.tag_name===expectedTag&&compatible(r,id)",js)
        self.assertNotIn("fallback={",js)

    def test_old_hash_tag_and_deletable_release_urls_not_embedded(self):
        html=PAGE.read_text(encoding='utf-8')
        for obsolete in ('v1.0.0-rc.2-m4.1',
                         'v2.0.0-beta.1b5ec9ef1c6c84f59a18582234cd5e578f59544b'):
            self.assertNotIn(obsolete,html)
        for platform in ('mac','windows','intel','linux-x64','linux-arm64'):
            self.assertRegex(html, r'<a[^>]*id="'+re.escape(platform)+r'"[^>]*aria-disabled="true"')
        self.assertIn("setLink(id,null,true)",self.script())

    @unittest.skipUnless(shutil.which('node'),'JavaScript runtime not installed')
    def test_javascript_syntax_and_only_new_verified_release_selection(self):
        js=self.script()
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'downloads.js'
            p.write_text(js,encoding='utf-8')
            parsed=subprocess.run(['node','--check',str(p)],capture_output=True,text=True)
            self.assertEqual(parsed.returncode,0,parsed.stderr)
            # Even if an obsolete RC includes every file, it cannot become
            # the download source when the new Beta lacks a platform asset.
            test=r"""
              const fs=require('fs');const assert=require('assert');
              const repo='kus142kus/AudiobookQC';
              const mk=(tag,name)=>({name,size:100,browser_download_url:
                'https://github.com/'+repo+'/releases/download/'+tag+'/'+name});
              const current='v2.0.0-beta.1', obsolete='v1.0.0-rc.2-m4.1';
              const releases=[
                {tag_name:current,created_at:'2026-12-03T19:00:00Z',prerelease:true,draft:false,
                 assets:['AQC-Setup.exe','AQC-Setup.exe.sha256',
                   'AQC-Model.zip','AQC-Model.zip.sha256',
                   'AudiobookQC-Mac.dmg','AudiobookQC-Mac.dmg.sha256'].map(n=>mk(current,n))},
                {tag_name:obsolete,created_at:'2026-11-25T19:00:00Z',prerelease:true,draft:false,
                 assets:['AQC-Setup.exe','AQC-Setup.exe.sha256','AQC-Model.zip','AQC-Model.zip.sha256',
                  'AudiobookQC-Mac.dmg','AudiobookQC-Mac.dmg.sha256',
                  'AudiobookQC-Mac-Intel-PREVIEW.dmg','AudiobookQC-Mac-Intel-PREVIEW.dmg.sha256',
                  'AudiobookQC-Linux-x64-PREVIEW-INSTALL.sh',
                  'AudiobookQC-Linux-x64-PREVIEW-INSTALL.sh.sha256',
                  'AudiobookQC-Linux-x64-PREVIEW.tar.gz.part01',
                  'AudiobookQC-Linux-ARM64-PREVIEW-INSTALL.sh',
                  'AudiobookQC-Linux-ARM64-PREVIEW-INSTALL.sh.sha256',
                  'AudiobookQC-Linux-ARM64-PREVIEW.tar.gz.part01'].map(n=>mk(obsolete,n))}
              ];
              const elements={};const klass=()=>({add(){},remove(){},toggle(){}});
              global.document={getElementById(id){return elements[id]||(
                elements[id]={classList:klass(),setAttribute(){},
                              removeAttribute(key){delete this[key];}});}};
              global.fetch=async()=>({ok:true,json:async()=>releases});
              eval(fs.readFileSync(process.argv[2],'utf8'));
              setTimeout(()=>{
                try{
                  assert(elements.mac.href.includes('/'+current+'/'));
                  assert(elements.windows.href.includes('/'+current+'/'));
                  assert(!elements.intel.href);
                  assert(!elements['linux-x64'].href);
                  assert(!elements['linux-arm64'].href);
                  console.log('ONLY_VERIFIED_SHORT_TAG_DOWNLOADS_OK');
                }catch(e){console.error(e);process.exitCode=1;}
              },150);
            """
            fixture=Path(td)/'test.js'
            fixture.write_text(test,encoding='utf-8')
            result=subprocess.run(['node',str(fixture),str(p)],
                                  capture_output=True,text=True,timeout=8)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('ONLY_VERIFIED_SHORT_TAG_DOWNLOADS_OK',result.stdout)


if __name__=='__main__': unittest.main()
