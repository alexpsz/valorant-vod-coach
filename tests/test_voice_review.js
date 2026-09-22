'use strict';
// Browser-independent media lifecycle and request-boundary checks. Run with node.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');

function setup({ready=true}={}) {
  class Element {
    constructor(){this.events=new Map();this.dataset={};this.innerHTML='';this.textContent='';this.value='';this.disabled=false;this.hidden=false;this.classList={add(){}};this.paused=true;this.readyState=ready?2:0;this.currentTime=0;this.duration=20;this.muted=false;this.volume=1;this.error=null;}
    addEventListener(k,fn){if(!this.events.has(k))this.events.set(k,new Set());this.events.get(k).add(fn);}
    removeEventListener(k,fn){this.events.get(k)?.delete(fn);}
    emit(k){for(const fn of [...(this.events.get(k)||[])])fn();}
    play(){if(this.paused){this.paused=false;this.emit('play');}return Promise.resolve();}
    pause(){if(!this.paused){this.paused=true;this.emit('pause');}}
    setAttribute(k,v){this[k]=v;}removeAttribute(k){delete this[k];}load(){}scrollIntoView(){}
    click(){return this.onclick?.();}querySelector(s){return nodes.get(s);}querySelectorAll(){return [];}
  }
  const nodes=new Map();
  ['#source-preview','#source-window','.voice-card','#voice-clip','#timing-video','#timing-status','#timing-matched','#timing-mismatch','#timing-position','#timing-duration','#timing-note','#close-timing'].forEach(s=>nodes.set(s,new Element()));
  nodes.get('.voice-card').dataset.segment='s1';
  const clip=nodes.get('#voice-clip'),video=nodes.get('#timing-video'),other=new Element();clip.duration=3;
  const document={querySelector:s=>nodes.get(s),querySelectorAll:s=>s==='video,audio'?[clip,video,other]:[]};
  const box={window:{},document,console,encodeURIComponent};vm.createContext(box);
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../valorant_prep/web/voice-review.js'),'utf8'),box);
  const draft={draft_id:'test',revision:7,context:{participants:[{participant_id:'ally-01',agent_label:'暮蝶',slot:1}]},sources:[{source_id:'pov',role:'pov'}],segments:[{segment_id:'s1',source_id:'pov',stream_index:2,clip_path:'s1.wav',source_window_ms:[10000,13000]}],audio_timing:{segments:[{segment_id:'s1',clip_source_window_ms:[10000.25,13000.25],clip_duration_s:3,current_check:{status:'MATCHED'}}]}};
  const requests=[];let revision=7;
  box.window.VoiceReview.bind({draft,api:async(...args)=>{requests.push(args);return {...draft,revision:revision+1};},draftPath:s=>'/api/drafts/test'+s,act:fn=>fn(),adopt(){},render(){},save:async()=>{revision=8;},isDirty:()=>true,getRevision:()=>revision,selectSegment(){}});
  return {ui:box.window.VoiceReview,nodes,clip,video,other,draft,requests,open:()=>nodes.get('#source-preview').click()};
}

test('counts and scores retain uncertainty and do not manufacture probabilities',()=>{
  const {ui,draft}=setup();
  draft.voice_feedback={participants:[{participant_id:'ally-01',human_confirmed_segments:3,effective_references:1,automatic_candidates:4,candidate_segment_ids:['s1'],prediction_status:'UNCALIBRATED',accuracy:null}]};
  draft.speaker_map={assignments:[{segment_id:'s1',top1:{participant_id:'ally-01',similarity:.918},top2:{participant_id:'ally-02',similarity:.701},margin:.217}]};
  draft.last_annotation_impact={added_candidates:0,withdrawn_candidates:1,reassigned_candidates:0,from_revision:6,to_revision:7,changes:[{segment_id:'s1',change_type:'CONFIRMED_CANDIDATE',from_state:'INFERRED_FROM_USER_ANCHOR',to_state:'USER_CONFIRMED_ANCHOR'}]};
  const html=ui.feedback(draft)+ui.matching(draft,'s1');
  assert.match(html,/有效参考/);assert.match(html,/自动分组混入别人不会使参考失效/);assert.match(html,/预测可靠性未校准/);assert.match(html,/0\.9180/);assert.match(html,/0\.7010/);assert.doesNotMatch(html,/91\.8%/);assert.match(html,/已人工确认，移出候选/);
});

test('legacy group blockers explain refresh without blaming human labels',()=>{
  const {ui,draft}=setup();
  draft.voice_feedback={participants:[{participant_id:'ally-01',human_confirmed_segments:3,effective_references:0,automatic_candidates:0,candidate_segment_ids:[],reference_blockers:[{code:'MIXED_CLUSTER',count:3,segment_ids:['s1']}]}]};
  const html=ui.feedback(draft);
  assert.match(html,/旧分组规则曾暂停匹配；刷新后按单段人工参考重新计算/);
  assert.match(html,/data-voice-blockers="ally-01"/);assert.match(html,/查看相关确认片段/);
  assert.doesNotMatch(html,/标注错误|请继续补标|准确率：0/);
});

test('enabled references with no matching candidate are not displayed as invalid',()=>{
  const {ui,draft}=setup();
  draft.voice_feedback={participants:[{participant_id:'ally-01',human_confirmed_segments:3,effective_references:3,automatic_candidates:0,candidate_segment_ids:[],reference_blockers:[]}]};
  const html=ui.feedback(draft);
  assert.match(html,/声音参考已启用；当前没有达到候选条件的未确认片段/);
  assert.doesNotMatch(html,/旧分组规则曾暂停匹配|data-reference-blocker/);
});

test('reopening a timing check preserves its escaped note',()=>{
  const {draft,open,nodes}=setup();draft.audio_timing.segments[0].current_check={status:'MISMATCH',note:'"前一人结束后" <仍有文字>'};open();
  assert.match(nodes.get('#source-window').innerHTML,/value="&quot;前一人结束后&quot; &lt;仍有文字&gt;"/);
  assert.doesNotMatch(nodes.get('#source-window').innerHTML,/<仍有文字>/);
});

test('audio owns a sample-rounded clock and all video playback stays muted',async()=>{
  const {open,clip,video,other,nodes,ui}=setup();open();
  clip.currentTime=1.2;await clip.play();
  assert.ok(Math.abs(video.currentTime-11.20025)<1e-8);assert.equal(video.muted,true);assert.equal(video.volume,0);assert.equal(video.paused,false);
  video.muted=false;video.volume=1;video.emit('volumechange');assert.equal(video.muted,true);assert.equal(video.volume,0);
  await other.play();assert.equal(other.paused,true);
  video.emit('seeked');video.currentTime=12;video.emit('seeking');video.emit('seeked');assert.ok(Math.abs(clip.currentTime-1.99975)<1e-8);
  clip.pause();assert.equal(video.paused,true);await clip.play();clip.emit('ended');assert.equal(video.paused,true);
  ui.stop();assert.equal(clip.paused,true);assert.equal(video.paused,true);assert.equal([...clip.events.values()].reduce((a,x)=>a+x.size,0),0);
  assert.match(nodes.get('#source-window').innerHTML,/音轨 2/);assert.match(nodes.get('#source-window').innerHTML,/本段/);
});

test('preview errors stop both players and cannot be accepted as a matched segment',async()=>{
  const {open,clip,video,nodes,requests}=setup();open();await clip.play();video.emit('error');
  assert.equal(clip.paused,true);assert.equal(video.paused,true);assert.equal(nodes.get('#timing-matched').disabled,true);
  assert.equal(nodes.get('#timing-mismatch').disabled,true);
  await assert.rejects(nodes.get('#timing-matched').click(),/当前无法核对/);
  await assert.rejects(nodes.get('#timing-mismatch').click(),/当前无法核对/);assert.equal(requests.length,0);
  assert.match(nodes.get('#timing-status').textContent,/已停止同步播放/);
});

test('a timing check uses the saved current revision and only the selected segment',async()=>{
  const {open,nodes,requests,clip,video}=setup();open();nodes.get('#timing-note').value='本段已试听';
  await nodes.get('#timing-matched').click();
  assert.equal(requests.length,1);const [route,method,body]=requests[0];
  assert.equal(route,'/api/drafts/test/timing-checks');assert.equal(method,'POST');assert.equal(body.expected_revision,8);assert.equal(body.segment_id,'s1');assert.equal(body.status,'MATCHED');assert.equal(body.note,'本段已试听');assert.equal(body.scope,undefined);assert.equal(body.whole_source_sync_verified,undefined);assert.equal(clip.paused,true);assert.equal(video.paused,true);
});

test('unloaded media never enables a matched check',async()=>{
  const {open,nodes,requests}=setup({ready:false});open();
  await assert.rejects(nodes.get('#timing-matched').click(),/先成功载入/);assert.equal(requests.length,0);
});

test('stale or unavailable timing evidence cannot be labelled matched or mismatched',async()=>{
  for(const [status,reason] of [['STALE','SOURCE_FINGERPRINT_CHANGED'],['STALE','CHECKED_MEDIA_CHANGED_OR_UNAVAILABLE'],['UNAVAILABLE','LISTENING_CLIP_UNAVAILABLE'],['ISSUE','SOURCE_MODEL_DURATION_MISMATCH'],['ISSUE','MISSING_SOURCE_AUDIO_IN_WINDOW']]){
    const {draft,open,nodes,requests}=setup();Object.assign(draft.audio_timing.segments[0],{status,reason,current_check:null});open();
    assert.equal(nodes.get('#timing-matched').disabled,true);assert.equal(nodes.get('#timing-mismatch').disabled,true);
    await assert.rejects(nodes.get('#timing-matched').click(),/当前无法核对/);assert.equal(requests.length,0);
  }
});

test('an obsolete check can be replaced when the current timing mapping is valid',async()=>{
  const {draft,open,nodes,requests}=setup();
  Object.assign(draft.audio_timing.segments[0],{status:'STALE',reason:'CHECK_EVIDENCE_OR_TIMING_CHANGED',current_check:null});
  open();
  assert.equal(nodes.get('#timing-matched').disabled,false);assert.equal(nodes.get('#timing-mismatch').disabled,false);
  await nodes.get('#timing-matched').click();
  assert.equal(requests.length,1);assert.equal(requests[0][2].segment_id,'s1');assert.equal(requests[0][2].status,'MATCHED');assert.equal(requests[0][2].expected_revision,8);
});
