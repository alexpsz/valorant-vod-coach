/* Optional API case experiment. The primary handoff button remains in app.js. */
(() => {
  'use strict';
  let timer = null, generation = 0;
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const busyStates = new Set(['PREPARING','QUEUED','RUNNING','RUNNING_DRAFT','RUNNING_REVIEW']);
  const labels = {PREPARING:'正在本地取帧',AWAITING_CONSENT:'已准备，等待确认发送',QUEUED:'等待执行',
    RUNNING_DRAFT:'模型正在分析案例',RUNNING_REVIEW:'模型正在复核内容',PAUSED:'已暂停，可从检查点继续',
    EXPERIMENTAL_CASE_READY:'实验案例已生成',NEEDS_REVIEW:'已生成草稿，仍需补看或修订'};
  function render() {
    return `<details id="api-case-panel" class="section"><summary>可选：API 单案例实验</summary>
      <p class="hint">选择一个第一视角窗口，使用自己的 API 或本地视觉模型生成案例草稿。完整复盘仍请使用上方的手动交接。</p>
      <p class="hint">此模式只分析画面及地图、阵容声明，声音未评估；模型复核不代表人工验收。</p>
      <button type="button" id="api-load">读取本地模型配置与任务</button><div id="api-controls"></div><div id="api-job" role="status" aria-live="polite"></div></details>`;
  }
  function bind({api, submission, notice}) {
    generation += 1;
    const own = generation;
    if (timer) clearTimeout(timer);
    timer = null;
    const panel = document.querySelector('#api-case-panel');
    if (!panel || !submission) return;
    const q = selector => panel.querySelector(selector);
    let job = null, profiles = [], pending = false;
    const current = () => own === generation && panel.isConnected;
    const act = async fn => {
      if (pending) return;
      pending = true;
      try { await fn(); } catch (error) { if (current()) notice(error.message, true); }
      finally { pending = false; }
    };
    const showJob = value => {
      if (!current()) return;
      job = value;
      const p = job?.plan;
      q('#api-job').innerHTML = !job ? '' : `<h3>${esc(labels[job.state] || job.state)}</h3>
        ${job.error ? `<p class="gap">${esc(job.error)}</p>` : ''}
        ${p ? `<dl class="summary-list"><dt>本计划模型</dt><dd>${esc(p.provider)} · ${esc(p.model)}</dd>
          <dt>服务地址</dt><dd>${esc(p.endpoint)}</dd><dt>选定窗口</dt><dd>${p.window_ms[0]/1000}–${p.window_ms[1]/1000} 秒 · ${p.sampling_fps} FPS</dd>
          <dt>准备发送</dt><dd>${p.image_count} 张画面，${(p.image_bytes/1024/1024).toFixed(2)} MB；地图与阵容声明</dd>
          <dt>调用上限</dt><dd>最多 ${p.max_requests} 次模型调用，每次最多 ${p.max_output_tokens_per_request} 个输出 token。费用取决于提供商，当前无法可靠预估金额。</dd></dl>` : ''}
        ${['AWAITING_CONSENT','PAUSED'].includes(job.state) ? `<label class="check"><input id="api-transfer" type="checkbox">我确认向本计划所列服务发送这些画面和声明，并以单案例实验方式分析。</label>
          <label class="check"><input id="api-execute-cloud" type="checkbox">允许本次云端处理（使用云端服务时必选）</label><button id="api-execute" type="button">开始案例分析</button>` : ''}
        ${busyStates.has(job.state) ? '<button id="api-cancel" type="button" class="quiet">停止后续步骤</button>' : ''}
        ${job.cancel_note ? `<p class="hint">${esc(job.cancel_note)}</p>` : ''}
        ${job.report_path ? `<p><a class="button" href="/api/analysis/jobs/${encodeURIComponent(job.job_id)}/report" target="_blank" rel="noopener noreferrer">打开案例报告</a></p><p class="hint">报告已保存在本地。若存在未闭合的前因后果，请继续在主流程补看。</p>` : ''}`;
      q('#api-execute')?.addEventListener('click', () => act(async () => {
        if (!q('#api-transfer').checked) throw Error('请先确认本计划的发送范围。');
        const consent = {plan_sha256:job.plan_sha256, approve_transfer:true, allow_cloud:q('#api-execute-cloud').checked};
        if (p.deployment === 'cloud' && !consent.allow_cloud) throw Error('所选模型在云端运行，请明确允许本次云端处理。');
        showJob(await api(`/api/analysis/jobs/${encodeURIComponent(job.job_id)}/execute`, 'POST', consent));
        poll();
      }));
      q('#api-cancel')?.addEventListener('click', () => act(async () => {
        showJob(await api(`/api/analysis/jobs/${encodeURIComponent(job.job_id)}/cancel`, 'POST', {}));
      }));
    };
    const poll = () => {
      if (timer) clearTimeout(timer);
      if (!current() || !job || !busyStates.has(job.state)) return;
      timer = setTimeout(async () => {
        try { const next = await api(`/api/analysis/jobs/${encodeURIComponent(job.job_id)}`); if (current()) showJob(next); }
        catch (error) { if (current()) notice('案例状态暂时不可读取；刷新状态不会重复发送模型请求。', true); }
        poll();
      }, 2000);
    };
    const showControls = () => {
      const source = (submission.source_options || []).find(s => s.role === 'pov');
      const streams = source?.video_streams || [];
      q('#api-controls').innerHTML = !profiles.length ? '<p class="hint">尚未配置模型。按 docs/api-setup.md 将无密钥示例保存为 config/analysis.local.json，再读取配置。API Key 的值只在本地后端读取。</p>' :
        `<label for="api-profile">模型配置</label><select id="api-profile">${profiles.map(p => `<option value="${esc(p.id)}">${esc(p.label || p.id)} · ${esc(p.model)} · ${p.protocol_status==='PASS'?'接口测试通过':'尚未测试'}</option>`).join('')}</select>
        <details><summary>测试这个模型是否真正读取图片</summary><p class="hint">发送两张合成图并检查顺序和结构化输出；不发送你的录像。通过只代表接口测试通过。</p>
        <label class="check"><input id="api-probe-consent" type="checkbox">同意这一次测试调用及可能产生的费用</label>
        <label class="check"><input id="api-probe-cloud" type="checkbox">允许测试使用云端服务</label><button id="api-probe" type="button">执行合成图片测试</button><p id="api-probe-result" class="hint"></p></details>
        ${streams.length ? `<div class="grid-two"><div><label for="api-start">开始时间（录像秒数）</label><input id="api-start" type="number" min="0" step="0.001" value="0"></div>
        <div><label for="api-end">结束时间（录像秒数）</label><input id="api-end" type="number" min="0.001" step="0.001" value="${Math.min(15,(source.duration_ms || 15000)/1000)}"></div></div>
        <label for="api-stream">视频流（明确选择）</label><select id="api-stream">${streams.map(i => `<option value="${i}">视频流 ${i}</option>`).join('')}</select>
        <label for="api-fps">窗口采样率</label><select id="api-fps"><option value="4">4 FPS · 战术前因后果</option><option value="8">8 FPS · 更密集的动作过程</option></select>
        <p class="hint">最长 30 秒、最多 120 张图。请选取足以解释前因后果的窗口；不会自动缩短窗口或降低采样率。</p><button id="api-prepare" type="button">在本地准备画面与发送计划</button>` :
        '<p class="hint">这份较早的交接没有提供视频流选项。可保留旧资料，使用 CLI 指定其视频流；或编辑草稿后生成新提交。</p>'}`;
      q('#api-probe')?.addEventListener('click', () => act(async () => {
        if (!q('#api-probe-consent').checked) throw Error('请确认一次合成图测试调用。');
        q('#api-probe-result').textContent = '正在检查模型读取图片及结构化输出的能力…';
        const result = await api('/api/analysis/probe', 'POST', {profile_id:q('#api-profile').value,
          approve_probe:true, allow_cloud:q('#api-probe-cloud').checked});
        if (current()) q('#api-probe-result').textContent = result.status === 'OK' ? '合成图片与输出测试通过；游戏复盘质量尚未评测。' : `测试未通过：${result.status}。不会据此启动复盘。`;
      }));
      q('#api-prepare')?.addEventListener('click', () => act(async () => {
        const start = Number(q('#api-start').value), end = Number(q('#api-end').value);
        if (!q('#api-start').value || !q('#api-end').value || !Number.isFinite(start) || !Number.isFinite(end) || end <= start) throw Error('请填写有效的开始和结束时间。');
        const result = await api('/api/analysis/prepare', 'POST', {draft_id:submission.draft_id,
          submission_id:submission.submission_id, profile_id:q('#api-profile').value,
          start_ms:Math.round(start*1000), end_ms:Math.round(end*1000), video_stream_index:Number(q('#api-stream').value), sampling_fps:Number(q('#api-fps').value)});
        showJob(result); poll();
      }));
    };
    q('#api-load').onclick = () => act(async () => {
      const results = await Promise.all([api('/api/analysis/profiles'), api('/api/analysis/list','POST',
        {draft_id:submission.draft_id,submission_id:submission.submission_id})]);
      if (!current()) return;
      profiles = results[0].profiles; showControls();
      if (results[1].jobs.length) { showJob(results[1].jobs[0]); poll(); }
    });
  }
  window.AnalysisPanel = {render, bind};
})();
