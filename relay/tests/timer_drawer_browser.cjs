// Settings drawer during a session, and the first screen without a status,
// against the isolated preview API. Never contacts real hardware.
// Wide screens: the drawer stops being modal while Unlock now is offered, so
// the page's own button stays pressable beside it. Narrow screens: the drawer
// stays modal and carries a second Unlock now that uses the same release.
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
const net=require('node:net'),{spawn}=require('node:child_process');
const root=path.resolve(__dirname,'../..');
const out=path.join(root,'tmp/relay-tests/timer-drawer');fs.mkdirSync(out,{recursive:true});
const playwright=require(path.join(root,'relay/tests/node_modules/playwright'));
const engine=process.env.OSTRELAY_BROWSER||'chromium';
const REFUSAL='The timer session changed';
const SHOWN_REFUSAL='The timer state changed. Please try again.';
const MESSAGE='The timer did not answer your last command. Check the time shown before sending it again.';
const WIDE=1240;

async function preview(){
 const socket=net.createServer();await new Promise(r=>socket.listen(0,'127.0.0.1',r));const port=socket.address().port;await new Promise(r=>socket.close(r));
 const child=spawn(process.env.PYTHON||'python3',[path.join(root,'tools/preview_ui.py'),'--port',String(port),'--v2'],{cwd:root,stdio:'ignore'});
 const origin='http://127.0.0.1:'+port;
 try{for(let i=0;i<150;i++){try{const r=await fetch(origin+'/api/v1/status');if(r.ok)return {child,origin};}catch{}await new Promise(r=>setTimeout(r,100));}throw new Error('isolated preview did not start');}catch(e){child.kill();throw e;}
}
const post=(origin,api,values={})=>fetch(origin+api,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(values)});
const timerState=async origin=>(await (await fetch(origin+'/api/v1/status')).json()).state;

async function scenario(browser,name,{width=390,height=844,session=true,noStatus=false}={},run){
 const {child,origin}=await preview();
 const context=await browser.newContext({viewport:{width,height},locale:'en-US',timezoneId:'UTC'});
 try{
  if(session)await post(origin,'/api/v1/timer/start',{duration_ms:String(30*60000)});
  const state={failStatus:noStatus,hang:null,refuse:null,posts:[],errors:[]};
  await context.route('**/api/v1/events/stream',route=>route.abort());
  await context.route('**/api/v1/status',route=>state.failStatus?route.abort():route.continue());
  await context.route('**/api/v1/timer/**',route=>{
   const request=route.request(),url=new URL(request.url());
   const body=new URLSearchParams(request.postData()||'');
   state.posts.push({path:url.pathname.replace('/api/v1/timer/',''),operation:body.get('operation_id')});
   if(state.hang&&state.hang.test(url.pathname))return undefined; // never answered
   if(state.refuse&&state.refuse.test(url.pathname))return route.fulfill({status:409,contentType:'application/json',body:JSON.stringify({error:REFUSAL,code:'stale_session',state:'running'})});
   return route.continue();
  });
  const page=await context.newPage();page.on('pageerror',e=>state.errors.push(e.message));
  await page.goto(origin+'/');
  if(!noStatus)await page.waitForFunction(s=>document.getElementById('stateBadge').textContent.trim()===s,session?'RUNNING':'OPEN');
  const releases=()=>state.posts.filter(item=>item.path==='release');
  const drawer=async()=>page.evaluate(()=>({modal:document.getElementById('settingsPanel').getAttribute('aria-modal'),
   inert:document.querySelector('.shell').inert,docked:document.documentElement.classList.contains('drawer-docked')}));
  const openSettings=async()=>{await page.locator('#settingsOpen').click();await page.locator('#settingsPanel').waitFor({state:'visible'});await page.waitForTimeout(350);};
  await run({page,origin,state,releases,drawer,openSettings,main:page.locator('#stopButton'),second:page.locator('#drawerUnlock')});
  assert.deepEqual(state.errors,[],name+': no page errors');
  await page.screenshot({path:path.join(out,name+'-'+engine+'.png')});
 }finally{await context.close();child.kill();}
}
// Escape closes the drawer and focus returns to the gear.
async function escapeReturnsToGear(page,label){
 await page.keyboard.press('Escape');
 await page.locator('#settingsPanel').waitFor({state:'hidden'});
 assert.equal(await page.evaluate(()=>document.activeElement&&document.activeElement.id),'settingsOpen',label+': focus returns to the gear');
}
// What a pointer at the centre of the element would hit.
const onTop=locator=>locator.evaluate(el=>{const r=el.getBoundingClientRect();return document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)===el;});

// The drawer's error line shows the message, inside the open drawer, beside its Unlock now.
async function drawerShows(page,message,label){
 const info=await page.evaluate(()=>{const line=document.getElementById('drawerError'),note=document.getElementById('settingsLockedNote'),panel=document.getElementById('settingsPanel');
  const r=line.getBoundingClientRect(),p=panel.getBoundingClientRect();
  return {text:line.textContent,role:line.getAttribute('role'),inNote:note.contains(line),shown:r.width>0&&r.height>0&&getComputedStyle(line).visibility!=='hidden',
   inside:r.left>=p.left&&r.right<=p.right&&r.top>=p.top&&r.bottom<=p.bottom,onTop:document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)?.closest('#drawerError')!==null};});
 assert.deepEqual(info,{text:message,role:'alert',inNote:true,shown:true,inside:true,onTop:true},label+': the message is visible inside the open drawer');
 assert.equal(await page.locator('#drawerError').isVisible(),true,label);
}

(async()=>{
 const browser=await playwright[engine].launch({headless:true});
 try{
  await scenario(browser,'drawer-release-390',{},async({page,origin,state,releases,drawer,openSettings,main,second})=>{
   await openSettings();
   assert.deepEqual(await drawer(),{modal:'true',inert:true,docked:false},'phones keep the drawer modal');
   assert.equal(await second.isVisible(),true,'the drawer offers Unlock now while the page does');
   assert.equal(await second.isEnabled(),true);
   assert.equal((await second.textContent()).trim(),'Unlock now');
   // A hanging release: both buttons say Unlocking…, a press is never queued and each has its own id.
   state.hang=/timer\/release/;
   await second.click();
   await page.waitForTimeout(300);
   assert.equal((await second.textContent()).trim(),'Unlocking…');
   assert.equal((await main.textContent()).trim(),'Unlocking…');
   assert.equal(await second.isEnabled(),true,'never shown disabled');
   await second.click();
   await page.waitForTimeout(300);
   assert.equal(releases().length,2,'a pending release can be pressed again from the drawer');
   assert.notEqual(releases()[0].operation,releases()[1].operation,'each press has its own operation id');
   await page.waitForFunction(m=>document.getElementById('actionError').textContent===m,MESSAGE,{timeout:12000});
   await drawerShows(page,MESSAGE,'timeout');
   await page.waitForFunction(()=>document.getElementById('drawerUnlock').textContent.trim()==='Unlock now',null,{timeout:2000});
   await page.waitForTimeout(2500);
   assert.equal(releases().length,2,'a release is never resent automatically');
   // A refusal is shown in the drawer too, and stays on the page.
   state.hang=null;state.refuse=/timer\/release/;
   await second.click();
   await page.waitForFunction(m=>document.getElementById('actionError').textContent===m,SHOWN_REFUSAL,{timeout:5000});
   await drawerShows(page,SHOWN_REFUSAL,'refusal');
   assert.equal(releases().length,3,'a refusal is not resent');
   // An answered release opens the timer; the drawer's button goes with the page's.
   state.refuse=null;
   await second.click();
   await page.waitForFunction(()=>document.getElementById('stateBadge').textContent.trim()==='OPEN',null,{timeout:5000});
   assert.equal(await timerState(origin),'open');
   assert.equal(await second.isVisible(),false,'not offered once the timer is open');
   assert.equal(await page.locator('#settingsPanel').isVisible(),true,'the drawer stays open');
   await escapeReturnsToGear(page,'390');
  });

  await scenario(browser,'drawer-second-button-past-pending-command',{},async({page,origin,state,releases,openSettings,second})=>{
   state.hang=/timer\/adjust/;
   await page.locator('[data-adjust="60000"]').click();
   await page.waitForTimeout(300);
   await openSettings();
   assert.equal(await second.isEnabled(),true,'a pending command does not hold Unlock now back');
   await second.click();
   await page.waitForTimeout(600);
   assert.equal(releases().length,1,'release bypasses the command queue');
   assert.equal(await timerState(origin),'open');
  });

  await scenario(browser,'drawer-release-1280',{width:1280,height:800},async({page,origin,releases,drawer,openSettings,main,second})=>{
   await openSettings();
   assert.deepEqual(await drawer(),{modal:'false',inert:false,docked:true},'wide screens: not modal while a session runs');
   assert.equal(await second.isVisible(),false,'the page button is used, not a second one');
   const boxes=await page.evaluate(()=>Object.fromEntries(['pauseButton','stopButton','sealButton','settingsPanel'].map(id=>[id,document.getElementById(id).getBoundingClientRect().toJSON()])));
   assert(boxes.settingsPanel.left>=boxes.sealButton.right,'the drawer covers none of the session buttons');
   assert.equal(await onTop(main),true,'Unlock now is not covered');
   assert.equal(await onTop(page.locator('#sealButton')),true,'Lock controls is not covered');
   await main.click();
   await page.waitForFunction(()=>document.getElementById('stateBadge').textContent.trim()==='OPEN',null,{timeout:5000});
   assert.equal(releases().length,1);
   assert.equal(await timerState(origin),'open');
   assert.deepEqual(await drawer(),{modal:'true',inert:true,docked:false},'modal again once no session runs');
   assert.equal(await page.evaluate(()=>document.getElementById('settingsPanel').contains(document.activeElement)),true,'focus moves into the drawer');
   await escapeReturnsToGear(page,'1280');
  });

  await scenario(browser,'drawer-modal-without-session-1280',{width:1280,height:800,session:false},async({page,drawer,openSettings,second})=>{
   await openSettings();
   assert.deepEqual(await drawer(),{modal:'true',inert:true,docked:false},'no session: the drawer stays modal');
   assert.equal(await second.isVisible(),false);
   assert.equal(await page.locator('#settingsLockedNote').isVisible(),false);
   // Tab stays inside the modal drawer.
   for(let i=0;i<40;i++)await page.keyboard.press('Tab');
   assert.equal(await page.evaluate(()=>document.getElementById('settingsPanel').contains(document.activeElement)),true,'focus is trapped');
   await escapeReturnsToGear(page,'no session');
  });

  await scenario(browser,'drawer-widths',{width:1280,height:800},async({page,drawer,openSettings})=>{
   await openSettings();
   for(const width of [900,1000,1100,1239,WIDE,1280,1366,1440,1920]){
    await page.setViewportSize({width,height:800});
    await page.waitForTimeout(200);
    const result=await drawer();
    const box=await page.evaluate(()=>({panel:document.getElementById('settingsPanel').getBoundingClientRect().left,
     stop:document.getElementById('stopButton').getBoundingClientRect().right,seal:document.getElementById('sealButton').getBoundingClientRect().right,
     panelWidth:document.getElementById('settingsPanel').getBoundingClientRect().width}));
    if(width>=WIDE){
     assert.equal(result.docked,true,width+': docked');
     assert(box.panel>=box.seal+4,width+': drawer clear of Lock controls');
     assert(box.panelWidth>=360,width+': drawer keeps a usable width');
    }else{
     assert.deepEqual(result,{modal:'true',inert:true,docked:false},width+': modal below the breakpoint');
     assert.equal(await page.locator('#drawerUnlock').isVisible(),true,width+': the drawer carries Unlock now');
    }
   }
  });

  await scenario(browser,'no-status-first-screen',{noStatus:true},async({page,origin,releases})=>{
   await page.locator('#connectionWarning').waitFor({state:'visible',timeout:40000});
   for(const [width,height] of [[320,568],[390,844],[1280,800]]){
    await page.setViewportSize({width,height});
    await page.evaluate(()=>window.scrollTo(0,0));
    await page.waitForTimeout(200);
    for(const id of ['setupControls','fixedDuration','startButton'])
     assert.equal(await page.locator('#'+id).isVisible(),false,`${width}: ${id} waits for the first status`);
    await page.screenshot({path:path.join(out,`no-status-${width}-${engine}.png`)});
    const layout=await page.evaluate(()=>{const box=id=>{const r=document.getElementById(id).getBoundingClientRect();return {top:Math.round(r.top),bottom:Math.round(r.bottom),width:Math.round(r.width)};};
     return {viewport:innerHeight,scrollY,card:box('connectionWarning'),unlock:box('stopButton'),dial:box('timerDial'),header:box('stateBadge')};});
    const fits=[layout.card,layout.unlock].map(r=>r.width>0&&r.top>=0&&r.bottom<=layout.viewport);
    assert.deepEqual(fits,[true,true],`${width}x${height}: the card and Unlock now are on the first screen ${JSON.stringify(layout)}`);
   }
   await page.locator('#stopButton').click();
   await page.waitForTimeout(600);
   assert.equal(releases().length,1);
   assert.equal(await timerState(origin),'open');
  });

  await scenario(browser,'setup-after-first-status',{session:false},async({page})=>{
   assert.equal(await page.locator('#setupControls').isVisible(),true,'the setup form appears with the first status');
   assert.equal(await page.locator('#startButton').isVisible(),true);
  });

  // The sticky session line never pans the drawer sideways or clips it.
  for(const width of [320,390]){
   await scenario(browser,'drawer-no-sideways-'+width,{width},async({page,openSettings})=>{
    await openSettings();
    const measure=()=>page.locator('.settings-scroll').evaluate(el=>({scroll:el.scrollWidth,client:el.clientWidth,left:el.scrollLeft,top:document.getElementById('settingsLockedNote').getBoundingClientRect().top-el.getBoundingClientRect().top}));
    const before=await measure();
    assert(before.scroll<=before.client,width+': .settings-scroll scrollWidth '+before.scroll+' > clientWidth '+before.client);
    assert(before.top>=0,width+': the session line is not clipped at the top ('+before.top+')');
    await page.locator('.settings-scroll').evaluate(el=>{el.scrollTop=el.scrollHeight;});
    await page.waitForTimeout(300);
    const after=await measure();
    assert(after.scroll<=after.client&&after.left===0,width+': no sideways scroll after scrolling');
    assert(after.top>=0,width+': the sticky line is not clipped ('+after.top+')');
   });
  }

  // The drawer's Unlock now stays on screen: opened from the connection chip
  // (which scrolls to Network) and after scrolling to the bottom.
  for(const via of ['chip','scroll']){
   await scenario(browser,'drawer-unlock-sticky-'+via,{},async({page,origin,state,openSettings,second,releases})=>{
    if(via==='chip'){
     state.failStatus=true;
     await page.locator('#connectionWarning').waitFor({state:'visible',timeout:40000});
     await page.locator('#connectionShortcut').click();
     await page.waitForTimeout(1200);
    }else{
     await openSettings();
     await page.locator('.settings-scroll').evaluate(el=>{el.scrollTop=el.scrollHeight;});
     await page.waitForTimeout(400);
    }
    const scrolled=await page.locator('.settings-scroll').evaluate(el=>el.scrollTop);
    assert(scrolled>200,via+': the drawer scrolled ('+scrolled+')');
    const box=await second.boundingBox();
    assert(box&&box.y>=0&&box.y+box.height<=844,via+': the drawer Unlock now is in view');
    assert.equal(await onTop(second),true,via+': not covered');
    await second.click();
    await page.waitForTimeout(800);
    assert.equal(releases().length,1,via+': pressable');
    state.failStatus=false;
    assert.equal(await timerState(origin),'open');
   });
  }

  // Docked: no page control is covered, banner actions included.
  for(const width of [1240,1280,1440]){
   await scenario(browser,'docked-covers-nothing-'+width,{width,height:800},async({page,state,openSettings,drawer})=>{
    state.failStatus=true;
    await page.locator('#connectionWarning').waitFor({state:'visible',timeout:40000});
    await openSettings();
    assert.deepEqual(await drawer(),{modal:'false',inert:false,docked:true},width+': docked');
    const covered=await page.evaluate(()=>{
     const panel=document.getElementById('settingsPanel').getBoundingClientRect(),bad=[];
     const nodes=[...document.querySelectorAll('.shell button, .shell a[href], .shell input, .shell select, .shell summary, .shell [tabindex]:not([tabindex="-1"])')];
     let checked=0;
     for(const el of nodes){
      if(!el.getClientRects().length||getComputedStyle(el).visibility==='hidden')continue;
      el.scrollIntoView({block:'center',inline:'center'});
      const r=el.getBoundingClientRect();if(!r.width||!r.height)continue;
      checked++;
      const x=r.left+r.width/2,y=r.top+r.height/2,hit=document.elementFromPoint(x,y);
      if(r.right>panel.left||!hit||!(hit===el||el.contains(hit)))bad.push((el.id||el.className||el.tagName)+'');
     }
     return {checked,bad,retry:nodes.includes(document.getElementById('connectionRetry'))};
    });
    assert(covered.checked>=8,width+': checked '+covered.checked+' controls');
    assert.equal(covered.retry,true,width+': Check again is among them');
    assert.deepEqual(covered.bad,[],width+': page controls covered by the docked drawer');
   });
  }

  console.log('PASS '+engine+': drawer Unlock now at 390 (same release, no queue, new id per press, never resent), page Unlock now beside a non-modal drawer at 1280, modal without a session, breakpoint '+WIDE+' px, setup form hidden until the first status, drawer Unlock now kept in view (chip and scroll), docked drawer covers no page control at 1240/1280/1440, no sideways drawer scroll at 320/390.');
  fs.writeFileSync(path.join(out,'RESULT-'+engine+'.json'),JSON.stringify({passed:true,engine},null,2));
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
