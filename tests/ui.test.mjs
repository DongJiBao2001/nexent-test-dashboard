// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import test from 'node:test';
import assert from 'node:assert/strict';
import {routingBannerHTML, responsibilityFor, filterValues, filterCaseRows, changeCaseFilter, multiFilterTitle, multiFilterHTML, compareCases, csvCell, escapeHTML, formatDate, evidenceURL, bulkCaseIDs, bulkTimeoutMs, readBulkArchive, bulkDialogHTML, evidenceDownloadLink} from '../web/app.js';
import {readFileSync} from 'node:fs';
import {executionDiagnosticsHTML, blockDiagnosticText} from '../web/app.js';

test('pre-execution blocks explain the stage and show recorded evidence inline',()=>{
  const html=executionDiagnosticsHTML({result:'BLOCKED',block_diagnostics:{step:'用例计划',worker:'未启动',
    reasons:['批次计划缺少用例执行绑定','<unsafe>'],source:'plan.json',result_source:'checkpoints/results.jsonl',
    evidence_uncreated:true}});
  assert.match(html,/阻断原因与执行记录/);
  assert.match(html,/批次计划缺少用例执行绑定/);
  assert.match(html,/checkpoints\/results\.jsonl/);
  assert.match(html,/没有生成用例级日志或附件/);
  assert.match(html,/下载诊断摘要/);
  assert.doesNotMatch(html,/<unsafe>/);
  assert.match(executionDiagnosticsHTML({result:'FAIL',reason:'既有摘要'}),/既有摘要/);
});

test('downloaded diagnostic identifies a generated historical summary and the recorded manual block',()=>{
  const batch={id:'b-example',batch:'example-run'};
  const row={case_id:'DEP-EXAMPLE',stage:'D5',profile:'local',result:'BLOCKED',executed_at:'2026-11-23T11:26:24Z',
    block_diagnostics:{step:'用例计划',worker:'未启动',reasons:['手工用例，本批未自动执行'],source:'plan.json',
      result_source:'checkpoints/results.jsonl',plan:{status:'manual',automation:'manual',has_execution_binding:false}}};
  const text=blockDiagnosticText(batch,row);
  assert.match(text,/根据批次记录生成/);
  assert.match(text,/北京时间.*19:26:24/);
  assert.match(text,/用例状态：手工/);
  assert.match(text,/执行绑定：无/);
  assert.match(text,/手工用例，本批未自动执行/);
  assert.match(text,/checkpoints\/results\.jsonl/);
});

test('one owner uses the current map consistently for filters',()=>{
  const raw={case_id:'C-1',owner:'Old',domain:'Old',result:'FAIL',current_responsibility:{owner:'New',domain:'Runtime',status:'ASSIGNED',basis:'Feature override'}};
  const displayed={...raw,...responsibilityFor(raw)};
  assert.equal(filterCaseRows([displayed],{owner:['New']}).length,1);
  assert.equal(filterCaseRows([displayed],{owner:['Old']}).length,0);
  assert.equal(raw.owner,'Old');assert.equal(displayed.result,'FAIL');
  assert.equal(responsibilityFor({owner:'Old'}).owner,'映射未配置');
});

test('missing map coverage is distinct from explicit unassigned ownership',()=>{
  const html=routingBannerHTML({status:'AVAILABLE',sync_status:'CURRENT'}, {pending_cases:18,unassigned_cases:0});
  assert.match(html,/18 条用例映射待同步/);assert.doesNotMatch(html,/责任田未分配或存在歧义/);
  assert.match(routingBannerHTML({status:'AVAILABLE'}, {pending_cases:0,unassigned_cases:2}),/2 条用例责任田未分配或存在歧义/);
});
test('failed and stale synchronization is visible while current map stays usable',()=>{
  assert.match(routingBannerHTML({status:'AVAILABLE',sync_status:'FAILED'}),/自动更新失败，暂用上次有效映射/);
  assert.match(routingBannerHTML({status:'AVAILABLE',sync_status:'STALE'}),/自动同步状态已过期/);
  assert.match(routingBannerHTML({status:'AVAILABLE',sync_status:'CURRENT'}),/自动同步已核对/);
  assert.doesNotMatch(routingBannerHTML({status:'AVAILABLE',sync_status:'CURRENT'}),/自动更新失败|状态已过期/);
});
test('unavailable or manual exports never pretend the updater is running',()=>{
  assert.match(routingBannerHTML({status:'UNAVAILABLE'}),/不代表用例没有负责人/);
  assert.match(routingBannerHTML({status:'UNAVAILABLE',sync_status:'FAILED'}),/自动更新失败，暂无有效映射/);
  assert.match(routingBannerHTML({status:'AVAILABLE',sync_status:'NOT_CONFIGURED'}),/自动同步尚未启用/);
});
test('routing health does not inject HTML from metadata',()=>{
  const html=routingBannerHTML({status:'AVAILABLE',head:'<img>',payload_sha256:'<script>',sync_status:'FAILED'});
  assert.doesNotMatch(html,/<img>|<script>/);assert.match(html,/&lt;img&gt;/);
});

test('dashboard has no owner mode switch or duplicate CSV owner columns',()=>{
  const source=readFileSync(new URL('../web/app.js',import.meta.url),'utf8');
  const html=readFileSync(new URL('../web/index.html',import.meta.url),'utf8');
  assert.doesNotMatch(source+html,/执行时责任人|当前跟进负责人|ownership-mode|ownershipMode/);
  assert.match(source,/const headers=\['批次','产品SHA','负责人','责任模块'/);
});

const compactJob=(parts=1)=>({batch:'b-test',plan:{case_ids:['C-1'],cases:[{case_id:'C-1',status:'LISTED',warnings:[],excluded_counts:{policy_entries:2},locations:[]}],parts:Array.from({length:parts},(_,i)=>({number:i+1,files:[{path:'step.log'}],size:1024})),large_files:[],total_files:10,total_size:8192}});
test('single ZIP dialog shows one download action without a duplicate table',()=>{
  const html=bulkDialogHTML(compactJob());
  assert.match(html,/>下载 ZIP<\/button>/);assert.doesNotMatch(html,/<table|data-bulk-part=/);
  assert.match(html,/id="bulk-part-status-1" hidden/);assert.doesNotMatch(html,/consent|敏感信息|内部使用|原始内容未脱敏/);
  assert.match(html,/<details class="bulk-more"><summary>更多详情<\/summary>/);assert.doesNotMatch(html,/<details[^>]*\bopen\b/);
  assert.doesNotMatch(html,/没有额外目录缺失|目录缺失、不可读与不完整记录|每包原始数据 ≤/);
  assert.ok(html.indexOf('data-action="bulk-manifest"')>html.indexOf('<details'));
  assert.match(html,/data-action="bulk-stop" disabled hidden/);
});
test('multiple ZIP details preserve individual downloads but start collapsed',()=>{
  const html=bulkDialogHTML(compactJob(3));assert.match(html,/下载全部 3 个 ZIP/);
  assert.equal((html.match(/data-bulk-part=/g)||[]).length,3);
  assert.ok(html.indexOf('<table>')>html.indexOf('<details'));assert.match(html,/id="bulk-part-status-3"/);
});
test('important missing and large-file counts remain visible without raw paths',()=>{
  const job=compactJob();job.plan.cases[0].status='PARTIAL';job.plan.cases[0].warnings=['目录不可读'];
  job.plan.large_files=[{case_id:'C-1',path:'cases/C-1/trace.zip',size:40000000,reason:'需单独下载',downloadable:true}];
  const html=bulkDialogHTML(job),preview=html.split('<details')[0];
  assert.match(preview,/1 条用例证据缺失或不完整/);assert.match(preview,/1 个大文件需单独处理/);
  assert.doesNotMatch(preview,/cases\/C-1/);assert.match(html,/data-evidence-url=/);assert.match(html,/目录不可读/);
});
test('empty compact plan preserves details and offers no misleading download',()=>{
  const job=compactJob(0),html=bulkDialogHTML(job);assert.match(html,/暂无可打包证据/);
  assert.match(html,/data-action="bulk-all" hidden/);assert.match(html,/下载完整清单 JSON/);
});
test('compact download detail escapes untrusted evidence metadata',()=>{
  const job=compactJob();job.plan.cases[0].status='PARTIAL';job.plan.cases[0].reason='<script>alert(1)</script>';
  const html=bulkDialogHTML(job);assert.doesNotMatch(html,/<script>/);assert.match(html,/&lt;script&gt;/);
});

test('download links are immediately usable without a declaration checkbox',()=>{
  const html=evidenceDownloadLink('下载','file','b-test','C-1','cases/C-1/step.log');
  assert.match(html,/href="/);assert.match(html,/ download /);assert.doesNotMatch(html,/aria-disabled|consent/);
  const url=new URL(html.match(/href="([^"]+)"/)[1].replaceAll('&amp;','&'),'http://localhost');
  assert.equal(url.searchParams.get('ack'),'1');assert.equal(url.searchParams.get('path'),'cases/C-1/step.log');
});
test('bulk download primary and individual parts start enabled',()=>{
  const html=bulkDialogHTML(compactJob(2));
  assert.match(html,/data-action="bulk-all" >下载全部 2 个 ZIP/);
  assert.match(html,/data-bulk-part="1">/);assert.doesNotMatch(html,/bulk-consent|evidence-consent/);
});
test('direct download labels are safely escaped',()=>assert.doesNotMatch(evidenceDownloadLink('<img src=x>','zip','b-test','C-1'),/<img/));
test('bulk archive waits longer than planning for slow SSH links',()=>{assert.equal(bulkTimeoutMs('plan'),45000);assert.equal(bulkTimeoutMs('zip'),1800000);});
test('bulk archive reports received bytes and preserves binary data',async()=>{
  const progress=[];const blob=await readBulkArchive(new Response(new Uint8Array([0,1,255]),{headers:{'Content-Length':'3'}}),(n,total)=>progress.push([n,total]));
  assert.deepEqual([...new Uint8Array(await blob.arrayBuffer())],[0,1,255]);assert.deepEqual(progress.at(-1),[3,3]);
});
test('bulk archive rejects partial responses',async()=>await assert.rejects(()=>readBulkArchive(new Response('ab',{headers:{'Content-Length':'3'}})),/未完整接收/));
test('bulk archive rejects oversized responses before and during reading',async()=>{
  await assert.rejects(()=>readBulkArchive(new Response('abc',{headers:{'Content-Length':'3'}}),()=>{},2),/安全大小/);
  await assert.rejects(()=>readBulkArchive(new Response('abc'),()=>{},2),/安全大小/);
});

test('bulk selected cases are restricted to current batch known cases',()=>assert.deepEqual(bulkCaseIDs('selected',[{case_id:'C-2'},{case_id:'C-1'}],new Set(['C-2','OTHER-BATCH'])),['C-2']));
test('bulk filtered scope includes all filtered rows not just current page',()=>assert.equal(bulkCaseIDs('filtered',Array.from({length:60},(_,i)=>({case_id:'C-'+i})),new Set()).length,60));
test('bulk selection deduplicates and stabilizes order',()=>assert.deepEqual(bulkCaseIDs('filtered',[{case_id:'B'},{case_id:'A'},{case_id:'A'}],new Set()),['A','B']));
test('invalid bulk selection modes are rejected',()=>assert.throws(()=>bulkCaseIDs('all-batches',[],new Set())));

test('evidence links encode identifiers and paths as query values',()=>{
  const url=new URL(evidenceURL('file','b-one','C-1','cases/C-1/a&b.log'),'http://localhost');
  assert.equal(url.pathname,'/api/evidence/file');
  assert.equal(url.searchParams.get('path'),'cases/C-1/a&b.log');
  assert.equal(url.searchParams.get('ack'),'1');
});
test('evidence list does not imply download consent',()=>assert.equal(new URL(evidenceURL('list','b-one','C-1'),'http://localhost').searchParams.has('ack'),false));
test('unknown evidence actions are rejected',()=>assert.throws(()=>evidenceURL('exec','b-one','C-1')));

const row = (result, extra={})=>({case_id:'C-1',result,contract_hash:'a',implementation_hash:'b',...extra});
test('matching fingerprints allow a recovered result',()=>assert.equal(compareCases([row('FAIL')],[row('PASS')])[0].type,'恢复通过'));
test('contract changes do not count as recovery',()=>assert.equal(compareCases([row('FAIL')],[row('PASS',{contract_hash:'changed'})])[0].type,'定义 / 实现变化'));
test('implementation changes do not count as recovery',()=>assert.equal(compareCases([row('FAIL')],[row('PASS',{implementation_hash:'changed'})])[0].type,'定义 / 实现变化'));
test('missing fingerprints are not silently equivalent',()=>assert.equal(compareCases([row('FAIL',{contract_hash:''})],[row('PASS')])[0].type,'定义指纹缺失'));
test('retirement is a scope change not a fix',()=>assert.equal(compareCases([row('FAIL')],[row('RETIRED')])[0].type,'退役 / 跳过'));
test('returning retired cases are not continuously passing',()=>assert.equal(compareCases([row('RETIRED')],[row('PASS')])[0].type,'重新纳入执行'));
test('not executed to pass is first execution',()=>assert.equal(compareCases([row('NOT_EXECUTED')],[row('PASS')])[0].type,'首次执行通过'));
test('not executed to fail is not a repeated failure',()=>assert.equal(compareCases([row('NOT_EXECUTED')],[row('FAIL')])[0].type,'首次执行未通过'));
test('both not executed stays explicit',()=>assert.equal(compareCases([row('NOT_EXECUTED')],[row('NOT_EXECUTED')])[0].type,'两批均未执行'));
test('current not executed is not a repeated assertion failure',()=>assert.equal(compareCases([row('FAIL')],[row('NOT_EXECUTED')])[0].type,'本批未执行'));
test('removed cases are not described as retired',()=>assert.equal(compareCases([row('FAIL')],[])[0].type,'不在本批计划'));
test('newly failing cases are identified',()=>assert.equal(compareCases([row('PASS')],[row('FAIL')])[0].type,'新增未通过'));
test('new cases are separated',()=>assert.equal(compareCases([],[row('FAIL')])[0].type,'新增用例'));
test('CSV formula injection is neutralized',()=>{for(const s of ['=HYPERLINK("bad")','+cmd','-1+2','@SUM(A1)',' \t=cmd'])assert.ok(csvCell(s).startsWith('"\''));});
test('CSV quoting and line breaks are safe',()=>assert.equal(csvCell('a"b\nc'),'"a""b c"'));
test('HTML metacharacters are escaped',()=>assert.equal(escapeHTML('<script a="x">&'),'&lt;script a=&quot;x&quot;&gt;&amp;'));
test('timestamps use Beijing across UTC day boundary',()=>assert.match(formatDate('2026-10-28T20:00:00Z'),/2026\/10\/29/));
test('missing timestamps stay unknown',()=>assert.equal(formatDate(null),'未记录'));

const filterRows=[
  {case_id:'A',title:'Alpha',stage:'D1',owner:'@甲',result:'FAIL'},
  {case_id:'B',title:'Beta',stage:'D2',owner:'@乙',result:'AUTOMATION_ERROR'},
  {case_id:'C',title:'Gamma',stage:'D3',owner:'@甲',result:'FAIL'},
  {case_id:'D',title:'Delta',stage:'D1',owner:'@乙',result:'PASS'},
  {case_id:'E',title:'Epsilon',stage:'D2',owner:'@丙',result:'TIMEOUT'}
];
test('multi-filters OR within a group and AND between groups',()=>{
  assert.deepEqual(filterCaseRows(filterRows,{stage:['D1','D2'],owner:['@甲','@乙'],result:['FAIL','AUTOMATION_ERROR']}).map(r=>r.case_id),['A','B']);
});
test('empty multi-filters mean all, and legacy single values remain supported',()=>{
  assert.equal(filterCaseRows(filterRows,{stage:[],owner:[],result:[]}).length,5);
  assert.deepEqual(filterCaseRows(filterRows,{stage:'D1',owner:'@甲'}).map(r=>r.case_id),['A']);
});
test('search and only-unpassed remain intersected with multi-selection',()=>{
  assert.deepEqual(filterCaseRows(filterRows,{stage:['D1','D2'],onlyFailed:true,q:'ALPHA'}).map(r=>r.case_id),['A']);
  assert.equal(filterCaseRows(filterRows,{onlyFailed:true}).length,4);
});
test('filter changes are immutable and selecting PASS disables only-unpassed',()=>{
  const initial={stage:['D1'],result:['FAIL'],onlyFailed:true};
  const next=changeCaseFilter(initial,'result','PASS',true);
  assert.deepEqual(next.result,['FAIL','PASS']);assert.equal(next.onlyFailed,false);
  assert.deepEqual(initial.result,['FAIL']);assert.equal(initial.onlyFailed,true);
  assert.deepEqual(changeCaseFilter(next,'result','PASS',false).result,['FAIL']);
});
test('checking only-unpassed clears incompatible selected results but keeps failures',()=>{
  assert.deepEqual(changeCaseFilter({result:['PASS','RETIRED','SKIPPED','SKIPPED_BY_POLICY','FAIL'],onlyFailed:false},'onlyFailed',null,true),{result:['FAIL'],onlyFailed:true});
});
test('multi-filter values deduplicate and summaries distinguish all/single/multiple',()=>{
  assert.deepEqual(filterValues(['D1','D1','',null]),['D1']);
  assert.equal(multiFilterTitle('stage',[]),'阶段 · 全部');
  assert.equal(multiFilterTitle('result',['FAIL']),'结果 · 失败');
  assert.equal(multiFilterTitle('stage',['D1','D2']),'阶段 · 已选 2');
});
test('multi-filter markup uses independently checked accessible options and escapes labels',()=>{
  const html=multiFilterHTML('owner',['@甲','<img src=x>'],['@甲']);
  assert.match(html,/<details class="multi-filter"/);assert.match(html,/按责任人筛选（可多选）/);
  assert.match(html,/value="@甲" aria-label="责任人：@甲" checked/);
  assert.match(html,/data-clear-filter="owner"/);assert.doesNotMatch(html,/<img|<select/);assert.match(html,/&lt;img src=x&gt;/);
});
test('filtered bulk IDs and CSV rows share the entire combined filter scope',()=>{
  const filtered=filterCaseRows(filterRows,{stage:['D1','D2'],result:['FAIL','TIMEOUT']});
  assert.deepEqual(bulkCaseIDs('filtered',filtered,new Set()),['A','E']);
  assert.equal(filtered.map(r=>csvCell(r.case_id)).join(','),'"A","E"');
});
