"""The public download page must never pin all OS links to an old release."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
PAGE=ROOT/'docs/index.html'


class WebsiteDownloadTests(unittest.TestCase):
    def script(self):
        html=PAGE.read_text(encoding='utf-8')
        matches=re.findall(r'<script>(.*?)</script>',html,flags=re.S)
        self.assertEqual(len(matches),1)
        return matches[0]

    def test_release_selection_is_per_platform_and_checks_model(self):
        js=self.script()
        self.assertIn("releases?per_page=30",js)
        self.assertIn("AQC-Model.zip",js)
        self.assertIn("validAsset(",js)
        self.assertIn("release.draft",js)
        self.assertIn("model.name+'.sha256'",js)
        self.assertIn("fallback",js)
        self.assertNotIn("const tag='v1.0.0-rc.2-m4.1'",js)

    def test_no_javascript_and_api_outage_use_existing_v2_binaries(self):
        # The father may open the download page with JavaScript blocked or
        # GitHub's API rate-limited. Never silently serve the obsolete RC2.
        verified='v2.0.0-beta.1b5ec9ef1c6c84f59a18582234cd5e578f59544b'
        html=PAGE.read_text(encoding='utf-8')
        script=self.script()
        for platform,filename in (('mac','AudiobookQC-Mac.dmg'),
                                  ('windows','AQC-Setup.exe')):
            self.assertIn('id="'+platform+'" href="https://github.com/'
                          'kus142kus/AudiobookQC/releases/download/'+verified+
                          '/'+filename+'"',html)
            self.assertIn(platform+":'"+verified+"'",script)
        # Platform-specific discovery is retained: macOS Intel/Linux preview
        # cannot accidentally consume an ARM64 DMG from the same beta.
        self.assertIn("intel:'v1.0.0-rc.2-m4.1'",script)
        self.assertIn("releases.find(r=>compatible(r,id))",script)

    @unittest.skipUnless(shutil.which('node'),'JavaScript runtime not installed')
    def test_javascript_syntax_and_partial_release_selection(self):
        js=self.script()
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'downloads.js'
            p.write_text(js,encoding='utf-8')
            parsed=subprocess.run(['node','--check',str(p)],capture_output=True,text=True)
            self.assertEqual(parsed.returncode,0,parsed.stderr)
            # Newer Mac-only prerelease and older complete multi-OS prerelease:
            # never point Windows at a tag without its matching model.
            test=r"""
              const fs=require('fs');const assert=require('assert');
              const repo='kus142kus/AudiobookQC';
              const mk=(tag,name)=>({name,size:100,browser_download_url:
                'https://github.com/'+repo+'/releases/download/'+tag+'/'+name});
              const base='v1.0.0-rc.2-m4.1', newer='v1.1.0-rc.2';
              const releases=[
                {tag_name:newer,created_at:'2026-11-29T19:00:00Z',prerelease:true,draft:false,
                 assets:['AudiobookQC-Mac.dmg','AudiobookQC-Mac.dmg.sha256'].map(n=>mk(newer,n))},
                {tag_name:base,created_at:'2026-11-25T19:00:00Z',prerelease:true,draft:false,
                 assets:['AQC-Setup.exe','AQC-Setup.exe.sha256',
                  'AQC-Model.zip','AQC-Model.zip.sha256',
                  'AudiobookQC-Mac.dmg','AudiobookQC-Mac.dmg.sha256',
                  'AudiobookQC-Mac-Intel-PREVIEW.dmg','AudiobookQC-Mac-Intel-PREVIEW.dmg.sha256',
                  'AudiobookQC-Linux-x64-PREVIEW-INSTALL.sh',
                  'AudiobookQC-Linux-x64-PREVIEW-INSTALL.sh.sha256',
                  'AudiobookQC-Linux-x64-PREVIEW.tar.gz.part01',
                  'AudiobookQC-Linux-ARM64-PREVIEW-INSTALL.sh',
                  'AudiobookQC-Linux-ARM64-PREVIEW-INSTALL.sh.sha256',
                  'AudiobookQC-Linux-ARM64-PREVIEW.tar.gz.part01'].map(n=>mk(base,n))}
              ];
              const elements={};const klass=()=>({add(){},remove(){},toggle(){}});
              global.document={getElementById(id){return elements[id]||(
                elements[id]={classList:klass(),setAttribute(){},removeAttribute(){}});}};
              global.fetch=async()=>({ok:true,json:async()=>releases});
              eval(fs.readFileSync(process.argv[2],'utf8'));
              setTimeout(()=>{
                try{
                  assert(elements.mac.href.includes('/'+newer+'/'));
                  assert(elements.windows.href.includes('/'+base+'/'));
                  assert(elements.intel.href.includes('/'+base+'/'));
                  assert(elements['linux-x64'].href.includes('/'+base+'/'));
                  assert(!elements.windows.href.includes('/'+newer+'/'));
                  console.log('PER_PLATFORM_RELEASE_SELECTION_OK');
                }catch(e){console.error(e);process.exitCode=1;}
              },150);
            """
            fixture=Path(td)/'test.js'
            fixture.write_text(test,encoding='utf-8')
            result=subprocess.run(['node',str(fixture),str(p)],capture_output=True,text=True,timeout=8)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('PER_PLATFORM_RELEASE_SELECTION_OK',result.stdout)


if __name__=='__main__':
    unittest.main()
