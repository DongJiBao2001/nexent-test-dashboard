// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
export const CATEGORY = {PRODUCT:'产品问题', SCRIPT:'测试脚本问题', ENVIRONMENT:'环境／依赖问题',
  FRAMEWORK:'测试框架问题', EXPECTED:'预期行为'};
export const STATUS = {PENDING:'待分析', CONFIRMED:'已确认', RETEST:'待复测', CLOSED:'已关闭'};
const eligible = new Set(['FAIL','AUTOMATION_ERROR','TIMEOUT','BLOCKED','BLOCKED_BY_DEPENDENCY','CLEANUP_FAILED','EXECUTION_FAILED']);
const e = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export const canTriage = value => eligible.has(value);
const tokenKey = 'nexent-dashboard-editor';

export async function api(endpoint, params={}, options={}) {
  const url = new URL('api/triage/'+endpoint, import.meta.url);
  url.search = new URLSearchParams(params);
  const response = await fetch(url, {cache:'no-store', ...options});
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(result.error || '失败分析暂不可用');
    error.status = response.status;
    throw error;
  }
  return result;
}

export function batchCounts(rows, records) {
  const counts = {};
  for (const row of rows) {
    if (!canTriage(row.result)) continue;
    const record = records[row.case_id];
    const category = record?.status && record.status !== 'PENDING' ? record.category : 'PENDING';
    counts[category] = (counts[category] || 0) + 1;
  }
  return counts;
}

function options(values, selected) {
  return Object.entries(values).map(([key,label]) =>
    `<option value="${e(key)}" ${key===selected?'selected':''}>${e(label)}</option>`).join('');
}

export function showEditor(container, {batch, caseId, record, batches, onSave, openRecord, formatTime}) {
  const linked = record?.id;
  let action = 'save';
  let verification;
  try { verification = JSON.parse(record?.verification || 'null'); } catch { verification = null; }
  const candidates = batches.filter(b=>b.started_at && batch.started_at &&
    Date.parse(b.started_at)>Date.parse(batch.started_at));
  container.innerHTML = `<h3>失败分析与处理 ${record?.issue_number?'· '+e(record.issue_number):''}</h3>
    ${record?`<p>最近更新 ${e(record.actor)} · ${e(formatTime(record.updated_at,true))}</p>`:''}
    <form class="triage-form">
      <fieldset>
        <label class="triage-wide">问题标题<input name="title" maxlength="220" placeholder="留空时使用用例标题" value="${e(record?.title)}"></label>
        <label>原因分类<select name="category">${options({'':'待分析',...CATEGORY},record?.category || '')}</select></label>
        <label>处理状态<select name="status">${options(STATUS,record?.status || 'PENDING')}</select></label>
        <label class="triage-wide">原因说明<textarea name="reason" rows="2" maxlength="2000">${e(record?.reason)}</textarea></label>
        <label class="triage-wide">处理结果<textarea name="resolution" rows="2" maxlength="2000">${e(record?.resolution)}</textarea></label>
        <label class="triage-wide">关联问题单（选填）<input name="issue_number" maxlength="160" placeholder="例如 NEX-123 或 GitHub Issue 地址"
          value="${e(record?.issue_number)}" ${record?.issue_number?'readonly':''}></label>
        <label class="triage-wide">证据、PR 或修复提交<input name="reference" maxlength="500" value="${e(record?.reference)}"></label>
        ${caseId!=='@deployment'?`<label class="triage-wide">关联通过的复测批次<select name="retest_batch"><option value="">保留当前关联</option>
          ${candidates.map(b=>`<option value="${e(b.id)}">${e(formatTime(b.started_at,true))} · ${e(b.head?.slice(0,8)||b.id)}</option>`).join('')}</select></label>`:''}
        ${verification?`<div class="triage-wide"><button type="button" class="text-link" data-triage-retest>查看已关联的复测 · ${e(verification.case_id)}</button>
          <label class="triage-check"><input type="checkbox" name="clear_verification">移除复测关联</label></div>`:''}
      </fieldset>
      ${record?`<details class="triage-history"><summary>更多操作</summary>
        <div class="triage-actions">
          <button type="button" class="button" data-triage-action="change-number">改关联</button>
          <button type="button" class="button" data-triage-action="split">拆分为独立记录</button>
          <button type="button" class="text-link" data-triage-action="save" hidden>取消此操作</button>
        </div>
        <p data-triage-action-hint hidden></p>
      </details>`:''}
      <div class="triage-actions"><button class="button primary" type="submit">保存分析</button>
        <button type="button" class="button" data-triage-token>编辑身份</button>
        <span role="status" data-triage-message></span></div>
      <section class="triage-identity" hidden>
        <label>个人编辑令牌<input name="token" type="password" autocomplete="off" spellcheck="false"></label>
        <button type="button" class="button" data-triage-login>验证令牌</button>
        <button type="button" class="text-link" data-triage-logout>清除令牌</button>
      </section>
    </form>
    ${record?`<details class="triage-history" data-triage-history><summary>修改历史</summary><div></div></details>`:''}`;
  const form = container.querySelector('form');
  const message = text => {form.querySelector('[data-triage-message]').textContent=text;};
  const identity = form.querySelector('.triage-identity');
  form.querySelector('[data-triage-token]').onclick = () => {identity.hidden=!identity.hidden;};
  form.querySelector('[data-triage-logout]').onclick = () => {
    sessionStorage.removeItem(tokenKey);
    form.elements.token.value='';
    message('已清除本次会话的令牌');
  };
  function secure() {
    if (!globalThis.isSecureContext) {
      message('填写请使用 HTTPS 或 SSH 隧道打开看板');
      return false;
    }
    return true;
  }
  form.querySelector('[data-triage-login]').onclick = async () => {
    if (!secure()) return;
    try {
      const token = form.elements.token.value.trim();
      const result = await api('identity',{}, {headers:{'X-Dashboard-Token':token}});
      sessionStorage.setItem(tokenKey,token);
      form.elements.token.value='';
      identity.hidden=true;
      message('编辑身份：'+result.name);
    } catch (error) {message(error.message);}
  };
  const submit = form.querySelector('[type=submit]');
  const number = form.elements.issue_number;
  for (const button of form.querySelectorAll('[data-triage-action]')) {
    button.onclick = () => {
      action = button.dataset.triageAction;
      number.value = action==='split'?'':record.issue_number||'';
      number.readOnly = action==='split' || (action==='save' && Boolean(record.issue_number));
      const hint = form.querySelector('[data-triage-action-hint]');
      hint.hidden = action==='save';
      hint.textContent = action==='split'?'保存后仅将当前用例拆出，问题单编号清空。':'填写新编号后保存，仅改关联当前用例。';
      form.querySelector('[data-triage-action=save]').hidden = action==='save';
      submit.textContent = {save:'保存分析','change-number':'保存新关联',split:'确认拆分'}[action];
      message('');
      if (action==='change-number') {number.focus();number.select();}
    };
  }
  const retestLink=form.querySelector('[data-triage-retest]');
  if (retestLink) retestLink.onclick=()=>openRecord(verification.batch,verification.case_id);
  form.onsubmit = async event => {
    event.preventDefault();
    if (!secure()) return;
    const token = sessionStorage.getItem(tokenKey);
    if (!token) {identity.hidden=false;message('先验证个人编辑令牌，再保存');return;}
    if (action==='change-number'&&!number.value.trim()) {message('请填写新的问题单编号');number.focus();return;}
    const data = Object.fromEntries(new FormData(form));
    delete data.token;
    Object.assign(data,{batch:batch.id,case_id:caseId,action,issue_id:linked||null,
      occurrence_version:record?.occurrence_version||0,issue_version:record?.version||0,
      clear_verification:Boolean(form.elements.clear_verification?.checked)});
    submit.disabled=true;
    try {
      const saved=await api('save',{}, {method:'POST',headers:{'Content-Type':'application/json','X-Dashboard-Token':token},body:JSON.stringify(data)});
      onSave(saved);
    } catch (error) {
      if (error.status===401){sessionStorage.removeItem(tokenKey);identity.hidden=false;}
      message(error.message);
    } finally {submit.disabled=false;}
  };
  const history=container.querySelector('[data-triage-history]');
  if (history) history.ontoggle=async () => {
    if (!history.open) return;
    try {
      const result=await api('history',{batch:batch.id,case:caseId});
      history.querySelector('div').innerHTML=result.history.map(row=>
        `<p>${e(formatTime(row.at,true))} · ${e(row.actor)} · ${e({CREATE:'新建',UPDATE:'更新',LINK:'关联',CHANGE_NUMBER:'改关联',SPLIT:'拆分'}[row.action])} ${e(row.snapshot.issue_number||'#'+row.issue_id)}
        · ${e(CATEGORY[row.snapshot.category]||STATUS.PENDING)} · ${e(STATUS[row.snapshot.status])}<br>
        ${e(row.snapshot.reason)} ${e(row.snapshot.resolution)}</p>`).join('');
    } catch (error) {history.querySelector('div').textContent=error.message;}
  };
}
