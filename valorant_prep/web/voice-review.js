'use strict';
// Clip audio owns the clock. A muted source video is only a visual cross-check.
window.VoiceReview = (() => {
  let active = null;
  const html = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const number = value => Number.isFinite(value) ? String(Number(value.toFixed(3))) : '待核对';
  const clock = value => {
    if(!Number.isFinite(value))return '待核对';
    const ms=Math.round(Math.abs(value)), seconds=Math.floor(ms/1000);
    const hours=Math.floor(seconds/3600), minutes=Math.floor(seconds/60)%60;
    return `${value<0?'-':''}${hours?String(hours).padStart(2,'0')+':':''}${String(minutes).padStart(2,'0')}:${String(seconds%60).padStart(2,'0')}.${String(ms%1000).padStart(3,'0')}`;
  };
  const score = value => Number.isFinite(value) ? value.toFixed(4) : '暂无';
  const people = d => d.context?.participants || [];
  const name = (d, id) => { const p=people(d).find(p=>p.participant_id===id); return p ? `${p.agent_label || p.agent_id || '角色未定'} · ${p.slot}${p.is_self?' · 我':''}` : '未知'; };
  const segment = (d, id) => (d.segments || []).find(s=>s.segment_id===id);
  const timing = (d, id) => (d.audio_timing?.segments || []).find(s=>s.segment_id===id);
  const role = (d, s) => d.sources?.find(x=>x.source_id===s?.source_id)?.role==='replay'?'回放独立时间轴':'第一视角时间轴';
  const stateLabel = value => ({USER_CONFIRMED_ANCHOR:'人工确认',INFERRED_FROM_USER_ANCHOR:'相似候选',CANDIDATE_FROM_ENROLLED_REFERENCE:'相似候选',UNKNOWN:'未知',CONFLICT:'冲突',MATCHED:'已核对一致（仅本段）',MISMATCH:'已报告不同步（仅本段）',STALE:'源或片段依据已变化，需重新核对',UNAVAILABLE:'缺少可核对的片段依据',ISSUE:'片段存在时间或音源问题'}[value] || '待核对');
  const changeLabel = value => ({ADDED_CANDIDATE:'新增候选',WITHDRAWN_CANDIDATE:'撤回候选',CONFIRMED_CANDIDATE:'已人工确认，移出候选',REASSIGNED_CANDIDATE:'候选改归',IDENTITY_STATE_CHANGED:'身份状态变化',REFERENCE_CHANGED:'参考发生变化',REVIEW_STATE_CHANGED:'核查状态变化'}[value] || '片段状态变化');
  const blockerMessage = code => ({MIXED_CLUSTER:'旧分组规则曾暂停匹配；刷新后按单段人工参考重新计算',INELIGIBLE_SAMPLE:'片段质量不适合参考',SEGMENT_ONLY_SCOPE:'仅确认本段，未用于匹配其他片段',NOT_REFERENCE_USE:'未选作声音参考',MISSING_EMBEDDING:'缺少有效声音特征',STALE_REFERENCE:'历史参考依据已变化',CONFLICTING_ANNOTATIONS:'同一段身份记录冲突',REVIEW_EXCLUSION:'片段已排除作参考',REFERENCE_BINDING_MISSING:'缺少可追溯依据'}[code] || '此片段暂未用于自动匹配');
  function referenceBlockers(person, rows) {
    if(!rows?.length)return '';
    return `<div class="voice-reference-blockers">${rows.map(row=>`<p class="hint" data-reference-blocker="${html(row.code)}">${html(blockerMessage(row.code))}（${number(row.count)} 段）</p>`).join('')}<button type="button" class="quiet" data-voice-blockers="${html(person)}">查看相关确认片段</button></div>`;
  }
  function blockedList(d, rows) {
    return (rows || []).map(row=>`<section class="voice-blocker-group"><h4>${html(blockerMessage(row.code))}</h4>${(row.segment_ids || []).map(id=>{const s=segment(d,id);return `<div class="voice-candidate-row" data-blocked-segment="${html(id)}"><div><strong>${html(role(d,s))}</strong><p class="time">${s?.source_window_ms?`${clock(s.source_window_ms[0])} — ${clock(s.source_window_ms[1])}`:'原声音位置待核对'} · 音轨 ${html(s?.stream_index ?? '未知')}</p></div>${clipButton(d,id,'查看原确认片段')}</div>`;}).join('') || '<p class="hint">当前片段不可用，原标注仍可在历史记录中查看。</p>'}</section>`).join('');
  }
  function clipButton(d,id,label='试听 / 核对') {
    const s=segment(d,id);
    return `<button type="button" class="quiet" data-voice-review="${html(id)}" ${s?.clip_path?'':'disabled'}>${html(label)}${s?.clip_path?'':'（片段不可用）'}</button>`;
  }
  function matching(d, id) {
    const a=d.speaker_map?.assignments?.find(x=>x.segment_id===id);
    if(!a?.top1)return '<p class="hint">此段暂无可比较的匹配分值。没有候选不等于没有发言。</p>';
    return `<div class="voice-match-details"><p><strong>首位匹配：</strong>${html(name(d,a.top1.participant_id))} · 分值 ${score(a.top1.similarity)}</p><p><strong>竞争候选：</strong>${a.top2?`${html(name(d,a.top2.participant_id))} · 分值 ${score(a.top2.similarity)}`:'暂无可比较的第二位参考'}${Number.isFinite(a.margin)?` · 分差 ${score(a.margin)}`:''}</p><p class="hint">这些是声音相似分值，不是概率或准确率。预测可靠性未校准，候选不会自动成为报告中的具名发言。</p></div>`;
  }
  function candidateList(d, ids) {
    if(!ids?.length)return '<p class="hint">当前没有相似候选。</p>';
    return ids.map(id=>{const s=segment(d,id);return `<div class="voice-candidate-row" data-candidate-segment="${html(id)}"><div><strong>${html(role(d,s))}</strong><p class="time">${s?.source_window_ms?`${clock(s.source_window_ms[0])} — ${clock(s.source_window_ms[1])}`:'源时间待核对'} · 音轨 ${html(s?.stream_index ?? '未知')}</p><details><summary>匹配分值与竞争候选</summary>${matching(d,id)}</details></div>${clipButton(d,id)}</div>`;}).join('');
  }
  function feedback(d) {
    const rows=d.voice_feedback?.participants || [];
    return `<section class="section voice-feedback" aria-labelledby="voice-feedback-title"><div class="section-head"><h2 id="voice-feedback-title">我方声音参考</h2><span class="voice-reliability">预测可靠性未校准</span></div><p class="hint">人工确认并选作参考的单人片段，会用于寻找该玩家的相似声音；自动分组混入别人不会使参考失效。片段本身仍需具备可用声音特征，候选仍需核查，数量不代表准确率。</p><div class="voice-roster">${people(d).filter(p=>p.participant_id.startsWith('ally')).map(p=>{const r=rows.find(x=>x.participant_id===p.participant_id);return `<article class="voice-player" data-voice-participant="${html(p.participant_id)}"><div class="voice-avatar" aria-hidden="true">${html((p.agent_label || p.agent_id || '?').slice(0,2))}</div><h3>${html(name(d,p.participant_id))}</h3><dl class="voice-counts"><div><dt>人工确认</dt><dd data-voice-count="human">${r?number(r.human_confirmed_segments):'—'}</dd></div><div><dt>有效参考</dt><dd data-voice-count="references">${r?number(r.effective_references):'—'}</dd></div><div><dt>相似候选</dt><dd data-voice-count="candidates">${r?number(r.automatic_candidates):'—'}</dd></div></dl><p class="hint">${r?'准确率：尚不可提供':'等待本地服务提供统计'}</p>${referenceBlockers(p.participant_id,r?.reference_blockers)}${r?.effective_references>0&&!r?.candidate_segment_ids?.length?'<p class="hint">声音参考已启用；当前没有达到候选条件的未确认片段。</p>':''}<button type="button" class="quiet" data-voice-candidates="${html(p.participant_id)}" ${r?.candidate_segment_ids?.length?'':'disabled'}>查看相似候选</button></article>`;}).join('')}</div><div id="voice-candidate-browser" hidden></div></section>${impact(d)}`;
  }
  function impact(d) {
    const x=d.last_annotation_impact;
    if(!x)return '';
    return `<section class="annotation-impact" aria-labelledby="annotation-impact-title"><h3 id="annotation-impact-title">最近一次标注的影响</h3><p>新增 ${number(x.added_candidates)} 段候选 · 移出 ${number(x.withdrawn_candidates)} 段候选 · 改归 ${number(x.reassigned_candidates)} 段候选</p><p class="hint">移出包括已被人工确认的片段和被撤回的候选，详情分别说明。这些变化不代表识别准确率提高。修订 ${html(x.from_revision)} → ${html(x.to_revision)}</p><details><summary>查看受影响片段（${x.changes?.length || 0}）</summary>${(x.changes || []).map(c=>`<div class="voice-candidate-row"><div><strong>${html(changeLabel(c.change_type))}</strong><p>${html(stateLabel(c.from_state))} · ${html(name(d,c.from_participant_id))} → ${html(stateLabel(c.to_state))} · ${html(name(d,c.to_participant_id))}</p><small>${html(segment(d,c.segment_id)?.source_window_ms?.join('–') || '时间待核对')} ms</small></div>${clipButton(d,c.segment_id,'查看这段')}</div>`).join('') || '<p class="hint">本次没有片段状态变化。</p>'}</details></section>`;
  }
  function stop() { if(active){const old=active;active=null;old.destroy();} }
  function bind({draft, api, draftPath, act, adopt, render, save, isDirty, getRevision, selectSegment}) {
    document.querySelectorAll('[data-voice-candidates]').forEach(button=>button.onclick=()=>{
      const row=draft.voice_feedback?.participants?.find(x=>x.participant_id===button.dataset.voiceCandidates);
      const panel=document.querySelector('#voice-candidate-browser');
      if(!panel)return;
      panel.hidden=false;panel.innerHTML=`<div class="section-head"><h3>${html(name(draft,button.dataset.voiceCandidates))}的相似候选</h3><button type="button" class="quiet" id="close-voice-candidates">收起</button></div>${candidateList(draft,row?.candidate_segment_ids)}`;
      panel.querySelector('#close-voice-candidates').onclick=()=>{panel.hidden=true;};bindClipButtons(panel);panel.scrollIntoView?.({block:'nearest'});
    });
    document.querySelectorAll('[data-voice-blockers]').forEach(button=>button.onclick=()=>{
      const row=draft.voice_feedback?.participants?.find(x=>x.participant_id===button.dataset.voiceBlockers);
      const panel=document.querySelector('#voice-candidate-browser');
      if(!panel)return;
      panel.hidden=false;panel.innerHTML=`<div class="section-head"><h3>${html(name(draft,button.dataset.voiceBlockers))}：暂未用于匹配的确认片段</h3><button type="button" class="quiet" id="close-voice-candidates">收起</button></div><p class="hint">这些原因说明系统为何暂未使用参考，并不说明你的身份标注错误。先查看相关片段，无需为了增加数量反复补标。同一片段可有多项原因，数量不可相加；历史参考不计入当前人工确认数。</p>${blockedList(draft,row?.reference_blockers)}`;
      panel.querySelector('#close-voice-candidates').onclick=()=>{panel.hidden=true;};bindClipButtons(panel);panel.scrollIntoView?.({block:'nearest'});
    });
    function bindClipButtons(root=document){root.querySelectorAll('[data-voice-review]').forEach(b=>b.onclick=()=>selectSegment(b.dataset.voiceReview));}
    bindClipButtons();
    const open=document.querySelector('#source-preview');
    if(open)open.onclick=()=>{
      if(active){stop();document.querySelector('#source-window').innerHTML='';open.textContent='同步核对声音与画面';open.setAttribute('aria-expanded','false');return;}
      const card=document.querySelector('.voice-card');const s=segment(draft,card?.dataset.segment);const clip=document.querySelector('#voice-clip');
      if(!s||!clip)return;
      document.querySelectorAll('video,audio').forEach(m=>m.pause());
      const t=timing(draft,s.segment_id);const sourceWindow=s.source_window_ms || [0,0];const clockWindow=t?.clip_source_window_ms || sourceWindow;
      const start=clockWindow[0]/1000;
      const panel=document.querySelector('#source-window');
      const checked=t?.current_check?.status || t?.check?.status || t?.status;
      panel.innerHTML=`<section class="timing-panel" aria-labelledby="timing-title"><div class="section-head"><h3 id="timing-title">同步核对 · ${html(role(draft,s))}</h3><button type="button" class="quiet" id="close-timing">关闭核对</button></div><p class="hint">画面强制静音。唯一试听声音来自上方片段的音轨 ${html(s.stream_index)}；播放、暂停和拖动会同步。这里只核对本段。</p><video id="timing-video" controls muted playsinline preload="metadata" src="/media/${encodeURIComponent(draft.draft_id)}/${encodeURIComponent(s.source_id)}#t=${start}" aria-label="静音源录像同步核对"></video><dl class="timing-facts"><dt>源录像窗口</dt><dd>${clock(sourceWindow[0])} — ${clock(sourceWindow[1])}</dd><dt>音频采样对应源窗</dt><dd>${number(clockWindow[0])}–${number(clockWindow[1])} ms${t?.rounding_tolerance_ms!=null?` · 取整容差 ${number(t.rounding_tolerance_ms)} ms`:''}</dd><dt>试听片段窗口</dt><dd>0–<span id="timing-duration">${Number.isFinite(t?.clip_duration_s)?Math.round(t.clip_duration_s*1000):'待载入'}</span> ms</dd>${t?.text_source_window_ms?`<dt>转写覆盖的源窗</dt><dd>${clock(t.text_source_window_ms[0])} — ${clock(t.text_source_window_ms[1])}</dd>`:''}<dt>当前播放位置</dt><dd id="timing-position">等待媒体载入</dd><dt>核对记录</dt><dd id="timing-record">${html(stateLabel(checked))}</dd></dl><p class="gap">${t?.text_extends_beyond_clip?'这段转写覆盖范围超出当前试听片段。':''}转写文字可能跨越说话人切换或多人重叠边界。先听清当前源窗，再确认身份；文字不能代替时间与声音核对。</p><p id="timing-status" role="status" aria-live="polite">正在载入画面与所选音轨…</p><label for="timing-note">不同步位置或核对备注（可选）</label><input id="timing-note" maxlength="500" value="${html(t?.current_check?.note || '')}" placeholder="例如：文字在前一人结束后仍延续"><div class="group timing-actions"><button type="button" id="timing-matched" class="primary" disabled>本段声音与画面一致</button><button type="button" id="timing-mismatch">记录本段不同步</button></div><p class="hint">确认不代表全场时间轴校准，也不确认其他片段的说话人。画面无法播放时，仍可继续原有身份标注。</p></section>`;
      open.textContent='收起同步核对';open.setAttribute('aria-expanded','true');
      const video=panel.querySelector('#timing-video');const message=panel.querySelector('#timing-status');const matched=panel.querySelector('#timing-matched');const mismatch=panel.querySelector('#timing-mismatch');mismatch.disabled=true;
      let destroyed=false,failed=false,videoSeeking=false,ready=false;let programmaticTarget=null;const listeners=[];
      const listen=(el,event,fn)=>{el.addEventListener(event,fn);listeners.push(()=>el.removeEventListener(event,fn));};
      const mute=()=>{video.muted=true;video.defaultMuted=true;video.volume=0;};
      const duration=()=>Number.isFinite(clip.duration)?clip.duration:(clockWindow[1]-clockWindow[0])/1000;
      const position=()=>{if(destroyed)return;panel.querySelector('#timing-position').textContent=`源 ${clock((start+clip.currentTime)*1000)} · 片段 ${clock(clip.currentTime*1000)}`;if(Number.isFinite(clip.duration))panel.querySelector('#timing-duration').textContent=Math.round(clip.duration*1000);};
      const fail=text=>{if(destroyed||failed)return;failed=true;matched.disabled=true;mismatch.disabled=true;clip.pause();video.pause();message.textContent=text+' 已停止同步播放，当前无法核对。播放失败不代表音画不同步；可关闭后继续身份标注。';message.classList.add('error');};
      const sync=()=>{if(destroyed||failed||video.readyState<1||videoSeeking)return;const target=start+clip.currentTime;if(Math.abs(video.currentTime-target)>.12){programmaticTarget=target;video.currentTime=target;}position();};
      const playable=()=>{if(destroyed||failed)return;ready=video.readyState>=2&&clip.readyState>=2;if(ready){matched.disabled=false;mismatch.disabled=false;message.textContent='已载入。试听并拖动片段，核对人物发言与画面位置；确认仅限此段。';}position();};
      const playVideo=()=>{if(destroyed||failed)return;mute();sync();const p=video.play();p?.catch(()=>fail('浏览器未能播放同步画面。'));};
      listen(video,'volumechange',()=>{if(!video.muted||video.volume!==0)mute();});
      listen(video,'loadedmetadata',()=>{mute();if(start>video.duration){fail('片段源起点超过录像时长。');return;}programmaticTarget=start+clip.currentTime;video.currentTime=programmaticTarget;playable();});
      listen(video,'canplay',playable);listen(clip,'canplay',playable);listen(clip,'loadedmetadata',()=>{sync();playable();});
      listen(clip,'play',()=>{if(failed){clip.pause();return;}playVideo();});listen(clip,'pause',()=>video.pause());listen(clip,'ended',()=>{video.pause();position();});
      listen(clip,'seeking',sync);listen(clip,'timeupdate',sync);
      listen(video,'play',()=>{mute();if(failed){video.pause();return;}if(clip.paused){clip.play()?.catch(()=>fail('浏览器未能播放所选音轨。'));}});
      listen(video,'pause',()=>{if(!destroyed&&!video.seeking&&!video.ended&&!clip.paused)clip.pause();});
      listen(video,'seeking',()=>{if(programmaticTarget!==null&&Math.abs(video.currentTime-programmaticTarget)<.15)return;videoSeeking=true;const next=Math.max(0,Math.min(duration(),video.currentTime-start));if(Math.abs(clip.currentTime-next)>.03)clip.currentTime=next;position();});
      listen(video,'seeked',()=>{programmaticTarget=null;videoSeeking=false;sync();});
      listen(video,'ended',()=>clip.pause());
      listen(video,'error',()=>fail('源录像无法预览，可能是编码或文件不可达。'));listen(clip,'error',()=>fail('所选音频片段无法播放。'));
      document.querySelectorAll('video,audio').forEach(media=>{if(media!==clip&&media!==video)listen(media,'play',()=>{media.pause();message.textContent='核对面板打开时只播放当前片段音轨；如需试听其他录像，请先关闭核对。';});});
      active={destroy(){destroyed=true;listeners.forEach(remove=>remove());clip.pause();video.pause();video.removeAttribute('src');video.load();}};
      mute();playable();if(clip.error)fail('所选音频片段无法播放。');
      if(t && (t.status==='UNAVAILABLE' || (t.status==='STALE' && t.reason!=='CHECK_EVIDENCE_OR_TIMING_CHANGED') || ['SOURCE_MODEL_DURATION_MISMATCH','MISSING_SOURCE_AUDIO_IN_WINDOW'].includes(t.reason) || (t.status==='ISSUE' && !t.current_check))){
        fail('当前片段的源或时间依据不可用，请先更新声音资料。');
        panel.querySelector('#timing-mismatch').disabled=true;
      }
      panel.querySelector('#close-timing').onclick=()=>open.click();
      for(const status of ['MATCHED','MISMATCH'])panel.querySelector(status==='MATCHED'?'#timing-matched':'#timing-mismatch').onclick=()=>act(async()=>{
        if(failed||!ready)throw new Error('请先成功载入并试听本段；当前无法核对，不能记录一致或不同步。');
        const note=panel.querySelector('#timing-note').value.trim();clip.pause();video.pause();if(isDirty())await save();
        adopt(await api(draftPath('/timing-checks'),'POST',{expected_revision:getRevision(),segment_id:s.segment_id,status,...(note?{note}:{})}));stop();render();
      });
    };
  }
  return {feedback, matching, bind, stop};
})();
