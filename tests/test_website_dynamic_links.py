"""Download links must be authentic, complete and usable without optional OS builds."""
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

    def test_core_release_is_atomic_and_optional_platforms_cannot_block_it(self):
        js=self.script()
        for required in ("releases?per_page=30", "AQC-Model.zip",
                         "validAsset(", "release.draft", "model.name+'.sha256'",
                         "const core=available.find(coreReady)||null;",
                         "const stable=r=>r&&!r.draft&&r.prerelease===false",
                         "Number(b.tag_name.split('.').pop())-Number(a.tag_name.split('.').pop())",
                         "compatible(r,'mac')&&compatible(r,'windows')",
                         "available.find(coreReady)", "available.find(r=>compatible(r,id))",
                         "archive+String(i+1).padStart(2,'0')"):
            self.assertIn(required,js)
        self.assertNotIn("Object.keys(models).every(platform=>compatible(r,platform))",js)
        self.assertNotIn("fallback={",js)

    def test_no_hash_tags_or_unsafe_direct_download_fallbacks(self):
        html=PAGE.read_text(encoding='utf-8')
        for obsolete in ('v1.0.0-rc.2-m4.1',
                         'v2.0.0-beta.3b5ec9ef1c6c84f59a18582234cd5e578f59544b'):
            self.assertNotIn(obsolete,html)
        for platform in ('mac','windows','intel','linux-x64','linux-arm64',
                         'linux-x64-deb','linux-arm64-deb'):
            self.assertRegex(html, r'<a[^>]*id="'+re.escape(platform)+r'"[^>]*aria-disabled="true"')
        self.assertIn("setLink(id,null,true)",self.script())

    @unittest.skipUnless(shutil.which('node'),'JavaScript runtime not installed')
    def test_production_js_picks_verified_same_release_core_and_separate_previews(self):
        with tempfile.TemporaryDirectory() as td:
            script=Path(td)/'downloads.js'
            script.write_text(self.script(),encoding='utf-8')
            parsed=subprocess.run(['node','--check',str(script)],
                                  capture_output=True,text=True)
            self.assertEqual(parsed.returncode,0,parsed.stderr)
            harness=r"""
              const fs=require('fs');const assert=require('assert');
              const repo='kus142kus/AudiobookQC';
              const current='v2.0.0',previous='v1.9.9',
                    earlier='v1.8.0',preview='v1.7.0';
              const hashed='v2.0.0-beta.'+'a'.repeat(40);
              const mode=process.argv[3];
              const mk=(tag,name)=>({name,size:100,browser_download_url:
                 'https://github.com/'+repo+'/releases/download/'+tag+'/'+name});
              const core=['AQC-Setup.exe','AQC-Model.zip','AudiobookQC-Mac.dmg'];
              const extra=['AudiobookQC-Mac-Intel.dmg'];
              for(const arch of ['x64','ARM64']){
                const prefix='AudiobookQC-Linux-'+arch;
                extra.push(prefix+'-INSTALL.sh',prefix+'-Setup.deb',
                           prefix+'.tar.gz.part01',prefix+'.tar.gz.part02');
              }
              const complete=core.concat(extra).flatMap(name=>[name,name+'.sha256']);
              const coreOnly=core.flatMap(name=>[name,name+'.sha256']);
              const release=(tag,assetNames)=>({tag_name:tag,prerelease:tag.includes('-'),draft:false,
                 published_at:'2026-12-03T11:00:00Z',
                 assets:assetNames.map(n=>mk(tag,n))});
              const releases=[release(hashed,complete)];
              if(mode==='complete')releases.push(release(current,complete));
              else if(mode==='current')releases.push(release(current,coreOnly));
              else if(mode==='incomplete')releases.push(release(current,coreOnly.filter(
                  name=>name!=='AudiobookQC-Mac.dmg.sha256')));
              if(mode==='previous')releases.push(release(previous,coreOnly));
              if(mode==='complete'||mode==='current'||mode==='previous'||
                 mode==='fallback'||mode==='incomplete'){
                releases.push(release(earlier,coreOnly));
                releases.push(release(preview,complete));
              }
              const elements={};const klass=()=>({add(){},remove(){},toggle(){}});
              global.document={getElementById(id){return elements[id]||(
                elements[id]={classList:klass(),setAttribute(){},
                             removeAttribute(key){delete this[key];}});}};
              global.fetch=async()=>({ok:true,json:async()=>releases});
              eval(fs.readFileSync(process.argv[2],'utf8'));
              setTimeout(()=>{
                try{
                  const expectedCore={
                    complete:current,current:current,previous:previous,
                    fallback:earlier,incomplete:earlier,none:null
                  }[mode];
                  const expectedExtra={
                    complete:current,current:preview,previous:preview,
                    fallback:preview,incomplete:preview,none:null
                  }[mode];
                  for(const id of ['mac','windows']){
                    if(!expectedCore)assert(!elements[id].href,id);
                    else assert(elements[id].href.includes('/'+expectedCore+'/'),id);
                  }
                  for(const id of ['intel','linux-x64','linux-arm64',
                                   'linux-x64-deb','linux-arm64-deb']){
                    if(!expectedExtra)assert(!elements[id].href,id);
                    else assert(elements[id].href.includes('/'+expectedExtra+'/'),id);
                  }
                  if(expectedCore){
                    const version=expectedCore.slice(1);
                    assert(elements['release-status'].textContent.includes(version));
                  }else{
                    assert(elements['release-status'].textContent.includes('недоступен'));
                  }
                  console.log('CORE_ATOMIC_AND_PREVIEW_SAFE',mode);
                }catch(e){console.error(e);process.exitCode=1;}
              },150);
            """
            fixture=Path(td)/'test.js'
            fixture.write_text(harness,encoding='utf-8')
            for mode in ('complete','current','previous','fallback','incomplete','none'):
                with self.subTest(mode=mode):
                    result=subprocess.run(['node',str(fixture),str(script),mode],
                                          capture_output=True,text=True,timeout=8)
                    self.assertEqual(result.returncode,0,result.stderr)
                    self.assertIn('CORE_ATOMIC_AND_PREVIEW_SAFE',result.stdout)


if __name__=='__main__': unittest.main()
