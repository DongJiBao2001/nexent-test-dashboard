// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import {CATEGORY, STATUS, api as triageAPI, batchCounts, canTriage, showEditor} from './triage.js';
const LABELS = {
  PASS: '通过', FAIL: '失败', AUTOMATION_ERROR: '自动化异常', TIMEOUT: '超时',
  BLOCKED: '阻断', BLOCKED_BY_DEPENDENCY: '依赖阻断', CLEANUP_FAILED: '清理失败',
  NOT_EXECUTED: '未执行', RETIRED: '退役', SKIPPED_BY_POLICY: '策略跳过', SKIPPED: '跳过',
  PASSED: '执行通过', FAILED: '存在未通过', INCOMPLETE: '未完成', COMPLETE: '完成',
  INTERRUPTED: '中断', RUNNING: '执行中', PENDING: '待执行', UNKNOWN: '未记录',
  PREPARING: '准备中', RESTORED: '已恢复', SENT: '已发送', PUBLISHED: '已发布',
  UNREVIEWED: '未审查', MAPPED_EXECUTION_PASSED: '映射执行通过',
};
const COLORS = { PASS: '#13ab8d', FAIL: '#e46a78', AUTOMATION_ERROR: '#e8ad57',
  TIMEOUT: '#9d83d4', BLOCKED: '#7897ba', BLOCKED_BY_DEPENDENCY: '#a3b5ce',
  CLEANUP_FAILED: '#d77f9e', NOT_EXECUTED: '#c7d0db', RETIRED: '#e2e7ee',
  SKIPPED_BY_POLICY: '#d7dfe8', SKIPPED: '#d7dfe8' };
const EXCLUDED = new Set(['PASS', 'RETIRED', 'SKIPPED_BY_POLICY', 'SKIPPED']);
const DOMAINS = { skill:'Skill仓库',mcp:'MCP仓库',agent_repository:'Agent仓库',knowledge:'知识库',
  model:'模型管理',evaluation:'智能体评估',system:'系统管理',memory:'记忆系统',runtime:'智能体运行',
  context:'上下文工程',task:'定时任务',agent_config:'智能体开发配置',sandbox:'沙箱',deployment:'安装部署 / 升级' };
const VIEWS = {overview:'全量测试总览',history:'历史测试批次',cases:'用例执行明细',owners:'责任田视图',compare:'批次对比',triage:'问题统计',launches:'Daily 启动记录'};
const TRIAGE_LABEL = {...CATEGORY, ...STATUS};
const KINDS = {daily:'正式全量',targeted:'定向补跑',recovery:'恢复验证',unknown:'类型未确认'};
const STAGE_NAMES = ['构建部署','组件契约','接口契约','集成测试','浏览器流程','可靠性验证','报告收口'];
const REFRESH_INTERVAL_MS = 60 * 60 * 1000;

export function escapeHTML(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
const e = escapeHTML;
export function filterValues(value) {
  return [...new Set((Array.isArray(value)?value:[value]).filter(v=>typeof v==='string'&&v!==''))];
}
export function filterCaseRows(rows,filters) {
  const query=String(filters.q||'').toLowerCase();
  const matches=Object.fromEntries(['stage','owner','result','causeCategory','triageStatus'].map(key=>[key,new Set(filterValues(filters[key]))]));
  return rows.filter(row=>(!filters.onlyFailed||!EXCLUDED.has(row.result))
    &&Object.entries(matches).every(([key,values])=>!values.size||values.has(row[key]))
    &&(!query||[row.case_id,row.title,row.feature_id,row.module,row.reason,row.author].join(' ').toLowerCase().includes(query)));
}
export function changeCaseFilter(filters,key,value,checked) {
  const next={...filters};
  if(key==='onlyFailed'){
    next.onlyFailed=checked;
    if(checked)next.result=filterValues(next.result).filter(result=>!EXCLUDED.has(result));
  }else if(['stage','owner','result','causeCategory','triageStatus'].includes(key)){
    const values=new Set(filterValues(next[key]));
    if(checked)values.add(value);else values.delete(value);
    next[key]=[...values];
    if(key==='result'&&checked&&EXCLUDED.has(value))next.onlyFailed=false;
  }
  return next;
}
const FILTER_TITLES={stage:'阶段',owner:'责任人',result:'结果',causeCategory:'原因分类',triageStatus:'处理状态'};
const filterLabel = value => TRIAGE_LABEL[value] || LABELS[value] || value;
export function multiFilterTitle(key,selected) {
  const values=filterValues(selected);
  return FILTER_TITLES[key]+' · '+(values.length===0?'全部':values.length===1?filterLabel(values[0]):'已选 '+values.length);
}
export function multiFilterHTML(key,values,selected) {
  const chosen=new Set(filterValues(selected)),title=FILTER_TITLES[key];
  return `<details class="multi-filter" data-multi-key="${e(key)}"><summary aria-label="按${title}筛选（可多选）"><span data-filter-title>${e(multiFilterTitle(key,selected))}</span><span class="multi-chevron" aria-hidden="true">⌄</span></summary><div class="multi-menu"><div class="multi-menu-head"><span>${title} · 可多选</span><button type="button" class="text-link" data-clear-filter="${e(key)}">清空</button></div><div class="multi-options">${values.map(value=>`<label><input type="checkbox" data-multi-filter="${e(key)}" value="${e(value)}" aria-label="${title}：${e(filterLabel(value))}" ${chosen.has(value)?'checked':''}><span>${e(filterLabel(value))}</span></label>`).join('')}</div></div></details>`;
}
function syncCaseFilterControls() {
  document.querySelectorAll('[data-multi-key]').forEach(menu=>{
    const key=menu.dataset.multiKey,chosen=new Set(filterValues(state.filters[key]));
    menu.querySelector('[data-filter-title]').textContent=multiFilterTitle(key,state.filters[key]);
    menu.querySelectorAll('[data-multi-filter]').forEach(input=>{input.checked=chosen.has(input.value);});
  });
  const onlyFailed=document.querySelector('[data-filter=onlyFailed]');
  if(onlyFailed)onlyFailed.checked=state.filters.onlyFailed;
}
export function responsibilityFor(row) {
  return row.current_responsibility||{owner:'映射未配置',domain:'映射未配置',status:'NOT_CONFIGURED',basis:'责任田映射未配置'};
}

export function routingBannerHTML(routing, coverage={}) {
  if(routing?.status!=='AVAILABLE')return `<div class="banner info">${routing?.sync_status==='FAILED'?'责任田自动更新失败，暂无有效映射':'责任田映射暂不可用'}；显示“映射不可用/未配置”，不代表用例没有负责人。</div>`;
  const health={FAILED:'自动更新失败，暂用上次有效映射',STALE:'自动同步状态已过期，当前映射可能落后',INVALID:'自动同步回执异常，请检查更新任务',NOT_CONFIGURED:'自动同步尚未启用或未提供回执'};
  const output=[];
  if(health[routing.sync_status])output.push(`<div class="banner info"><div><b>${e(health[routing.sync_status])}</b><p>导出于 ${e(formatDate(routing.generated_at,true))}${routing.sync_checked_at?' · 检查于 '+e(formatDate(routing.sync_checked_at,true)):''}。测试结果不受影响。</p></div></div>`);
  if(coverage.pending_cases>0)output.push(`<div class="banner info"><b>${e(coverage.pending_cases)} 条用例映射待同步</b><p>当前映射未覆盖这些用例或 Feature，请同步或核对历史范围；这不等于仓库未分配负责人。</p></div>`);
  if(coverage.unassigned_cases>0)output.push(`<div class="banner info"><b>${e(coverage.unassigned_cases)} 条用例责任田未分配或存在歧义</b><p>请检查产品仓库的责任田配置。</p></div>`);
  output.push(`<div class="banner info"><div><b>负责人按责任田映射展示</b><p>映射 ${e((routing.payload_sha256||'').slice(0,12))} · Git 基点 ${e((routing.head||'').slice(0,9))} · ${routing.uncommitted?'本地未提交配置；不代表 develop 或 Daily 已生效':'已提交配置导出'} · 导出于 ${e(formatDate(routing.generated_at,true))}${routing.sync_status==='CURRENT'?' · 自动同步已核对':''}。历史测试原件保持不变。</p></div></div>`);
  return output.join('');
}
function viewCases(){return state.batch.cases.map(row=>{
  const display=responsibilityFor(row);
  const triage=state.triage?.records[row.case_id];
  return {...row,owner:display.owner,domain:display.domain,display_responsibility:display,triage,
    causeCategory:canTriage(row.result)?((triage?.status!=='PENDING' && triage?.category)||'PENDING'):'',
    triageStatus:canTriage(row.result)?triage?.status||'PENDING':''};
});}
export function csvCell(value) {
  let string = String(value ?? '').replace(/[\r\n]+/g, ' ');
  if (/^[\s]*[=+@\-\t]/.test(string)) string = "'" + string;
  return '"' + string.replaceAll('"', '""') + '"';
}
export function formatDate(value, full=false) {
  if (!value || !Number.isFinite(Date.parse(value))) return '未记录';
  const d = new Date(value);
  return new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',
    ...(full ? {hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false} : {})}).format(d);
}
function shortDate(value) {return value ? formatDate(value).slice(5).replace('/', '.') : '未知';}
function elapsed(seconds) {
  if (seconds == null) return '—';
  if (seconds >= 3600) return `${Math.floor(seconds/3600)}h ${Math.round(seconds%3600/60)}m`;
  if (seconds >= 60) return `${Math.floor(seconds/60)}m ${Math.round(seconds%60)}s`;
  return `${Number(seconds).toFixed(seconds < 10 ? 1 : 0)}s`;
}
export function evidenceURL(kind, batch, caseId, path='') {
  if (!['list','file','zip'].includes(kind)) throw Error('不支持的证据操作');
  const query=new URLSearchParams({batch,case:caseId});
  if(kind!=='list')query.set('ack','1');
  if(kind==='file')query.set('path',path);
  return '/api/evidence/'+kind+'?'+query;
}
export function bulkCaseIDs(mode, rows, selected) {
  if(!['selected','filtered'].includes(mode))throw Error('批量选择方式无效');
  return [...new Set(rows.filter(r=>mode==='filtered'||selected.has(r.case_id)).map(r=>r.case_id))].sort();
}
export function bulkTimeoutMs(kind){return kind==='plan'?45000:30*60*1000;}
export async function readBulkArchive(response,notify=()=>{},limit=48*1024*1024) {
  const expected=Number(response.headers.get('Content-Length'))||0;
  if(expected>limit)throw Error('分包响应超过安全大小限制');
  const reader=response.body.getReader(),chunks=[];let received=0;
  try {
    while(true){const {done,value}=await reader.read();if(done)break;received+=value.byteLength;
      if(received>limit)throw Error('分包响应超过安全大小限制');
      chunks.push(value);notify(received,expected);
    }
    if(expected&&expected!==received)throw Error('分包未完整接收，请重试');
    return new Blob(chunks,{type:'application/zip'});
  }finally{try{await reader.cancel();}catch{}reader.releaseLock();}
}
export function evidenceDownloadLink(label,kind,batch,caseId,path='') {
  const url=evidenceURL(kind,batch,caseId,path);
  return `<a class="text-link" href="${e(url)}" download data-evidence-url="${e(url)}">${e(label)}</a>`;
}
function fileSize(size) {
  return size>=1048576?(size/1048576).toFixed(2)+' MiB':size>=1024?(size/1024).toFixed(1)+' KiB':size+' B';
}
function tone(result) {
  if (['PASS','PASSED','COMPLETE','RESTORED','SENT','PUBLISHED'].includes(result)) return 'good';
  if (['FAIL','FAILED','CLEANUP_FAILED','INTERRUPTED'].includes(result)) return 'bad';
  if (['AUTOMATION_ERROR','INCOMPLETE','BLOCKED','BLOCKED_BY_DEPENDENCY'].includes(result)) return 'warn';
  if (result === 'TIMEOUT') return 'purple';
  if (['RUNNING','PREPARING'].includes(result)) return 'blue';
  return '';
}
function pill(result, label) {return `<span class="pill ${tone(result)}">${e(label || LABELS[result] || result || '未记录')}</span>`;}
function stateLabel(batch) {
  if (batch.execution_complete && batch.status === 'FAILED') return '已完成 · 有未通过';
  if (batch.execution_complete && batch.status === 'PASSED') return '已完成 · 执行通过';
  return LABELS[batch.status] || batch.status;
}
function domain(value) {return DOMAINS[value] || value || '未分配';}
function empty(title, description='') {return `<div class="empty"><div class="empty-icon">◫</div><h3>${e(title)}</h3><p>${e(description)}</p></div>`;}
function sum(counts, names) {return names.reduce((n,k) => n+(counts?.[k] || 0), 0);}
function bar(counts, width=100) {
  const total = Object.values(counts || {}).reduce((a,b) => a+b, 0);
  let x = 0;
  const rects = Object.entries(counts || {}).sort(([a],[b]) => (a==='PASS'?-1:b==='PASS'?1:a.localeCompare(b))).map(([name,n]) => {
    const w = total ? n/total*width : 0;
    const rect = `<rect x="${x}" y="0" width="${w}" height="6" fill="${COLORS[name] || '#c8d4e0'}"><title>${e(LABELS[name] || name)} ${n}</title></rect>`;
    x += w; return rect;
  }).join('');
  return `<svg viewBox="0 0 ${width} 6" preserveAspectRatio="none" role="img" aria-label="结果分布">${total ? rects : `<rect width="${width}" height="6" fill="#e8eef4"/>`}</svg>`;
}
function metric(label, value, foot, color='', suffix='', icon='') {
  return `<article class="metric ${color}"><div class="label">${e(label)}<span class="metric-icon" aria-hidden="true">${icon}</span></div><div class="value">${e(value)}${suffix?`<small>${e(suffix)}</small>`:''}</div><div class="foot">${e(foot)}</div></article>`;
}
export function compareCases(before, after) {
  const old = new Map(before.map(r=>[r.case_id,r]));
  const current = new Map(after.map(r=>[r.case_id,r]));
  return [...new Set([...old.keys(),...current.keys()])].sort().map(id => {
    const a=old.get(id),b=current.get(id);
    let type;
    if (!a) type='新增用例';
    else if (!b) type='不在本批计划';
    else if (b.result==='RETIRED' || ['SKIPPED','SKIPPED_BY_POLICY'].includes(b.result)) type='退役 / 跳过';
    else if (['RETIRED','SKIPPED','SKIPPED_BY_POLICY'].includes(a.result)) type='重新纳入执行';
    else if (!a.contract_hash || !b.contract_hash || !a.implementation_hash || !b.implementation_hash) type='定义指纹缺失';
    else if (a.contract_hash!==b.contract_hash || a.implementation_hash!==b.implementation_hash) type='定义 / 实现变化';
    else if (a.result==='NOT_EXECUTED' && b.result==='PASS') type='首次执行通过';
    else if (a.result==='NOT_EXECUTED' && b.result==='NOT_EXECUTED') type='两批均未执行';
    else if (a.result==='NOT_EXECUTED') type='首次执行未通过';
    else if (b.result==='NOT_EXECUTED') type='本批未执行';
    else if (!EXCLUDED.has(a.result) && b.result==='PASS') type='恢复通过';
    else if (a.result==='PASS' && !EXCLUDED.has(b.result)) type='新增未通过';
    else if (!EXCLUDED.has(a.result) && !EXCLUDED.has(b.result)) type='持续未通过';
    else type='保持通过';
    return {id,before:a,after:b,type};
  });
}

const state = {index:null,batch:null,selected:null,view:'overview',cache:new Map(),page:0,
  triage:null,triageError:'',stats:{from:'',to:'',category:'',offset:0},
  selectedCases:new Set(),bulk:null,refreshPending:false,indexCheckedAt:0,
  filters:{q:'',stage:[],owner:[],result:[],onlyFailed:true},historyKind:'daily',historyFilters:{from:'',to:'',status:'',branch:''},compareId:null,compareRows:[],compareType:'',comparePage:0,loading:false};
const $ = selector => document.querySelector(selector);
function toast(message) {$('#toast').textContent=message;$('#toast').hidden=false;setTimeout(()=>{$('#toast').hidden=true;},2600);}
async function clipboard(value) {
  try {await navigator.clipboard.writeText(value);toast('已复制');}
  catch {toast('浏览器未允许复制，请在详情中手动选择文本');}
}
function bookmark() {
  const url=new URL(location.href);url.searchParams.set('view',state.view);
  if (state.selected) url.searchParams.set('batch',state.selected);
  url.searchParams.delete('ownership');
  history.replaceState(null,'',url);
}
function formatOption(b) {return `${shortDate(b.started_at)} ${b.started_at ? formatDate(b.started_at,true).slice(-8,-3) : ''} · ${KINDS[b.kind]} · ${b.head?.slice(0,7) || '版本未记录'}`;}
async function batchData(id) {
  const entry=state.index.batches.find(b=>b.id===id);
  if (!entry || !/^batches\/b-[0-9a-f]{18}\.[0-9a-f]{20}\.json$/.test(entry.data_file)) throw Error('批次数据入口无效');
  if (state.cache.has(entry.data_file)) return state.cache.get(entry.data_file);
  const response=await fetch('/data/'+entry.data_file,{cache:'no-cache'});
  if (!response.ok) throw Error('批次数据暂不可读取');
  const raw=await response.text();
  if (globalThis.crypto?.subtle) {
    const digest=[...new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(raw)))].map(n=>n.toString(16).padStart(2,'0')).join('');
    if (digest!==entry.data_sha256) throw Error('批次快照校验失败，请刷新重试');
  }
  const data=JSON.parse(raw);
  if (data.schema_version!==1 || data.id!==id || !Array.isArray(data.cases)) throw Error('批次数据结构不受支持');
  state.cache.set(entry.data_file,data); return data;
}
async function selectBatch(id,view) {
  if (!state.index.batches.some(b=>b.id===id)) return;
  if(state.selected!==id){state.selectedCases.clear();state.triage=null;state.triageError='';}
  state.selected=id;state.page=0;if(view)state.view=view;bookmark();
  $('#content').innerHTML='<div class="loading"><span class="spinner"></span><p>正在读取批次快照…</p></div>';
  try {
    const [data,triage]=await Promise.all([batchData(id),triageAPI('batch',{batch:id}).catch(error=>error)]);
    if(state.selected!==id)return;
    state.batch=data;state.triage=triage instanceof Error?null:triage;
    state.triageError=triage instanceof Error?triage.message:'';
    render();
  }
  catch(error){$('#content').innerHTML=empty('无法加载这个批次',error.message);}
}
function deferRefreshWhileDetailOpen() {
  if (!$('#detail-dialog').open) return false;
  state.refreshPending=true;
  return true;
}
function hasUnsavedAnalysis() {
  return Boolean($('#detail-dialog[open] .triage-form[data-dirty=true]'));
}
function canCloseDetail() {
  return !hasUnsavedAnalysis() || window.confirm('失败分析尚未保存。确定要关闭详情吗？');
}
async function refresh(initial=false) {
  if(deferRefreshWhileDetailOpen() || state.loading)return;
  state.refreshPending=false;state.loading=true;$('#refresh').disabled=true;
  try {
    const response=await fetch('/data/index.json',{cache:'no-store'});
    if(!response.ok)throw Error('尚未生成看板数据，请检查独立采集器');
    const index=await response.json();
    if(index.schema_version!==1 || !Array.isArray(index.batches))throw Error('数据索引版本不受支持');
    if(deferRefreshWhileDetailOpen())return;
    state.index=index;state.indexCheckedAt=Date.now();
    const chosen=new URL(location.href).searchParams.get('batch');
    const id=(initial && index.batches.some(b=>b.id===chosen)?chosen:null) || state.selected || index.latest_daily || index.batches[0]?.id;
    $('#batch-select').innerHTML=index.batches.map(b=>`<option value="${e(b.id)}">${e(formatOption(b))}</option>`).join('') || '<option>暂无批次</option>';
    $('#launch-count').textContent=index.launches.filter(l=>l.has_error).length;
    if(id) await selectBatch(id);
    else {state.batch=null;render();}
    updateFreshness();
  } catch(error){
    if(deferRefreshWhileDetailOpen())return;
    $('#freshness').textContent='数据读取失败';$('#freshness').classList.add('stale');
    if(!state.index)$('#content').innerHTML=empty('暂时无法连接数据源',error.message);
    else {renderBanners(error.message);toast('刷新失败，保留上次数据');}
  } finally{state.loading=false;$('#refresh').disabled=false;}
}
function staleIndex() {
  const age=state.indexCheckedAt-Date.parse(state.index.generated_at);
  return !Number.isFinite(age) || age>3*60*1000;
}
function updateFreshness() {
  $('#freshness').textContent=`采集于 ${formatDate(state.index.generated_at,true)}`;
  $('#freshness').classList.toggle('stale',staleIndex());
}
function renderBanners(error) {
  if(!state.index)return;
  const output=[];const latest=state.index.launches[0];
  const routing=state.index.current_routing;
  output.push(routingBannerHTML(routing,state.batch?.routing_source));
  if(latest?.has_error && (!state.batch?.started_at || Date.parse(latest.started_at)>Date.parse(state.batch.started_at))) {
    output.push(`<div class="banner"><span class="banner-icon">⚠</span><div><b>最近一次 Daily 启动未完成 · ${e(formatDate(latest.started_at,true))}</b><p>${e(latest.reason)}。下方统计仍属于所选历史批次，不代表这次触发已执行。</p></div>${latest.workflow?`<a href="${e(latest.workflow.url)}" target="_blank" rel="noreferrer">GitHub ↗</a>`:'<button class="text-link" data-view="launches">查看启动记录 →</button>'}</div>`);
  }
  if(error)output.push(`<div class="banner danger">刷新失败，展示上次快照：${e(error)}</div>`);
  if(state.index.batches.find(b=>b.id===state.selected)?.source_available===false)output.push('<div class="banner info">原始批次已移出可读目录或元数据损坏。当前展示保留的历史脱敏快照，不声称原件仍可访问。</div>');
  if(staleIndex())output.push('<div class="banner info">上次读取时的采集数据已超过 3 分钟或采集时间未知。可手动刷新核对。</div>');
  if(state.batch?.warnings.length)output.push(`<div class="banner info"><div><b>该批次存在 ${state.batch.warnings.length} 项数据完整性提示</b><p>${e(state.batch.warnings.join(' · '))}。结果不自动补为通过。</p></div></div>`);
  if(state.index.errors.length)output.push(`<div class="banner info"><div>有 ${state.index.errors.length} 个批次暂不可读取或解析。其余批次不受影响，原始数据与权限未修改。</div><button class="text-link" data-action="data-errors">查看详情 →</button></div>`);
  $('#banners').innerHTML=output.join('');
}
function meta() {
  const b=state.batch;
  return `<div class="batch-meta">${pill(b.status,stateLabel(b))}<span>${e(KINDS[b.kind])}</span><span class="divider"></span><span class="mono">${e(b.head?.slice(0,9) || 'SHA 未记录')}</span><span>分支：${e(b.branch||'未记录')}</span><span class="divider"></span><span>${e(formatDate(b.started_at,true))}</span><span>总耗时 ${e(elapsed(b.duration))}</span><span class="count-chip">${e(b.result_source==='checkpoint'?'最终 checkpoint':b.result_source==='journal'?'增量 journal':'缺少结果')}</span></div>`;
}
function metrics() {
  const b=state.batch,c=b.counts;
  return `<section class="metrics" aria-label="批次指标">${metric('通过 / 应执行',c.PASS || 0,`占比 ${b.pass_rate==null?'—':b.pass_rate+'%'} · 计划 ${b.planned} 条`,'green',`/ ${b.denominator}`,'↗')}${metric('断言失败',c.FAIL || 0,'需区分产品、用例和环境原因','red','','×')}${metric('自动化异常',c.AUTOMATION_ERROR || 0,'不等同于已确认的环境问题','orange','','!')}${metric('阻断 / 未执行',sum(c,['BLOCKED','BLOCKED_BY_DEPENDENCY','NOT_EXECUTED']),'仍计入应执行分母','purple','','◇')}${metric('超时 / 清理失败',sum(c,['TIMEOUT','CLEANUP_FAILED']),`退役 / 跳过 ${sum(c,['RETIRED','SKIPPED','SKIPPED_BY_POLICY'])} 条`,'','','◷')}</section>`;
}
function stagePanel() {
  return `<section class="panel"><div class="panel-head"><h2>执行链路 <small>BUILD → TEST → CLOSE</small></h2><span class="sub">阶段完成不代表该阶段用例全部通过</span></div><div class="panel-body stage-grid">${state.batch.stages.map((s,i)=>`<div class="stage"><div class="stage-top"><span class="stage-id">${e(s.id)}</span><span class="stage-check">${s.status==='COMPLETE'?'✓':s.status==='RUNNING'?'◉':s.status==='INTERRUPTED'?'!':'·'}</span></div><span class="stage-name">${STAGE_NAMES[i]}</span><div class="stage-number">${s.id==='D0'||s.id==='D6'?e(LABELS[s.status]||s.status):(s.counts.PASS||0)}${s.id!=='D0'&&s.id!=='D6'?`<small>/ ${s.planned}</small>`:''}</div>${bar(s.counts)}<small>${s.id==='D0'?'镜像 / 部署 / 预检':s.id==='D6'?'报告 / 通知 / 发布':`${e(elapsed(s.case_duration_sum))} · 用例累计耗时`}</small></div>`).join('')}</div></section>`;
}
function trendPanel() {
  const all=state.index.batches.filter(b=>b.kind==='daily'&&b.pass_rate!=null).slice(0,8).reverse();
  const points=all.map((b,i)=>({x:35+(all.length===1?430:i/(all.length-1)*430),y:112-b.pass_rate*.85,b}));
  const line=points.map(p=>`${p.x},${p.y}`).join(' ');
  return `<section class="panel"><div class="panel-head"><h2>历史通过率趋势</h2><span class="sub">最近 ${all.length} 次正式全量</span></div><div class="panel-body">${all.length?`<svg class="trend" viewBox="0 0 500 150" role="img" aria-label="历史通过率趋势">${[0,50,100].map(v=>`<line class="gridline" x1="30" y1="${112-v*.85}" x2="480" y2="${112-v*.85}"/><text x="0" y="${115-v*.85}">${v}%</text>`).join('')}<polyline class="trend-line" points="${line}"/>${points.map(p=>`<circle cx="${p.x}" cy="${p.y}" r="4.7"><title>${e(formatDate(p.b.started_at))} ${p.b.pass_rate}%</title></circle><text x="${p.x}" y="137" text-anchor="middle">${e(shortDate(p.b.started_at))}</text>`).join('')}</svg><div class="chart-legend"><span><i class="legend-dot legend-pass"></i>通过 / 应执行（剔除退役与跳过）</span><span>阻断、超时、未执行仍在分母</span></div>`:empty('尚无可比较的正式全量')}</div></section>`;
}
function ownerGroups() {
  const groups=new Map();
  for(const row of viewCases()){
    if(!groups.has(row.owner))groups.set(row.owner,{owner:row.owner,rows:[],counts:{}});
    const g=groups.get(row.owner);g.rows.push(row);g.counts[row.result]=(g.counts[row.result]||0)+1;
  }
  return [...groups.values()].map(g=>({...g,failed:g.rows.filter(r=>!EXCLUDED.has(r.result)).length})).sort((a,b)=>b.failed-a.failed);
}
function ownersPanel() {
  const groups=ownerGroups().filter(g=>g.failed).slice(0,6),max=Math.max(...groups.map(g=>g.failed),1);
  return `<section class="panel"><div class="panel-head"><h2>未通过 · 责任田分布</h2><button class="text-link" data-view="owners">全部责任田 →</button></div><div class="panel-body">${groups.length?groups.map(g=>`<div class="owner-row"><button data-owner="${e(g.owner)}">${e(g.owner==='Unassigned'?'未分配':g.owner)}</button><svg viewBox="0 0 100 7" preserveAspectRatio="none" role="img" aria-label="${e(g.owner)} ${g.failed} 条"><rect width="${g.failed/max*100}" height="7" rx="3" fill="${g.owner==='Unassigned'||g.owner==='未分配'?'#a6b7c9':'#74b9b1'}"/></svg><b>${g.failed}</b></div>`).join(''):empty('没有未通过用例')}<div class="chart-legend">按责任田映射分组，不代表缺陷归因。</div></div></section>`;
}
function caseRows(rows,selectable=false) {
  return rows.map(r=>`<tr>${selectable?`<td class="case-select"><input type="checkbox" data-select-case="${e(r.case_id)}" aria-label="选择用例 ${e(r.case_id)}" ${state.selectedCases.has(r.case_id)?'checked':''}></td>`:''}<td><button class="case-id" data-case="${e(r.case_id)}">${e(r.case_id)}</button><span class="case-title" title="${e(r.title)}">${e(r.title)}</span></td><td>${e(r.stage)}</td><td>${pill(r.result)}</td>${selectable?`<td>${e(causeLabel(r))}</td><td>${e(state.triage&&r.triageStatus?STATUS[r.triageStatus]:'—')}</td>`:''}<td class="owner-cell">${e(r.owner==='Unassigned'?'未分配':r.owner)}<small>${e(domain(r.domain))}</small></td><td>${e(elapsed(r.duration))}</td><td><button class="text-link" data-case="${e(r.case_id)}">详情 ↗</button></td></tr>`).join('');
}
const tableHead='<thead><tr><th>用例 / 检查项</th><th>阶段</th><th>执行结果</th><th>负责人</th><th>耗时</th><th>证据</th></tr></thead>';
function failurePreview() {
  const rows=viewCases().filter(r=>!EXCLUDED.has(r.result));
  return `<section class="panel"><div class="panel-head"><h2>需要关注的用例 <small>${rows.length} ITEMS</small></h2><button class="text-link" data-view="cases">查看全部 →</button></div><div class="table-wrap">${rows.length?`<table>${tableHead}<tbody>${caseRows(rows.slice(0,6))}</tbody></table>`:empty('本批次没有未通过用例','仍请独立检查验收覆盖、清理与发布回执。')}</div></section>`;
}
function closurePanel() {
  const b=state.batch,c=b.closure;
  const item=(label,result,detail,custom)=>`<div class="closure-item"><div class="closure-label">${label}</div>${pill(result,custom)}<p>${e(detail)}</p></div>`;
  return `<section class="panel"><div class="panel-head"><h2>收口与证据交付</h2><span class="sub">独立于用例通过率</span></div><div class="panel-body closure-grid">${item('计划执行完整性',b.execution_complete===true?'COMPLETE':b.execution_complete===false?'INCOMPLETE':'UNKNOWN',`${b.recorded} 条记录 / ${b.planned} 条计划`)}${item('验收完整性','UNREVIEWED',`未审查 ${b.acceptance_counts.UNREVIEWED||0} · 不完整 ${b.acceptance_counts.INCOMPLETE||0}`)}${item('Local 环境恢复',c.local_verified===true?'RESTORED':c.local_verified===false?'FAILED':'UNKNOWN',`恢复回执：${LABELS[c.local_restoration]||c.local_restoration}`)}${item('飞书通知',c.notification,'只展示原通知回执，不重复发送')}${item('共享报告发布',c.publication,'发布失败不改写测试结果',c.publication==='FAILED'?'发布失败':undefined)}${item('Syncthing 同步','UNKNOWN','未独立比对接收端，不声称已同步','未经验证')}</div><div class="hint">原始证据保留在 Ubuntu，可在用例详情中按白名单下载；下载不代表已共享或同步。故障摘要为固定脱敏描述；Local evidence 指向原件。Git 最后修改者不等同于问题引入者。</div></section>`;
}
function filteredCases() {
  return filterCaseRows(viewCases(),state.filters);
}
function causeLabel(row) {
  if (!row.causeCategory) return '—';
  return state.triage ? filterLabel(row.causeCategory) : '暂不可用';
}
function retestBatch(record) {
  try {return JSON.parse(record?.verification || 'null')?.batch || '';} catch {return '';}
}
function batchTriagePanel() {
  if (!state.triage) return `<section class="panel"><div class="panel-head"><h2>失败归因</h2></div>
    <div class="panel-body">${e(state.triageError||'暂不可用')}</div></section>`;
  const counts=batchCounts(state.batch.cases,state.triage.records);
  const total=Object.values(counts).reduce((a,b)=>a+b,0);
  const done=total-(counts.PENDING||0);
  const deployment=state.triage.records['@deployment'];
  return `<section class="panel"><div class="panel-head"><h2>本批次原因分布</h2><span class="sub">已确认 ${done} / ${total} 条用例记录</span></div>
    <div class="triage-counts">${Object.entries({PENDING:STATUS.PENDING,...CATEGORY}).map(([key,label])=>
      `<button class="button" data-batch-cause="${e(key)}">${e(label)} <b>${counts[key]||0}</b></button>`).join('')}
      ${state.triage.deployment_review?`<button class="button" data-case="@deployment">D0 分析 · ${e(STATUS[deployment?.status]||STATUS.PENDING)}</button>`:''}</div>
    <div class="hint">按用例记录计数。D0 单独登记。${total?' 本批次归因完成率 '+Math.round(done/total*100)+'%。':''}</div></section>`;
}

function statsView() {
  const filters=state.stats;
  return `<section class="panel"><div class="panel-head"><h2>跨批次问题统计</h2></div>
    <div class="filters triage-controls"><label>从 <input type="date" data-stats="from" value="${e(filters.from)}"></label>
    <label>到 <input type="date" data-stats="to" value="${e(filters.to)}"></label></div>
    <div id="triage-stats"></div><div class="hint">按北京时间筛选批次。相同问题单编号跨批次合并；未关联问题单的已确认记录单列。部署中断按一条 D0 记录计数。</div></section>`;
}

async function updateStats() {
  const target=$('#triage-stats');
  if (!target) return;
  const filters={...state.stats};
  target.textContent='正在读取问题统计…';
  try {
    const data=await triageAPI('stats',filters);
    if (!target.isConnected || Object.keys(filters).some(k=>filters[k]!==state.stats[k])) return;
    const zero={issues:0,records:0,unlinked:0};
    const all=Object.values(data.counts).reduce((sum,r)=>({issues:sum.issues+r.issues,records:sum.records+r.records,
      unlinked:sum.unlinked+r.unlinked}),zero);
    const categories={...CATEGORY,CONFLICT:'归因待核对'};
    const buttons=Object.entries({'':'全部分类',...categories}).filter(([key])=>
      key!=='CONFLICT'||data.counts.CONFLICT||filters.category===key).map(([key,label])=>{
      const value=key?data.counts[key]||zero:all;
      return `<button class="button" data-stats-category="${e(key)}" aria-pressed="${filters.category===key}">${e(label)} · ${value.issues} 个问题 / ${value.records} 条记录</button>`;
    }).join('');
    const active=filters.category?data.counts[filters.category]||zero:all;
    target.innerHTML=`<div class="triage-counts">${buttons}<span class="sub">未关联问题单 ${active.unlinked} 条</span></div>
      ${data.issues.length?`<div class="table-wrap"><table class="triage-table">
      <thead><tr><th>问题单</th><th>原因分类</th><th>处理状态</th><th>影响记录</th></tr></thead>
      <tbody>${data.issues.map(issue=>`<tr><td><button class="text-link" data-show-issue="${issue.id}" data-issue-label="${e(issue.issue_number||'未关联问题单')}">${e(issue.issue_number||'未关联问题单')} · ${e(issue.title)}</button></td>
      <td>${e(categories[issue.category])}</td><td>${e(STATUS[issue.status]||'状态不一致')}</td><td>${issue.records}</td></tr>`).join('')}</tbody></table></div>`:empty('所选范围暂无已确认的问题')}
      <div class="pagination"><span>第 ${Math.floor(filters.offset/50)+1} 页</span><div>
      <button class="button" data-stats-page="-50" ${filters.offset?'':'disabled'}>上一页</button>
      <button class="button" data-stats-page="50" ${data.more?'':'disabled'}>下一页</button></div></div>`;
  } catch (error) {if(target.isConnected)target.textContent=error.message;}
}

async function openRecord(batch,id) {
  if ($('#detail-dialog').open) {
    if (!canCloseDetail()) return;
    $('#detail-dialog').close();
  }
  await selectBatch(batch,'cases');
  if (state.batch?.id===batch) detail(id);
  else toast('当前看板没有这条历史批次快照');
}

async function issueOccurrences(id,label) {
  const body=$('#detail-body');
  body.innerHTML=`<div class="dialog-head"><h2>${e(label)} · 影响记录</h2>
    <button class="icon-button" data-action="close-dialog" aria-label="关闭详情">×</button></div><div class="dialog-body" id="issue-records">正在读取…</div>`;
  $('#detail-dialog').showModal();
  const target=$('#issue-records');
  try {
    const {rows,more}=await triageAPI('occurrences',{issue:id,from:state.stats.from,to:state.stats.to});
    if (!target.isConnected) return;
    target.innerHTML=rows.map(row=>`<p><button class="text-link" data-record-batch="${e(row.batch)}" data-record-case="${e(row.case_id)}">
      ${e(row.batch_day)} · ${e(row.case_id==='@deployment'?'D0 构建／部署／预检':row.case_id)}</button></p>`).join('')+
      (more?'<p>最多显示 200 条。可缩小日期范围继续查看。</p>':'');
  } catch (error) {if(target.isConnected)target.textContent=error.message;}
}

function attachTriage(container,id) {
  const batch=state.batch;
  if (!state.triage) return;
  const editor=document.createElement('section');
  editor.className='detail-section';
  container.append(editor);
  showEditor(editor,{batch,caseId:id,record:state.triage.records[id],batches:state.index.batches,openRecord,formatTime:formatDate,
    onSave:async saved=>{
      if (state.batch?.id!==batch.id || !editor.isConnected) return;
      for (const [caseId,record] of Object.entries(state.triage.records)) {
        if (record.id===saved.id)state.triage.records[caseId]={...saved,occurrence_version:record.occurrence_version};
      }
      state.triage.records[id]=saved;
      render();
      editor.remove();
      attachTriage(container,id);
      toast('失败分析已保存');
    }});
}
function casesView() {
  const owners=[...new Set(viewCases().map(r=>r.owner))].sort(),results=[...new Set(state.batch.cases.map(r=>r.result))].sort();

  return `${meta()}<section class="panel case-panel"><div class="panel-head"><h2>用例执行明细</h2><span class="sub">支持 Case-ID、标题、Feature 和 Git 修改者检索</span></div><div class="filters"><input type="search" data-filter="q" value="${e(state.filters.q)}" placeholder="搜索用例 / Feature / 修改者" aria-label="搜索用例">${multiFilterHTML('stage',['D1','D2','D3','D4','D5'],state.filters.stage)}${multiFilterHTML('owner',owners,state.filters.owner)}${multiFilterHTML('result',results,state.filters.result)}${state.triage?multiFilterHTML('causeCategory',['PENDING',...Object.keys(CATEGORY)],state.filters.causeCategory)+multiFilterHTML('triageStatus',Object.keys(STATUS),state.filters.triageStatus):''}<label><input type="checkbox" data-filter="onlyFailed" ${state.filters.onlyFailed?'checked':''}>仅未通过</label><div class="filter-actions"><button class="button" data-action="copy-list">复制清单</button><button class="button primary" data-action="export">↓ 导出 CSV</button></div></div><div id="case-table"></div><div class="hint">点右侧「详情」填写原因和处理结果。</div></section>`;
}
function updateCaseTable() {
  const rows=filteredCases(),size=25;state.page=Math.max(0,Math.min(state.page,Math.ceil(rows.length/size)-1));
  const page=rows.slice(state.page*size,(state.page+1)*size);
  const head=tableHead.replace('<th>执行结果</th>','<th>执行结果</th><th>原因分类</th><th>处理状态</th>').replace('<tr>',`<tr><th><input type="checkbox" id="select-page-cases" aria-label="选择当前页用例" ${page.length&&page.every(r=>state.selectedCases.has(r.case_id))?'checked':''}></th>`);
  $('#case-table').innerHTML=`<div class="bulk-toolbar"><span>已选 ${state.selectedCases.size} 条（跨页保留，仅限本批次）</span><button class="button" data-action="clear-selection" ${state.selectedCases.size?'':'disabled'}>清空勾选</button><button class="button" data-action="bulk-selected" ${state.selectedCases.size?'':'disabled'}>下载勾选用例证据</button><button class="button primary" data-action="bulk-filtered" ${rows.length?'':'disabled'}>下载筛选结果证据（${rows.length} 条）</button></div><div class="table-wrap">${rows.length?`<table>${head}<tbody>${caseRows(page,true)}</tbody></table>`:empty('没有匹配的用例','可以切换结果、负责人，或关闭“仅未通过”。')}</div><div class="pagination"><span>共 ${rows.length} 条 · 每页 ${size} 条</span><div><button class="button" data-page="-1" ${state.page===0?'disabled':''}>上一页</button><span>${rows.length?state.page+1:0} / ${Math.ceil(rows.length/size)}</span><button class="button" data-page="1" ${(state.page+1)*size>=rows.length?'disabled':''}>下一页</button></div></div>`;
}
function historyView() {
  const statuses=[...new Set(state.index.batches.map(b=>b.status))].sort();
  const branches=[...new Set(state.index.batches.map(b=>b.branch||'未记录'))].sort();
  const options=(values,selected)=>values.map(v=>`<option value="${e(v)}" ${v===selected?'selected':''}>${e(LABELS[v]||v)}</option>`).join('');
  const f=state.historyFilters;
  return `<section class="panel"><div class="panel-head"><h2>历史测试批次</h2><select id="history-kind" class="compare-select" aria-label="按批次类型筛选"><option value="">所有批次类型</option>${Object.entries(KINDS).map(([k,v])=>`<option value="${k}" ${state.historyKind===k?'selected':''}>${v}</option>`).join('')}</select></div>
  <div class="filters"><label>开始日期 <input type="date" data-history-filter="from" value="${e(f.from)}" aria-label="开始日期"></label><label>结束日期 <input type="date" data-history-filter="to" value="${e(f.to)}" aria-label="结束日期"></label><select data-history-filter="status" aria-label="按批次状态筛选"><option value="">全部执行状态</option>${options(statuses,f.status)}</select><select data-history-filter="branch" aria-label="按分支筛选"><option value="">全部分支</option>${options(branches,f.branch)}</select><button class="button" data-action="clear-history">清除条件</button></div>
  <div id="history-table"></div><div class="hint">批次类型读取 provenance.batch_mode；分支缺失时保持未记录，不从当前 Git 分支推断。profiles 子分组不重复入表。</div></section>`;
}
function updateHistoryTable() {
  const f=state.historyFilters;
  const batches=state.index.batches.filter(b=>{
    const date=b.started_at?formatDate(b.started_at).replaceAll('/','-'):'';
    return (!state.historyKind||b.kind===state.historyKind)&&(!f.status||b.status===f.status)&&
      (!f.branch||(b.branch||'未记录')===f.branch)&&(!f.from||(date&&date>=f.from))&&(!f.to||(date&&date<=f.to));
  });
  $('#history-table').innerHTML=`<div class="table-wrap">${batches.length?`<table><thead><tr><th>开始时间 / 批次</th><th>类型</th><th>执行状态</th><th>产品 SHA / 分支</th><th>通过 / 计划</th><th>耗时</th><th></th></tr></thead><tbody>${batches.map(b=>`<tr><td>${e(formatDate(b.started_at,true))}<span class="case-title mono" title="${e(b.batch)}">${e(b.batch)}</span></td><td>${e(KINDS[b.kind])}</td><td>${pill(b.status,stateLabel(b))}</td><td class="owner-cell"><span class="mono">${e(b.head?.slice(0,9)||'未记录')}</span><small>${e(b.branch||'分支未记录')}</small></td><td>${b.counts.PASS||0} / ${b.planned}</td><td>${e(elapsed(b.duration))}</td><td><button class="text-link" data-batch="${e(b.id)}">查看 →</button></td></tr>`).join('')}</tbody></table>`:empty('没有匹配的历史批次','可以清除日期、状态或分支筛选。')}</div><div class="pagination"><span>共 ${batches.length} 个批次</span><span>日期按北京时间筛选</span></div>`;
}
function ownersView() {
  return `${meta()}<p class="data-note">按责任田映射分组；负责人用于跟进，不代表缺陷归因，历史测试原件保持不变。</p><div class="owner-cards">${ownerGroups().map(g=>`<section class="owner-card"><h3>${e(g.owner==='Unassigned'?'未分配':g.owner)}</h3><p>${e([...new Set(g.rows.map(r=>domain(r.domain)))].join(' / '))}</p><div class="owner-stats"><span><strong>${g.rows.length}</strong>计划用例</span><span><strong>${g.failed}</strong>未通过</span><span><strong>${g.counts.PASS||0}</strong>执行通过</span></div>${bar(g.counts)}<button class="text-link" data-owner="${e(g.owner)}">查看所属用例 →</button></section>`).join('')}</div>`;
}
function launchesView() {
  return `<p class="data-note">展示本机 Daily 启动记录，覆盖“未生成测试批次就失败”的情况。没有明确批次关联时保持未关联，不按时间猜测。GitHub 未接单或异机 Runner 的前置失败可能不在这里。</p><section class="panel"><div class="panel-head"><h2>启动与前置门禁</h2><span class="sub">${state.index.launches.length} 条记录</span></div><div class="table-wrap">${state.index.launches.length?`<table><thead><tr><th>启动时间</th><th>状态</th><th>产品 SHA</th><th>门禁 / 诊断摘要</th><th>GitHub</th><th>原始记录</th></tr></thead><tbody>${state.index.launches.map(l=>`<tr><td>${e(formatDate(l.started_at,true))}</td><td>${pill(l.status)}</td><td class="mono">${e(l.head?.slice(0,9)||'未记录')}</td><td class="launch-reason">${e(l.reason)}</td><td>${l.workflow?`<a href="${e(l.workflow.url)}" target="_blank" rel="noreferrer">#${e(l.workflow.run_id)} ↗</a>`:'未关联'}</td><td><button class="text-link" data-launch="${e(l.id)}">Local evidence</button></td></tr>`).join('')}</tbody></table>`:empty('尚无可读取的启动记录')}</div></section>`;
}
function compareView() {
  const entries=state.index.batches.filter(b=>b.kind==='daily' && b.id!==state.selected);
  if(!entries.some(b=>b.id===state.compareId))state.compareId=entries[0]?.id;
  return `${meta()}<section class="panel"><div class="panel-head"><h2>与历史全量对比</h2><span class="sub">指纹变化不记为直接恢复</span></div><div class="compare-controls"><label for="compare-select">基准批次</label><select id="compare-select" class="compare-select">${entries.map(b=>`<option value="${e(b.id)}" ${state.compareId===b.id?'selected':''}>${e(formatOption(b))}</option>`).join('')}</select><span class="muted">→</span><span class="sub">当前所选批次</span></div><div id="compare-results">${entries.length?'<div class="loading">正在比对定义与结果…</div>':empty('还没有第二个正式全量批次')}</div><div class="hint">仅在 Case-ID、合同与实现指纹一致时认定“恢复通过”。退役、跳过、不在本批计划和定义变化均单独展示。</div></section>`;
}
async function updateCompare() {
  if(!state.compareId || !$('#compare-results'))return;
  const selected=state.selected,base=state.compareId;
  try {
    const previous=await batchData(base);
    if(state.selected!==selected || state.compareId!==base || !$('#compare-results'))return;
    state.compareRows=compareCases(previous.cases,state.batch.cases);
    const types={};for(const r of state.compareRows)types[r.type]=(types[r.type]||0)+1;
    const shown=state.compareRows.filter(r=>(!state.compareType?r.type!=='保持通过':r.type===state.compareType));
    const size=25;state.comparePage=Math.max(0,Math.min(state.comparePage,Math.ceil(shown.length/size)-1));
    $('#compare-results').innerHTML=`<div class="compare-counts">${Object.entries(types).map(([type,count])=>`<button class="button compare-chip" data-compare-type="${e(type)}"><strong>${count}</strong>${e(type)}</button>`).join('')}<button class="button" data-compare-type="">重置筛选</button></div><div class="table-wrap">${shown.length?`<table><thead><tr><th>Case-ID</th><th>对比分类</th><th>基准结果</th><th>当前结果</th><th>负责人</th></tr></thead><tbody>${shown.slice(state.comparePage*size,(state.comparePage+1)*size).map(r=>`<tr><td class="mono">${e(r.id)}</td><td>${e(r.type)}</td><td>${r.before?pill(r.before.result):'—'}</td><td>${r.after?pill(r.after.result):'—'}</td><td>${e(responsibilityFor(r.after||r.before).owner)}</td></tr>`).join('')}</tbody></table>`:empty('没有匹配的变化')}</div><div class="pagination"><span>共 ${shown.length} 条 · 每页 ${size} 条</span><div><button class="button" data-compare-page="-1" ${state.comparePage===0?'disabled':''}>上一页</button><span>${shown.length?state.comparePage+1:0} / ${Math.ceil(shown.length/size)}</span><button class="button" data-compare-page="1" ${(state.comparePage+1)*size>=shown.length?'disabled':''}>下一页</button></div></div>`;
  }catch(error){$('#compare-results').innerHTML=empty('无法完成对比',error.message);}
}
export function executionDiagnosticsHTML(row) {
  const diagnosis=row.block_diagnostics;
  if(!diagnosis)return `<div class="detail-section"><h3>执行诊断摘要</h3><p>${e(row.execution_note||row.reason)}</p></div>`;
  return `<div class="detail-section"><h3>阻断原因与执行记录</h3>
    <dl class="detail-grid"><div><dt>阻断环节</dt><dd>${e(diagnosis.step)}</dd></div><div><dt>用例进程</dt><dd>${e(diagnosis.worker)}</dd></div></dl>
    <ul>${diagnosis.reasons.map(reason=>`<li>${e(reason)}</li>`).join('')}</ul>
    ${diagnosis.source?`<p>阻断依据 <code>${e(diagnosis.source)}</code></p>`:''}
    <p>结果记录 <code>${e(diagnosis.result_source)}</code> · ${e(LABELS[row.result]||row.result)}</p>
    ${diagnosis.evidence_uncreated?`<p class="data-note">该次用例未启动，没有生成用例级日志或附件。</p><button type="button" class="button" data-action="download-diagnostic" data-id="${e(row.case_id)}">下载诊断摘要</button>`:''}</div>`;
}
export function blockDiagnosticText(batch,row) {
  const diagnosis=row.block_diagnostics;
  const plan=diagnosis.plan||{};
  const label={active:'启用',blocked:'阻断',manual:'手工',automated:'自动化'};
  const lines=[
    '用例阻断诊断摘要（由看板根据批次记录生成）',
    `批次：${batch.batch} (${batch.id})`,
    `用例：${row.case_id} · ${row.title||'未记录标题'}`,
    `测试阶段 / 部署分组：${row.stage} / ${row.profile}`,
    `结果记录时间（北京时间）：${formatDate(row.executed_at,true)}`,
    `结果：${LABELS[row.result]||row.result} (${row.result})`,
    `阻断环节：${diagnosis.step}`,
    `用例进程：${diagnosis.worker}`,
    `用例状态：${label[plan.status]||'未记录'}`,
    `自动化类型：${label[plan.automation]||'未记录'}`,
    `执行绑定：${plan.has_execution_binding===true?'有':plan.has_execution_binding===false?'无':'未记录'}`,
    ...diagnosis.reasons.map(reason=>`原因：${reason}`),
    `阻断依据：${diagnosis.source||'未记录'}`,
    `结果台账：${diagnosis.result_source}`,
    '该次用例没有启动，未生成用例级日志或附件。',
  ];
  return lines.join('\n')+'\n';
}
function detail(id) {
  if (id==='@deployment' && state.triage?.deployment_review) {
    $('#detail-body').innerHTML='<div class="dialog-head"><h2>D0 构建／部署／预检</h2><button class="icon-button" data-action="close-dialog" aria-label="关闭详情">×</button></div><div class="dialog-body"></div>';
    attachTriage($('#detail-body .dialog-body'),id);
    if (!$('#detail-dialog').open)$('#detail-dialog').showModal();
    return;
  }
  const r=state.batch.cases.find(c=>c.case_id===id);if(!r)return;
  const field=(name,value)=>`<div><dt>${name}</dt><dd>${e(value)}</dd></div>`;
  const paths=r.evidence.length?`<div class="detail-section"><h3>Local evidence</h3>${r.evidence.map(p=>`<div class="evidence-path">${e(p)}</div>`).join('')}<button class="button" data-action="copy-evidence" data-id="${e(r.case_id)}">复制证据路径</button><p>路径在 Ubuntu 上。下方可下载允许类型的证据；配置、密钥和原始输入不提供下载，也不声称已同步。</p></div>`:'';
  $('#detail-body').innerHTML=`<div class="dialog-head"><div><h2 class="mono">${e(r.case_id)}</h2><p>${e(r.title)}</p></div><button class="icon-button" data-action="close-dialog" aria-label="关闭详情">×</button></div><div class="dialog-body"><dl class="detail-grid">${field('阶段 / 部署分组',r.stage+' / '+r.profile)}${field('执行结果',LABELS[r.result]||r.result)}${field('负责人',responsibilityFor(r).owner)}${field('责任模块',domain(responsibilityFor(r).domain))}${field('Git 最后修改者（不是缺陷归因）',r.author)}${field('相关提交',r.commit || '未记录')}${field('用例耗时',elapsed(r.duration))}${field(r.block_diagnostics?'结果记录时间':'执行时间',formatDate(r.executed_at,true))}${field('验收映射',LABELS[r.acceptance]||r.acceptance)}${field('语义审查',LABELS[r.semantic_review]||r.semantic_review)}</dl>${executionDiagnosticsHTML(r)}<div class="detail-section"><h3>责任田依据</h3><p>${e(responsibilityFor(r).basis)}</p></div>${paths}</div>`;
  if (!r.block_diagnostics?.evidence_uncreated && !r.execution_note) {
    const section=document.createElement('section');
    section.className='detail-section';
    section.innerHTML=`<h3>测试机证据下载</h3><p>查看并下载当前用例在测试机上的证据。</p><button class="button" data-action="load-evidence">查看可下载证据</button><div id="evidence-files" data-batch="${e(state.batch.id)}" data-case="${e(id)}"></div>`;
    $('#detail-body .dialog-body').append(section);
  }
  if (canTriage(r.result)) attachTriage($('#detail-body .dialog-body'),id);
  if (!$('#detail-dialog').open)$('#detail-dialog').showModal();
}
async function loadEvidence() {
  const container=$('#evidence-files');if(!container)return;
  const {batch,case:id}=container.dataset;
  container.textContent='正在只读查询测试机证据…';
  try {
    const response=await fetch(evidenceURL('list',batch,id),{cache:'no-store'});
    const data=await response.json();
    if(!response.ok)throw Error(data.error||'证据目录暂不可读取');
    if(container!==$('#evidence-files'))return;
    container.innerHTML=`${data.warnings.map(w=>`<p class="data-note">${e(w)}</p>`).join('')}<p>允许类型文件 ${data.files.length} 个 · ${e(fileSize(data.total_size))}。单文件上限 64 MiB，打包上限 32 MiB。</p>${data.files.length?`<div class="evidence-actions">${data.bundle_available?`${evidenceDownloadLink('下载 ZIP','zip',batch,id)}`:'<span class="data-note">不满足完整打包条件，请分别下载可用文件。</span>'}</div><div class="table-wrap"><table><thead><tr><th>测试机相对路径</th><th>大小</th><th>下载</th></tr></thead><tbody>${data.files.map(f=>`<tr><td class="evidence-name">${e(f.path)}</td><td>${e(fileSize(f.size))}</td><td>${f.downloadable?`${evidenceDownloadLink('下载','file',batch,id,f.path)}`:'超过单文件限制'}</td></tr>`).join('')}</tbody></table></div>`:'<p>没有可下载的白名单证据，原路径仍可用于 SSH 排查。</p>'}`;
  }catch(error){if(container===$('#evidence-files'))container.textContent=error.message;}
}
function saveDownload(blob,filename) {
  const url=URL.createObjectURL(blob),link=document.createElement('a');
  link.href=url;link.download=filename;document.body.append(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
async function bulkRequest(job,kind,extra={},notify) {
  job.controller=new AbortController();
  const timer=setTimeout(()=>job.controller.abort(),bulkTimeoutMs(kind));
  try {
    const response=await fetch('/api/evidence/bulk-'+kind,{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({batch:job.batch,cases:job.ids,...extra}),signal:job.controller.signal});
    if(!response.ok){const failure=await response.json();throw Error(failure.error||'批量证据请求失败');}
    if(kind==='plan')return await response.json();
    if(!response.headers.get('Content-Type')?.includes('application/zip'))throw Error('下载响应类型无效');
    return await readBulkArchive(response,notify);
  }finally{clearTimeout(timer);job.controller=null;}
}
async function openBulk(mode) {
  const ids=bulkCaseIDs(mode,mode==='selected'?state.batch.cases:filteredCases(),state.selectedCases);
  if(!ids.length||ids.length>1000){toast('请选择同一批次内 1–1000 条用例');return;}
  const job={batch:state.batch.id,ids,plan:null,running:false,stop:false,controller:null,status:new Map()};
  state.bulk=job;
  $('#detail-body').innerHTML=`<div class="dialog-head"><div><h2>下载证据</h2><p>${mode==='selected'?'勾选用例':'当前筛选结果'} · ${ids.length} 条用例</p></div><button class="icon-button" data-action="close-dialog" aria-label="关闭详情">×</button></div><div class="dialog-body" id="bulk-body"><p>正在准备下载…</p></div>`;
  $('#detail-dialog').showModal();
  try {
    job.plan=await bulkRequest(job,'plan');
    if(state.bulk!==job||!$('#bulk-body')||job.stop)return;
    renderBulk(job);
  }catch(error){if(state.bulk===job&&$('#bulk-body'))$('#bulk-body').textContent=error.name==='AbortError'?'已取消或请求超时，可缩小范围后重试':error.message;}
}
export function bulkDialogHTML(job) {
  const plan=job.plan;
  const issues=plan.cases.filter(c=>c.status!=='LISTED'||c.warnings?.length||c.locations?.some(l=>l.status!=='READABLE'));
  const excluded=plan.cases.reduce((sum,c)=>sum+Object.values(c.excluded_counts||{}).reduce((a,b)=>a+b,0),0);
  const count=plan.parts.length;
  const warning=[issues.length?`${issues.length} 条用例证据缺失或不完整`:'',plan.large_files.length?`${plan.large_files.length} 个大文件需单独处理`:''].filter(Boolean).join('；');
  const packages=count>1?`<h3>分包下载</h3><div class="table-wrap"><table><thead><tr><th>分包 / 大小</th><th>下载</th><th>状态</th></tr></thead><tbody>${plan.parts.map(p=>`<tr><td>第 ${e(p.number)} 包 · ${e(fileSize(p.size))}</td><td><button class="button" data-bulk-part="${e(p.number)}">下载第 ${e(p.number)} 包</button></td><td id="bulk-part-status-${e(p.number)}">待下载</td></tr>`).join('')}</tbody></table></div>`:'';
  const large=plan.large_files.length?`<h3>未打包的大文件</h3><div class="table-wrap"><table><thead><tr><th>文件</th><th>大小</th><th>下载</th></tr></thead><tbody>${plan.large_files.map(f=>`<tr><td class="evidence-name">${e(f.case_id)}<br>${e(f.path)}<small>${e(f.reason)}</small></td><td>${e(fileSize(f.size))}</td><td>${f.downloadable?`${evidenceDownloadLink('单独下载','file',job.batch,f.case_id,f.path)}`:'不提供下载'}</td></tr>`).join('')}</tbody></table></div>`:'';
  const missing=issues.length?`<h3>缺失与不完整记录</h3><div class="bulk-issues">${issues.slice(0,100).map(c=>`<div><strong>${e(c.case_id)}</strong>${c.reason?' · '+e(c.reason):''}${(c.warnings||[]).map(w=>`<p>${e(w)}</p>`).join('')}${(c.locations||[]).filter(l=>l.status!=='READABLE').map(l=>`<p class="evidence-name">${e(l.path)}：${e(l.reason)}</p>`).join('')}</div>`).join('')}</div>${issues.length>100?'<p>其余记录见完整清单。</p>':''}`:'';
  return `<div class="bulk-key-info"><strong>${plan.total_files} 个文件</strong><span>${e(fileSize(plan.total_size))}</span><span>${count} 个 ZIP${count>1?' · 自动分包':''}</span></div>${warning?`<p class="bulk-warning">${e(warning)}，详见下方详情。</p>`:''}
    <div class="evidence-actions bulk-primary-actions"><button class="button primary" data-action="bulk-all" ${count?'':'hidden'}>${count>1?'下载全部 '+count+' 个 ZIP':'下载 ZIP'}</button><button class="button" data-action="bulk-stop" disabled hidden>停止下载</button></div>
    ${count?'':'<p class="data-note">暂无可打包证据，请查看详情。</p>'}
    <div id="bulk-progress" role="status" aria-live="polite"></div>
    ${count===1?`<span id="bulk-part-status-${e(plan.parts[0].number)}" hidden>待下载</span>`:''}
    <details class="bulk-more"><summary>更多详情</summary><div class="bulk-more-content">
      ${excluded?`<p class="data-note">已按策略排除 ${excluded} 个文件或目录项。</p>`:''}
      <button class="button" data-action="bulk-manifest">下载完整清单 JSON</button>
      ${packages}${large}${missing}
      <p class="data-note">每包原始数据最多 32 MiB。浏览器可能提示允许多文件下载；可逐包重试，并在浏览器下载列表确认保存结果。</p>
    </div></details>`;
}
function renderBulk(job) {
  $('#bulk-body').innerHTML=bulkDialogHTML(job);
}
function updateBulkControls() {
  const job=state.bulk;if(!job||!$('#bulk-body'))return;
  const enabled=!job.running;
  $('#bulk-body').querySelectorAll('[data-bulk-part],[data-action="bulk-all"]').forEach(b=>b.disabled=!enabled);
  const stop=$('#bulk-body').querySelector('[data-action="bulk-stop"]');
  stop.disabled=!job.running;stop.hidden=!job.running;
  $('#bulk-body').querySelectorAll('[data-evidence-url]').forEach(link=>{
    link.setAttribute('aria-disabled',String(!enabled));
    if(enabled){link.href=link.dataset.evidenceUrl;link.setAttribute('download','');}else link.removeAttribute('href');
  });
}
async function downloadBulk(numbers) {
  const job=state.bulk;if(!job?.plan||job.running)return;
  job.running=true;job.stop=false;updateBulkControls();
  try {
    for(const number of numbers) {
      if(job.stop||state.bulk!==job)break;
      const status=$('#bulk-part-status-'+number);
      status.textContent='生成 / 传输中…';$('#bulk-progress').textContent=job.plan.parts.length===1?'正在准备 ZIP…':`正在下载第 ${number} / ${job.plan.parts.length} 包…`;
      try {
        const blob=await bulkRequest(job,'zip',{plan_id:job.plan.plan_id,part:number,ack:true},(received,total)=>{
          if(state.bulk===job&&$('#bulk-progress'))$('#bulk-progress').textContent=`${job.plan.parts.length>1?'第 '+number+' 包 · ':''}${fileSize(received)}${total?' / '+fileSize(total):''}`;
        });
        if(job.stop||state.bulk!==job)break;
        saveDownload(blob,`${job.batch}-evidence-part-${String(number).padStart(3,'0')}.zip`);
        status.textContent='已交浏览器';job.status.set(number,'dispatched');
        await new Promise(resolve=>setTimeout(resolve,1100));
      }catch(error){if(state.bulk===job&&$('#bulk-body'))status.textContent=error.name==='AbortError'?'已取消或请求超时':error.message;throw error;}
    }
    if(state.bulk===job&&$('#bulk-progress'))$('#bulk-progress').textContent=job.stop?'已停止后续下载。':'已交浏览器，请在下载列表中确认。';
  }catch(error){if(state.bulk===job&&$('#bulk-progress'))$('#bulk-progress').textContent='队列已停止。'+(error.name==='AbortError'?'已取消或超时':error.message);}
  finally{job.running=false;updateBulkControls();}
}
function stopBulk(){if(state.bulk){state.bulk.stop=true;state.bulk.controller?.abort();}}
function render() {
  $('#page-title').textContent=VIEWS[state.view] || VIEWS.overview;
  $('#page-subtitle').textContent=state.view==='overview'?'让每一次全量，都有清晰的结果与去向。':'保留真实状态、批次版本与证据，不把未知变成通过。';
  document.querySelectorAll('nav [data-view]').forEach(b=>b.classList.toggle('active',b.dataset.view===state.view));
  if(state.selected)$('#batch-select').value=state.selected;
  renderBanners();
  if(!state.batch && !['history','launches'].includes(state.view)){$('#content').innerHTML=empty('还没有可展示的测试批次','独立采集器会在读取到报告后更新此页。');return;}
  const views={overview:()=>`${meta()}${metrics()}${stagePanel()}<div class="two-col">${trendPanel()}${ownersPanel()}</div>${batchTriagePanel()}${failurePreview()}${closurePanel()}`,
    cases:()=>batchTriagePanel()+casesView(),history:historyView,owners:ownersView,launches:launchesView,compare:compareView,triage:statsView};
  $('#content').innerHTML=(views[state.view]||views.overview)();
  if(state.view==='cases')updateCaseTable();
  if(state.view==='history')updateHistoryTable();
  if(state.view==='compare')updateCompare();
  if(state.view==='triage')updateStats();
}
function exportCSV() {
  const rows=filteredCases();
  const headers=['批次','产品SHA','负责人','责任模块','阶段','Case-ID','用例名称','执行结果','原因分类','处理状态','问题单编号','看板记录编号','原因说明','处理结果','修复或证据引用','复测批次','脱敏摘要','Git最后修改者','提交','验收状态','耗时秒','执行时间（北京）','Local evidence','分配依据','映射SHA256','映射Git基点','映射未提交'];
  const values=rows.map(r=>{const source=state.batch.routing_source||{};return [state.batch.batch,state.batch.head,r.owner,domain(r.domain),r.stage,r.case_id,r.title,r.result,causeLabel(r),STATUS[r.triageStatus]||'',r.triage?.issue_number||'',r.triage?.id||'',r.triage?.reason||'',r.triage?.resolution||'',r.triage?.reference||'',retestBatch(r.triage),r.reason,r.author,r.commit,r.acceptance,r.duration,formatDate(r.executed_at,true),r.evidence.join(' | '),responsibilityFor(r).basis,source.payload_sha256||'',source.head||'',String(source.uncommitted??'')];});
  const blob=new Blob(['\ufeff'+[headers,...values].map(row=>row.map(csvCell).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8;'});
  const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`nexent-${state.batch.id}-cases.csv`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);toast(`已导出 ${rows.length} 条用例`);
}
function bind() {
  $('#batch-select').addEventListener('change',event=>selectBatch(event.target.value));
  $('#refresh').addEventListener('click',()=>refresh());
  document.addEventListener('click',event=>{
    const activeMenu=event.target.closest('.multi-filter');
    document.querySelectorAll('.multi-filter[open]').forEach(menu=>{if(menu!==activeMenu)menu.open=false;});
    const target=event.target.closest('button,a');if(!target)return;
    if(target.dataset.clearFilter){
      state.filters={...state.filters,[target.dataset.clearFilter]:[]};
      state.page=0;syncCaseFilterControls();updateCaseTable();
    }
    if(target.dataset.view){state.view=target.dataset.view;bookmark();render();}
    if(target.dataset.batch)selectBatch(target.dataset.batch,'overview');
    if(target.dataset.owner){state.filters={q:'',stage:[],owner:[target.dataset.owner],result:[],onlyFailed:true};state.page=0;state.view='cases';bookmark();render();}
    if(target.dataset.case)detail(target.dataset.case);
    if(target.dataset.batchCause){
      state.filters={q:'',stage:[],owner:[],result:[],onlyFailed:true,triageStatus:[],
        causeCategory:[target.dataset.batchCause]};
      state.page=0;state.view='cases';bookmark();render();
    }
    if(target.hasAttribute('data-stats-category')){
      state.stats.category=target.dataset.statsCategory;state.stats.offset=0;updateStats();
    }
    if(target.dataset.statsPage){state.stats.offset+=Number(target.dataset.statsPage);updateStats();}
    if(target.dataset.showIssue)issueOccurrences(target.dataset.showIssue,target.dataset.issueLabel);
    if(target.dataset.recordBatch)openRecord(target.dataset.recordBatch,target.dataset.recordCase);
    if(target.dataset.page){state.page+=Number(target.dataset.page);updateCaseTable();}
    if(target.hasAttribute('data-compare-type')){state.compareType=target.dataset.compareType;state.comparePage=0;updateCompare();}
    if(target.dataset.comparePage){state.comparePage+=Number(target.dataset.comparePage);updateCompare();}
    if(target.dataset.launch){const launch=state.index.launches.find(l=>l.id===target.dataset.launch);if(launch)clipboard(launch.source_path);}
    if(target.dataset.action==='close-dialog' && canCloseDetail())$('#detail-dialog').close();
    if(target.dataset.action==='clear-selection'){state.selectedCases.clear();updateCaseTable();}
    if(target.dataset.action==='bulk-selected')openBulk('selected');
    if(target.dataset.action==='bulk-filtered')openBulk('filtered');
    if(target.dataset.action==='bulk-all'&&state.bulk?.plan)downloadBulk(state.bulk.plan.parts.map(p=>p.number));
    if(target.dataset.bulkPart)downloadBulk([Number(target.dataset.bulkPart)]);
    if(target.dataset.action==='bulk-stop')stopBulk();
    if(target.dataset.action==='bulk-manifest'&&state.bulk?.plan)saveDownload(new Blob([JSON.stringify(state.bulk.plan,null,2)],{type:'application/json'}),`${state.bulk.batch}-evidence-plan.json`);
    if(target.dataset.action==='load-evidence')loadEvidence();
    if(target.dataset.action==='download-diagnostic'){
      const row=state.batch?.cases.find(item=>item.case_id===target.dataset.id);
      if(row?.block_diagnostics?.evidence_uncreated){
        const body=blockDiagnosticText(state.batch,row);
        saveDownload(new Blob([body],{type:'text/plain;charset=utf-8'}),`${state.batch.id}-${row.case_id}-block-diagnostic.txt`);
      }
    }
    if(target.dataset.action==='data-errors'){
      $('#detail-body').innerHTML=`<div class="dialog-head"><h2>数据源可读性提示</h2><button class="icon-button" data-action="close-dialog" aria-label="关闭详情">×</button></div><div class="dialog-body">${state.index.errors.map(r=>`<div class="detail-section"><h3>${e(r.error)}</h3><div class="evidence-path">${e(r.batch)}</div></div>`).join('')}<p class="data-note">看板不会为了读取历史报告而修改原始目录权限。已采集的有效快照会继续保留。</p></div>`;
      $('#detail-dialog').showModal();
    }
    if(target.dataset.action==='export')exportCSV();
    if(target.dataset.action==='clear-history'){state.historyFilters={from:'',to:'',status:'',branch:''};render();}
    if(target.dataset.action==='copy-evidence'){const r=state.batch.cases.find(c=>c.case_id===target.dataset.id);if(r)clipboard(r.evidence.join('\n'));}
    if(target.dataset.action==='copy-list')clipboard(filteredCases().map(r=>`${r.owner} | ${r.stage} | ${r.case_id} | ${LABELS[r.result]||r.result}\n${r.reason}\nLocal evidence: ${r.evidence.join(' ')}`).join('\n\n'));
  });
  document.addEventListener('input',event=>{
    if(event.target.dataset.filter==='q'){state.filters.q=event.target.value;state.page=0;updateCaseTable();}
  });
  document.addEventListener('change',event=>{
    if(event.target.dataset.selectCase){if(event.target.checked)state.selectedCases.add(event.target.dataset.selectCase);else state.selectedCases.delete(event.target.dataset.selectCase);updateCaseTable();}
    if(event.target.id==='select-page-cases'){filteredCases().slice(state.page*25,(state.page+1)*25).forEach(r=>event.target.checked?state.selectedCases.add(r.case_id):state.selectedCases.delete(r.case_id));updateCaseTable();}
    const filter=event.target.dataset.multiFilter;
    if(filter){
      state.filters=changeCaseFilter(state.filters,filter,event.target.value,event.target.checked);
      state.page=0;syncCaseFilterControls();updateCaseTable();
    }
    if(event.target.dataset.stats){
      state.stats[event.target.dataset.stats]=event.target.value;state.stats.offset=0;updateStats();
    }
    if(event.target.dataset.filter==='onlyFailed'){
      state.filters=changeCaseFilter(state.filters,'onlyFailed',null,event.target.checked);
      state.page=0;syncCaseFilterControls();updateCaseTable();
    }
    if(event.target.id==='history-kind'){state.historyKind=event.target.value;render();}
    if(event.target.dataset.historyFilter){state.historyFilters[event.target.dataset.historyFilter]=event.target.value;updateHistoryTable();}
    if(event.target.id==='compare-select'){state.compareId=event.target.value;state.compareType='';state.comparePage=0;updateCompare();}
  });
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'){
      const activeMenu=event.target.closest('.multi-filter[open]');
      document.querySelectorAll('.multi-filter[open]').forEach(menu=>{menu.open=false;});
      if(activeMenu){event.preventDefault();activeMenu.querySelector('summary').focus();}
    }
  });
  const dialog=$('#detail-dialog');
  dialog.addEventListener('click',event=>{if(event.target===dialog && canCloseDetail())dialog.close();});
  dialog.addEventListener('cancel',event=>{if(!canCloseDetail())event.preventDefault();});
  dialog.addEventListener('close',()=>{
    stopBulk();
    if(state.refreshPending)refresh();
  });
  window.addEventListener('beforeunload',event=>{
    if(!hasUnsavedAnalysis())return;
    event.preventDefault();
    event.returnValue=true;
  });
}
if(typeof document!=='undefined'){
  const initialView=new URL(location.href).searchParams.get('view');if(Object.hasOwn(VIEWS,initialView))state.view=initialView;
  bind();refresh(true);setInterval(()=>refresh(),REFRESH_INTERVAL_MS);
}
