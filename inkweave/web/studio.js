/* ==========================================================================
   InkWeave 合笔 · 小说工坊 3.0 —— 协作层：圆桌会议 / 智能体对话 / 拍板 / 灵枢画布
   - 每个编辑都是真实的一次云端大模型调用：流式输出、逐字上屏、发言落库
   - 圆桌不是一人一段的流水线：每位发言都要接住前面同事的话，形成真实议事
   - 章节正文也以流式实时呈现（圆桌与书稿页同时可见）
   ========================================================================== */
'use strict';
var msgSeq = 0;

function ag(id) {
  return AGENTS[id] || { id: id, name: id, role: '成员', seal: '合', color: '#555', tagline: '', creed: '', modelKeys: [], temperature: 0.7, persona: '' };
}
function abortError() { var e = new Error('已停止'); e.name = 'AbortError'; return e; }
function chapterCount() {
  var b = (S.project && S.project.brief) || {};
  var n = Number(b.chapters) || 4;
  return Math.max(1, Math.min(8, n));
}
function targetWords() {
  var b = (S.project && S.project.brief) || {};
  return Math.max(300, Number(b.target_words) || 800);
}
function modelFor(agentId) {
  var m = (S.studio && S.studio.models && S.studio.models[agentId]) || (S.agentModels && S.agentModels[agentId]) || 'auto';
  return m || 'auto';
}
function addUsage(usage) {
  if (!usage || typeof usage !== 'object') return;
  var t = Number(usage.total_tokens) || ((Number(usage.prompt_tokens) || 0) + (Number(usage.completion_tokens) || 0));
  if (!t) return;
  S.tokens = (Number(S.tokens) || 0) + t;
  if (S.studio) S.studio.tokens = S.tokens;
  updateHeadTokens();
  var el = document.querySelector('.token-line b'); if (el) el.textContent = fmtNum(S.tokens);
}

/* ---------- 编辑部状态持久化（documents.kind = 'studio'，程序读写） ---------- */
async function saveStudio() {
  if (!S.pid || !S.studio) return;
  if (typeof markSaving === 'function') markSaving('编辑部进度');
  try {
    var content = JSON.stringify(S.studio);
    if (S.studioDocId && typeof IWCloud.db.updateDocument === 'function') {
      await IWCloud.db.updateDocument(S.studioDocId, { content: content });
    } else {
      var row = await IWCloud.db.addDocument({ project_id: S.pid, kind: 'studio', title: '编辑部状态', content: content, version: 1, words: 0, note: '程序状态，勿手改', author: 'system' });
      if (row && row.id) S.studioDocId = row.id;
    }
    S.lastSavedAt = Date.now();
    if (typeof markSaved === 'function') markSaved('编辑部进度');
  } catch (e) {
    /* 状态落库失败不阻塞本轮；下次保存会重试，但要在顶栏把失败亮出来 */
    if (typeof markSaveError === 'function') markSaveError('编辑部进度', e);
  }
}

async function persistMsg(msg) {
  if (!S.pid) return;
  try {
    var meta = { rt: true, sp: msg.sp, tag: msg.tag || '', phase: msg.phase || '', model: msg.model || '', kind: msg.kind || 'say' };
    if (msg.data) meta.data = msg.data;
    if (msg.action) meta.action = msg.action;
    var row = await IWCloud.db.addChat({ project_id: S.pid, role: msg.sp === 'human' ? 'user' : 'assistant', content: msg.content || '', meta_json: meta });
    if (row && row.id) msg.dbId = row.id;
  } catch (e) {
    if (typeof markSaveError === 'function') markSaveError('会议实录', e);
    if (!S._rtWarned) { S._rtWarned = true; toast('会议实录保存失败：' + IWCloud.errMsg(e), 'bad'); }
  }
}

/* ---------- 成员在场状态（谁在想、谁在写） ---------- */
function setPresence(agentId, state, note, node) {
  if (state) S.presence[agentId] = { state: state, note: note || '', node: node || '' };
  else delete S.presence[agentId];
  paintPresence();
}
function paintPresence() {
  if (S.tab !== 'roundtable') return;
  $$('#tab-body .agent-row').forEach(function (row) {
    var id = row.dataset.agent; var p = S.presence[id];
    row.classList.toggle('active', !!p);
    var el = $('.as', row); if (el) el.textContent = p ? (p.note || '正在想…') : (el.dataset.default || '');
  });
}

/* ==========================================================================
   发言解析：<data>JSON</data> 与发言分离
   ========================================================================== */
function parseJsonLoose(text) {
  if (!text) return null;
  var s = String(text).trim();
  s = s.replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/i, '').trim();
  try { return JSON.parse(s); } catch (e) { /* try harder */ }
  var a = s.indexOf('{'), b = s.lastIndexOf('}');
  if (a >= 0 && b > a) {
    try { return JSON.parse(s.slice(a, b + 1)); } catch (e2) { /* next */ }
    var s2 = s.slice(a, b + 1).replace(/,\s*([}\]])/g, '$1');
    try { return JSON.parse(s2); } catch (e3) { /* give up */ }
  }
  return null;
}
function speechOnly(raw) {
  var s = String(raw || '');
  var i = s.indexOf('<data>');
  if (i < 0) { var m = s.match(/<data\s*>/); if (m) i = m.index; }
  if (i >= 0) return s.slice(0, i).trim();
  // 末尾可能正在流出一个不完整的 <data> 标记：先别让半截标签闪出来
  var p = s.match(/<(?:d(?:a(?:t(?:a)?)?)?)?$/);
  if (p) s = s.slice(0, p.index);
  return s.trim();
}
function splitData(raw) {
  var s = String(raw || '');
  var i = s.indexOf('<data>');
  if (i < 0) { var m = s.match(/<data\s*>/); if (m) i = m.index; }
  if (i < 0) {
    // 模型没用标记但整段就是 JSON 的情况
    var j = parseJsonLoose(s);
    if (j && typeof j === 'object') return { speech: '', data: j, hasBlock: false };
    return { speech: s.trim(), data: null, hasBlock: false };
  }
  var speech = s.slice(0, i).trim();
  var rest = s.slice(i).replace(/^<data\s*>/, '');
  var e = rest.lastIndexOf('</data>');
  var jsonStr = e >= 0 ? rest.slice(0, e) : rest;
  return { speech: speech, data: parseJsonLoose(jsonStr), hasBlock: true };
}

/* ==========================================================================
   提示词：角色系统消息与正文模式
   ========================================================================== */
function systemFor(agentId, opts) {
  opts = opts || {};
  var a = ag(agentId); var limit = opts.limit || 160;
  return '你是「合笔工坊」——一间只写小说的编辑部——的成员。\n' +
    '编辑部成员：墨衡（总编）、闻汐（采风员）、星野（灵感师）、沈砚（主笔）、白露（责编）、苏辞（润色师）。\n' +
    a.persona + '\n\n' +
    '【发言规矩】\n' +
    '1. 用第一人称直接说话，像真人编辑在会上发言：具体、有锋芒、有画面感；不写公文腔，不用 1. 2. 3. 编号，不写 markdown 标题，不总结陈词。\n' +
    '2. 必须接住前面某位同事的话：点名并回应（附议、反驳、补充或追问），把讨论往前推，不要各说各的。\n' +
    '3. 不说「作为AI」「语言模型」之类的话，不复述指令，不写免责声明。\n' +
    '4. ' + (opts.long ? '这次可以写得充分些，但仍要干净有力。' : '发言控制在 ' + limit + ' 字左右，句子干净有力。') + '\n' +
    (opts.json
      ? '5. 发言写完后，另起一行输出 <data> 紧跟一个严格合法的 JSON 再跟 </data>：键名与题目给的 schema 完全一致，不增键、不删键、不要注释、不要 markdown 代码块，字符串里不要出现未转义换行。<data> 之后不要再说话。\n'
      : '5. 只输出你的发言正文，不要输出 JSON、不要输出任何标记。\n');
}
function proseSystem(agentId, no, target) {
  var a = ag(agentId);
  return '你是「合笔工坊」小说编辑部的' + a.role + '。' + a.persona + '\n\n' +
    '【本次任务是写小说正文，不是开会发言】\n' +
    '- 只输出本章正文：Markdown 格式，第一行是「## 第' + no + '章 章节标题」，空一行后开始正文段落。\n' +
    '- 不要输出任何解释、修改说明、致辞、道歉、JSON 或代码块围栏（```）。\n' +
    '- 篇幅约 ' + target + ' 字，可略多，不要少于目标的 80%。\n' +
    '- 中文小说文风：用动作、对白、感官细节推进；不要总结升华，不写「这一刻他忽然明白」式点题，不滥用排比和比喻；对白要像真人说话；不要出现「AI」「本章」「故事」等元叙述。\n' +
    '- 人物姓名、设定、视角必须与既定创作圣经一致，不得擅自新增主要人物或改变情节走向。\n';
}

/* ==========================================================================
   流式调用与流式上屏
   ========================================================================== */
function schedulePaint(msg) {
  if (msg._raf) return;
  var fn = function () { msg._raf = null; paintMsgText(msg); };
  msg._raf = (window.requestAnimationFrame || function (f) { return setTimeout(f, 40); })(fn);
}
function paintMsgText(msg) {
  if (!msg.streaming || S.tab !== 'roundtable') return;
  var el = $('[data-mid="' + msg.id + '"] .rt-text'); if (!el) return;
  var speech = speechOnly(msg.raw || '');
  el.classList.remove('thinking'); el.classList.add('streaming');
  el.textContent = speech || '正在斟酌措辞…';
  scrollFeedBottom();
}
function finishPaint(msg) {
  if (S.tab !== 'roundtable') return;
  var el = $('[data-mid="' + msg.id + '"] .rt-text');
  if (!el) return;
  el.classList.remove('streaming', 'thinking');
  el.textContent = msg.content || '';
  scrollFeedBottom();
}

/**
 * 让某位编辑发言：一次真实模型调用，流式上屏，发言与 <data> 分离，落库并保存状态。
 * opts: { user, tag, json, limit, long, note, node, temperature, fallbackSpeech, history? }
 */
async function agentSpeak(agentId, opts) {
  opts = opts || {};
  var signal = S.abort ? S.abort.signal : null;
  if (signal && signal.aborted) throw abortError();
  var a = ag(agentId); var model = modelFor(agentId);
  var ph = (S.phase && S.phase !== 'idle' && S.phase !== 'done') ? S.phase : (S.studio.phase && S.studio.phase !== 'idle' && S.studio.phase !== 'done' ? S.studio.phase : (S.studio.phase === 'done' ? 'delivery' : 'kickoff'));
  var msg = { id: 'm' + (++msgSeq) + '-' + uid(), sp: agentId, content: '', tag: opts.tag || '', phase: ph, model: modelShort(model), kind: 'say', streaming: true, thinking: true, raw: '', ts: new Date().toISOString() };
  S.rt.push(msg);
  setPresence(agentId, 'thinking', opts.note || '正在想…', opts.node || '');
  drawRoundtable(); scrollFeedBottom(true);
  var sys = systemFor(agentId, opts);
  var temp = typeof opts.temperature === 'number' ? opts.temperature : (a.temperature || 0.7);
  var attempts = opts.json ? 2 : 1; var parsed = null; var raw = '';
  try {
    for (var att = 0; att < attempts; att++) {
      msg.raw = ''; msg.content = ''; msg.streaming = true; msg.thinking = true;
      var userText = opts.user + (att ? '\n\n【重要】上一次你输出里的 <data> 不是合法 JSON（或没有输出）。请重新完整回答：先按你的口吻发言（可短一些），再另起一行输出 <data>紧跟严格合法 JSON</data>，键名与 schema 完全一致，不要注释、不要代码块。' : '');
      var res = await IWCloud.llm.stream({
        model: model, system: sys, user: userText, temperature: temp, signal: signal
      }, function (delta) { msg.raw += delta; schedulePaint(msg); });
      if (signal && signal.aborted) throw abortError();
      addUsage(res && res.usage);
      raw = msg.raw || (res && res.text) || '';
      parsed = opts.json ? splitData(raw) : { speech: raw.trim(), data: null };
      if (!opts.json || (parsed && parsed.data != null)) break;
    }
    if (!raw.trim()) throw new Error('模型没有返回内容，请稍后重试');
    var speech = String((parsed && parsed.speech) || '').trim();
    if (!speech) speech = opts.fallbackSpeech || ((parsed && parsed.data) ? '我把想法整理在卡片里了，你们看这样成不成。' : '（没有多说什么）');
    msg.streaming = false; msg.thinking = false; msg.raw = '';
    msg.content = speech; msg.data = (parsed && parsed.data) || null; msg.ts = new Date().toISOString();
    finishPaint(msg);
    setPresence(agentId, null, '', '');
    await persistMsg(msg);
    await saveStudio();
    return msg;
  } catch (e) {
    msg.streaming = false; msg.raw = '';
    S.rt = S.rt.filter(function (x) { return x !== msg; });
    setPresence(agentId, null, '', '');
    drawRoundtable();
    throw e;
  }
}

/* ---------- 章节正文流式写作（不进发言气泡，实时渲染在圆桌 / 书稿页） ---------- */
var _clRaf = null;
function displayChapterLive(live) {
  var t = String((live && live.raw) || '');
  t = t.replace(/^```(?:markdown|md)?\s*/i, '');
  return t || '（落笔中…）';
}
function scheduleChapterPaint() {
  if (_clRaf) return;
  var fn = function () { _clRaf = null; paintChapterLive(); };
  _clRaf = (window.requestAnimationFrame || function (f) { return setTimeout(f, 50); })(fn);
}
function paintChapterLive() {
  var live = S.chapterLive; if (!live) return;
  var rawText = displayChapterLive(live);
  if (S.tab === 'roundtable') {
    var el = $('#rt-live-text'); if (el) el.textContent = rawText.length > 900 ? '……' + rawText.slice(-900) : rawText;
    var meta = $('#rt-live-meta'); if (meta) meta.textContent = '· 已写约 ' + wordCount(rawText) + ' 字';
    scrollFeedBottom();
  } else if (S.tab === 'manuscript') {
    var pel = $('#ms-live-text'); if (pel) pel.innerHTML = mdToHtml(rawText);
    var plist = $('#ms-live-count'); if (plist) plist.textContent = fmtNum(wordCount(rawText)) + ' 字';
  }
}
async function agentWriteChapter(agentId, no, opts) {
  opts = opts || {};
  var signal = S.abort ? S.abort.signal : null;
  if (signal && signal.aborted) throw abortError();
  var model = modelFor(agentId); var title = opts.title || ('第' + no + '章'); var target = opts.targetWords || targetWords();
  S.chapterLive = { no: no, title: title, agentId: agentId, raw: '', note: opts.note || '', model: modelShort(model) };
  setPresence(agentId, 'writing', opts.note || '正在落笔…', 'ch:' + no);
  refreshActiveTab();
  try {
    var res = await IWCloud.llm.stream({
      model: model, system: proseSystem(agentId, no, target), user: opts.user, temperature: typeof opts.temperature === 'number' ? opts.temperature : (ag(agentId).temperature || 0.8), signal: signal
    }, function (delta) { if (S.chapterLive) { S.chapterLive.raw += delta; scheduleChapterPaint(); } });
    if (signal && signal.aborted) throw abortError();
    addUsage(res && res.usage);
    var raw = (S.chapterLive ? S.chapterLive.raw : '') || (res && res.text) || '';
    var content = cleanChapterText(raw, no, title);
    if (wordCount(content) < 40) throw new Error('模型这次只写了很短一段（可能被截断），请继续未完成的会重试');
    return content;
  } finally {
    S.chapterLive = null;
    setPresence(agentId, null, '', '');
  }
}
function cleanChapterText(raw, no, title) {
  var t = String(raw || '').trim();
  t = t.replace(/^```(?:markdown|md)?\s*/i, '').replace(/\s*```$/i, '').trim();
  // 去掉标题前可能出现的致意/说明（只保留第一个标题开始的部分）
  var hi = t.search(/^#{1,3}\s+/m);
  if (hi > 0 && hi < 160) t = t.slice(hi).trim();
  if (/^第\s*[0-9一二三四五六七八九十]+\s*章/.test(t) && !/^#/.test(t)) t = '## ' + t;
  if (!/^#{1,3}\s+/.test(t)) {
    // 模型直接给了正文：补上章节标题，保证章节标题可读
    t = '## 第' + no + '章 ' + String(title || '').replace(/^第\d+章\s*/, '') + '\n\n' + t;
  }
  return t.trim();
}

/* ==========================================================================
   圆桌会议渲染
   ========================================================================== */
function phaseIndex(ph) {
  if (ph === 'done') return PHASES.length;
  for (var i = 0; i < PHASES.length; i++) if (PHASES[i].id === ph) return i;
  return -1;
}
function phaseRailHtml() {
  var cur = phaseIndex(S.studio.phase === 'done' ? 'done' : (S.phase && S.phase !== 'idle' ? S.phase : S.studio.phase));
  return '<div class="phase-rail">' + PHASES.map(function (p, i) {
    var cls = cur >= PHASES.length || i < cur ? 'done' : (i === cur ? 'active' : '');
    var num = cls === 'done' ? '✓' : p.num.replace('第', '').replace('幕', '');
    return '<div class="phase-chip ' + cls + '" title="' + esc(p.sub) + '"><span class="pn">' + num + '</span><span class="nm">' + esc(p.name) + '</span><span class="ln"></span></div>';
  }).join('') + '</div>';
}
function actDivider(ph) {
  var pm = null; for (var i = 0; i < PHASES.length; i++) if (PHASES[i].id === ph) pm = PHASES[i];
  if (!pm) pm = PHASES[0];
  return '<div class="rt-act"><span class="an">' + pm.num + ' · ' + pm.name + '<small>' + esc(pm.sub) + '</small></span><i></i></div>';
}
function messageHtml(m) {
  var a = m.sp === 'human' ? { name: '你', role: '写作者', seal: '笔', color: '#4a4338' } : ag(m.sp);
  if (m.kind === 'artifact') {
    var act = m.action ? '<button class="ev-act" data-ev="' + esc(m.action.kind) + '" data-no="' + esc(m.action.no || '') + '">' + esc(m.action.label || '查看') + ' →</button>' : '';
    return '<div class="rt-event" data-mid="' + m.id + '"><span class="ev-av" style="background:' + a.color + '">' + a.seal + '</span><span class="ev-tx">' + esc(m.content) + '</span>' + act + '</div>';
  }
  var isHuman = m.sp === 'human';
  var tag = m.tag ? '<span class="rt-tag ' + (TAG_META[m.tag] || 't-reply') + '">' + esc(m.tag) + '</span>' : '';
  var model = m.model ? '<span class="rt-model">' + esc(m.model) + '</span>' : '';
  var streaming = !!m.streaming;
  var speech = streaming ? speechOnly(m.raw || '') : (m.content || '');
  var cls = 'rt-text' + (streaming ? ' streaming' : '') + (streaming && !speech ? ' thinking' : '');
  return '<div class="rt-msg ' + (isHuman ? 'human' : '') + '" data-mid="' + m.id + '">' +
    '<div class="rt-av" style="background:' + a.color + '">' + a.seal + '</div>' +
    '<div class="rt-bd"><div class="rt-head"><span class="nm">' + esc(a.name) + '</span><span class="rl">' + esc(a.role) + '</span>' + tag + model + '</div>' +
    '<div class="' + cls + '">' + esc(speech || '正在斟酌措辞…') + '</div></div></div>';
}
function chapterLiveHtml() {
  var live = S.chapterLive; var a = ag(live.agentId);
  return '<div class="rt-event" id="rt-live" style="align-items:flex-start;border-style:solid;border-color:#e2c9a2;background:#fffaf0">' +
    '<span class="ev-av" style="background:' + a.color + '">' + a.seal + '</span>' +
    '<div class="ev-tx" style="min-width:0"><b>' + a.name + ' 正在写第 ' + live.no + ' 章《' + esc(live.title || '') + '》</b> <span class="small muted" id="rt-live-meta">· 已写约 ' + wordCount(displayChapterLive(live)) + ' 字</span>' +
    '<div id="rt-live-text" style="white-space:pre-wrap;max-height:190px;overflow:hidden;margin-top:6px;font-family:var(--serif);font-size:13.5px;line-height:1.9;color:#3a3229;opacity:.92">' + esc(displayChapterLive(live)) + '</div></div>' +
    '<button class="ev-act" data-ev="manuscript" data-no="' + live.no + '">去书稿页看 →</button></div>';
}
function decisionCardHtml(pd) {
  return '<div class="decision-card" id="rt-decision"><div class="dc-k">需要你拍板 · NEEDS YOU</div>' +
    '<div class="dc-t">' + esc(pd.title) + '</div>' + (pd.desc ? '<div class="dc-d">' + esc(pd.desc) + '</div>' : '') +
    '<div class="dc-opts">' + pd.options.map(function (o, i) {
      return '<button class="dc-opt" data-dc-opt="' + i + '"><span><b>' + esc(o.label) + (o.recommended ? '<span class="rec">推荐</span>' : '') + '</b>' + (o.detail ? '<small>' + esc(o.detail) + '</small>' : '') + '</span></button>';
    }).join('') + '</div></div>';
}
function feedHtml() {
  var html = ''; var lastPhase = '';
  S.rt.forEach(function (m) {
    var ph = m.phase || '';
    if (ph && ph !== lastPhase) { html += actDivider(ph); lastPhase = ph; }
    html += messageHtml(m);
  });
  if (S.chapterLive) html += chapterLiveHtml();
  if (S.pendingDecision) html += decisionCardHtml(S.pendingDecision);
  var hasStreamSay = S.rt.some(function (m) { return m.streaming && m.kind === 'say'; });
  if (S.running && !S.chapterLive && !S.pendingDecision && !hasStreamSay) {
    html += '<div class="rt-event"><span class="ev-tx">编辑部正在翻资料、斟酌下一句…</span></div>';
  }
  return html;
}
function emptyRoundtableHtml() {
  var seats = AGENT_ORDER.map(function (id) {
    var a = AGENTS[id];
    return '<div class="rt-seat"><div class="st-av" style="background:' + a.color + '">' + a.seal + '</div><div class="st-nm">' + a.name + '</div><div class="st-rl">' + a.role + '</div><div class="st-cr">' + esc(a.creed) + '</div></div>';
  }).join('');
  var started = S.studio.phase && S.studio.phase !== 'idle';
  var btn = S.running ? '' : '<button class="btn primary lg" id="rt-empty-start">' + (started ? '继续未完成的会 →' : '敲钟开会 · 开写 →') + '</button>';
  return '<div class="rt-empty"><div class="re-title">六个人已经入座，只等故事的第一句话。</div>' +
    '<div class="re-sub">不是把提示词丢给一个模型等交稿：采风员闻汐先找切口，灵感师星野抛三颗故事种子，责编白露逐条挑刺，主笔沈砚说他最想写哪个，总编墨衡拍板——然后他们才动笔写第一章。你可以全程围观，也可以随时插话或拍板。</div>' +
    '<div class="rt-seats">' + seats + '</div>' + btn + '</div>';
}
function rosterHtml() {
  var rows = AGENT_ORDER.map(function (id) {
    var a = AGENTS[id]; var p = S.presence[id]; var active = !!p;
    var model = (S.studio.models && S.studio.models[id]) || (S.agentModels && S.agentModels[id]) || 'auto';
    return '<div class="agent-row ' + (active ? 'active' : '') + '" data-agent="' + id + '">' +
      '<div class="agent-av" style="background:' + a.color + '">' + a.seal + '</div>' +
      '<div class="agent-info"><div class="an"><b>' + a.name + '</b><span class="ar">' + a.role + '</span></div>' +
      '<div class="as" data-default="' + esc(a.creed) + '">' + esc(active ? (p.note || '正在想…') : a.creed) + '</div>' +
      '<div class="am" title="' + esc(model) + '">' + esc(modelShort(model)) + '</div></div></div>';
  }).join('');
  return '<div class="card roster"><div class="roster-h"><b>编辑部席位</b><span class="rsub">六个人 · 六种口音</span></div>' + rows +
    '<div class="token-line">✦ 累计用量 <b>' + fmtNum(S.tokens || 0) + '</b> tokens</div></div>';
}
function sideDecisionsHtml() {
  var list = (S.studio.decisions || []).slice(-4);
  var pend = S.pendingDecision;
  var html = '<div class="card decisions"><div class="card-h"><h3>会上拍板</h3><span class="sub">' + (pend ? '有 1 件等你定' : (list.length ? '已拍板 ' + S.studio.decisions.length + ' 件' : '暂无')) + '</span></div>';
  if (pend) html += '<div class="dc-mini" style="background:var(--gold-soft);border:1px solid var(--gold-line)"><b>⏳ ' + esc(pend.title) + '</b>请在上方圆桌的卡片里选择</div>';
  if (list.length) html += list.slice().reverse().map(function (d) {
    return '<div class="dc-mini"><b>' + esc(d.title) + '</b><span class="ans">✓ ' + esc(d.answerLabel || d.answer || '') + '</span></div>';
  }).join('');
  else if (!pend) html += '<div class="small muted">还没有需要拍板的事。</div>';
  return html + '</div>';
}
function progressMiniHtml() {
  var N = chapterCount(); var rows = '';
  for (var i = 1; i <= N; i++) {
    var ch = (S.studio.chapters && S.studio.chapters[i]) || {};
    var polishDone = !!(S.studio.done && S.studio.done['ch' + i + '_polish']);
    var cur = S.chapterLive && S.chapterLive.no === i;
    var done = (ch.content && ch.stage === 'polished') || polishDone;
    var stageTxt = done ? '已润色' : ch.stage === 'revised' ? '已改稿' : ch.stage === 'reviewed' ? '审读中' : (cur ? '写作中' : (ch.content ? '初稿' : '待写'));
    rows += '<div class="pm-row ' + (done ? 'done ' : '') + (cur || ch.content ? 'cur' : '') + '"><span class="pm-dot"></span><span class="trunc" style="max-width:150px">第 ' + i + ' 章 ' + esc(ch.title || '') + '</span><span class="pm-r">' + stageTxt + '</span></div>';
  }
  return '<div class="card progress-mini"><div class="roster-h" style="padding-bottom:4px"><b>章节进度</b><span class="rsub">' + fmtNum(S.project.words || 0) + ' 字</span></div>' + rows + '</div>';
}
function composerHtml() {
  var dis = S.running || S.chatBusy;
  var target = S.composerTarget || 'editor';
  var targets = AGENT_ORDER.map(function (id) {
    var a = AGENTS[id];
    return '<button type="button" class="ct-chip ' + (target === id ? 'on' : '') + '" data-target="' + id + '"><span class="mini-av" style="background:' + a.color + '">' + a.seal + '</span>' + a.name + ' · ' + a.role + '</button>';
  }).join('');
  var quicks = [
    { t: 'critic', q: '白露，再狠一点挑刺，别留情面。' },
    { t: 'muse', q: '星野，再来三个更野的反转。' },
    { t: 'author', q: '沈砚，把结尾写得更克制。' },
    { t: 'scout', q: '闻汐，还有哪些细节没落地？' },
    { t: 'editor', q: '墨衡，这本书现在最该改的一件事是什么？' }
  ].map(function (x) {
    return '<button type="button" class="qchip" data-quick="' + esc(x.q) + '" data-quick-target="' + x.t + '">' + esc(x.q) + '</button>';
  }).join('');
  return '<div class="rt-compose">' +
    '<div class="composer-targets"><span class="ct-label">对谁说</span>' + targets + '</div>' +
    '<div class="composer-row"><textarea class="textarea" id="rt-in" rows="2" placeholder="' + (dis ? '会议进行中，等这一轮说完再插话…' : '对编辑部说点什么，或点上方名字指定某位编辑回答…') + '" ' + (dis ? 'disabled' : '') + '>' + esc(S.composerDraft || '') + '</textarea>' +
    '<button type="button" class="btn primary" id="rt-send" ' + (dis ? 'disabled' : '') + '>发言</button></div>' +
    '<div class="quick-chips">' + quicks + '</div>' +
    '<div class="composer-hint"><span>Enter 发送 · Shift+Enter 换行</span><span>你的话会以「写作者」身份进入会议实录，被点名的编辑会当场回应</span></div></div>';
}
function scrollFeedBottom(force) {
  var feed = $('#rt-feed'); if (!feed) return;
  if (force) { feed.scrollTop = feed.scrollHeight; return; }
  if (feed.scrollHeight - feed.scrollTop - feed.clientHeight < 180) feed.scrollTop = feed.scrollHeight;
}
function renderRoundtableTab(root) {
  var empty = !S.rt.length && !S.pendingDecision && !S.chapterLive;
  root.innerHTML = '<div class="rt-grid">' +
    '<section class="rt-main">' + phaseRailHtml() +
      '<div class="rt-feed" id="rt-feed">' + (empty ? emptyRoundtableHtml() : feedHtml()) + '</div>' + composerHtml() +
    '</section>' +
    '<aside class="rt-side" id="rt-side">' + rosterHtml() + sideDecisionsHtml() + progressMiniHtml() + '</aside>' +
  '</div>';
  root.onclick = onRoundtableClick;
  var ta = $('#rt-in');
  if (ta) {
    ta.oninput = function () { S.composerDraft = ta.value; };
    ta.onkeydown = function (e) {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendComposer(); }
    };
  }
  scrollFeedBottom(true);
}
function drawRoundtable() {
  if (S.tab !== 'roundtable' || !S.project) return;
  var body = $('#tab-body'); if (!body) return;
  var ta = $('#rt-in'); if (ta) S.composerDraft = ta.value;
  renderRoundtableTab(body);
}
function sendComposer() {
  if (S.running || S.chatBusy) { toast('会议进行中，等这一轮说完再插话', ''); return; }
  var ta = $('#rt-in'); var text = ta ? ta.value.trim() : '';
  if (!text) { toast('写点什么再发言', ''); return; }
  S.composerDraft = '';
  if (ta) ta.value = '';
  humanSpeak(text, S.composerTarget || 'editor');
}
function handleEventAction(kind, no) {
  if (kind === 'chapter' || kind === 'manuscript') {
    if (no) { S.activeChapter = Number(no); S.chapterView[S.activeChapter] = null; }
    switchTab('manuscript');
  } else if (kind === 'deliver' || kind === 'final') switchTab('deliver');
  else if (kind === 'sources') switchTab('sources');
  else if (kind === 'review') switchTab('review');
  else if (kind === 'canvas') switchTab('canvas');
}
function onRoundtableClick(e) {
  var t = e.target && e.target.closest ? e.target.closest('[data-target],[data-quick],[data-dc-opt],[data-ev],#rt-empty-start,#rt-send') : null;
  if (!t) return;
  if (t.id === 'rt-empty-start') { startStudio(); return; }
  if (t.id === 'rt-send') { sendComposer(); return; }
  if (t.dataset.target) {
    S.composerTarget = t.dataset.target;
    $$('.ct-chip', t.parentNode).forEach(function (c) { c.classList.toggle('on', c.dataset.target === S.composerTarget); });
    return;
  }
  if (t.dataset.quick) {
    S.composerTarget = t.dataset.quickTarget || 'editor';
    var inp = $('#rt-in'); if (inp) { inp.value = t.dataset.quick; S.composerDraft = t.dataset.quick; inp.focus(); }
    $$('.ct-chip').forEach(function (c) { c.classList.toggle('on', c.dataset.target === S.composerTarget); });
    return;
  }
  if (t.dataset.dcOpt != null) { resolveDecisionByIndex(Number(t.dataset.dcOpt)); return; }
  if (t.dataset.ev) { handleEventAction(t.dataset.ev, t.dataset.no); return; }
}

/* ==========================================================================
   拍板（Needs You）：非阻塞渲染，Promise 等待写作者选择
   ========================================================================== */
function requestDecision(cfg) {
  return new Promise(function (resolve) {
    var settled = false; var signal = S.abort ? S.abort.signal : null;
    function done(val) {
      if (settled) return; settled = true;
      if (signal) { try { signal.removeEventListener('abort', onAbort); } catch (e) { /* ignore */ } }
      if (S.pendingDecision && S.pendingDecision.key === cfg.key) S.pendingDecision = null;
      resolve(val);
    }
    function onAbort() { done(null); }
    if (signal) signal.addEventListener('abort', onAbort, { once: true });
    S.pendingDecision = { key: cfg.key, title: cfg.title, desc: cfg.desc || '', options: cfg.options || [], resolve: done };
    if (S.tab === 'roundtable') { drawRoundtable(); scrollFeedBottom(true); }
    else { refreshActiveTab(); toast('编辑部有件事等你拍板：请切回「圆桌会议」', '', 5000); }
  });
}
function resolveDecisionByIndex(i) {
  var pd = S.pendingDecision; if (!pd) return;
  var opt = (pd.options || [])[i]; if (!opt) return;
  var resolve = pd.resolve; resolve(opt);
}
async function decide(cfg) {
  var opt = await requestDecision(cfg);
  var signal = S.abort ? S.abort.signal : null;
  if (!opt) {
    if (signal && signal.aborted) throw abortError();
    return cfg.options[0];
  }
  (S.studio.decisions || (S.studio.decisions = [])).push({ key: cfg.key, title: cfg.title, value: opt.value, answerLabel: opt.label, chosenReason: opt.detail || '', at: new Date().toISOString() });
  await saveStudio();
  await pushEvent('human', '写作者拍板：' + cfg.title + ' → ' + opt.label, { tag: '裁决' });
  return opt;
}

/* ---------- 事件消息（交稿 / 裁决 / 付印等，非模型发言，落库可回放） ---------- */
async function pushEvent(sp, text, opts) {
  opts = opts || {};
  var ph = (S.phase && S.phase !== 'idle' && S.phase !== 'done') ? S.phase : (S.studio.phase === 'done' ? 'delivery' : (S.studio.phase && S.studio.phase !== 'idle' ? S.studio.phase : 'kickoff'));
  var msg = { id: 'e' + (++msgSeq) + '-' + uid(), sp: sp || 'editor', kind: 'artifact', content: text, tag: opts.tag || '', phase: ph, model: '', streaming: false, ts: new Date().toISOString(), action: opts.action || null };
  S.rt.push(msg);
  await persistMsg(msg);
  await saveStudio();
  if (S.tab === 'roundtable') { drawRoundtable(); scrollFeedBottom(true); }
  else if (S.tab === 'canvas') renderTabBody();
  return msg;
}
async function setPhase(id) {
  S.phase = id;
  if (S.studio) S.studio.phase = id;
  await saveStudio();
  refreshActiveTab();
}
function refreshActiveTab() {
  if (!S.project) return;
  if (S.tab === 'roundtable') drawRoundtable();
  else renderTabBody();
}

/* ==========================================================================
   写作者插话：被点名的编辑当场回应（真实多轮协作）
   ========================================================================== */
async function humanSpeak(text, target) {
  text = String(text || '').trim(); if (!text || !S.project) return;
  if (S.running || S.chatBusy) { toast('会议进行中，等这一轮说完再插话', ''); return; }
  // 文本里的 @名字 优先于下拉选择
  var picked = null;
  AGENT_ORDER.forEach(function (id) { if (text.indexOf('@' + AGENTS[id].name) >= 0) picked = id; });
  if (picked) target = picked;
  if (!AGENTS[target]) target = 'editor';
  var ac = new AbortController(); S.abort = ac; S.chatBusy = true;
  try {
    var ph = (S.studio.phase && S.studio.phase !== 'idle' && S.studio.phase !== 'done') ? S.studio.phase : (S.studio.phase === 'done' ? 'delivery' : 'kickoff');
    var humanMsg = { id: 'h' + (++msgSeq) + '-' + uid(), sp: 'human', content: text, tag: '', phase: ph, model: '', kind: 'say', streaming: false, ts: new Date().toISOString() };
    S.rt.push(humanMsg);
    S.composerDraft = '';
    drawRoundtable(); scrollFeedBottom(true);
    await persistMsg(humanMsg);
    var a = ag(target);
    var ctx = (typeof projCtx === 'function' ? projCtx() : '');
    if (S.studio.seed && typeof seedBlock === 'function') ctx += '\n' + seedBlock();
    if (S.studio.bible && typeof bibleBlock === 'function') ctx += '\n' + bibleBlock();
    if ((target === 'scout' || target === 'critic' || target === 'author' || target === 'polisher') && S.sources.length && typeof sourcesBrief === 'function') ctx += '\n【资料库】\n' + sourcesBrief();
    if ((target === 'critic' || target === 'author' || target === 'polisher' || target === 'editor') && typeof fullManuscriptText === 'function') {
      var ms = fullManuscriptText(); if (ms && ms.trim()) ctx += '\n【当前书稿】\n' + ms.slice(0, 6500);
    }
    ctx += '\n\n【会议实录（最近）】\n' + (typeof transcript === 'function' ? transcript(14, { maxLen: 300 }) : '');
    var user = ctx + '\n\n【写作者刚才在圆桌上对你说】\n「' + text + '」\n\n【你的任务】\n请以' + a.name + '（' + a.role + '）的身份当场回应：先接住写作者的话，再顺带回应前面同事的相关观点；如果写作者在问意见或要求改，就给出具体、可执行的看法或改法，不要泛泛而谈。只发言，不输出 JSON。';
    await agentSpeak(target, { tag: '回应', limit: 180, note: '正在回应写作者…', user: user, temperature: 0.75, node: S.studio.phase === 'done' ? 'final' : (S.chapterLive ? 'ch:' + S.chapterLive.no : '') });
  } catch (e) {
    if (e && e.name === 'AbortError') { /* 用户中止 */ }
    else { var info = IWCloud.llmErrorInfo(e); toast(info.title + '：' + info.message, 'bad'); }
  } finally {
    S.abort = null; S.chatBusy = false;
    if (S.tab === 'roundtable') drawRoundtable();
  }
}

/* ==========================================================================
   灵枢画布（小说版 liblib.tv）：节点 = 编辑部产物，连线 = 创作流向
   ========================================================================== */
var CV_W = 1620, CV_H = 1000;
var CV_COL = { seed: 18, source: 232, spark: 440, bible: 652, chapter: 880, review: 1148, final: 1382 };
var CV_SIZE = { seed: [196, 150], source: [186, 112], spark: [180, 128], twist: [180, 112], bible: [204, 152], chapter: [226, 132], review: [196, 144], final: [200, 140] };

function canvasNodesData() {
  var st = S.studio || {}; var b = (S.project && S.project.brief) || {}; var nodes = [];
  var srcIdx = 0, sparkIdx = 0;
  var seed = st.seed || {};
  nodes.push({
    key: 'seed', kind: 'seed', col: 'seed', idx: 0, glyph: '种', color: '#b0392a', kindLabel: '选题卡',
    title: seed.title ? '《' + seed.title + '》' : '故事种子（待拍板）', sub: seed.logline || String(b.seed || '').slice(0, 72),
    badges: st.titleFinal ? [st.titleFinal] : [], foot: (st.seeds && st.seeds.length) ? ('候选 ' + st.seeds.length + ' 个') : '待开会',
    state: seed.title ? 'done' : ((st.seeds && st.seeds.length) ? 'active' : 'idle')
  });
  (S.sources || []).slice(0, 8).forEach(function (s) {
    var tags = (s.tags_json && s.tags_json.tags) || [];
    var nv = !!(s.tags_json && (s.tags_json.need_verify || tags.indexOf('待核实') >= 0));
    var badges = ['C' + (Number(s.credibility) || 3)];
    if (s.privacy === 'red') badges.push('保密'); else if (s.privacy === 'amber') badges.push('内部');
    if (nv) badges.push('待核实'); if (s.rights === 'forbidden') badges.push('禁用');
    nodes.push({
      key: 'src:' + s.id, kind: 'source', col: 'source', idx: srcIdx++, glyph: '材', color: '#2f6b5c',
      kindLabel: '素材卡 · ' + (TYPE_LABEL[s.source_type] || '资料'), title: s.title || '未命名素材', sub: s.summary || s.quote || '',
      badges: badges, foot: s.origin === 'agent-scout' ? '闻汐' : '手动',
      state: (S.presence.scout && S.presence.scout.node === 'sources') ? 'active' : 'done'
    });
  });
  (st.sparks || []).slice(0, 4).forEach(function (sp) {
    nodes.push({
      key: 'spark:' + sparkIdx, kind: 'spark', col: 'spark', idx: sparkIdx, glyph: '火', color: '#a26a1d', kindLabel: '灵感火花',
      title: sp.image || ('火花' + (sparkIdx + 1)), sub: '母题：' + (sp.motif || '') + ' · 种在' + (sp.where || '全书') + (sp.from ? ' · 来自 ' + sp.from : ''),
      badges: [], foot: '星野', state: 'done'
    });
    sparkIdx++;
  });
  if ((st.twists || []).length) {
    nodes.push({
      key: 'twist', kind: 'twist', col: 'spark', idx: 0, glyph: '转', color: '#8a5a14', kindLabel: '反直觉的点子',
      title: String(st.twists[0] || '反转').slice(0, 30), sub: (st.twists || []).slice(1).join('；'),
      badges: [], foot: '星野', state: 'done'
    });
  }
  var bb = st.bible;
  nodes.push({
    key: 'bible', kind: 'bible', col: 'bible', idx: 0, glyph: '经', color: '#a33a2a', kindLabel: '创作圣经',
    title: bb ? (bb.theme || '主题待定') : '创作圣经（待收束）',
    sub: bb ? ('人物：' + (bb.characters || []).map(function (c) { return c.name; }).join('、') + ((bb.motifs || []).length ? ' ｜ 意象：' + bb.motifs.join('、') : '')) : '人物、规则、章节章程',
    badges: bb ? [chapterCount() + ' 章'] : [], foot: bb ? '墨衡' : '', state: bb ? 'done' : (S.phase === 'bible' ? 'active' : 'idle')
  });
  for (var i = 1; i <= chapterCount(); i++) {
    var ch = (st.chapters && st.chapters[i]) || {};
    var plan = bb && (bb.chapters || []).filter(function (c) { return Number(c.no) === i; })[0];
    var title = ch.title || (plan && plan.title) || ('第' + i + '章');
    var polished = !!(ch.content && ch.stage === 'polished');
    var rv = (st.reviews.chapter || {})[i];
    var plain = ch.content ? String(ch.content).replace(/^#+\s*第\d+章[^\n]*\n+/, '').replace(/\s+/g, ' ').slice(0, 60) : '';
    nodes.push({
      key: 'ch:' + i, kind: 'chapter', col: 'chapter', no: i, idx: i - 1, glyph: String(i), color: '#3b5675', kindLabel: '第 ' + i + ' 章',
      title: title, sub: plain || ((plan && plan.purpose) || '等待主笔落笔'),
      badges: ch.content ? [fmtNum(wordCount(ch.content)) + ' 字', ch.stage === 'polished' ? '已润色' : ch.stage === 'revised' ? '已改稿' : ch.stage === 'reviewed' ? '已审读' : '初稿'] : [],
      foot: rv ? ('责编 ' + rv.score + ' 分') : '沈砚',
      state: polished ? 'done' : (ch.content || (S.chapterLive && S.chapterLive.no === i) ? 'active' : 'idle')
    });
  }
  var fr = st.reviews.final; var critic = (fr && fr.critic) || {};
  nodes.push({
    key: 'review', kind: 'review', col: 'review', idx: 0, glyph: '审', color: '#6a4c8c', kindLabel: '会审',
    title: fr ? ('综合 ' + (critic.score != null ? Number(critic.score).toFixed(1) : '—') + ' 分') : '会审（待开始）',
    sub: fr ? (critic.verdict || '三方会审记录') : '责编 · 灵感师 · 采风员',
    badges: fr ? ['原创 ' + ((fr.muse && fr.muse.originality) || '—'), '风险 ' + ((fr.scout && fr.scout.risk) || '—')] : [],
    foot: fr ? '白露 · 星野 · 闻汐' : '', state: fr ? 'done' : (S.phase === 'review' ? 'active' : 'idle')
  });
  var finalDoc = (typeof latestDoc === 'function' ? latestDoc('final') : null);
  var doneF = !!(finalDoc && (S.project.status === 'done' || (st.phase === 'done' && st.done && st.done.delivery)));
  nodes.push({
    key: 'final', kind: 'final', col: 'final', idx: 0, glyph: '印', color: '#2f6b5c', kindLabel: '成书',
    title: S.project.title || '未命名', sub: st.blurb || (finalDoc ? '终稿 v' + finalDoc.version : '等待付印'),
    badges: finalDoc ? ['v' + finalDoc.version, fmtNum(finalDoc.words || 0) + ' 字'] : ['待付印'],
    foot: doneF ? '已付印' : '印厂', state: finalDoc ? 'done' : (S.phase === 'delivery' ? 'active' : 'idle')
  });
  return nodes;
}
function cvDefaultPos(n) {
  var x = CV_COL[n.col] != null ? CV_COL[n.col] : 20; var y = 120;
  if (n.kind === 'seed') y = 160;
  else if (n.kind === 'source') y = 64 + (n.idx || 0) * 108;
  else if (n.kind === 'spark') y = 76 + (n.idx || 0) * 134;
  else if (n.kind === 'twist') y = 610;
  else if (n.kind === 'bible') y = 190;
  else if (n.kind === 'chapter') y = 64 + ((n.no || 1) - 1) * 142;
  else if (n.kind === 'review') y = 200;
  else if (n.kind === 'final') y = 190;
  return { x: x, y: y };
}
function cvPath(fp, fk, tp, tk) {
  var fs = CV_SIZE[fk] || [196, 132], ts = CV_SIZE[tk] || [196, 132];
  var x1 = fp.x + fs[0], y1 = fp.y + fs[1] * 0.5, x2 = tp.x, y2 = tp.y + ts[1] * 0.5;
  var dx = Math.max(36, (x2 - x1) * 0.5);
  return 'M' + x1.toFixed(0) + ' ' + y1.toFixed(0) + ' C ' + (x1 + dx).toFixed(0) + ' ' + y1.toFixed(0) + ', ' + (x2 - dx).toFixed(0) + ' ' + y2.toFixed(0) + ', ' + x2.toFixed(0) + ' ' + y2.toFixed(0);
}
function cvEdgesData(nodes, posMap) {
  var keys = {}; nodes.forEach(function (n) { keys[n.key] = n; });
  var out = [];
  var ph = (S.phase && S.phase !== 'idle' && S.phase !== 'done') ? S.phase : (S.studio.phase === 'done' ? 'delivery' : (S.studio.phase || ''));
  var activeNode = null;
  AGENT_ORDER.forEach(function (id) { if (!activeNode && S.presence[id] && S.presence[id].node) activeNode = S.presence[id].node; });
  function add(a, b, active) {
    if (!keys[a] || !keys[b] || !posMap[a] || !posMap[b]) return;
    out.push({ from: a, to: b, active: !!active, d: cvPath(posMap[a], keys[a].kind, posMap[b], keys[b].kind) });
  }
  var sparks = nodes.filter(function (n) { return n.kind === 'spark' || n.kind === 'twist'; });
  var fieldActive = activeNode === 'spark:0' || ph === 'fieldwork';
  sparks.forEach(function (n) { add('seed', n.key, fieldActive); });
  var bibleActive = activeNode === 'bible' || ph === 'bible';
  nodes.filter(function (n) { return n.kind === 'source'; }).slice(0, 5).forEach(function (n) { add(n.key, 'bible', bibleActive); });
  sparks.forEach(function (n) { add(n.key, 'bible', bibleActive); });
  nodes.filter(function (n) { return n.kind === 'chapter'; }).forEach(function (n) {
    add('bible', n.key, activeNode === n.key || (S.chapterLive && S.chapterLive.no === n.no));
  });
  nodes.filter(function (n) { return n.kind === 'chapter'; }).forEach(function (n) {
    add(n.key, 'review', ph === 'review' || ph === 'delivery' || activeNode === 'review');
  });
  add('review', 'final', ph === 'delivery' || ph === 'done');
  return out;
}
function cvNodeHtml(n, activeNode, activeAgent) {
  var live = activeNode && n.key === activeNode;
  var active = live || n.state === 'active';
  var size = CV_SIZE[n.kind] || [196, 132];
  var tag = '';
  if (live && activeAgent) {
    var a = ag(activeAgent); var p = S.presence[activeAgent];
    tag = '<span class="cv-agent-tag"><span class="aav" style="background:' + a.color + '">' + a.seal + '</span>' + a.name + ' · ' + esc(String((p && p.note) || '工作中').slice(0, 14)) + '</span>';
  }
  return '<div class="cv-node k-' + n.kind + ' ' + (n.state === 'idle' ? 'idle ' : '') + (active ? 'active ' : '') + (live ? 'has-agent' : '') + '" data-cvn="' + esc(n.key) + '" style="left:' + n.x.toFixed(0) + 'px;top:' + n.y.toFixed(0) + 'px;width:' + size[0] + 'px">' +
    '<div class="nk"><span class="glyph" style="background:' + n.color + '">' + n.glyph + '</span>' + esc(n.kindLabel) + '</div>' +
    '<div class="nt">' + esc(n.title) + '</div>' + (n.sub ? '<div class="ns">' + esc(n.sub) + '</div>' : '') +
    '<div class="nf">' + (n.badges || []).map(function (b) { return '<span class="nb">' + esc(b) + '</span>'; }).join('') +
      '<span style="margin-left:auto;overflow:hidden;text-overflow:ellipsis">' + esc(n.foot || '') + '</span></div>' +
    (n.state === 'done' ? '<span class="ncheck">✓</span>' : '') + tag + '</div>';
}
function applyCvView() {
  var world = $('#cv-world'); if (!world) return;
  var v = S.cvView || { x: 0, y: 0, z: 0.8 };
  world.style.transform = 'translate(' + v.x.toFixed(0) + 'px,' + v.y.toFixed(0) + 'px) scale(' + v.z + ')';
  var zv = $('#cv-zoom-val'); if (zv) zv.textContent = Math.round(v.z * 100) + '%';
}
function saveCanvasState() {
  if (!S.pid) return;
  try { localStorage.setItem('iw_canvas_' + S.pid, JSON.stringify({ layout: S.layout || {}, view: S.cvView || null })); } catch (e) { /* ignore */ }
}
function loadCanvasState() {
  if (S.layoutPid === S.pid) return;
  S.layout = {}; S.cvView = null;
  try {
    var raw = localStorage.getItem('iw_canvas_' + S.pid);
    if (raw) { var obj = JSON.parse(raw) || {}; S.layout = obj.layout || {}; S.cvView = obj.view || null; }
  } catch (e) { S.layout = {}; }
  S.layoutPid = S.pid;
}
function cvFit() {
  var wrap = $('#cv-wrap'); if (!wrap) return;
  var w = wrap.clientWidth || 1000, h = wrap.clientHeight || 520;
  var z = Math.max(0.38, Math.min(1.05, (w - 24) / CV_W));
  S.cvView = { x: Math.max(6, (w - CV_W * z) / 2), y: Math.max(4, Math.min(24, (h - CV_H * z) / 2)), z: z };
  applyCvView(); saveCanvasState();
}
function zoomCanvas(dir) {
  var wrap = $('#cv-wrap'); var v = Object.assign({ x: 0, y: 0, z: 0.8 }, S.cvView || {});
  var cx = wrap ? wrap.clientWidth / 2 : 400, cy = wrap ? wrap.clientHeight / 2 : 250;
  var nz = Math.max(0.32, Math.min(1.6, v.z * (dir > 0 ? 1.14 : 0.88)));
  var k = nz / v.z;
  v.x = cx - (cx - v.x) * k; v.y = cy - (cy - v.y) * k; v.z = nz;
  S.cvView = v; applyCvView(); saveCanvasState();
}
function currentCanvasNodes() {
  var nodes = canvasNodesData();
  nodes.forEach(function (n) {
    var el = document.querySelector('.cv-node[data-cvn="' + String(n.key).replace(/"/g, '') + '"]');
    var d = cvDefaultPos(n);
    var x = el ? parseFloat(el.style.left) : NaN, y = el ? parseFloat(el.style.top) : NaN;
    var saved = S.layout && S.layout[n.key];
    n.x = !isNaN(x) ? x : (saved && saved.x != null ? saved.x : d.x);
    n.y = !isNaN(y) ? y : (saved && saved.y != null ? saved.y : d.y);
  });
  return nodes;
}
function redrawCanvasEdges() {
  var svg = $('#cv-edges'); if (!svg) return;
  var nodes = currentCanvasNodes(); var pos = {};
  nodes.forEach(function (n) { pos[n.key] = { x: n.x, y: n.y }; });
  var edges = cvEdgesData(nodes, pos);
  svg.innerHTML = edges.map(function (e) { return '<path class="cv-edge ' + (e.active ? 'active' : 'dim') + '" d="' + e.d + '"/>'; }).join('');
}
function paintCanvas() {
  var wrap = $('#cv-wrap'); if (!wrap) return;
  var nodes = canvasNodesData();
  nodes.forEach(function (n) { var d = cvDefaultPos(n); var saved = S.layout && S.layout[n.key]; n.x = saved && saved.x != null ? saved.x : d.x; n.y = saved && saved.y != null ? saved.y : d.y; });
  var posMap = {}; nodes.forEach(function (n) { posMap[n.key] = { x: n.x, y: n.y }; });
  var edges = cvEdgesData(nodes, posMap);
  var activeNode = null, activeAgent = null;
  AGENT_ORDER.forEach(function (id) { if (!activeNode && S.presence[id] && S.presence[id].node) { activeNode = S.presence[id].node; activeAgent = id; } });
  var labels = [
    ['seed', '选 题'], ['source', '采 风'], ['spark', '灵 感'], ['bible', '圣 经'], ['chapter', '章 节'], ['review', '会 审'], ['final', '成 书']
  ].map(function (x) { return '<div class="cv-col-label" style="left:' + (CV_COL[x[0]] + 4) + 'px;top:26px">' + x[1] + '</div>'; }).join('');
  var world = $('#cv-world'); if (!world) return;
  world.style.width = CV_W + 'px'; world.style.height = CV_H + 'px';
  world.innerHTML = '<svg class="cv-edges" id="cv-edges" width="' + CV_W + '" height="' + CV_H + '">' + edges.map(function (e) { return '<path class="cv-edge ' + (e.active ? 'active' : 'dim') + '" d="' + e.d + '"/>'; }).join('') + '</svg>' +
    labels + nodes.map(function (n) { return cvNodeHtml(n, activeNode, activeAgent); }).join('');
  var hasData = nodes.some(function (n) { return n.kind !== 'seed' || n.state !== 'idle'; });
  var emptyEl = $('#cv-empty');
  if (emptyEl) emptyEl.style.display = hasData ? 'none' : 'grid';
  applyCvView();
}
function renderCanvasTab(root) {
  loadCanvasState();
  root.innerHTML =
    '<div class="cv-toolbar"><div><span class="chip" style="border-color:var(--red-line);color:var(--red);background:var(--red-soft)">灵枢画布</span> <span class="small muted" style="margin-left:6px">选题 → 采风 → 灵感 → 圣经 → 章节 → 会审 → 成书，编辑部每交出一样东西，画布上就多一个节点。</span></div>' +
      '<span class="cv-hint">拖动空白平移 · 拖动卡片摆放 · 滚轮缩放 · 点击卡片看内容</span></div>' +
    '<div class="cv-wrap" id="cv-wrap">' +
      '<div class="cv-world" id="cv-world"></div>' +
      '<div class="cv-zoom" id="cv-zoom"><button type="button" data-zoom="out" title="缩小">−</button><span class="zv" id="cv-zoom-val">80%</span><button type="button" data-zoom="in" title="放大">＋</button><button type="button" data-zoom="fit" title="适配画布" style="width:auto;padding:0 8px;font-size:11px">适配</button></div>' +
      '<div class="cv-legend"><span class="lg"><i style="background:#b0392a"></i>选题</span><span class="lg"><i style="background:#2f6b5c"></i>素材</span><span class="lg"><i style="background:#a26a1d"></i>灵感</span><span class="lg"><i style="background:#a33a2a"></i>圣经</span><span class="lg"><i style="background:#3b5675"></i>章节</span><span class="lg"><i style="background:#6a4c8c"></i>会审</span></div>' +
      '<div class="cv-empty" id="cv-empty"><div class="ce-box"><div class="ce-t">画布还空着，只有一张故事种子的便签</div><div class="ce-d">敲钟开会后，采风卡、灵感火花、创作圣经、逐章书稿与会审记录会一个接一个落在这块画布上，像一间贴满稿纸的编辑部。</div><button class="btn primary sm" id="cv-start">' + (S.running ? '编辑部正在工作…' : '敲钟开会 · 开写 →') + '</button></div></div>' +
    '</div>';
  paintCanvas();
  if (!S.cvView) cvFit();
  var wrap = $('#cv-wrap');
  var drag = null;
  wrap.addEventListener('pointerdown', function (e) {
    if (e.target.closest('.cv-node') || e.target.closest('.cv-zoom') || e.target.closest('button') || e.target.closest('.ce-box')) return;
    drag = { mode: 'pan', sx: e.clientX, sy: e.clientY, ox: (S.cvView || {}).x || 0, oy: (S.cvView || {}).y || 0, moved: false };
    wrap.classList.add('dragging');
    try { wrap.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
  });
  wrap.addEventListener('pointermove', function (e) {
    if (!drag || drag.mode !== 'pan') return;
    var dx = e.clientX - drag.sx, dy = e.clientY - drag.sy;
    if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
    S.cvView = Object.assign({ z: 0.8 }, S.cvView || {}, { x: drag.ox + dx, y: drag.oy + dy });
    applyCvView();
  });
  function endPan() { if (drag && drag.mode === 'pan') { drag = null; wrap.classList.remove('dragging'); saveCanvasState(); } }
  wrap.addEventListener('pointerup', endPan);
  wrap.addEventListener('pointercancel', endPan);
  wrap.addEventListener('wheel', function (e) { e.preventDefault(); zoomCanvas(e.deltaY < 0 ? 1 : -1); }, { passive: false });
  var zoomBox = $('#cv-zoom');
  if (zoomBox) zoomBox.onclick = function (e) {
    var b = e.target.closest('[data-zoom]'); if (!b) return;
    var k = b.dataset.zoom;
    if (k === 'in') zoomCanvas(1); else if (k === 'out') zoomCanvas(-1); else if (k === 'fit') cvFit();
  };
  var cvStart = $('#cv-start'); if (cvStart) cvStart.onclick = function () { if (!S.running) startStudio(); };
  $$('.cv-node', wrap).forEach(function (nodeEl) {
    nodeEl.addEventListener('pointerdown', function (e) {
      e.stopPropagation();
      var key = nodeEl.dataset.cvn;
      var st = { sx: e.clientX, sy: e.clientY, nx: parseFloat(nodeEl.style.left) || 0, ny: parseFloat(nodeEl.style.top) || 0, moved: false };
      try { nodeEl.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
      function mv(ev) {
        var z = (S.cvView && S.cvView.z) || 0.8;
        var dx = (ev.clientX - st.sx) / z, dy = (ev.clientY - st.sy) / z;
        if (Math.abs(dx) + Math.abs(dy) > 3) st.moved = true;
        if (!st.moved) return;
        var nx = st.nx + dx, ny = st.ny + dy;
        nodeEl.style.left = nx.toFixed(0) + 'px'; nodeEl.style.top = ny.toFixed(0) + 'px';
        S.layout[key] = { x: nx, y: ny };
        redrawCanvasEdges();
      }
      function up() {
        nodeEl.removeEventListener('pointermove', mv); nodeEl.removeEventListener('pointerup', up); nodeEl.removeEventListener('pointercancel', up);
        if (st.moved) { S.layout[key] = { x: parseFloat(nodeEl.style.left) || 0, y: parseFloat(nodeEl.style.top) || 0 }; saveCanvasState(); }
        else { openNodeDrawer(key); }
      }
      nodeEl.addEventListener('pointermove', mv); nodeEl.addEventListener('pointerup', up); nodeEl.addEventListener('pointercancel', up);
    });
  });
}
function openNodeDrawer(key) {
  var nodes = canvasNodesData(); var n = nodes.filter(function (x) { return x.key === key; })[0]; if (!n) return;
  var st = S.studio || {}; var html = ''; var kicker = n.kindLabel; var title = n.title;
  if (n.kind === 'seed') {
    var seed = st.seed || {};
    html += '<div class="rv-body">' + esc(seed.logline || '') + '</div>';
    if (seed.hook) html += '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:12px 0 6px;font-weight:600">钩子</div><div class="rv-body">' + esc(seed.hook) + '</div>';
    if (seed.conflict) html += '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:12px 0 6px;font-weight:600">核心冲突</div><div class="rv-body">' + esc(seed.conflict) + '</div>';
    if (seed.ending) html += '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:12px 0 6px;font-weight:600">结尾余味</div><div class="rv-body">' + esc(seed.ending) + '</div>';
    if ((st.seeds || []).length > 1) html += '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:14px 0 6px;font-weight:600">会上讨论过的其他种子</div>' + st.seeds.map(function (s, i) { return '<div class="issue-item"><span class="ii-no">' + (i + 1) + '</span><div>' + esc(s.title || '') + ' — ' + esc(s.logline || '') + '</div></div>'; }).join('');
    if (st.authorPick && st.authorPick.first_scene) html += '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:14px 0 6px;font-weight:600">主笔脑海里的第一个画面</div><div class="rv-body">' + esc(st.authorPick.first_scene) + '</div>';
    if (st.critiques && st.critiques.fatal) html += '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:14px 0 6px;font-weight:600">责编挑出的最要命一条</div><div class="rv-body">' + esc(st.critiques.fatal) + '</div>';
  } else if (n.kind === 'source') {
    var s = (S.sources || []).filter(function (x) { return 'src:' + x.id === key; })[0]; if (!s) return;
    var nv = !!(s.tags_json && (s.tags_json.need_verify || ((s.tags_json.tags || []).indexOf('待核实') >= 0)));
    html += '<div class="src-meta" style="margin-bottom:8px">' + [s.creator, s.year, s.publisher, s.locator].filter(Boolean).map(esc).join(' · ') + '</div>' +
      (s.quote ? '<div class="src-quote">“' + esc(s.quote) + '”</div>' : '') + (s.summary ? '<div class="src-sum">' + esc(s.summary) + '</div>' : '') +
      '<div class="src-badges"><span class="chip">' + esc(TYPE_LABEL[s.source_type] || s.source_type) + '</span><span class="chip">可信度 C' + (Number(s.credibility) || 3) + '</span>' +
      '<span class="badge ' + ((PRIV_META[s.privacy] || PRIV_META.green).cls) + '">' + (PRIV_META[s.privacy] || PRIV_META.green).label + '</span>' +
      '<span class="badge ' + ((RIGHTS_META[s.rights] || RIGHTS_META['cite-only']).cls) + '">' + (RIGHTS_META[s.rights] || RIGHTS_META['cite-only']).label + '</span>' +
      (nv ? '<span class="badge b-amber">需作者核实</span>' : '') + '</div>';
  } else if (n.kind === 'spark') {
    var sp = (st.sparks || [])[Number(key.split(':')[1])] || {};
    html += '<div class="rv-body">' + esc(sp.motif || '') + '</div>' +
      '<div class="kv mt12"><span class="k">种在</span><span>' + esc(sp.where || '全书') + '</span><span class="k">来自素材</span><span>' + esc(sp.from || '—') + '</span><span class="k">为什么</span><span>' + esc(sp.why || '—') + '</span></div>';
  } else if (n.kind === 'twist') {
    html += (st.twists || []).map(function (t, i) { return '<div class="issue-item"><span class="ii-no">' + (i + 1) + '</span><div>' + esc(t) + '</div></div>'; }).join('');
  } else if (n.kind === 'bible') {
    var bb = st.bible || {};
    html += '<div class="kv"><span class="k">主题</span><span>' + esc(bb.theme || '—') + '</span><span class="k">调性</span><span>' + esc(bb.tone || '—') + '</span><span class="k">世界规则</span><span>' + (bb.rules || []).map(esc).join('；') + '</span><span class="k">母题意象</span><span>' + (bb.motifs || []).map(esc).join('、') + '</span><span class="k">要避开的坑</span><span>' + (bb.avoid || []).map(esc).join('；') + '</span></div>';
    html += '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:16px 0 6px;font-weight:600">人物</div>' + (bb.characters || []).map(function (c) {
      return '<div class="issue-item"><span class="ii-no">' + esc(String(c.name || '?').slice(0, 1)) + '</span><div><b>' + esc(c.name || '') + '</b> · ' + esc(c.role || '') + '<div class="ii-p">想要：' + esc(c.want || '—') + '；秘密：' + esc(c.secret || '—') + '；说话：' + esc(c.voice || '—') + '</div><div class="ii-f">弧光：' + esc(c.arc || '—') + '</div></div></div>';
    }).join('');
    html += '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:16px 0 6px;font-weight:600">章节章程</div>' + (bb.chapters || []).map(function (c) {
      return '<div class="issue-item"><span class="ii-no">' + c.no + '</span><div><b>' + esc(c.title || '') + '</b><div class="ii-p">' + esc(c.purpose || '') + '</div><div class="ii-f">钩子：' + esc(c.hook || '—') + ' · 视角：' + esc(c.pov || '—') + '</div></div></div>';
    }).join('');
  } else if (n.kind === 'chapter') {
    var ch = (st.chapters && st.chapters[n.no]) || {};
    html += '<div class="ms-note">' + fmtNum(wordCount(ch.content || '')) + ' 字 · ' + esc(ch.stage === 'polished' ? '已润色定稿' : ch.stage === 'revised' ? '已按责编意见改稿' : ch.stage === 'reviewed' ? '责编已审读' : '主笔初稿') + '</div>' +
      (ch.content ? '<div class="prose" style="max-height:50vh;overflow:auto;font-size:14.5px">' + mdToHtml(ch.content) + '</div>' : '<div class="small muted">这一章还没落笔。</div>') +
      '<div class="mt12"><button class="btn sm" data-dr-go="manuscript" data-no="' + n.no + '">去书稿页读这一章（含所有版本）→</button></div>';
  } else if (n.kind === 'review') {
    var fr = st.reviews.final;
    if (fr && fr.critic) {
      html += '<div class="kv"><span class="k">综合评分</span><span>' + (fr.critic.score != null ? Number(fr.critic.score).toFixed(1) : '—') + (fr.editor && fr.editor.verdict ? ' · ' + esc(fr.editor.verdict) : '') + '</span>' +
        '<span class="k">责编六维</span><span>' + Object.keys(fr.critic.scores || {}).map(function (k) { return esc(k) + ' ' + fr.critic.scores[k]; }).join(' · ') + '</span>' +
        '<span class="k">灵感师</span><span>' + esc(fr.muse && fr.muse.delight || '') + '</span>' +
        '<span class="k">待核实</span><span>' + ((fr.scout && fr.scout.unverified) || []).map(esc).join('；') + '</span></div>';
    } else html += '<div class="small muted">会审还没开始。所有章节写完后，三位编辑会在这里留下评分与批注。</div>';
    html += '<div class="mt12"><button class="btn sm" data-dr-go="review">去会审页看完整记录 →</button></div>';
  } else if (n.kind === 'final') {
    html += (st.blurb ? '<div class="rv-body" style="font-size:15px">「' + esc(st.blurb) + '」</div>' : '') +
      (st.editorNote ? '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:14px 0 6px;font-weight:600">编辑手记</div><div class="rv-body">' + esc(st.editorNote) + '</div>' : '') +
      '<div class="mt12"><button class="btn sm" data-dr-go="deliver">去付印页看成书 →</button></div>';
  }
  openDrawer(title, kicker, html, function (drawer, close) {
    $$('[data-dr-go]', drawer).forEach(function (b) { b.onclick = function () { var no = b.dataset.no; close(); handleEventAction(b.dataset.drGo, no); }; });
  });
}
