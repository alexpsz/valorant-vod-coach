"""Small browser-independent checks for local UI data and failure boundaries."""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "valorant_prep" / "web" / "app.js"


@unittest.skipUnless(shutil.which("node"), "Node is unavailable; UI checks SKIP")
class WebStaticTests(unittest.TestCase):
    def test_poll_reconnect_refreshes_token_and_rejects_stale_draft(self):
        script = r"""
const vm=require('vm'),fs=require('fs');
const jobs=new Map(),classes=new Set();let next=0;
const node={textContent:'',innerHTML:'',addEventListener(){}};
const box={console,AbortController,URL,Set,Map,JSON,encodeURIComponent,
 setTimeout(fn){jobs.set(++next,fn);return next;},clearTimeout(id){jobs.delete(id);},
 document:{querySelector:()=>node,querySelectorAll:()=>[],body:{classList:{add:x=>classes.add(x),remove:x=>classes.delete(x)}}},
 window:{addEventListener(){}},localStorage:{},navigator:{}};
vm.createContext(box);
vm.runInContext(fs.readFileSync(process.argv[1],'utf8').replace(/boot\(\);\s*$/, ''),box);
async function runNext(){const [id,fn]=jobs.entries().next().value;jobs.delete(id);await fn();}
(async()=>{
 vm.runInContext(`notice=()=>{};render=()=>{};adopt=d=>{state.draft=d};state.projectRoot='project';state.draft={draft_id:'a',revision:1,processing:{status:'PROCESSING'}};api=async()=>{throw Error('offline')};startPoll();`,box);
 await runNext();if(!classes.has('service-offline'))throw Error('missing offline state');
 vm.runInContext(`api=async path=>path==='/api/session'?{project_root:'project',token:'fresh'}:{draft_id:'a',revision:2,processing:{status:'WITH_GAPS',stage:'interrupted'}}`,box);
 await runNext();
 if(classes.has('service-offline')||vm.runInContext(`state.token!=='fresh'||state.draft.revision!==2`,box))throw Error('reconnect failed');
 jobs.clear();
 vm.runInContext(`state.draft={draft_id:'a',processing:{status:'PROCESSING'}};api=async path=>{if(path==='/api/session')return {project_root:'project',token:'old'};state.draft={draft_id:'b',processing:{status:'DRAFT'}};return {draft_id:'a',processing:{status:'READY'}}};startPoll();`,box);
 await runNext();if(vm.runInContext(`state.draft.draft_id!=='b'`,box))throw Error('stale response replaced current draft');
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        subprocess.run(["node", "-e", script, str(JS)], check=True, capture_output=True)

    def test_javascript_syntax(self):
        for script in (JS, JS.with_name("file-picker.js")):
            subprocess.run(["node", "--check", str(script)], check=True, capture_output=True)

    def test_restore_and_request_boundaries(self):
        script = r"""
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const nodes=new Map(),memory=new Map();
const node=key=>{if(!nodes.has(key))nodes.set(key,{textContent:'',innerHTML:'',classList:{add(){},remove(){}},addEventListener(){}});return nodes.get(key);};
const box={console,URL,Set,Map,JSON,encodeURIComponent,setInterval:()=>1,clearInterval(){},setTimeout:()=>1,clearTimeout(){},AbortController,
 document:{querySelector:node,querySelectorAll:()=>[],body:node('body')},
 window:{addEventListener(){}},localStorage:{getItem:k=>memory.get(k)||null,setItem:(k,v)=>memory.set(k,v)},
 fetch:async()=>{throw new Error('unexpected network')},navigator:{}};
vm.createContext(box);
let source=fs.readFileSync(process.argv[1],'utf8').replace(/boot\(\);\s*$/, '');
vm.runInContext(source,box);
vm.runInContext(`
(async()=>{
 if(esc('<img src=x onerror="run()">').includes('<'))throw Error('unsafe HTML');
 const c=defaults();if(c.participants.length!==10 || c.participants[0].team!=='ally')throw Error('invalid roster');
 if(c.participants.some(p=>p.is_self))throw Error('preselected recorder');
 state.catalog={maps:[],agents:[]};
 state.token='local-token';
 const d={draft_id:'test',revision:3,context:c,sources:[],processing:{status:'DRAFT'},segments:[],annotations:[],submissions:[]};
 localStorage.setItem('prep.edit.test',JSON.stringify({revision:2,context:{...c,focus:'unsaved local edit'},dirty:true,step:0,streams:['source:2']}));
 globalThis.fetch=async(path,options)=>({ok:true,json:async()=>d});
 await loadDraft('test');
 if(state.context.focus!=='unsaved local edit'||!state.dirty||!state.selectedStreams.has('source:2'))throw Error('reload erased local edit');
 if(state.draft.revision!==3)throw Error('restore lost server revision');
 globalThis.fetch=async(path,options)=>{if(options.headers['X-Prep-Token']!=='local-token')throw Error('missing mutation token');return {ok:false,status:409,json:async()=>({error:{code:'REVISION_CONFLICT',message:'new revision'}})};};
 let rejected=false;try{await save();}catch(e){rejected=e.status===409;}
 if(!rejected||state.context.focus!=='unsaved local edit'||!state.dirty)throw Error('failed save lost edit');
 state.submission={submission_id:'s-1',revision:3,analysis_status:'NOT_STARTED',preparation_status:'READY_FOR_AGENT_WITH_GAPS',handoff_path:'D:/local/handoff.json',directory:'D:/local',prompt:'Use this frozen snapshot'};
 if(!completionPage().includes('AI 战术分析尚未开始')||state.submission.analysis_status!=='NOT_STARTED')throw Error('false analysis state');
 if(completionPage().includes('READY_FOR_AGENT_WITH_GAPS'))throw Error('raw preparation status');
 if(outputText('AUTO')==='AUTO')throw Error('raw legacy output');
 if(document.querySelector('#draft-switch').innerHTML.includes(' · r3'))throw Error('technical revision exposed in draft menu');
 let writes=0;globalThis.fetch=async()=>{writes++;throw Error('unexpected request')};
 state.draft.sources=[];state.draft.processing={status:'DRAFT'};state.dirty=false;
 let missing='';try{await prepare()}catch(e){missing=e.message}
 if(!missing.includes('还没有登记录像')||writes||state.step!==1)throw Error('missing VOD not explained at audio entry');
 state.draft.sources=[{source_id:'pov-1',role:'pov',path:'D:/match.mkv',streams:[{index:2,codec_type:'audio',codec_name:'aac',channels:2}]}];
 state.selectedStreams.clear();missing='';try{await prepare()}catch(e){missing=e.message}
 if(!missing.includes('没有勾选音轨')||writes)throw Error('missing track not explained');
 state.selectedStreams.add('pov-1:2');
 if(chosenStreams().length!==1||!audioInputs().includes('match.mkv')||!audioInputs().includes('checked'))throw Error('audio page lost selected inputs');
 state.title='我的自定义复盘';globalThis.fetch=async(path,options)=>{const body=JSON.parse(options.body);if(body.title!=='我的自定义复盘'||body.selected_streams[0].stream_index!==2)throw Error('selection/name not saved');return {ok:true,json:async()=>({...state.draft,title:body.title,selected_streams:body.selected_streams})}};
 await save();if(!draftHeader().includes('我的自定义复盘'))throw Error('name not editable');
 const anchor={source_id:'pov-1',stream_index:1,source_window_ms:[2000,5000],source_fingerprint:{mtime_ns:12,size_bytes:34},evidence_version:'v1'};
 state.draft.segments=[{segment_id:'new-segment',...anchor}];
 state.draft.annotations=[{annotation_id:'old-ann',segment_id:'old-segment',action:'CONFIRM_SINGLE_SPEAKER',anchor_reference:anchor}];
 if(!annotationHistory().includes('data-segment="new-segment"'))throw Error('durable history not rebound');
 state.draft.annotations.push({annotation_id:'revoke-1',action:'REVOKE',supersedes:'old-ann'});
 if(annotationHistory().includes('data-revoke="old-ann"'))throw Error('revoked history still actionable');
 state.draft.annotations.pop();state.draft.segments[0].evidence_version='v2';
 if(annotationHistory().includes('data-revoke="old-ann"'))throw Error('stale evidence matched');
 state.draft.speaker_map={assignments:[{claim_status:'INFERRED',identity_state:'CANDIDATE_FROM_ENROLLED_REFERENCE',participant_id:'ally-01',human_confirmed_this_segment:false}]};
 if(counts().human!==0||counts().inferred!==1)throw Error('candidate promoted to human');
 state.draft.voice_feedback={totals:{unknown:2,conflict:3,game_voice:4,multiple_speakers:5,non_speech:6}};
 if(counts().unknown!==2||counts().conflict!==3||counts().gameVoice!==4||counts().multiple!==5||counts().nonSpeech!==6)throw Error('global states do not use feedback categories');
 if(!voiceStateBreakdown(counts()).includes('游戏配音 4 段')||!voiceStateBreakdown(counts()).includes('多人说话 5 段'))throw Error('non-unknown states hidden');
 state.draft.voice_feedback=null;
 state.draft.speaker_map.assignments=[{identity_state:'UNKNOWN'},{identity_state:'CONFLICT'},{reason:'GAME_VOICE'},{reason:'MULTIPLE_SPEAKERS'},{source_types:['NON_SPEECH']}];
 if(counts().unknown!==1)throw Error('fallback unknown includes classified sounds');
 if(!audioPage().includes('已有人工确认的玩家')||audioPage().includes('已有人工参考的玩家'))throw Error('human confirmations mislabeled effective references');
 state.reviewSegmentId=null;state.segmentIndex=0;
 state.draft.segments=[{segment_id:'tiny',source_window_ms:[0,318],clip_path:'tiny.wav'},
 {segment_id:'good',source_window_ms:[2000,5000],clip_path:'good.wav',quality:{reference_eligible:true}},
 {segment_id:'missing',source_window_ms:[5000,8000]},
 {segment_id:'extra',source_window_ms:[9000,12000],clip_path:'extra.wav'}];
 state.draft.recommended_segment_ids=['good'];state.draft.speaker_map={assignments:[]};
 if(candidates().length!==2||currentVoiceSegment().segment_id!=='good')throw Error('bad fragments entered audition queue');
 state.draft.speaker_map.assignments=[{segment_id:'good',human_confirmed_this_segment:true}];
 if(currentVoiceSegment().segment_id!=='extra')throw Error('handled sample repeated');
 state.reviewSegmentId='good';state.segmentIndex=0;
 if(currentVoiceSegment().segment_id!=='good')throw Error('cannot reopen handled sample');
 if(voiceTime(318)!=='00:00.318')throw Error('fractional timestamp hidden');
 state.reviewSegmentId=null;state.voiceSeen=new Set();
 const voice={source_id:'pov',embedding_model:'same-model',clip_path:'clip.wav',source_window_ms:[2000,6000]};
 state.draft.segments=[{...voice,segment_id:'known',embedding:[1,0]},
 {...voice,segment_id:'repeat',embedding:[.99,.01]}, {...voice,segment_id:'different',embedding:[0,1]}];
 state.draft.speaker_map={assignments:[{segment_id:'known',human_confirmed_this_segment:true}]};
 state.draft.recommended_segment_ids=['repeat'];
 if(currentVoiceSegment().segment_id!=='different')throw Error('known voice outranks a new voice');
 markVoiceSeen(currentVoiceSegment());
 if(currentVoiceSegment().segment_id!=='repeat')throw Error('next repeats an auditioned clip');
})().catch(e=>{console.error(e);globalThis.failed=true;});
`,box);
setImmediate(()=>{if(box.failed)process.exitCode=1;});
"""
        subprocess.run(["node", "-e", script, str(JS)], check=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
