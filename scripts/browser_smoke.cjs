/* Real Chromium browser checks. Desktop tests use a mocked native bridge,
 * not the speech models or actual OS installers; those have separate CI.
 */
'use strict';
const fs=require('node:fs'),path=require('node:path'),http=require('node:http');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'..');
const proof=path.join(root,'output','playwright');
fs.mkdirSync(proof,{recursive:true});
const repo='kus142kus/AudiobookQC',tag='v2.0.0';
const asset=n=>({name:n,size:1024,browser_download_url:'https://github.com/'+repo+'/releases/download/'+tag+'/'+n});
function release(omit=[]){
 const names=['AQC-Setup.exe','AQC-Model.zip','AudiobookQC-Mac.dmg','AudiobookQC-Mac-Intel.dmg'];
 for(const arch of ['x64','ARM64']){
  const p='AudiobookQC-Linux-'+arch;
  names.push(p+'-INSTALL.sh',p+'-Setup.deb',p+'.tar.gz.part01',p+'.tar.gz.part02');
 }
 return {tag_name:tag,prerelease:false,draft:false,published_at:'2026-12-14T19:59:29Z',
  assets:names.flatMap(n=>[asset(n),asset(n+'.sha256')]).filter(a=>!omit.includes(a.name))};
}
const html=fs.readFileSync(path.join(root,'web/index.html'),'utf8');
const css=fs.readFileSync(path.join(root,'web/style.css'),'utf8');
const js=fs.readFileSync(path.join(root,'web/app.js'),'utf8');
assert(html.includes('<!-- AQC_STYLES -->') && html.includes('<!-- AQC_SCRIPT -->'));
const app=html.replace('<!-- AQC_STYLES -->','<style>'+css+'</style>')
 .replace('<!-- AQC_SCRIPT -->','<script>'+js+'</script>');
const landing=fs.readFileSync(path.join(root,'docs/index.html'));
const server=http.createServer((req,res)=>{
 res.writeHead(200,{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'});
 res.end(req.url==='/app'?app:landing);
});
async function api(page,data,status=200){
 await page.route(url=>url.hostname==='api.github.com'&&url.pathname==='/repos/'+repo+'/releases',
  route=>route.fulfill({status,contentType:'application/json',
   headers:{'Access-Control-Allow-Origin':'*'},
   body:JSON.stringify(status===200?[data]:{message:'Unavailable'})}));
}
async function site(browser,base){
 const page=await browser.newPage({viewport:{width:1360,height:900}});
 await api(page,release());await page.goto(base+'/');
 await page.waitForFunction(()=>!!document.getElementById('mac').href);
 const expected={mac:'AudiobookQC-Mac.dmg',windows:'AQC-Setup.exe',
  intel:'AudiobookQC-Mac-Intel.dmg',
  'linux-x64':'AudiobookQC-Linux-x64-INSTALL.sh',
  'linux-arm64':'AudiobookQC-Linux-ARM64-INSTALL.sh',
  'linux-x64-deb':'AudiobookQC-Linux-x64-Setup.deb',
  'linux-arm64-deb':'AudiobookQC-Linux-ARM64-Setup.deb'};
 for(const [id,name]of Object.entries(expected)){
  assert.equal(await page.locator('#'+id).getAttribute('href'),
   'https://github.com/'+repo+'/releases/download/'+tag+'/'+name,id);
 }
 assert.match(await page.locator('#release-status').innerText(),/2\.0\.0/);
 await page.screenshot({path:path.join(proof,'downloads-desktop.png'),fullPage:true});
 await page.setViewportSize({width:390,height:844});await page.reload();
 await page.waitForFunction(()=>!!document.getElementById('mac').href);
 const width=await page.evaluate(()=>[document.documentElement.scrollWidth,innerWidth]);
 assert(width[0]<=width[1]+1,'Mobile horizontal overflow: '+width);
 await page.screenshot({path:path.join(proof,'downloads-mobile.png'),fullPage:true});
 await page.close();
 const outage=await browser.newPage();await api(outage,release(),503);await outage.goto(base+'/');
 await outage.waitForFunction(()=>document.getElementById('release-status').textContent.includes('недоступен'));
 assert.equal(await outage.locator('#windows').getAttribute('href'),null);await outage.close();
 const partial=await browser.newPage();await api(partial,release(['AQC-Model.zip.sha256']));
 await partial.goto(base+'/');
 await partial.waitForFunction(()=>document.getElementById('release-status').textContent.includes('недоступен'));
 assert.equal(await partial.locator('#mac').getAttribute('href'),null);
 assert.equal(await partial.locator('#windows').getAttribute('href'),null);await partial.close();
}
async function desktop(browser,base){
 const page=await browser.newPage({viewport:{width:1280,height:880}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(()=>{
  const project={id:'mock',name:'Пробная глава',text_name:'chapter.txt',duration:10,
   duration_label:'0:10',processed:10,processed_label:'0:10',status:'completed',
   message:'Анализ завершён',high_count:1,click_count:0,
   parts:[{index:1,start:'0:00',end:'0:10',status:'done'}],
   issues:[{id:'one',time:'0:03',kind:'replacement',spoken:'кот',expected:'код',
    review:'todo',reason:'Проверить слово на слух',context:'Был код'}]};
  window.__testHost={created:false,reports:[],project};
  window.pywebview={api:{
   get_projects:async()=>window.__testHost.created?[{...project,ready:1,total:1}]:[],
   pick_file:async kind=>kind==='audio'?'/home/test/chapter.wav':'/home/test/chapter.txt',
   pick_folder:async()=>null,new_project:async()=>{window.__testHost.created=true;return 'mock'},
   get_project:async()=>project,load_clip:async()=>({loaded:true,playing:false,position:0,duration:7}),
   player_state:async()=>({loaded:true,playing:false,position:0,duration:7}),
   review:async(_id,issue,status)=>{if(issue==='one')project.issues[0].review=status},
   save_report:async(_id,n)=>{window.__testHost.reports.push(n)},
   toggle_play:async()=>({loaded:true,playing:true,position:0,duration:7}),
   set_speed:async()=>({loaded:true,playing:false,position:0,duration:7}),
   seek:async()=>({loaded:true,playing:false,position:0,duration:7}),
   pause:async()=>null,resume:async()=>null,delete:async()=>null
  }};
 });
 await page.goto(base+'/app');await page.evaluate(()=>dispatchEvent(new Event('pywebviewready')));
 await page.locator('#pickAudio').click();await page.locator('#pickText').click();
 assert.equal(await page.locator('#audioLabel').innerText(),'chapter.wav');
 assert.equal(await page.locator('#textLabel').innerText(),'chapter.txt');
 await page.locator('#createBtn').click();
 // The newly created project must render on the initial call, not after polling.
 await page.locator('#projectTitle').getByText('Пробная глава').waitFor({timeout:1500});
 assert.equal(await page.locator('#progressPercent').innerText(),'100%');
 await page.locator('[data-issue="one"]').click();
 await page.locator('#selectedTime').getByText('0:03').waitFor();
 await page.locator('#markFalse').click();
 assert.equal(await page.evaluate(()=>window.__testHost.project.issues[0].review),'false');
 await page.locator('[data-report="1"]').click();
 await page.locator('#finalReportBtn').click();
 assert.deepEqual(await page.evaluate(()=>window.__testHost.reports),[1,0]);
 await page.screenshot({path:path.join(proof,'app-mocked-project.png'),fullPage:true});
 assert.deepEqual(errors,[],'Uncaught browser errors');await page.close();
}
(async()=>{
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const origin='http://127.0.0.1:'+server.address().port;
 const browser=await chromium.launch({headless:true});
 try{await site(browser,origin);await desktop(browser,origin);
  console.log('AQC_PLAYWRIGHT_SITE_AND_MOCKED_DESKTOP_E2E_OK');
 }finally{await browser.close();server.close()}
})().catch(err=>{console.error(err);server.close();process.exitCode=1});
