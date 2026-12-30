// Timer page Unlock now behaviour against the isolated preview API. Never
// contacts real hardware. The page must never withhold a release the timer
// would accept, and must never resend one by itself.
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
const net=require('node:net'),{spawn}=require('node:child_process');
const root=path.resolve(__dirname,'../..');
const out=path.join(root,'tmp/relay-tests/timer-release');fs.mkdirSync(out,{recursive:true});
const playwright=require(path.join(root,'relay/tests/node_modules/playwright'));
const engine=process.env.OSTRELAY_BROWSER||'chromium';
const MESSAGE='The timer did not answer your last command. Check the time shown before sending it again.';
const STATE_CHANGED='The timer state changed. Please try again.';

async function preview(){
 const socket=net.createServer();await new Promise(r=>socket.listen(0,'127.0.0.1',r));const port=socket.address().port;await new Promise(r=>socket.close(r));
 const child=spawn(process.env.PYTHON||'python3',[path.join(root,'tools/preview_ui.py'),'--port',String(port),'--v2'],{cwd:root,stdio:'ignore'});
 const origin='http://127.0.0.1:'+port;
 try{for(let i=0;i<150;i++){try{const r=await fetch(origin+'/api/v1/status');if(r.ok)return {child,origin};}catch{}await new Promise(r=>setTimeout(r,100));}throw new Error('isolated preview did not start');}catch(e){child.kill();throw e;}
}
const post=(origin,api,values={})=>fetch(origin+api,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(values)});
const timerState=async origin=>(await (await fetch(origin+'/api/v1/status')).json()).state;

// One page per scenario on a fresh preview with a running 30 min session.
// `net` decides per request: fail status reads, hang or refuse commands.
async function scenario(browser,name,{locked=false,live=false,noTimeout=false,noStatus=false,open=false}={},run){
 const {child,origin}=await preview();
 const context=await browser.newContext({viewport:{width:390,height:844},locale:'en-US',timezoneId:'UTC'});
 try{
  if(!open)await post(origin,'/api/v1/timer/start',{duration_ms:String(30*60000)});
  if(locked)await post(origin,'/api/v1/timer/lock-controls');
  if(noTimeout)await context.addInitScript(()=>{delete AbortSignal.timeout;});
  const state={failStatus:noStatus,hangStatus:false,hang:null,refuse:null,abort:null,swallow:null,unavailable:null,posts:[],statusReads:0,errors:[]};
  // The live stream is left alone only where a scenario needs polling to stop.
  if(!live)await context.route('**/api/v1/events/stream',route=>route.abort());
  await context.route('**/api/v1/status',route=>{state.statusReads++;if(state.hangStatus)return undefined;return state.failStatus?route.abort():route.continue();});
  await context.route('**/api/v1/timer/**',route=>{
   const request=route.request(),url=new URL(request.url());
   const body=new URLSearchParams(request.postData()||'');
   state.posts.push({path:url.pathname.replace('/api/v1/timer/',''),operation:body.get('operation_id'),boot:body.has('if_boot_id'),session:body.has('if_session_id')});
   if(state.hang&&state.hang.test(url.pathname))return undefined; // never answered
   if(state.abort&&state.abort.test(url.pathname))return route.abort();
   // Applied by the timer, but the answer is lost.
   if(state.swallow&&state.swallow.test(url.pathname))return route.fetch().then(()=>route.abort());
   if(state.unavailable&&state.unavailable.test(url.pathname))return route.fulfill({status:503,contentType:'application/json',
    body:JSON.stringify({error:'Response unavailable',code:'response_unavailable'})});
   if(state.refuse&&state.refuse.test(url.pathname))return route.fulfill({status:409,contentType:'application/json',
    body:JSON.stringify({error:'The timer session changed',code:'stale_session',state:'running'})});
   return route.continue();
  });
  const page=await context.newPage();page.on('pageerror',e=>state.errors.push(e.message));
  await page.goto(origin+'/');
  if(!noStatus)await page.waitForFunction(()=>/^(RUNNING|CONTROLS LOCKED|OPEN)$/.test(document.getElementById('stateBadge').textContent.trim()));
  const unlock=page.locator('#stopButton');
  const releases=()=>state.posts.filter(item=>item.path==='release');
  await run({page,origin,state,unlock,releases});
  assert.deepEqual(state.errors,[],name+': no page errors');
  await page.screenshot({path:path.join(out,name+'-'+engine+'.png')});
 }finally{await context.close();child.kill();}
}
// Unlock now is on screen and pressable whenever it is shown.
async function offered(unlock,label){
 assert.equal(await unlock.isVisible(),true,label+': Unlock now shown');
 assert.equal(await unlock.isEnabled(),true,label+': Unlock now enabled');
}

(async()=>{
 const browser=await playwright[engine].launch({headless:true});
 try{
  await scenario(browser,'stale-then-unlock',{},async({page,origin,state,unlock,releases})=>{
   state.failStatus=true;
   await page.locator('#connectionWarning').waitFor({state:'visible',timeout:40000});
   assert.equal(await page.locator('#connectionWarningTitle').textContent(),'Connection lost');
   assert.equal(await page.locator('#timerDial').evaluate(el=>el.classList.contains('stale')),true,'stale ring dims');
   assert.equal(await page.locator('#pauseButton').isDisabled(),true,'Pause waits for a fresh status');
   assert.equal(await page.locator('[data-adjust="60000"]').isDisabled(),true,'adjust waits for a fresh status');
   await offered(unlock,'stale');
   // Check again reads the status and sends nothing.
   const reads=state.statusReads,posts=state.posts.length;
   assert.equal(await page.locator('#connectionRetry').textContent(),'Check again');
   await page.locator('#connectionRetry').click();
   await page.waitForTimeout(300);
   assert(state.statusReads>reads,'Check again reads the status');
   assert.equal(state.posts.length,posts,'Check again sends no command');
   await unlock.click();
   await page.waitForTimeout(600);
   assert.equal(releases().length,1,'one release sent');
   assert.equal(releases()[0].boot||releases()[0].session,false,'a stale release carries no session conditions (fails open)');
   assert.equal(await timerState(origin),'open');
  });

  await scenario(browser,'unlock-while-another-command-pending',{},async({page,origin,state,unlock,releases})=>{
   state.hang=/timer\/adjust/;
   await page.locator('[data-adjust="60000"]').click();
   await page.waitForTimeout(300);
   assert.equal(await page.locator('[data-adjust="-60000"]').isDisabled(),true,'other commands wait for the pending one');
   await offered(unlock,'command pending');
   await unlock.click();
   await page.waitForTimeout(600);
   assert.equal(releases().length,1,'release bypasses the command queue');
   assert.equal(await timerState(origin),'open');
  });

  await scenario(browser,'release-hangs',{},async({page,state,unlock,releases})=>{
   state.hang=/timer\/release/;
   await unlock.click();
   await page.waitForTimeout(300);
   await offered(unlock,'release pending');
   assert.equal((await unlock.textContent()).trim(),'Unlocking…');
   assert.equal(await page.locator('#pauseButton').isDisabled(),true,'other commands wait while a release is pending');
   await unlock.click();
   await page.waitForTimeout(300);
   assert.equal(releases().length,2,'a pending release can be pressed again');
   assert.notEqual(releases()[0].operation,releases()[1].operation,'each press has its own operation id');
   await page.waitForFunction(m=>document.getElementById('actionError').textContent===m,MESSAGE,{timeout:12000});
   await page.waitForFunction(()=>document.getElementById('stopButton').textContent.trim()==='Unlock now',null,{timeout:2000});
   await offered(unlock,'after the time limit');
   await page.waitForTimeout(2500);
   assert.equal(releases().length,2,'a release is never resent automatically');
  });

  await scenario(browser,'release-refused-stale-session',{},async({page,state,unlock,releases})=>{
   state.refuse=/timer\/release/;
   const reads=state.statusReads;
   await unlock.click();
   await page.waitForFunction(m=>document.getElementById('actionError').textContent===m,STATE_CHANGED);
   await page.waitForTimeout(800);
   assert.equal(releases().length,1,'a refused release is not resent');
   assert(state.statusReads>reads,'the page reads the status after a refusal');
   await offered(unlock,'refused');
  });

  await scenario(browser,'no-abortsignal-timeout',{noTimeout:true},async({page,origin,unlock,releases})=>{
   assert.equal(await page.evaluate(()=>typeof AbortSignal.timeout),'undefined');
   await offered(unlock,'old browser');
   await unlock.click();
   await page.waitForTimeout(600);
   assert.equal(releases().length,1);
   assert.equal(await timerState(origin),'open');
  });

  await scenario(browser,'unanswered-command-reads-status-once',{live:true},async({page,state})=>{
   // With the live stream open the page stops polling, so every status read
   // after this point comes from the unanswered command.
   await page.waitForFunction(()=>document.getElementById('liveUpdatesMessage').textContent.startsWith('Live'),null,{timeout:15000});
   await page.waitForTimeout(1500);
   const reads=state.statusReads;
   state.abort=/timer\/adjust/;
   await page.locator('[data-adjust="60000"]').click();
   await page.waitForTimeout(3000);
   assert.equal(state.posts.filter(item=>item.path==='adjust').length,1,'an unanswered command is never resent');
   assert.equal(state.statusReads-reads,1,'an unanswered command reads the status exactly once');
   assert.equal(await page.locator('#actionError').textContent(),MESSAGE);
   assert.equal(await page.locator('#connectionWarning').isHidden(),true,'a successful read clears the card');
  });

  await scenario(browser,'unanswered-command-card-stays-without-status',{},async({page,state,unlock})=>{
   state.abort=/timer\/adjust/;state.failStatus=true;
   await page.locator('[data-adjust="60000"]').click();
   await page.locator('#connectionWarning').waitFor({state:'visible'});
   assert.equal(await page.locator('#connectionWarningTitle').textContent(),'Command not confirmed');
   assert.equal(await page.locator('#connectionWarning').evaluate(el=>el.classList.contains('caution')),true);
   assert.equal(await page.locator('#connectionRetry').textContent(),'Check again');
   await offered(unlock,'unconfirmed');
   assert.equal(await page.locator('#actionError').textContent(),'','the sentence is said once, in the card');
  });

  await scenario(browser,'unanswered-command-clears-without-check-again',{live:true},async({page,state})=>{
   // The one status read fails; the next status (polling or live) clears the card.
   await page.waitForFunction(()=>document.getElementById('liveUpdatesMessage').textContent.startsWith('Live'),null,{timeout:15000});
   state.abort=/timer\/adjust/;state.failStatus=true;
   await page.locator('[data-adjust="60000"]').click();
   await page.locator('#connectionWarning').waitFor({state:'visible'});
   assert.equal(await page.locator('#connectionWarningTitle').textContent(),'Command not confirmed');
   state.failStatus=false;
   await post(page.url().replace(/\/$/,''),'/api/v1/timer/adjust',{delta_ms:'-60000'});
   await page.locator('#connectionWarning').waitFor({state:'hidden',timeout:10000});
   assert.equal(await page.locator('#actionError').textContent(),MESSAGE,'the warning stays under the buttons');
  });

  await scenario(browser,'no-status-then-unlock',{noStatus:true},async({page,origin,unlock,releases})=>{
   await page.locator('#connectionWarning').waitFor({state:'visible',timeout:40000});
   assert.equal(await page.locator('#connectionWarningTitle').textContent(),'Timer status unavailable');
   await offered(unlock,'no status');
   assert.equal(await page.locator('#pauseButton').isVisible(),false,'Pause needs a status');
   assert.equal(await page.locator('#sealButton').isVisible(),false,'Lock controls needs a status');
   await unlock.click();
   await page.waitForTimeout(600);
   assert.equal(releases().length,1);
   assert.equal(releases()[0].boot||releases()[0].session,false,'without a status the release carries no conditions');
   assert.equal(await timerState(origin),'open');
  });

  await scenario(browser,'controls-locked',{locked:true},async({page,origin,state,unlock,releases})=>{
   assert.equal(await unlock.isVisible(),false,'the timer refuses release while controls are locked');
   state.failStatus=true;
   await page.locator('#connectionWarning').waitFor({state:'visible',timeout:40000});
   await offered(unlock,'stale controls-locked status');
   await unlock.click();
   await page.waitForTimeout(800);
   assert.equal(releases().length,1);
   assert.equal(await timerState(origin),'running','the timer refuses while its controls are locked');
   // The refusal is said plainly, in both languages.
   const LOCKED="The timer's controls are locked. It opens when its time ends; use the physical emergency release if needed.";
   await page.waitForFunction(m=>document.getElementById('actionError').textContent===m,LOCKED,{timeout:5000});
   await page.locator('#languageButton').click();
   await page.waitForFunction(()=>document.documentElement.lang==='zh-Hans');
   assert.equal(await page.locator('#actionError').textContent(),'计时器的控制已锁定。时间结束时会自动解锁；如有需要，请使用实体紧急释放。');
  });

  await scenario(browser,'open-fresh-not-offered',{},async({page,origin,unlock})=>{
   await post(origin,'/api/v1/timer/release');
   await page.waitForFunction(()=>document.getElementById('stateBadge').textContent.trim()==='OPEN',null,{timeout:5000});
   assert.equal(await unlock.isVisible(),false,'a fresh open status needs no Unlock now');
  });

  await scenario(browser,'fresh-status-keeps-conditions',{},async({page,origin,unlock,releases})=>{
   await unlock.click();
   await page.waitForTimeout(600);
   assert.equal(releases().length,1);
   assert(releases()[0].boot&&releases()[0].session,'a release on a fresh status carries the boot and session conditions');
   assert.equal(await timerState(origin),'open');
  });

  await scenario(browser,'real-stale-session',{},async({page,origin,state,unlock,releases})=>{
   // Status reads fail while another client ends the session and starts a new one.
   state.failStatus=true;
   await page.locator('#connectionWarning').waitFor({state:'visible',timeout:40000});
   await post(origin,'/api/v1/timer/release');
   await post(origin,'/api/v1/timer/start',{duration_ms:String(20*60000)});
   assert.equal(await timerState(origin),'running');
   await offered(unlock,'stale, new session behind it');
   await unlock.click();
   await page.waitForTimeout(800);
   assert.equal(releases().length,1);
   assert.equal(releases()[0].boot||releases()[0].session,false,'no conditions on a stale status');
   assert.equal(await timerState(origin),'open','Unlock now opens the new session');
  });

  await scenario(browser,'unanswered-start-then-unlock',{open:true},async({page,origin,state,unlock,releases})=>{
   // A Start the timer applied but whose answer was lost, and no status since.
   await page.locator('#fixedDuration').waitFor({state:'visible'});
   await page.locator('[data-preset]').first().click().catch(()=>{});
   state.swallow=/timer\/start/;state.failStatus=true;
   await page.locator('#startButton').click();
   const confirm=page.locator('#confirmDialog.show #confirmAccept');
   if(await confirm.isVisible().catch(()=>false))await confirm.click();
   await page.locator('#connectionWarningTitle').filter({hasText:'Command not confirmed'}).waitFor({timeout:15000});
   assert.equal(await timerState(origin),'running','the timer applied the Start');
   await offered(unlock,'after an unanswered Start');
   await unlock.click();
   await page.waitForTimeout(800);
   assert.equal(releases().length,1);
   assert.equal(releases()[0].session,false,'no session condition after an unanswered command');
   assert.equal(await timerState(origin),'open','Unlock now opens the session the lost Start created');
  });

  await scenario(browser,'command-503-unconfirmed',{live:true},async({page,state})=>{
   await page.waitForFunction(()=>document.getElementById('liveUpdatesMessage').textContent.startsWith('Live'),null,{timeout:15000});
   await page.waitForTimeout(1500);
   const reads=state.statusReads;
   state.unavailable=/timer\/adjust/;
   await page.locator('[data-adjust="60000"]').click();
   await page.waitForTimeout(3000);
   // Only the unconfirmed path (card, then one status read) leaves this line.
   assert.equal(await page.locator('#actionError').textContent(),MESSAGE,'a 503 is handled as Command not confirmed');
   assert.equal(state.statusReads-reads,1,'a 503 reads the status exactly once');
   assert.equal(state.posts.filter(item=>item.path==='adjust').length,1,'and is never resent');
   assert.notEqual(await page.locator('#actionError').textContent(),'Response unavailable','no raw API text');
  });

  await scenario(browser,'hung-first-status-read',{noStatus:true},async({page,origin,state,unlock,releases})=>{
   state.failStatus=false;state.hangStatus=true;
   await page.reload();
   const started=Date.now();
   await page.locator('#connectionWarning').waitFor({state:'visible',timeout:14000});
   assert(Date.now()-started<14000,'a hung status read gives up after 10 s');
   assert.equal(await page.locator('#connectionWarningTitle').textContent(),'Timer status unavailable');
   await offered(unlock,'hung first read');
   await unlock.click();
   await page.waitForTimeout(800);
   assert.equal(releases().length,1);
   assert.equal(await timerState(origin),'open');
  });

  console.log('PASS '+engine+': Unlock now on a stale status, past a pending command, re-pressable while a release hangs (10 s limit, never resent), refusal shown, no AbortSignal.timeout, one status read per unanswered command, no status, fresh controls-locked and fresh open not offered; release conditions only on a fresh status (real stale session, unanswered Start), stale refusals in plain words, 503 unconfirmed, hung status read times out.');
  fs.writeFileSync(path.join(out,'RESULT-'+engine+'.json'),JSON.stringify({passed:true,engine},null,2));
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
