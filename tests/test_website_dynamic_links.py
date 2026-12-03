"""Download links must never be broken or point to obsolete hashed releases."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
PAGE=ROOT/'docs/index.html'
TAG='v2.0.0-beta.3'


class WebsiteDownloadTests(unittest.TestCase):
    def script(self):
        html=PAGE.read_text(encoding='utf-8')
        matches=re.findall(r'<script>(.*?)</script>',html,flags=re.S)
        self.assertEqual(len(matches),1)
        return matches[0]

    def test_release_selection_requires_full_same_tag_and_sha_sidecars(self):
        js=self.script()
        for required in ("releases?per_page=30","AQC-Model.zip",
                         "validAsset(","release.draft","model.name+'.sha256'",
                         "const expectedTag='"+TAG+"'",
                         "const previousTag='v2.0.0-beta.2'",
                         "Object.keys(models).every(platform=>compatible(r,platform))",
                         "complete(expectedTag)||complete(previousTag)",
                         "archive+String(i+1).padStart(2,'0')"):
            self.assertIn(required,js)
        self.assertNotIn("fallback={",js)

    def test_old_hash_tag_and_deletable_release_urls_not_embedded(self):
        html=PAGE.read_text(encoding='utf-8')
        for obsolete in ('v1.0.0-rc.2-m4.1',
                         'v2.0.0-beta.2b5ec9ef1c6c84f59a18582234cd5e578f59544b'):
            self.assertNotIn(obsolete,html)
        for platform in ('mac','windows','intel','linux-x64','linux-arm64',
                         'linux-x64-deb','linux-arm64-deb'):
            self.assertRegex(html, r'<a[^>]*id="'+re.escape(platform)+r'"[^>]*aria-disabled="true"')
        self.assertIn("setLink(id,null,true)",self.script())

    @unittest.skipUnless(shutil.which('node'),'JavaScript runtime not installed')
    def test_js_links_switch_together_only_after_24_verified_files(self):
        js=self.script()
        with tempfile.TemporaryDirectory() as td:
            script=Path(td)/'downloads.js'
            script.write_text(js,encoding='utf-8')
            parsed=subprocess.run(['node','--check',str(script)],
                                  capture_output=True,text=True)
            self.assertEqual(parsed.returncode,0,parsed.stderr)
            # All three cases use the REAL production JS selection algorithm.
            harness=r"""
              const fs=require('fs');const assert=require('assert');
              const repo='kus142kus/AudiobookQC';
              const current='v2.0.0-beta.3',old='v2.0.0-beta.2';
              const hashed='v2.0.0-beta.'+'a'.repeat(40);
              const mode=process.argv[3];
              const mk=(tag,name)=>({name,size:100,browser_download_url:
                 'https://github.com/'+repo+'/releases/download/'+tag+'/'+name});
              const core=['AQC-Setup.exe','AQC-Model.zip','AudiobookQC-Mac.dmg'];
              const extra=['AudiobookQC-Mac-Intel-PREVIEW.dmg'];
              for(const arch of ['x64','ARM64']){
                const prefix='AudiobookQC-Linux-'+arch+'-PREVIEW';
                extra.push(prefix+'-INSTALL.sh',prefix+'-Setup.deb',
                           prefix+'.tar.gz.part01',prefix+'.tar.gz.part02');
              }
              const complete=core.concat(extra).flatMap(name=>[name,name+'.sha256']);
              const coreOnly=core.flatMap(name=>[name,name+'.sha256']);
              const release=(tag,full)=>({tag_name:tag,prerelease:true,draft:false,
                published_at:'2026-12-03T11:00:00Z',
                assets:(full?complete:coreOnly).map(n=>mk(tag,n))});
              const releases=[release(current,mode==='new'),release(hashed,true)];
              if(mode!=='none')releases.push(release(old,true));
              const elements={};const klass=()=>({add(){},remove(){},toggle(){}});
              global.document={getElementById(id){return elements[id]||(
                elements[id]={classList:klass(),setAttribute(){},
                             removeAttribute(key){delete this[key];}});}};
              global.fetch=async()=>({ok:true,json:async()=>releases});
              eval(fs.readFileSync(process.argv[2],'utf8'));
              setTimeout(()=>{
                try{
                  const target=mode==='new'?current:mode==='previous'?old:null;
                  for(const id of ['mac','windows','intel','linux-x64',
                                   'linux-arm64','linux-x64-deb','linux-arm64-deb']){
                    if(!target)assert(!elements[id].href,id);
                    else assert(elements[id].href.includes('/'+target+'/'),id);
                  }
                  console.log('FULL_OS_SHORT_TAG_ATOMIC_DOWNLOADS_OK',mode);
                }catch(e){console.error(e);process.exitCode=1;}
              },150);
            """
            fixture=Path(td)/'test.js'
            fixture.write_text(harness,encoding='utf-8')
            for mode in ('new','previous','none'):
                with self.subTest(mode=mode):
                    result=subprocess.run(['node',str(fixture),str(script),mode],
                                          capture_output=True,text=True,timeout=8)
                    self.assertEqual(result.returncode,0,result.stderr)
                    self.assertIn('FULL_OS_SHORT_TAG_ATOMIC_DOWNLOADS_OK',result.stdout)


if __name__=='__main__': unittest.main()
