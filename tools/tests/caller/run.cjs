const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const {webcrypto} = require('node:crypto');
// Offline behavior checks; no Agora SDK, network, microphone, or credentials required.
const file = require('node:path').resolve(__dirname, '../../../service/web/index.html');
const source = [...fs.readFileSync(file, 'utf8').matchAll(/<script>([\s\S]*?)<\/script>/g)].map(match=>match[1]).join('\n');
new vm.Script(source);
const deferred = () => {let resolve, reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
const flush = async () => {for(let i=0;i<30;i++)await Promise.resolve();};
const ID='a'.repeat(32), ID2='b'.repeat(32);
const grant = (overrides={}) => ({appId:'test-app',channel:'stackchan-human-'+ID,uid:'20002',robotUid:'20001',token:'test-only-token',ttl:600,expiresAt:Math.floor(Date.now()/1000)+600,...overrides});
const snapshot = (state='ringing',rtc=null,reason='',id=ID) => ({call:{id,caller:'Alex',state,reason},rtc});
const created = (id=ID) => ({call_id:id,access_token:'test-only-capability-'+id,...snapshot('ringing',null,'',id)});
function microphone(){
  const media={readyState:'live',getSettings:()=>({deviceId:'airpods'})};
  return {stops:0,closes:0,muted:false,getMediaStreamTrack:()=>media,getTrackLabel:()=> 'Test AirPods',getVolumeLevel:()=>0,
    stop(){this.stops++;},close(){this.closes++;media.readyState='ended';},setMuted(value){this.muted=value;return Promise.resolve();}};
}
function remote(uid='20001') {return {uid,hasAudio:true,audioTrack:{plays:0,stops:0,play(){this.plays++;},stop(){this.stops++;}}};}
function harness(options={}){
  const elements=new Map(),timers=new Map(),intervals=[],events={},requests=[],clients=[],mics=[],enumerations=[];
  let clock=0,timerId=0,polls=0,creates=0;
  function element(id){if(!elements.has(id))elements.set(id,{value:id==='name'?'Alex':'',textContent:id==='call-state'?'Checking availability':'',disabled:false,hidden:false,children:[],dataset:{},style:{},classList:{add(){},remove(){},toggle(){}},setAttribute(){},focus(){},addEventListener(name,fn){this['on'+name]=fn;},appendChild(v){this.children.push(v);},replaceChildren(...values){this.children=values;this.value=values[0]?.value||'';}});return elements.get(id);}
  const location={hash:options.invite?'#invite='+options.invite:'',pathname:'/',search:'',origin:'https://calls.example.test',protocol:'https:'},replacements=[];
  const forbiddenStorage=new Proxy({},{get(){throw Error('browser storage must not be accessed');},set(){throw Error('browser storage must not be written');}});
  const context={document:{body:element('body'),getElementById:element,createElement:()=>({value:'',textContent:'',style:{},classList:{toggle(){}}})},navigator:{mediaDevices:{enumerateDevices:async()=>[]}},requestAnimationFrame:()=>{},crypto:webcrypto,Uint8Array,TextEncoder,Date,Math,Set,Error,Number,Array,Promise,URL,URLSearchParams,
    localStorage:forbiddenStorage,sessionStorage:forbiddenStorage,
    location,history:{replaceState:(_state,_title,url)=>{replacements.push(url);location.hash='';}},
    performance:{now:()=>clock},AbortSignal:{timeout:()=>({})},window:{addEventListener:(name,fn)=>{events[name]=fn;}},
    setTimeout:(fn,ms)=>{const id=++timerId;timers.set(id,{fn,ms});return id;},clearTimeout:id=>timers.delete(id),clearInterval:()=>{},setInterval:fn=>{intervals.push(fn);return intervals.length;},
    fetch:async(path,init={})=>{const request={path,...init,body:init.body?JSON.parse(init.body):null};requests.push(request);let value;
      if(path==='/auth/config')value=options.authConfig?await options.authConfig():{required:true,mode:'password'};
      else if(path==='/auth/session')value=options.exchange?await options.exchange(request):{access_token:'s'.repeat(43),expires_at:Math.floor(Date.now()/1000)+28800};
      else if(path==='/status')value=options.status?await options.status(request):{device_online:true,busy:false};
      else if(path==='/calls')value=options.create?await options.create(++creates,request):created();
      else if(path==='/calls/poll')value=options.poll?await options.poll(++polls,request):snapshot();
      else if(path==='/calls/end')value=snapshot('ended');else throw Error('unexpected path');
      if(value?.httpError)return {ok:false,status:value.status||401,json:async()=>({error:value.httpError})};return {ok:true,status:200,json:async()=>value};},
    AgoraRTC:{setLogLevel(){},getMicrophones:async skip=>{enumerations.push(skip);return [{deviceId:'airpods',label:'Test AirPods'}];},resumeAudioContext(){},
      createMicrophoneAudioTrack:async config=>{const track=options.microphone?await options.microphone(config):microphone();mics.push(track);return track;},
      createClient:()=>{const client={remoteUsers:options.remoteUsers||[],handlers:{},joins:[],publishes:[],unpublishes:[],subscriptions:[],leaves:0,
        on(name,fn){this.handlers[name]=fn;},join(...args){this.joins.push(args);return options.join?options.join():Promise.resolve('20002');},
        publish(track){this.publishes.push(track);return options.publish?options.publish(track):Promise.resolve();},
        unpublish(track){this.unpublishes.push(track);return Promise.resolve();},
        subscribe(user,type){this.subscriptions.push([user.uid,type]);return options.subscribe?options.subscribe(user):Promise.resolve();},
        leave(){this.leaves++;return Promise.resolve();}};clients.push(client);return client;}}
  };
  vm.createContext(context);vm.runInContext(source,context);
  return {context,element,events,requests,clients,mics,enumerations,timers,intervals,location,replacements,
    click:id=>element(id).onclick(),tickMeter:()=>intervals.forEach(fn=>fn()),clock:value=>{clock=value;},
    submitPassword(value){element('call-password').value=value;return element('password-access').onsubmit({preventDefault(){}});},
    submitInvitation(value){element('invitation-link').value=value;return element('invitation-recovery').onsubmit({preventDefault(){}});},
    state:()=>vm.runInContext('UI.state',context),start:(args={})=>context.startCall({name:'Alex',password:'test-password',deviceId:'airpods',...args}),end:()=>context.endCall(),mute:value=>context.setMuted(value),
    calls:path=>requests.filter(r=>r.path===path),
    expireAccess(){const id=vm.runInContext('accessTimer',context);const timer=timers.get(id);assert.ok(timer);timers.delete(id);timer.fn();},
    async runPresence(){const id=vm.runInContext('presenceTimer',context),timer=timers.get(id);assert.ok(timer);timers.delete(id);await timer.fn();await flush();},
    async runPoll(){const a=vm.runInContext('attempt',context);if(a){const timer=timers.get(a.pollTimer);if(timer){timers.delete(a.pollTimer);await timer.fn();}}await flush();}
  };
}

const tests=[];function test(name,fn){tests.push([name,fn]);}
const activeOptions=extra=>({remoteUsers:[remote()],poll:()=>snapshot('active',grant()),...extra});
test('page load never opens microphone, authenticates or creates call',async()=>{
  const h=harness();await flush();assert.equal(h.mics.length,0);assert.equal(h.requests.length,0);assert.equal(h.state(),'idle');
});
test('password precedes mic and call; ringing never publishes',async()=>{
  const h=harness();await h.start();await flush();assert.equal(h.state(),'calling');assert.equal(h.clients.length,0);
  assert.deepEqual(h.requests.slice(0,4).map(r=>r.path),['/auth/config','/auth/session','/status','/calls']);
  assert.equal(h.calls('/auth/session')[0].body.password,'test-password');
  assert.equal(h.calls('/calls')[0].headers.Authorization,'Bearer '+'s'.repeat(43));
  await h.end();assert.equal(h.mics[0].closes,1);assert.equal(h.state(),'ended');assert.equal(h.calls('/calls/end').length,1);
});
test('incorrect password does not open mic or call',async()=>{
  const h=harness({exchange:()=>({httpError:'password_invalid'})});await h.start();assert.equal(h.state(),'error');
  assert.equal(h.mics.length,0);assert.equal(h.calls('/calls').length,0);assert.match(h.element('statusText').textContent,/Incorrect password/);
});
test('offline and busy prevent mic acquisition',async()=>{
  for(const status of [{device_online:false,busy:false},{device_online:true,busy:true}]){
    const h=harness({status:()=>status});await h.start();assert.equal(h.state(),'error');assert.equal(h.mics.length,0);assert.equal(h.calls('/calls').length,0);
  }
});
test('selected microphone and existing encoder retained',async()=>{
  let config;const h=harness({microphone:c=>{config=c;return microphone();}});await h.start();
  assert.equal(config.microphoneId,'airpods');assert.equal(config.encoderConfig.sampleRate,16000);assert.equal(config.encoderConfig.bitrate,32);assert.equal(config.encoderConfig.stereo,false);
});
test('cancel during password exchange prevents subsequent mic/call',async()=>{
  const d=deferred(),h=harness({exchange:()=>d.promise});const start=h.start();await flush();await h.end();
  d.resolve({access_token:'s'.repeat(43),expires_at:Math.floor(Date.now()/1000)+28800});await start;
  assert.equal(h.mics.length,0);assert.equal(h.calls('/calls').length,0);assert.equal(h.state(),'ended');
});
test('cancel during mic prompt closes late track without call',async()=>{
  const d=deferred(),track=microphone(),h=harness({microphone:()=>d.promise});const start=h.start();await flush();await h.end();d.resolve(track);await start;
  assert.equal(track.closes,1);assert.equal(h.calls('/calls').length,0);
});
test('late call creation after cancellation is explicitly ended',async()=>{
  const d=deferred(),h=harness({create:()=>d.promise});const start=h.start();await flush();await h.end();d.resolve(created());await start;await flush();
  assert.equal(h.calls('/calls/end').length,1);assert.equal(h.clients.length,0);
});
test('accepted call joins correct UID and channel, confirms grant before publishing',async()=>{
  const h=harness(activeOptions());await h.start();await flush();const c=h.clients[0];
  assert.deepEqual(c.joins[0].slice(0,4),['test-app','stackchan-human-'+ID,'test-only-token','20002']);
  assert.equal(h.calls('/calls/poll').length,2);assert.equal(c.publishes.length,1);assert.equal(h.state(),'connected');
  assert.equal(c.subscriptions[0][0],'20001');
  await h.end();assert.equal(h.mics[0].closes,1);assert.ok(c.leaves>0);assert.equal(h.state(),'ended');
});
test('call ended during join never publishes',async()=>{
  const d=deferred(),h=harness(activeOptions({join:()=>d.promise,poll:n=>n===1?snapshot('active',grant()):snapshot('ended')}));
  await h.start();await flush();d.resolve();await flush();assert.equal(h.clients[0].publishes.length,0);assert.equal(h.mics[0].closes,1);
});
test('local hangup during join never publishes',async()=>{
  const d=deferred(),h=harness(activeOptions({join:()=>d.promise}));await h.start();await flush();const end=h.end();
  assert.equal(h.mics[0].closes,1);d.resolve();await end;await flush();assert.equal(h.clients[0].publishes.length,0);
});
test('malformed grant fails closed',async()=>{
  const h=harness({poll:()=>snapshot('active',grant({uid:'20001'}))});await h.start();await flush();assert.equal(h.clients.length,0);assert.equal(h.mics[0].closes,1);assert.equal(h.state(),'error');
});
test('mute drives actual track; remote mouth remains driven by remote audio',async()=>{
  const h=harness(activeOptions());await h.start();await flush();h.mics[0].getVolumeLevel=()=>.6;
  h.clients[0].remoteUsers[0].audioTrack.getVolumeLevel=()=>.7;
  await h.mute(true);assert.equal(h.mics[0].muted,true);h.tickMeter();assert.equal(vm.runInContext('A.mouthT',h.context),.7);
  assert.equal(vm.runInContext('UI.muted',h.context),true);await h.mute(false);assert.equal(h.mics[0].muted,false);
});
test('second call reuses memory-only session; expiry requires password',async()=>{
  const h=harness();await h.start();await h.end();await h.start({password:''});assert.equal(h.calls('/auth/session').length,1);
  await h.end();h.expireAccess();await h.start({password:''});assert.equal(h.state(),'error');assert.equal(h.calls('/calls').length,2);
});
test('session revoked server-side clears access before call',async()=>{
  const h=harness({status:()=>({httpError:'session_expired'})});await h.start();assert.equal(h.state(),'error');assert.equal(h.mics.length,0);assert.equal(vm.runInContext('accessValid()',h.context),false);
});
test('pagehide closes tracks and sends keepalive end',async()=>{
  const h=harness(activeOptions());await h.start();await flush();h.events.pagehide();await flush();
  assert.equal(h.mics[0].closes,1);assert.equal(h.calls('/calls/end')[0].keepalive,true);assert.equal(vm.runInContext('callerSession',h.context),'');
});
test('remote departure, expired token, poll failure all close microphone',async()=>{
  for(const event of ['user-left','token-privilege-did-expire','connection-state-change']){
    const h=harness(activeOptions());await h.start();await flush();h.clients[0].handlers[event](event==='user-left'?{uid:'20001'}:'DISCONNECTED');await flush();assert.equal(h.mics[0].closes,1);
  }
  const h=harness({poll:()=>{throw Error('network');}});await h.start();await flush();assert.equal(h.mics[0].closes,1);assert.equal(h.state(),'error');
});
test('autoplay recovery is available',async()=>{
  const h=harness(activeOptions());await h.start();await flush();h.context.AgoraRTC.onAutoplayFailed();assert.equal(h.element('resume-playback').hidden,false);
  h.click('resume-playback');assert.equal(h.element('resume-playback').hidden,true);
});
test('connected rendering never resets elapsed timer on polling',async()=>{
  const h=harness(activeOptions());await h.start();await flush();vm.runInContext('UI.t0=123',h.context);await h.runPoll();assert.equal(vm.runInContext('UI.t0',h.context),123);
});
(async()=>{let failed=0;for(const [name,fn] of tests){try{await fn();console.log('PASS '+name);}catch(e){failed++;console.error('FAIL '+name,e);}}console.log(`${tests.length-failed}/${tests.length} passed`);process.exitCode=failed?1:0;})();
