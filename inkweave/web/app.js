/* ==========================================================================
   InkWeave 合笔 · 小说工坊 3.0 —— 核心层（原生 JS，无构建）
   工具 / 状态 / 登录 / 应用壳 / 书桌 / 配方广场 / 项目页与各页签（除圆桌与画布）
   - 云服务：window.IWCloud（薄封装，见 /assets/client.js）
   - 业务数据：用户私有云端表（RLS: owner_id = auth.uid()），应用从不发送 owner_id
   - AI 协作：全部在 studio.js 里通过云端大模型完成
   ========================================================================== */
'use strict';
var $ = function (s, r) { return (r || document).querySelector(s); };
var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
var DEFS = window.IWDefs || {};
var AGENTS = DEFS.AGENTS || {}; var AGENT_ORDER = DEFS.AGENT_ORDER || [];
var RECIPES = DEFS.RECIPES || []; var GENRES = DEFS.GENRES || [];
var PHASES = DEFS.PHASES || []; var TABS = DEFS.TABS || [];
var TAG_META = DEFS.TAG_META || {}; var COVER_PALETTES = DEFS.COVER_PALETTES || [];

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
    return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c];
  });
}
function uid() { return Math.random().toString(36).slice(2, 8) + Date.now().toString(36).slice(-6); }
function fmtNum(n) { n = Number(n) || 0; return n.toLocaleString('zh-CN'); }
function wordCount(md) {
  var t = String(md || '').replace(/```[\s\S]*?```/g, ' ').replace(/[#>*_`\-\[\]\(\)!|:;,.，。！？、；：“”‘’（）《》〈〉—…\s]/g, '');
  return t.length;
}
function fmtTime(iso) {
  if (!iso) return '';
  var d = new Date(iso); if (isNaN(d)) return '';
  var p = function (x) { return (x < 10 ? '0' : '') + x; };
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}
function timeAgo(iso) {
  var d = new Date(iso); if (isNaN(d)) return '';
  var s = (Date.now() - d.getTime()) / 1000;
  if (s < 60) return '刚刚';
  if (s < 3600) return Math.floor(s / 60) + ' 分钟前';
  if (s < 86400) return Math.floor(s / 3600) + ' 小时前';
  if (s < 86400 * 30) return Math.floor(s / 86400) + ' 天前';
  return fmtTime(iso).slice(0, 10);
}
function toast(msg, kind, ms) {
  var root = $('#toasts'); if (!root) return;
  var el = document.createElement('div');
  el.className = 'toast ' + (kind || '');
  el.innerHTML = '<span>' + (kind === 'ok' ? '✓' : kind === 'bad' ? '!' : '·') + '</span><span>' + esc(msg) + '</span>';
  root.appendChild(el);
  setTimeout(function () { el.style.opacity = '0'; el.style.transition = 'opacity .3s'; setTimeout(function () { el.remove(); }, 320); }, ms || 3400);
}
/* ---------- 保存状态：任何写入云端的地方都调用，顶栏永远显示东西存到哪了 ---------- */
function _hhmm(ts) { var d = new Date(ts || Date.now()); var p = function (x) { return (x < 10 ? '0' : '') + x; }; return p(d.getHours()) + ':' + p(d.getMinutes()); }
function paintSaveState() {
  var el = $('#save-state'); if (!el) return;
  var s = S.save || {};
  var state = s.state || 'saved';
  el.className = 'save-chip ' + state;
  var txt = '', title = '';
  if (state === 'saving') { txt = '正在存云端…'; title = '正在保存' + (s.label ? '：' + s.label : ''); }
  else if (state === 'error') { txt = '保存失败 · 点击查看'; title = s.msg || '保存失败'; }
  else if (state === 'dirty') { txt = '有未保存改动'; title = s.label || ''; }
  else { txt = '已存云端 ' + _hhmm(s.at || S.lastSavedAt || Date.now()); title = '最近一次保存' + (s.label ? '：' + s.label : '') + (s.at ? ' · ' + fmtTime(new Date(s.at).toISOString()) : '') + '。点击查看详情'; }
  el.innerHTML = '<span class="sc-dot"></span><span class="sc-tx">' + esc(txt) + '</span>';
  el.title = title;
}
function markSaving(label) { S.save = { state: 'saving', at: Date.now(), label: label || '', msg: '' }; paintSaveState(); }
function markSaved(label) { S.lastSavedAt = Date.now(); S.save = { state: 'saved', at: S.lastSavedAt, label: label || '', msg: '' }; paintSaveState(); }
function markSaveError(label, err) { S.save = { state: 'error', at: Date.now(), label: label || '', msg: (label ? label + '：' : '') + IWCloud.errMsg(err, '保存失败') }; paintSaveState(); }

function openModal(cfg) {
  var root = $('#modal-root'); if (!root) return function () {};
  var ov = document.createElement('div');
  ov.className = 'overlay';
  ov.innerHTML = '<div class="modal ' + (cfg.size || '') + '" role="dialog" aria-modal="true">' +
    '<div class="modal-h"><h3>' + esc(cfg.title || '') + '</h3>' + (cfg.badge || '') + '<button class="ico-btn" data-x="close" aria-label="关闭">✕</button></div>' +
    '<div class="modal-b">' + (cfg.body || '') + '</div>' +
    (cfg.footer ? '<div class="modal-f">' + cfg.footer + '</div>' : '') + '</div>';
  root.appendChild(ov);
  function close() { ov.remove(); }
  $('[data-x="close"]', ov).onclick = close;
  ov.addEventListener('click', function (e) { if (e.target === ov) close(); });
  if (cfg.onMount) cfg.onMount(ov, close);
  return close;
}
function confirmBox(title, text, okLabel, danger) {
  return new Promise(function (resolve) {
    openModal({
      title: title, size: 'sm',
      body: '<div style="font-size:13.5px;line-height:1.85;color:var(--ink-2)">' + esc(text) + '</div>',
      footer: '<button class="btn" data-x="no">取消</button><button class="btn ' + (danger ? 'danger' : 'primary') + '" data-x="ok">' + esc(okLabel || '确定') + '</button>',
      onMount: function (m, close) {
        $('[data-x="no"]', m).onclick = function () { close(); resolve(false); };
        $('[data-x="ok"]', m).onclick = function () { close(); resolve(true); };
      }
    });
  });
}
function openDrawer(title, kicker, bodyHtml, onMount) {
  var root = $('#drawer-root'); if (!root) return;
  root.innerHTML = '<div class="drawer-ov" id="dr-ov"><div class="drawer" role="dialog" aria-modal="true">' +
    '<div class="drawer-h"><div style="flex:1;min-width:0"><div class="k">' + esc(kicker || '') + '</div><h3>' + esc(title || '') + '</h3></div>' +
    '<button class="ico-btn" id="dr-x" aria-label="关闭">✕</button></div><div class="drawer-b">' + (bodyHtml || '') + '</div></div></div>';
  function close() { root.innerHTML = ''; document.removeEventListener('keydown', onKey); }
  function onKey(e) { if (e.key === 'Escape') close(); }
  $('#dr-x').onclick = close;
  $('#dr-ov').addEventListener('click', function (e) { if (e.target.id === 'dr-ov') close(); });
  document.addEventListener('keydown', onKey);
  if (typeof onMount === 'function') onMount($('.drawer', root), close);
}

/* ---------- 极简 Markdown 渲染（先转义再格式化，防 XSS） ---------- */
function mdInline(s) {
  s = esc(s);
  s = s.replace(/`([^`]+)`/g, '<code>$1</code>');
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
  s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, function (m, t, u) {
    if (!/^(https?:|mailto:|\/)/i.test(u)) return t;
    return '<a href="' + u.replace(/"/g, '%22') + '" target="_blank" rel="noopener">' + t + '</a>';
  });
  return s;
}
function mdToHtml(md) {
  var src = String(md || '').replace(/\r\n/g, '\n');
  var blocks = src.split(/```/);
  var html = '';
  for (var i = 0; i < blocks.length; i++) {
    if (i % 2 === 1) {
      var firstNl = blocks[i].indexOf('\n');
      var code = firstNl >= 0 ? blocks[i].slice(firstNl + 1) : blocks[i];
      html += '<pre><code>' + esc(code) + '</code></pre>';
      continue;
    }
    var lines = blocks[i].split('\n');
    var para = []; var list = null; var listType = '';
    function flushPara() { if (para.length) { html += '<p>' + para.map(mdInline).join('<br>') + '</p>'; para = []; } }
    function flushList() { if (list) { html += '<' + listType + '>' + list.map(function (x) { return '<li>' + mdInline(x) + '</li>'; }).join('') + '</' + listType + '>'; list = null; listType = ''; } }
    for (var j = 0; j < lines.length; j++) {
      var ln = lines[j];
      var h = ln.match(/^(#{1,4})\s+(.*)$/);
      if (h) { flushPara(); flushList(); var lv = Math.min(h[1].length, 4); html += '<h' + lv + '>' + mdInline(h[2]) + '</h' + lv + '>'; continue; }
      if (/^\s*([-*+])\s+/.test(ln)) { flushPara(); if (listType !== 'ul' || !list) { flushList(); listType = 'ul'; list = []; } list.push(ln.replace(/^\s*[-*+]\s+/, '')); continue; }
      if (/^\s*\d+[.)、]\s+/.test(ln)) { flushPara(); if (listType !== 'ol' || !list) { flushList(); listType = 'ol'; list = []; } list.push(ln.replace(/^\s*\d+[.)、]\s+/, '')); continue; }
      if (/^\s*[-*_]{3,}\s*$/.test(ln)) { flushPara(); flushList(); html += '<hr>'; continue; }
      if (/^>\s?/.test(ln)) { flushPara(); flushList(); html += '<blockquote>' + mdInline(ln.replace(/^>\s?/, '')) + '</blockquote>'; continue; }
      if (/^\s*\|.*\|\s*$/.test(ln) && j + 1 < lines.length && /^\s*\|[\s:\-|]+\|\s*$/.test(lines[j + 1])) {
        flushPara(); flushList();
        var cells = ln.trim().slice(1, -1).split('|').map(function (c) { return c.trim(); });
        var rows = []; j += 2;
        while (j < lines.length && /^\s*\|.*\|\s*$/.test(lines[j])) { rows.push(lines[j].trim().slice(1, -1).split('|').map(function (c) { return c.trim(); })); j++; }
        html += '<table><thead><tr>' + cells.map(function (c) { return '<th>' + mdInline(c) + '</th>'; }).join('') + '</tr></thead><tbody>' +
          rows.map(function (r) { return '<tr>' + r.map(function (c) { return '<td>' + mdInline(c) + '</td>'; }).join('') + '</tr>'; }).join('') + '</tbody></table>';
        j--; continue;
      }
      if (!ln.trim()) { flushPara(); flushList(); continue; }
      para.push(ln);
    }
    flushPara(); flushList();
  }
  return html;
}

/* ==========================================================================
   全局状态与元数据
   ========================================================================== */
var S = {
  session: null, projects: [], settings: {}, models: [], agentModels: {},
  project: null, pid: null, tab: 'roundtable',
  sources: [], docs: [], capsules: [],
  studio: {}, studioDocId: null,
  running: false, abort: null, phase: 'idle',
  presence: {}, rt: [], tokens: 0,
  pendingDecision: null, layout: {}, layoutPid: null,
  activeChapter: null, chapterView: {}, msEditing: false,
  ready: false, autoStartFor: null, recipeFilter: '全部',
  lastSavedAt: null,
  /* v3.1：保存状态 / 收纳台 / 素材媒体 / 草稿自动保存 */
  save: { state: 'saved', at: null, label: '', msg: '' },
  mediaUrls: {}, draftDocs: {}, draftTimers: {},
  inboxPid: null, inboxSources: [], inboxChannel: 'all', inboxQuery: '',
};
var STATUS_META = {
  draft: { label: '尚未开写', cls: 'b-gray' }, writing: { label: '编辑部工作中', cls: 'b-brand' },
  review: { label: '待复核', cls: 'b-amber' }, done: { label: '已付印', cls: 'b-green' },
  archived: { label: '已归档', cls: 'b-gray' }
};
var PRIV_META = { green: { label: '公开', cls: 'b-green' }, amber: { label: '内部', cls: 'b-amber' }, red: { label: '保密', cls: 'b-red' } };
var RIGHTS_META = {
  'public-domain': { label: '公有领域', cls: 'b-green' }, 'open-license': { label: '开放许可', cls: 'b-green' },
  'licensed': { label: '已授权', cls: 'b-blue' }, 'cite-only': { label: '仅引用', cls: 'b-gray' },
  'inspiration-only': { label: '仅灵感', cls: 'b-amber' }, 'forbidden': { label: '禁用', cls: 'b-red' }
};
var TYPE_LABEL = {
  newspaper: '报纸', magazine: '杂志', book: '专业书', web: '网络', forum: '论坛', novel: '小说',
  film: '影视', gazetteer: '地方志', internal: '内部资料', other: '其他'
};
/* 灵感从哪儿来：闻汐采风 / 收纳台六个入口 / 手动录入 */
var CHANNEL_META = {
  scout: { label: '闻汐采风', cls: 'c-scout' }, note: { label: '随手记', cls: 'c-note' },
  clip: { label: '剪藏', cls: 'c-clip' }, file: { label: '文件', cls: 'c-file' },
  image: { label: '图片', cls: 'c-image' }, notes: { label: '笔记导入', cls: 'c-notes' },
  mobile: { label: '手机·社区', cls: 'c-mobile' }, manual: { label: '手动录入', cls: 'c-manual' },
};
function sourceChannel(s) {
  var o = String((s && s.origin) || '');
  if (o === 'agent-scout') return 'scout';
  if (o.indexOf('inbox:') === 0) return o.slice(6);
  return 'manual';
}
function sourceMeta(s) {
  var t = s && s.tags_json;
  if (typeof t === 'string') { try { t = JSON.parse(t); } catch (e) { t = {}; } }
  return (t && typeof t === 'object') ? t : {};
}
function fmtBytes(n) {
  n = Number(n) || 0;
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(n < 10240 ? 1 : 0) + ' KB';
  return (n / 1024 / 1024).toFixed(1) + ' MB';
}
function safeHref(u) { u = String(u || '').trim(); return /^https?:\/\//i.test(u) ? u : ''; }
function clipText(t, n) { t = String(t == null ? '' : t); return t.length > n ? t.slice(0, n) + '…' : t; }

function phaseMeta(id) { for (var i = 0; i < PHASES.length; i++) if (PHASES[i].id === id) return PHASES[i]; return PHASES[0]; }
function modelId(m) { return m && (m.id || m.model || m.name) || ''; }
function modelShort(id) {
  if (!id || id === 'auto') return '自动';
  for (var i = 0; i < S.models.length; i++) { if (modelId(S.models[i]) === id) return S.models[i].name || id; }
  return id;
}
function paletteFor(p) {
  var idx = parseInt(p && p.cover_color, 10);
  if (isNaN(idx) || idx < 0 || idx >= COVER_PALETTES.length) {
    var t = String((p && (p.title || p.id)) || ''); var h = 0;
    for (var i = 0; i < t.length; i++) h = (h * 31 + t.charCodeAt(i)) % 9973;
    idx = h % COVER_PALETTES.length;
  }
  return COVER_PALETTES[idx];
}
function userInfo() {
  var u = (S.session && S.session.user) || {};
  var name = u.name || u.nickname || u.user_metadata && (u.user_metadata.name || u.user_metadata.nickname) || u.email || u.phone || '写作者';
  var email = u.email || u.phone || '';
  return { name: String(name), email: String(email), id: u.id || '', initial: String(name).trim().slice(0, 1).toUpperCase() || '写' };
}
function ensureModels() {
  if (S.models && S.models.length) return Promise.resolve(S.models);
  return IWCloud.llm.models().then(function (list) {
    S.models = (list || []).filter(function (m) { return m && m.id; });
    S.agentModels = computeAgentModels();
    return S.models;
  }).catch(function () { return []; });
}
/** 给六个岗位分配不同的云端模型：优先手动绑定，其次按角色气质关键词挑不同家族，避免整桌一个声音 */
function computeAgentModels() {
  var prefs = (S.settings && S.settings.agent_models) || {};
  var list = (S.models || []).filter(function (m) { return m && m.id; });
  var used = {}; var out = {};
  AGENT_ORDER.forEach(function (role) {
    var manual = prefs[role];
    if (manual && manual !== 'auto' && list.some(function (m) { return m.id === manual; })) { out[role] = manual; used[manual] = true; return; }
    var keys = (AGENTS[role] && AGENTS[role].modelKeys) || [];
    var pick = null;
    for (var i = 0; i < keys.length && !pick; i++) {
      for (var j = 0; j < list.length; j++) {
        var id = String(list[j].id).toLowerCase();
        if (id.indexOf(keys[i]) >= 0 && !used[list[j].id]) { pick = list[j]; break; }
      }
    }
    if (!pick) { for (var k = 0; k < list.length; k++) { if (!used[list[k].id]) { pick = list[k]; break; } } }
    if (!pick) pick = list[0] || null;
    out[role] = pick ? pick.id : 'auto';
    if (pick) used[pick.id] = true;
  });
  return out;
}

/* ==========================================================================
   认证：手机号 / 邮箱验证码 + 微信 / WorkBuddy 授权
   ========================================================================== */
var Login = { mode: 'phone', pending: null, cooldown: 0, timer: null, busy: false, err: '' };
function loginRender() {
  var app = $('#app'); if (app) app.classList.add('hidden');
  var root = $('#login-root'); if (!root) { root = document.createElement('div'); root.id = 'login-root'; document.body.appendChild(root); }
  root.className = ''; root.innerHTML = loginHtml();
  bindLogin(root);
  unsplash();
}
function loginHtml() {
  var isPhone = Login.mode === 'phone';
  return '' +
    '<div class="login-wrap"><div class="login-card">' +
      '<div class="login-logo">合</div>' +
      '<h1>InkWeave 合笔</h1>' +
      '<div class="tag">一间会开会的 AI 编辑部。<br>选题、采风、灵感碰撞、逐章写作、会审改稿——六位编辑围坐圆桌，把一本书讨论出来。</div>' +
      '<div class="seg-wide"><button type="button" data-m="phone" class="' + (isPhone ? 'on' : '') + '">手机号登录</button><button type="button" data-m="email" class="' + (!isPhone ? 'on' : '') + '">邮箱登录</button></div>' +
      '<div class="field"><label>' + (isPhone ? '手机号' : '邮箱') + '</label>' +
        '<input class="input" id="lg-id" type="' + (isPhone ? 'tel' : 'email') + '" inputmode="' + (isPhone ? 'numeric' : 'email') + '" placeholder="' + (isPhone ? '请输入 11 位手机号' : 'name@example.com') + '" autocomplete="' + (isPhone ? 'tel' : 'email') + '"></div>' +
      '<div class="field"><label>验证码</label><div class="code-row">' +
        '<input class="input" id="lg-code" inputmode="numeric" maxlength="6" placeholder="6 位验证码" autocomplete="one-time-code">' +
        '<button class="btn" id="lg-send" type="button" style="min-width:110px">获取验证码</button></div>' +
        '<div class="hint" id="lg-hint">未注册的' + (isPhone ? '手机号' : '邮箱') + '验证后会自动创建账户，无需设置密码。</div></div>' +
      '<div class="err-line" id="lg-err">' + esc(Login.err || '') + '</div>' +
      '<button class="btn primary lg block" id="lg-submit" type="button" style="margin-top:4px">登录 / 注册</button>' +
      '<div class="divider">其他方式</div>' +
      '<button class="oauth-btn" id="lg-wx" type="button"><span style="color:#16a34a;font-weight:700">微</span> 微信授权登录</button>' +
      '<button class="oauth-btn" id="lg-wb" type="button"><span style="color:#b0392a;font-weight:700">W</span> 使用 WorkBuddy 登录</button>' +
      '<div class="footnote" style="margin-top:14px;text-align:center">资料、书稿与会议实录只保存在你的云端账户下（行级权限隔离，不跨用户共享）。</div>' +
    '</div></div>';
}
function bindLogin(root) {
  $$('.seg-wide button', root).forEach(function (b) { b.onclick = function () { Login.mode = b.dataset.m; Login.pending = null; Login.err = ''; Login.cooldown = 0; loginRender(); }; });
  var send = $('#lg-send', root), submit = $('#lg-submit', root), idEl = $('#lg-id', root), codeEl = $('#lg-code', root), errEl = $('#lg-err', root);
  if (Login.cooldown > 0) { send.disabled = true; send.textContent = Login.cooldown + ' 秒后重发'; }
  idEl.oninput = function () { errEl.textContent = ''; };
  codeEl.oninput = function () { errEl.textContent = ''; };
  send.onclick = function () {
    var v = idEl.value.trim(); errEl.textContent = '';
    if (Login.mode === 'phone' && !/^1\d{10}$/.test(v)) { errEl.textContent = '请输入正确的 11 位手机号'; return; }
    if (Login.mode === 'email' && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v)) { errEl.textContent = '请输入正确的邮箱地址'; return; }
    if (Login.busy || Login.cooldown > 0) return;
    Login.busy = true; send.disabled = true; send.innerHTML = '<span class="spin"></span>';
    var payload = Login.mode === 'phone' ? { phone: v } : { email: v };
    IWCloud.auth.sendOtp(payload).then(function (res) {
      Login.busy = false;
      if (res && res.error) { errEl.textContent = IWCloud.errMsg(res.error, '验证码发送失败，请稍后重试'); send.disabled = false; send.textContent = '获取验证码'; return; }
      var d = (res && res.data) || {};
      Login.pending = { kind: Login.mode, value: v, verificationId: d.verificationId, isExistingUser: !!d.isExistingUser };
      Login.cooldown = 60; send.textContent = '60 秒后重发';
      clearInterval(Login.timer);
      Login.timer = setInterval(function () {
        Login.cooldown--; var b = $('#lg-send'); if (!b) { clearInterval(Login.timer); return; }
        if (Login.cooldown <= 0) { clearInterval(Login.timer); b.disabled = false; b.textContent = '重新获取'; } else { b.textContent = Login.cooldown + ' 秒后重发'; }
      }, 1000);
      var hint = $('#lg-hint'); if (hint) hint.textContent = '验证码已发送，请查收并填入上方。';
      if (codeEl) codeEl.focus();
    });
  };
  submit.onclick = function () {
    var v = idEl.value.trim(), code = codeEl.value.trim(); errEl.textContent = '';
    if (!Login.pending || Login.pending.value !== v) { errEl.textContent = '请先获取当前' + (Login.mode === 'phone' ? '手机号' : '邮箱') + '的验证码'; return; }
    if (!/^\d{4,8}$/.test(code)) { errEl.textContent = '请输入收到的验证码'; return; }
    if (Login.busy) return;
    Login.busy = true; submit.disabled = true; submit.innerHTML = '<span class="spin"></span> 验证中…';
    var payload = { verificationId: Login.pending.verificationId, token: code, isExistingUser: Login.pending.isExistingUser };
    if (Login.pending.kind === 'phone') payload.phone = Login.pending.value; else payload.email = Login.pending.value;
    IWCloud.auth.verifyOtp(payload).then(function (res) {
      Login.busy = false; submit.disabled = false; submit.textContent = '登录 / 注册';
      if (res && res.error) { errEl.textContent = IWCloud.errMsg(res.error, '验证码校验失败，请重试'); return; }
      Login.pending = null; Login.err = ''; bootAfterAuth();
    });
  };
  $('#lg-wx', root).onclick = function () { oauthStart('wechat'); };
  $('#lg-wb', root).onclick = function () { oauthStart('workbuddy'); };
}
function oauthStart(provider) {
  IWCloud.auth.startOAuth(provider).then(function (r) {
    if (r && r.error) { var errEl = $('#lg-err'); if (errEl) errEl.textContent = r.error; }
  });
}

/* ==========================================================================
   启动：先处理授权回调 → 再取会话 → 守卫
   ========================================================================== */
function splash(text) {
  var el = document.getElementById('splash');
  if (!el) { el = document.createElement('div'); el.id = 'splash'; el.className = 'splash'; document.body.appendChild(el); }
  el.innerHTML = '<div class="box"><div class="logo">合</div><div>' + esc(text || '正在磨墨…') + '</div></div>';
  el.style.display = 'grid';
}
function unsplash() { var el = document.getElementById('splash'); if (el) el.style.display = 'none'; }

async function boot() {
  splash('正在连接云服务…');
  if (!IWCloud.available()) {
    unsplash();
    document.body.innerHTML = '<div class="login-wrap"><div class="login-card"><div class="login-logo">合</div><h1>InkWeave 合笔</h1>' +
      '<div class="alert bad" style="margin-top:14px"><span class="ic">!</span><span>云服务未连接：缺少 publicConfig（inkweave.public.json）或 SDK 未加载。请确认应用已开通云服务后重新部署。</span></div></div></div>';
    return;
  }
  // 1) 授权回调必须先于任何会话守卫处理
  var cb = null;
  try { cb = await IWCloud.auth.handleCallback(); } catch (e) { cb = { error: IWCloud.errMsg(e) }; }
  if (cb && cb.error) { Login.err = cb.error; loginRender(); return; }
  // 2) 取会话
  var res = await IWCloud.auth.getSession();
  if (res && res.error) { Login.err = IWCloud.errMsg(res.error); loginRender(); return; }
  var session = res && res.data ? (res.data.session || res.data) : null;
  if (!session || !session.user) { loginRender(); return; }
  S.session = session;
  await bootAfterAuth();
}
async function bootAfterAuth() {
  unsplash();
  var r = await IWCloud.auth.getSession();
  var session = r && r.data ? (r.data.session || r.data || S.session) : S.session;
  if (!session || !session.user) { loginRender(); return; }
  S.session = session;
  await loadWorkspace();
  await ensureModels();
  S.ready = true;
  renderShell();
  unsplash();
}
async function loadWorkspace() {
  try {
    var list = await IWCloud.db.listProjects();
    S.projects = list || [];
    var st = await IWCloud.db.getSettings(S.session.user.id);
    S.settings = (st && st.prefs) || {};
  } catch (e) {
    toast('读取书桌失败：' + IWCloud.errMsg(e), 'bad');
    S.projects = []; S.settings = {};
  }
}

/* ==========================================================================
   应用壳与路由
   ========================================================================== */
function pageTitle(view) {
  return ({ home: '书桌', inbox: '收纳台', recipes: '灵感配方铺', library: '采风库', capsules: '时光胶囊', settings: '设置' }[view] || '书桌');
}
function renderShell() {
  var u = userInfo();
  var hash = location.hash || '#/home';
  var cur = hash.replace(/^#\//, '').split('/');
  var view = cur[0] || 'home'; var pid = cur[1] || null;
  var app = $('#app'); app.classList.remove('hidden');
  var rootL = $('#login-root'); if (rootL) rootL.innerHTML = '';
  var projItems = S.projects.map(function (p) {
    var pal = paletteFor(p); var sm = STATUS_META[p.status] || STATUS_META.draft;
    return '<button class="proj-mini ' + (String(pid) === String(p.id) ? 'on' : '') + '" data-pid="' + p.id + '">' +
      '<span class="dot" style="background:' + (p.status === 'done' ? '#7fbfa8' : p.status === 'writing' || p.status === 'review' ? '#e0996f' : '#9a8f7d') + '"></span>' +
      '<span class="nm">' + esc(p.title || '未命名新书') + '</span>' +
      '<span class="wd">' + (p.words ? fmtNum(p.words) : '') + '</span></button>';
  }).join('');
  app.innerHTML =
    '<aside class="sidebar" id="sidebar">' +
      '<div class="brand"><div class="brand-seal">合</div><div><div class="brand-name">合笔工坊</div><div class="brand-sub">INKWEAVE · 小说工坊</div></div></div>' +
      '<nav class="nav">' +
        '<button class="nav-item ' + (view === 'home' ? 'on' : '') + '" data-nav="home"><span class="ic">▤</span>书桌</button>' +
        '<button class="nav-item ' + (view === 'inbox' ? 'on' : '') + '" data-nav="inbox"><span class="ic">⇩</span>收纳台</button>' +
        '<button class="nav-item ' + (view === 'recipes' ? 'on' : '') + '" data-nav="recipes"><span class="ic">✦</span>灵感配方铺</button>' +
        '<button class="nav-item ' + (view === 'library' ? 'on' : '') + '" data-nav="library"><span class="ic">❏</span>采风库</button>' +
        '<button class="nav-item ' + (view === 'capsules' ? 'on' : '') + '" data-nav="capsules"><span class="ic">✉</span>时光胶囊</button>' +
        '<button class="nav-item ' + (view === 'settings' ? 'on' : '') + '" data-nav="settings"><span class="ic">⚙</span>设置</button>' +
      '</nav>' +
      '<div class="side-sec">我的书稿</div>' +
      '<div class="proj-list" id="side-projects">' + (projItems || '<div class="small" style="padding:8px 10px;color:#857b6a">书桌还空着</div>') + '</div>' +
      '<div class="side-foot">' +
        '<div class="user-chip"><div class="avatar">' + esc(u.initial) + '</div><div style="min-width:0"><div class="un">' + esc(u.name) + '</div><div class="um">' + esc(u.email || '云端账户') + '</div></div></div>' +
        '<button class="nav-item" id="btn-signout" style="font-size:12.5px"><span class="ic">⇥</span>退出登录</button>' +
      '</div>' +
    '</aside>' +
    '<div class="main">' +
      '<header class="topbar"><button class="btn ghost mob-menu" id="btn-menu" aria-label="菜单">☰</button><h1 id="top-title">' + esc(pageTitle(view)) + '</h1><div class="crumb" id="crumb"></div><button class="save-chip saved" id="save-state" type="button" role="status" style="margin-left:auto"></button><div class="flex gap8" id="top-actions"></div></header>' +
      '<div id="view"></div>' +
    '</div>';
  bindShell();
  route();
}
function bindShell() {
  $('#btn-signout').onclick = async function () {
    if (S.running) { toast('编辑部还在工作，请先停止本轮', ''); return; }
    await IWCloud.auth.signOut();
    S.session = null; S.projects = []; S.project = null; S.pid = null; S.ready = false;
    $('#app').innerHTML = ''; $('#app').classList.add('hidden');
    if (location.hash) history.replaceState(null, '', location.pathname + location.search);
    loginRender();
  };
  $$('.nav-item[data-nav]').forEach(function (b) { b.onclick = function () { if (S.running && String(S.pid)) { /* 允许离开视图，流水线在后台继续 */ } location.hash = '#/' + b.dataset.nav; closeSide(); }; });
  $$('.proj-mini').forEach(function (b) { b.onclick = function () { location.hash = '#/p/' + b.dataset.pid; closeSide(); }; });
  var mb = $('#btn-menu'); if (mb) mb.onclick = function () { $('#sidebar').classList.toggle('open'); };
  var sc = $('#save-state'); if (sc) sc.onclick = function () {
    if ((S.save || {}).state === 'error') { toast(S.save.msg || '保存失败，请稍后重试', 'bad', 6000); return; }
    toast('最近保存：' + (S.lastSavedAt ? fmtTime(new Date(S.lastSavedAt).toISOString()) : '云端已同步') + (S.save && S.save.label ? ' · ' + S.save.label : ''), 'ok');
  };
}
function closeSide() { var sb = $('#sidebar'); if (sb) sb.classList.remove('open'); }
/** 书签小工具/外部链接把内容送到 #/clip?title=…&url=…&text=…：不登录不丢参数，登录后直接弹剪藏面板 */
function handleClipRoute() {
  var raw = location.hash || '';
  var qi = raw.indexOf('?');
  var params = new URLSearchParams(qi >= 0 ? raw.slice(qi + 1) : '');
  var clip = { title: params.get('title') || '', url: params.get('url') || '', text: params.get('text') || '' };
  history.replaceState(null, '', location.pathname + location.search + '#/inbox');
  var tt = $('#top-title'); if (tt) tt.textContent = pageTitle('inbox');
  var crumb = $('#crumb'); if (crumb) crumb.innerHTML = '';
  $$('.nav-item[data-nav]').forEach(function (b) { b.classList.toggle('on', b.dataset.nav === 'inbox'); });
  S.project = null; S.pid = null;
  if (typeof renderInbox === 'function') renderInbox();
  if (typeof openInboxClip === 'function') openInboxClip(clip);
}
function route() {
  if (!S.ready) return;
  if (!S.session) { loginRender(); return; }
  paintSaveState();
  if ((location.hash || '').indexOf('#/clip') === 0) { handleClipRoute(); return; }
  var hash = location.hash || '#/home';
  var parts = hash.replace(/^#\//, '').split('/');
  var view = parts[0] || 'home';
  var viewEl = $('#view'); if (!viewEl) return;
  $$('.nav-item[data-nav]').forEach(function (b) { b.classList.toggle('on', b.dataset.nav === view); });
  var tt = $('#top-title'); if (tt) tt.textContent = pageTitle(view);
  var ta = $('#top-actions'); if (ta) ta.innerHTML = '';
  var crumb = $('#crumb'); if (crumb) crumb.innerHTML = '';
  if (view === 'p' && parts[1]) {
    if (S.running && S.pid && String(parts[1]) !== String(S.pid)) {
      toast('编辑部正在为《' + ((S.project && S.project.title) || '当前书稿') + '》工作，先停止或等它写完再换一本', '');
      history.replaceState(null, '', '#/p/' + S.pid);
      return;
    }
    openProject(parts[1]); return;
  }
  S.project = null; S.pid = null; S.tab = 'roundtable';
  viewEl.className = '';
  if (view === 'home') { refreshProjectsThen(renderHome); return; }
  else if (view === 'inbox') { if (typeof renderInbox === 'function') renderInbox(); else location.hash = '#/home'; }
  else if (view === 'recipes') renderRecipes();
  else if (view === 'library') renderLibrary();
  else if (view === 'capsules') renderCapsules();
  else if (view === 'settings') renderSettings();
  else { location.hash = '#/home'; }
}

/* ==========================================================================
   书桌（首页）
   ========================================================================== */
/** 回书桌前重新拉一次项目列表：书名/字数/进度可能已被编辑部在云端更新，避免书桌显示旧封面 */
async function refreshProjectsThen(render) {
  try { var list = await IWCloud.db.listProjects(); if (list) S.projects = list; } catch (e) { /* 保留已有缓存 */ }
  var cur = (location.hash || '#/home').replace(/^#\//, '').split('/')[0] || 'home';
  if (S.session && cur === 'home') render();
}
function renderHome() {
  var view = $('#view'); view.className = '';
  var u = userInfo();
  var hour = new Date().getHours();
  var greet = hour < 6 ? '夜深了' : hour < 11 ? '早上好' : hour < 14 ? '午安' : hour < 18 ? '下午好' : '晚上好';
  var totalWords = S.projects.reduce(function (a, p) { return a + (Number(p.words) || 0); }, 0);
  var seated = AGENT_ORDER.map(function (id) {
    var a = AGENTS[id];
    return '<div class="hr-line"><div class="hr-av" style="background:' + a.color + '">' + a.seal + '</div><div class="hr-tx"><b>' + a.name + ' · ' + a.role + '</b>' + a.tagline + '</div></div>';
  }).join('');
  var cards = S.projects.map(function (p) {
    var pal = paletteFor(p); var sm = STATUS_META[p.status] || STATUS_META.draft;
    var b = p.brief || {}; var ph = phaseMeta(S && p.id === S.pid && S.studio ? S.studio.phase : (p.status === 'done' ? 'delivery' : p.status === 'writing' ? 'writing' : p.status === 'review' ? 'review' : 'idle'));
    var stageText = p.status === 'done' ? '已付印成书' : p.status === 'writing' ? '编辑部工作中' : p.status === 'review' ? '会审待复核' : (b.chapters ? '未开写 · 计划 ' + b.chapters + ' 章' : '未开写');
    var chapters = b.chapters || 4;
    var doneCh = Math.min(chapters, Math.round(((p.metrics && p.metrics.chapters_done) || 0)));
    var pct = p.status === 'done' ? 100 : Math.round(doneCh / Math.max(1, chapters) * 100);
    return '<div class="book-card" data-open="' + p.id + '" role="button" tabindex="0">' +
      '<div class="book-cover" style="background:linear-gradient(145deg,' + pal[0] + ',' + pal[1] + ')">' +
        '<span class="spine"></span><span class="glyph" style="color:' + pal[2] + '">' + esc(String(p.title || '书').slice(0, 1)) + '</span>' +
        '<div class="cv-kicker"><span>' + esc(b.genre || '长篇小说') + '</span><span>' + esc(sm.label) + '</span></div>' +
        '<div class="cv-title">' + esc(p.title || '未命名新书') + '</div>' +
      '</div>' +
      '<div class="book-info">' +
        '<div class="bm"><span>' + esc(stageText) + '</span></div>' +
        '<div class="bar" style="height:4px"><i style="width:' + pct + '%;background:' + pal[2] + '"></i></div>' +
        '<div class="bfoot"><span>' + fmtNum(p.words || 0) + ' 字</span><span>·</span><span>' + (p.updated_at ? timeAgo(p.updated_at) + '动过笔' : '新开') + '</span>' +
          '<button class="del" data-del="' + p.id + '" title="删除">删除</button></div>' +
      '</div></div>';
  }).join('');
  view.innerHTML =
    '<section class="hero">' +
      '<div class="hero-copy">' +
        '<div class="hero-eyebrow">合笔工坊 · 六人编辑部 · 为一部小说开会</div>' +
        '<h1 class="hero-title">' + esc(greet) + '，' + esc(u.name) + '。<br>把一盏灯，交给<em>一屋子写小说的人</em>。</h1>' +
        '<div class="hero-sub">不是把提示词丢给一个模型等它交稿。你只需给出一个故事种子：采风员去找细节，灵感师抛故事与反转，责编逐章挑刺，主笔改到能看，润色师统稿，总编拍板付印。每一步都看得见他们怎么说、怎么争、怎么改。</div>' +
        '<div class="hero-actions"><button class="btn primary lg" id="hero-new">＋ 开一本新书</button><button class="btn line lg" id="hero-recipes">逛逛灵感配方</button><button class="btn line lg" id="hero-restore">⇪ 从备份恢复</button></div>' +
      '</div>' +
      '<div class="hero-roster">' + seated + '</div>' +
    '</section>' +
    (S.projects.length ? '' : '') +
    '<div class="section-head"><h2>我的书桌</h2><span class="sub">' + (S.projects.length ? S.projects.length + ' 本书稿 · 共 ' + fmtNum(totalWords) + ' 字' : '还空着') + '</span></div>' +
    (S.projects.length ? '<div class="shelf">' + cards + '</div>' :
      '<div class="empty-shelf"><div class="t">书桌还空着，先给编辑部一个故事种子吧</div><div class="d">哪怕只是一句话：「一座会收走记忆的当铺，在雨夜迎来一个想赎回自己名字的女孩。」</div>' +
      '<button class="btn primary" id="empty-new">＋ 开一本新书</button></div>');
  var bn = $('#hero-new'), en = $('#empty-new'), hr = $('#hero-recipes');
  if (bn) bn.onclick = function () { newBookDialog(); };
  if (en) en.onclick = function () { newBookDialog(); };
  if (hr) hr.onclick = function () { location.hash = '#/recipes'; };
  var hrst = $('#hero-restore'); if (hrst) hrst.onclick = function () { if (typeof openRestoreBackup === 'function') openRestoreBackup(); else toast('恢复模块尚未加载', 'bad'); };
  $$('[data-open]', view).forEach(function (el) {
    el.onclick = function (e) { if (e.target.dataset && e.target.dataset.del) return; location.hash = '#/p/' + el.dataset.open; };
    el.onkeydown = function (e) { if (e.key === 'Enter') location.hash = '#/p/' + el.dataset.open; };
  });
  $$('[data-del]', view).forEach(function (el) {
    el.onclick = async function (e) {
      e.stopPropagation();
      if (S.running) { toast('先停止正在工作的编辑部', ''); return; }
      var id = el.dataset.del; var p = S.projects.filter(function (x) { return String(x.id) === String(id); })[0];
      var ok = await confirmBox('删除《' + ((p && p.title) || '未命名') + '》？', '项目连同它的资料、章节、会议实录与终稿会一起从你的云端账户删除，无法恢复。', '删除', true);
      if (!ok) return;
      try {
        await IWCloud.db.deleteProject(id);
        S.projects = S.projects.filter(function (x) { return String(x.id) !== String(id); });
        toast('已删除', 'ok'); renderShell();
      } catch (err) { toast('删除失败：' + IWCloud.errMsg(err), 'bad'); }
    };
  });
}

/* ==========================================================================
   灵感配方铺（类 liblib.tv 模板 / 做同款）
   ========================================================================== */
function renderRecipes() {
  var view = $('#view'); view.className = '';
  var filters = ['全部'].concat(RECIPES.map(function (r) { return r.filter; }).filter(function (v, i, a) { return a.indexOf(v) === i; }));
  var list = RECIPES.filter(function (r) { return S.recipeFilter === '全部' || r.filter === S.recipeFilter; });
  view.innerHTML =
    '<div class="page-head"><div><h2>灵感配方铺</h2><div class="sub" style="margin-top:6px">六套写小说的「做法」：每一套都配好了节奏骨架、文字气质与分工建议。挑一套，一键开一本同款新书——配方只是起手式，开写后由你的编辑部现场发挥。</div></div>' +
    '<div class="actions"><button class="btn" id="rc-blank">从零开一本</button></div></div>' +
    '<div class="filter-row">' + filters.map(function (f) {
      return '<button class="chip ' + (S.recipeFilter === f ? 'on' : '') + '" data-f="' + esc(f) + '">' + esc(f) + '</button>';
    }).join('') + '</div>' +
    '<div class="recipe-grid">' + list.map(function (r) {
      var idx = RECIPES.indexOf(r);
      return '<article class="recipe-card">' +
        '<div class="recipe-cover" data-recipe-view="' + idx + '" style="background:linear-gradient(135deg,' + r.colors[0] + ',' + r.colors[1] + ')">' +
          '<span class="rg" style="color:' + r.accent + '">' + r.glyph + '</span>' +
          '<div class="rk">' + esc(r.genre) + ' · 约 ' + r.chapters + ' 章</div>' +
          '<div class="rn">' + esc(r.name) + '</div>' +
          '<span class="rs">' + esc(r.tone) + '</span>' +
        '</div>' +
        '<div class="recipe-body">' +
          '<div class="recipe-desc">' + esc(r.desc) + '</div>' +
          '<div class="recipe-sig">' + esc(r.signature) + '</div>' +
          '<div class="recipe-foot"><div class="pill-row"><span class="chip">' + r.chapters + ' 章</span><span class="chip">每章约 ' + r.words + ' 字</span><span class="chip">' + esc(r.genre) + '</span></div>' +
          '<button class="btn sm right" data-recipe-view="' + idx + '">看骨架</button><button class="btn primary sm" data-recipe-use="' + idx + '">用此配方开书 →</button></div>' +
        '</div></article>';
    }).join('') + '</div>' +
    '<div class="footnote mt20">配方改编自长篇写作的常见骨架（三幕 / 章节钩子），不保证任何写作结果；书中人物与事件均为虚构。</div>';
  $('#rc-blank').onclick = function () { newBookDialog(); };
  $$('[data-f]', view).forEach(function (b) { b.onclick = function () { S.recipeFilter = b.dataset.f; renderRecipes(); }; });
  $$('[data-recipe-view]', view).forEach(function (b) { b.onclick = function (e) { e.stopPropagation(); showRecipe(RECIPES[Number(b.dataset.recipeView)]); }; });
  $$('[data-recipe-use]', view).forEach(function (b) { b.onclick = function (e) { e.stopPropagation(); newBookDialog(RECIPES[Number(b.dataset.recipeUse)]); }; });
}
function showRecipe(r) {
  if (!r) return;
  openModal({
    title: r.name + ' · 配方骨架', size: 'sm',
    body: '<div class="rk" style="font-size:11px;letter-spacing:.2em;color:var(--red);margin-bottom:8px">' + esc(r.genre) + ' · ' + esc(r.tone) + '</div>' +
      '<div class="recipe-desc" style="margin-bottom:12px">' + esc(r.desc) + '</div>' +
      '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:0 0 6px;font-weight:600">三幕节奏</div>' +
      '<ul class="recipe-beat-list">' + r.beats.map(function (b) { return '<li>' + esc(b) + '</li>'; }).join('') + '</ul>' +
      '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:14px 0 6px;font-weight:600">一个可用的故事种子</div>' +
      '<div class="recipe-sig">' + esc(r.seedHint) + '</div>' +
      '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:14px 0 6px;font-weight:600">文字气质</div>' +
      '<div class="recipe-desc">' + esc(r.signature) + '</div>',
    footer: '<button class="btn" data-x="close2">关闭</button><button class="btn primary" data-x="use">用此配方开书 →</button>',
    onMount: function (m, close) {
      $('[data-x="close2"]', m).onclick = close;
      $('[data-x="use"]', m).onclick = function () { close(); newBookDialog(r); };
    }
  });
}

/* ==========================================================================
   开新书弹窗
   ========================================================================== */
function newBookDialog(recipe) {
  if (S.running) { toast('编辑部正在工作，先等它写完或停止', ''); return; }
  var r = recipe || null;
  var genres = GENRES.map(function (g) { return '<option' + (r && r.genre === g ? ' selected' : '') + '>' + esc(g) + '</option>'; }).join('');
  var defCh = r ? r.chapters : 4; var defW = r ? r.words : 800;
  var body =
    (r ? '<div class="alert brand" style="margin-bottom:14px"><span class="ic">✦</span><span>正在使用配方 <b>' + esc(r.name) + '</b>：' + esc(r.tone) + '。种子可以改成你自己的，配方只提供节奏与气质。</span></div>' : '') +
    '<div class="field"><label>故事种子 <span style="color:var(--red)">*</span></label>' +
      '<textarea class="textarea" id="nb-seed" rows="3" maxlength="600" placeholder="一句话或一小段：' + esc(r ? r.seedHint : '一个你想读的故事。比如：一座会收走居民最珍贵记忆的当铺，在一个雨夜迎来一个想赎回自己名字的女孩。') + '">' + (r ? esc(r.seedHint) : '') + '</textarea>' +
      '<div class="hint">这句话会原样交给编辑部。越具体（谁、在哪、发生了什么反常的事），选题会越有东西可争。</div></div>' +
    '<div class="row2"><div class="field"><label>书名（可选，留空由总编在选题会上起）</label><input class="input" id="nb-title" maxlength="40" placeholder="留空交给总编"></div>' +
    '<div class="field"><label>类型</label><select class="select" id="nb-genre">' + genres + '</select></div></div>' +
    '<div class="row3"><div class="field"><label>章数</label><select class="select" id="nb-chapters">' + [3, 4, 5, 6].map(function (n) { return '<option value="' + n + '"' + (n === defCh ? ' selected' : '') + '>' + n + ' 章</option>'; }).join('') + '</select></div>' +
    '<div class="field"><label>每章目标字数</label><select class="select" id="nb-words">' + [600, 800, 1000, 1200].map(function (n) { return '<option value="' + n + '"' + (n === defW ? ' selected' : '') + '>' + n + ' 字</option>'; }).join('') + '</select></div>' +
    '<div class="field"><label>运行方式</label><select class="select" id="nb-mode"><option value="auto">自动导播 · 总编代决</option><option value="manual">圆桌拍板 · 关键处等你定</option></select>' +
      '<div class="hint">自动：一路开完会。拍板：选题与付印前会停下来等你选。</div></div></div>' +
    '<div class="field"><label>补充设定（可选：想要的调性、人物、禁忌、必须出现的东西）</label><textarea class="textarea" id="nb-notes" rows="2" maxlength="400" placeholder="例如：不要穿越；结局要克制；主角是个嘴硬的中学门卫。"></textarea></div>' +
    '<div class="alert" style="font-size:12.5px"><span class="ic">✦</span><span>开写后会真实调用云端大模型（约 25–35 次调用，依章数而定），耗时数分钟，消耗你账户下的模型额度。会议中可随时停止，进度会保存，下次可继续。</span></div>';
  openModal({
    title: r ? '用「' + r.name + '」开一本新书' : '开一本新书', size: 'wide',
    body: body,
    footer: '<button class="btn" data-x="cancel">再想想</button><button class="btn primary" data-x="create" id="nb-create">敲钟开会 · 开写 →</button>',
    onMount: function (m, close) {
      $('[data-x="cancel"]', m).onclick = close;
      $('[data-x="create"]', m).onclick = async function () {
        var seed = $('#nb-seed', m).value.trim();
        if (seed.length < 6) { toast('给编辑部一个具体点的故事种子（至少 6 个字）', 'bad'); $('#nb-seed', m).focus(); return; }
        var title = $('#nb-title', m).value.trim();
        var genre = $('#nb-genre', m).value;
        var chapters = parseInt($('#nb-chapters', m).value, 10) || 4;
        var words = parseInt($('#nb-words', m).value, 10) || 800;
        var mode = $('#nb-mode', m).value;
        var notes = $('#nb-notes', m).value.trim();
        var btn = $('#nb-create', m); btn.disabled = true; btn.innerHTML = '<span class="spin"></span> 正在支起桌子…';
        try {
          var brief = { seed: seed, genre: genre, chapters: chapters, target_words: words, mode: mode, notes: notes, recipe: r ? r.id : null, tone: r ? r.tone : '' };
          var p = await IWCloud.db.createProject({
            title: title || '未命名新书', topic: seed.slice(0, 120), brief: brief, status: 'draft',
            cover_color: String(COVER_PALETTES.length ? Math.floor(Math.random() * COVER_PALETTES.length) : 0), words: 0, metrics: {}
          });
          if (!p || !p.id) throw new Error('项目创建失败（云端未返回项目）');
          close();
          S.projects.unshift(p);
          S.autoStartFor = String(p.id);
          toast('桌子支好了，编辑部入座', 'ok');
          location.hash = '#/p/' + p.id;
          if (String(S.pid) === String(p.id)) { /* 已在该项目则直接开 */ if (!S.running) openProject(p.id); }
        } catch (e) { btn.disabled = false; btn.textContent = '敲钟开会 · 开写 →'; toast('开书失败：' + IWCloud.errMsg(e), 'bad'); }
      };
    }
  });
}

/* ==========================================================================
   项目页：加载、头部、页签
   ========================================================================== */
function normalizeStudio(st, project) {
  st = st || {};
  var out = Object.assign({}, st, {
    phase: st.phase || 'idle', done: st.done || {},
    cuts: st.cuts || [], seeds: st.seeds || [], seedIdx: (st.seedIdx == null ? null : st.seedIdx), seed: st.seed || null,
    critiques: st.critiques || null, authorPick: st.authorPick || null, editorPick: st.editorPick || null,
    sparks: st.sparks || [], twists: st.twists || [], debate: st.debate || [],
    scoutNotes: st.scoutNotes || [], bible: st.bible || null, chapters: st.chapters || {},
    reviews: st.reviews || { chapter: {}, final: null },
    decisions: st.decisions || [], tokens: st.tokens || 0, models: st.models || {},
    titleFinal: st.titleFinal || '', editorNote: st.editorNote || '', blurb: st.blurb || '', checks: st.checks || null,
    sourceAdded: st.sourceAdded || 0, step: st.step || '',
  });
  if (!out.reviews.chapter) out.reviews.chapter = {};
  return out;
}
async function openProject(id) {
  if (!S.session) return;
  S.pid = String(id);
  try {
    var p = await IWCloud.db.getProject(id);
    if (!p) throw new Error('未找到这本书（可能已被删除）');
    if (String(S.pid) !== String(id)) return;
    S.project = p;
    S.tab = S.tab && TABS.some(function (t) { return t.id === S.tab; }) ? S.tab : 'roundtable';
    S.activeChapter = null; S.chapterView = {}; S.msEditing = false; S.layoutPid = null;
    await loadProjectData();
    renderProject();
    if (String(S.autoStartFor) === String(id)) { S.autoStartFor = null; if (!S.running) startStudio(); }
  } catch (e) {
    toast('打开书稿失败：' + IWCloud.errMsg(e), 'bad');
    location.hash = '#/home';
  }
}
async function loadProjectData() {
  if (!S.pid) return;
  var uid = (S.session && S.session.user && S.session.user.id) || '';
  var rs = await Promise.all([
    IWCloud.db.listSources(S.pid),
    IWCloud.db.listDocuments(S.pid),
    IWCloud.db.listChat(S.pid, uid, 600).catch(function () { return []; })
  ]);
  S.mediaUrls = S.mediaUrls || {};
  S.sources = (rs[0] || []).map(function (x) {
    var t = x.tags_json;
    if (typeof t === 'string') { try { t = JSON.parse(t); } catch (e) { t = {}; } }
    x.tags_json = (t && typeof t === 'object') ? t : {};
    return x;
  });
  S.docs = rs[1] || [];
  S.draftDocs = {};
  S.docs.forEach(function (d) {
    if (d && d.kind === 'chapter_draft') {
      var dm = /^ch:(\d+)$/.exec(String(d.note || ''));
      if (dm) S.draftDocs[Number(dm[1])] = d;
    }
  });
  var sdocs = S.docs.filter(function (d) { return d.kind === 'studio'; }).sort(function (a, b) { return (b.id || 0) - (a.id || 0); });
  var sdoc = sdocs[0] || null;
  S.studioDocId = sdoc ? sdoc.id : null;
  var st = {};
  if (sdoc && sdoc.content) { try { st = JSON.parse(sdoc.content) || {}; } catch (e) { st = {}; } }
  S.studio = normalizeStudio(st, S.project);
  S.tokens = S.studio.tokens || 0;
  if (!S.studio.models || !Object.keys(S.studio.models).length) {
    S.studio.models = Object.assign({}, S.agentModels || computeAgentModels());
  }
  var chats = rs[2] || [];
  S.rt = chats.map(function (row) {
    var meta = {};
    try { meta = typeof row.meta_json === 'string' ? JSON.parse(row.meta_json) : (row.meta_json || {}); } catch (e) { meta = {}; }
    return {
      id: 'r' + row.id, dbId: row.id, sp: meta.sp || (row.role === 'user' ? 'human' : 'editor'),
      content: row.content || '', tag: meta.tag || '', phase: meta.phase || '', model: meta.model || '',
      kind: meta.kind || 'say', data: meta.data || null, action: meta.action || null, ts: row.created_at, streaming: false, local: false,
    };
  });
}
function renderProject() {
  var view = $('#view'); if (!view || !S.project) return;
  view.className = '';
  var p = S.project; var pal = paletteFor(p);
  var st = S.studio || {}; var brief = p.brief || {};
  var phaseId = st.phase === 'done' ? 'delivery' : (st.phase && st.phase !== 'idle' ? st.phase : 'idle');
  var pm = phaseMeta(phaseId === 'idle' ? 'kickoff' : phaseId);
  var status = (S.running ? 'writing' : p.status) || 'draft';
  var sm = STATUS_META[status] || STATUS_META.draft;
  var chaptersN = Number(brief.chapters) || 4;
  var doneCh = Object.keys(st.chapters || {}).filter(function (k) { return st.chapters[k] && st.chapters[k].content; }).length;
  var viewTitle = ({ roundtable: '圆桌会议', canvas: '灵枢画布', sources: '采风·资料', manuscript: '书稿', review: '会审', deliver: '付印' })[S.tab] || '圆桌会议';
  var tt = $('#top-title'); if (tt) tt.textContent = p.title || '未命名新书';
  var crumb = $('#crumb');
  if (crumb) crumb.innerHTML = '<span style="font-family:var(--serif);letter-spacing:.06em">' + esc(viewTitle) + '</span>';
  var running = !!S.running;
  var CTA = '';
  if (running) CTA = '<button class="btn primary" disabled><span class="spin"></span> 编辑部工作中…</button><button class="btn" id="pj-stop">停止</button>';
  else if (st.phase === 'done' || p.status === 'done') CTA = '<button class="btn primary" id="pj-goto-deliver">看成书 →</button>';
  else if (st.phase && st.phase !== 'idle') CTA = '<button class="btn primary" id="pj-run">继续未完成的会 →</button>';
  else CTA = '<button class="btn primary" id="pj-run">敲钟开会 · 开写 →</button>';
  view.innerHTML =
    '<div class="pj-head">' +
      '<div class="pj-titlewrap">' +
        '<div class="pj-kicker">' + esc(brief.genre || '小说') + ' · ' + (brief.recipe ? '配方「' + esc((RECIPES.filter(function (r) { return r.id === brief.recipe; })[0] || {}).name || brief.recipe) + '」' : '原创书稿') + '</div>' +
        '<h2 class="pj-title">' + esc(p.title || '未命名新书') + '</h2>' +
        '<div class="pj-sub"><span class="badge ' + sm.cls + ' b-dot">' + sm.label + '</span>' +
          '<span>计划 ' + chaptersN + ' 章 · 每章约 ' + (Number(brief.target_words) || 800) + ' 字</span>' +
          '<span>' + (st.phase === 'done' ? '已付印' : (st.phase && st.phase !== 'idle' ? esc(pm.num) + ' · ' + esc(pm.name) : '尚未开写')) + '</span>' +
          '<span>' + fmtNum(p.words || 0) + ' 字</span>' +
          (st.bible && st.seed ? '<span>种子：' + esc(String((st.seed && st.seed.title) || (brief.seed || '')).slice(0, 22)) + '</span>' : '') +
        '</div>' +
      '</div>' +
      '<div class="pj-actions">' +
        '<span class="chip" id="pj-tokens" title="本轮及历史累计模型用量">✦ 用量 <b>' + fmtNum(S.tokens || 0) + '</b> tok</span>' + CTA +
      '</div>' +
    '</div>' +
    '<div class="ptabs">' + TABS.map(function (t) {
      var cnt = t.id === 'sources' ? S.sources.length : t.id === 'manuscript' ? (doneCh || '') : '';
      return '<button class="ptab ' + (S.tab === t.id ? 'on' : '') + '" data-tab="' + t.id + '"><span class="ic">' + t.icon + '</span>' + t.name +
        (cnt !== '' && cnt != null ? '<span class="cnt">' + cnt + '</span>' : '') + (t.id === 'roundtable' && running ? '<span class="live"></span>' : '') + '</button>';
    }).join('') + '</div>' +
    '<div id="tab-body"></div>';
  $$('.ptab', view).forEach(function (b) { b.onclick = function () { switchTab(b.dataset.tab); }; });
  var runB = $('#pj-run'); if (runB) runB.onclick = function () { startStudio(); };
  var stopB = $('#pj-stop'); if (stopB) stopB.onclick = function () { stopStudio(); };
  var dlB = $('#pj-goto-deliver'); if (dlB) dlB.onclick = function () { switchTab('deliver'); };
  renderTabBody();
}
function switchTab(tab) {
  S.tab = tab; S.msEditing = false;
  var p = S.project; if (!p) return;
  if (location.hash !== '#/p/' + S.pid + '/' + tab) history.replaceState(null, '', '#/p/' + S.pid + '/' + tab);
  renderProject();
}
function updateHeadTokens() {
  var el = $('#pj-tokens'); if (el) el.innerHTML = '✦ 用量 <b>' + fmtNum(S.tokens || 0) + '</b> tok';
}
function renderTabBody() {
  var body = $('#tab-body'); if (!body) return;
  body.onclick = null;
  if (S.tab === 'roundtable') renderRoundtableTab(body);
  else if (S.tab === 'canvas') renderCanvasTab(body);
  else if (S.tab === 'sources') renderSourcesTab(body);
  else if (S.tab === 'manuscript') renderManuscriptTab(body);
  else if (S.tab === 'review') renderReviewTab(body);
  else if (S.tab === 'deliver') renderDeliverTab(body);
  else renderRoundtableTab(body);
}

/* ==========================================================================
   采风·资料
   ========================================================================== */
function openImageLightbox(url, title) {
  var d = document.createElement('div'); d.className = 'ib-lightbox';
  d.innerHTML = '<img src="' + esc(url) + '" alt="' + esc(title || '图片') + '">';
  function close() { d.remove(); document.removeEventListener('keydown', onKey); }
  function onKey(e) { if (e.key === 'Escape') close(); }
  d.onclick = close; document.addEventListener('keydown', onKey); document.body.appendChild(d);
}
/** 图片/附件：把云端私有路径换成短期签名地址再显示（链接只在内存里缓存，不写数据库） */
function hydrateMedia(root) {
  $$('[data-img-path]', root).forEach(function (img) {
    var path = img.dataset.imgPath; if (!path) return;
    function ok(url) {
      img.src = url; img.classList.remove('ph'); img.onerror = null;
      img.onclick = function () { openImageLightbox(url, img.dataset.imgTitle || ''); };
    }
    function fail() {
      img.onerror = null; var d = document.createElement('div'); d.className = 'src-thumb-err';
      d.textContent = '图片暂时读取不到（可稍后刷新重试）';
      if (img.parentNode) img.parentNode.replaceChild(d, img);
    }
    img.onerror = fail;
    if (S.mediaUrls && S.mediaUrls[path]) { ok(S.mediaUrls[path]); return; }
    if (!IWCloud.storage || typeof IWCloud.storage.signedUrl !== 'function') { fail(); return; }
    IWCloud.storage.signedUrl(path, 1800).then(function (url) {
      if (!url) throw new Error('图片链接为空');
      S.mediaUrls[path] = url; ok(url);
    }).catch(fail);
  });
  $$('[data-file-path]', root).forEach(function (a) {
    a.onclick = async function (e) {
      e.preventDefault();
      var path = a.dataset.filePath; if (!path) return;
      try {
        var url = S.mediaUrls && S.mediaUrls[path];
        if (!url) {
          if (!IWCloud.storage || typeof IWCloud.storage.signedUrl !== 'function') throw new Error('云端存储不可用');
          url = await IWCloud.storage.signedUrl(path, 600); S.mediaUrls[path] = url;
        }
        window.open(url, '_blank', 'noopener');
      } catch (err) { toast('打开原件失败：' + IWCloud.errMsg(err), 'bad'); }
    };
  });
}
function sourceBadgesHtml(s) {
  var t = sourceMeta(s); var chm = CHANNEL_META[sourceChannel(s)] || CHANNEL_META.manual;
  var pm = PRIV_META[s.privacy] || PRIV_META.green; var rm = RIGHTS_META[s.rights] || RIGHTS_META['cite-only'];
  var tags = (t.tags || []).filter(Boolean);
  var needVerify = !!(t.need_verify || tags.indexOf('待核实') >= 0);
  return '<span class="ch-badge ' + chm.cls + '">' + esc(chm.label) + '</span>' +
    '<span class="chip">' + esc(TYPE_LABEL[s.source_type] || s.source_type || '资料') + '</span>' +
    '<span class="badge ' + pm.cls + '">' + pm.label + '</span>' +
    '<span class="badge ' + rm.cls + '">' + rm.label + '</span>' +
    '<span class="chip">可信度 C' + (Number(s.credibility) || 3) + '</span>' +
    (needVerify ? '<span class="badge b-amber">⚠ 需作者核实</span>' : '') +
    tags.filter(function (x) { return x && x !== '待核实'; }).slice(0, 5).map(function (x) { return '<span class="chip">#' + esc(x) + '</span>'; }).join('');
}
function sourceCardHtml(s, i, opts) {
  opts = opts || {};
  var t = sourceMeta(s); var file = t.file || null;
  var url = safeHref(s.url) || safeHref(t.url);
  var summary = String(s.summary || '');
  var metaBits = [s.creator, s.year, s.publisher, s.locator].filter(Boolean).map(esc).join(' · ');
  var html = '<div class="src-card ' + (s.privacy === 'red' ? 'red ' : '') + (s.rights === 'forbidden' ? 'forbidden ' : '') + '" data-src-id="' + esc(s.id) + '">' +
    '<div class="src-top"><span class="src-no">' + (i + 1) + '</span><div style="flex:1;min-width:0">' +
      '<div class="src-title">' + esc(s.title || '未命名资料') + '</div>' +
      '<div class="src-meta">' + (metaBits || '出处不详') + '</div>' +
    '</div></div>';
  if (file) {
    var fname = file.name || '附件'; var isImg = /^image\//i.test(String(file.mime || ''));
    if (isImg && file.path) {
      html += '<div class="src-thumb-wrap"><img class="src-thumb ph" data-img-path="' + esc(file.path) + '" data-img-title="' + esc(s.title || fname) + '" alt="' + esc(s.title || fname) + '"></div>';
    } else if (file.path) {
      html += '<div><a class="src-file" href="#" data-file-path="' + esc(file.path) + '" title="打开原件">▤ ' + esc(fname) + (file.size ? ' · ' + fmtBytes(file.size) : '') + ' · 打开原件 ↗</a></div>';
    } else {
      html += '<div class="src-meta" style="margin-top:6px">▤ ' + esc(fname) + (file.size ? ' · ' + fmtBytes(file.size) : '') + '</div>';
    }
  }
  if (s.quote) html += '<div class="src-quote">“' + esc(clipText(s.quote, 260)) + '”</div>';
  if (summary) html += '<div class="src-sum' + (summary.length > 170 ? ' clamp' : '') + '">' + esc(summary) + '</div>';
  if (url) html += '<div><a class="src-link" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">↗ ' + esc(clipText(url.replace(/^https?:\/\//i, ''), 88)) + '</a></div>';
  html += '<div class="src-badges">' + sourceBadgesHtml(s) +
    '<span style="margin-left:auto;display:inline-flex;align-items:center;gap:2px">' +
      '<button class="btn ghost sm" data-src-full="' + esc(s.id) + '">详情</button>' +
      (opts.allowDelete === false ? '' : '<button class="del" data-src-del="' + esc(s.id) + '" style="margin-left:0">删除</button>') +
    '</span></div></div>';
  return html;
}
function openSourceDetail(s) {
  var t = sourceMeta(s); var file = t.file || null;
  var url = safeHref(s.url) || safeHref(t.url);
  var body = '<div class="src-badges" style="margin:0 0 12px">' + sourceBadgesHtml(s) + '</div>';
  if (file && /^image\//i.test(String(file.mime || '')) && file.path) {
    body += '<div class="src-thumb-wrap" style="margin-bottom:12px"><img class="src-thumb ph" data-img-path="' + esc(file.path) + '" data-img-title="' + esc(s.title || '') + '" alt=""></div>';
  } else if (file && file.path) {
    body += '<div class="mb12"><a class="src-file" href="#" data-file-path="' + esc(file.path) + '">▤ ' + esc(file.name || '附件') + (file.size ? ' · ' + fmtBytes(file.size) : '') + ' · 打开原件 ↗</a></div>';
  }
  if (s.quote) body += '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:12px 0 6px;font-weight:600">引文</div><div class="src-quote" style="margin-top:0">“' + esc(s.quote) + '”</div>';
  if (s.summary) body += '<div class="rv-subh" style="font-size:11px;letter-spacing:.14em;color:var(--muted);margin:12px 0 6px;font-weight:600">内容 / 摘要</div>' +
    '<div style="font-family:var(--serif);font-size:14.5px;line-height:1.95;white-space:pre-wrap;word-break:break-word;max-height:46vh;overflow:auto;padding:12px 14px;background:var(--paper-2);border:1px solid var(--line);border-radius:10px">' + esc(s.summary) + '</div>';
  if (url) body += '<div style="margin-top:10px"><a class="src-link" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">↗ ' + esc(url) + '</a></div>';
  body += '<div class="kv" style="margin-top:14px"><span class="k">来源渠道</span><span>' + esc((CHANNEL_META[sourceChannel(s)] || CHANNEL_META.manual).label) + (t.app ? ' · ' + esc(t.app) : '') + '</span>' +
    '<span class="k">作者 / 机构</span><span>' + esc(s.creator || '—') + '</span>' +
    '<span class="k">年份 / 出处</span><span>' + esc([s.year, s.publisher, s.locator].filter(Boolean).join(' · ') || '—') + '</span>' +
    '<span class="k">采集时间</span><span>' + esc(fmtTime(s.created_at) || '—') + '</span></div>';
  openModal({
    title: s.title || '资料详情', size: 'wide', body: body,
    footer: '<button class="btn" data-x="close2">关闭</button>',
    onMount: function (m, close) { $('[data-x="close2"]', m).onclick = close; hydrateMedia(m); }
  });
}
function bindSourceActions(root, list, opts) {
  opts = opts || {};
  hydrateMedia(root);
  $$('[data-src-full]', root).forEach(function (b) {
    b.onclick = function () {
      var s = list.filter(function (x) { return String(x.id) === String(b.dataset.srcFull); })[0];
      if (s) openSourceDetail(s);
    };
  });
  $$('[data-src-del]', root).forEach(function (b) {
    b.onclick = async function () {
      if (typeof opts.canDelete === 'function' && !opts.canDelete()) return;
      var ok = await confirmBox('删除这条资料？', '删除后不再用于后续写作；已写成的章节不会自动改动。', '删除', true);
      if (!ok) return;
      markSaving('删除资料');
      try {
        await IWCloud.db.deleteSource(b.dataset.srcDel);
        markSaved('资料已删除');
        toast('已删除', 'ok');
        if (typeof opts.afterDelete === 'function') await opts.afterDelete(b.dataset.srcDel);
      } catch (e) { markSaveError('删除资料', e); toast('删除失败：' + IWCloud.errMsg(e), 'bad'); }
    };
  });
}
function renderSourcesTab(root) {
  var counts = {}; S.sources.forEach(function (s) { var c = sourceChannel(s); counts[c] = (counts[c] || 0) + 1; });
  var chLine = Object.keys(counts).map(function (c) { var m = CHANNEL_META[c] || CHANNEL_META.manual; return '<span class="ch-badge ' + m.cls + '">' + m.label + ' ' + counts[c] + '</span>'; }).join(' ');
  var cards = S.sources.map(function (s, i) { return sourceCardHtml(s, i); }).join('');
  root.innerHTML = '<div class="page-head" style="margin-bottom:14px"><div><h2 style="font-size:20px">采风 · 灵感收纳</h2>' +
      '<div class="sub" style="margin-top:4px">这里既有闻汐采回来的素材卡，也有你从笔记软件、手机、社区、浏览器、文件和图片里收进来的灵感。每条都标出来源、隐私、权利与可信度；标为「保密」的不会交给模型。</div>' +
      (chLine ? '<div class="pill-row" style="margin-top:9px">' + chLine + '</div>' : '') + '</div>' +
      '<div class="actions"><button class="btn" id="src-inbox">⇩ 收纳台 · 接入外部灵感</button><button class="btn" id="src-add">＋ 手动添加资料</button><button class="btn primary" id="src-scout"' + (S.running ? ' disabled' : '') + '>请闻汐再采一批 →</button></div></div>' +
    (S.sources.length ? '<div class="src-list" id="src-list">' + cards + '</div>' :
      '<div class="card"><div class="empty"><div class="big">采</div><div class="t">还没有采风所得</div><div class="d">开写后闻汐会先去把小说的「地方感」找回来：地点、行当、器物、黑话和人情。也可以先去「收纳台」从笔记、剪藏、文件或图片里收几条，或请闻汐专门去采一批。</div><div class="mt16"><button class="btn" id="src-empty-inbox">⇩ 打开收纳台</button></div></div></div>');
  var inboxBtn = $('#src-inbox'); if (inboxBtn) inboxBtn.onclick = function () { S.inboxPid = S.pid; location.hash = '#/inbox'; };
  var emptyBtn = $('#src-empty-inbox'); if (emptyBtn) emptyBtn.onclick = function () { S.inboxPid = S.pid; location.hash = '#/inbox'; };
  $('#src-add').onclick = addSourceModal;
  var sc = $('#src-scout'); if (sc) sc.onclick = function () { scoutMore(); };
  bindSourceActions(root, S.sources, {
    canDelete: function () { if (S.running) { toast('编辑部工作中，先别删资料', ''); return false; } return true; },
    afterDelete: async function () { await loadProjectData(); renderProject(); }
  });
}
function addSourceModal() {
  openModal({
    title: '手动添加一条资料', size: 'wide',
    body:
      '<div class="row2"><div class="field"><label>来源类型</label><select class="select" id="as-type">' + Object.keys(TYPE_LABEL).map(function (k) { return '<option value="' + k + '">' + TYPE_LABEL[k] + '</option>'; }).join('') + '</select></div>' +
      '<div class="field"><label>标题 *</label><input class="input" id="as-title" placeholder="资料标题"></div></div>' +
      '<div class="row3"><div class="field"><label>作者 / 机构</label><input class="input" id="as-creator"></div>' +
      '<div class="field"><label>年份</label><input class="input" id="as-year" placeholder="如 2024"></div>' +
      '<div class="field"><label>出处 / 定位</label><input class="input" id="as-locator" placeholder="如 第 7 版、第 3 章"></div></div>' +
      '<div class="field"><label>原文引文（可选，短引为宜）</label><textarea class="textarea" id="as-quote" rows="2"></textarea></div>' +
      '<div class="field"><label>摘要 *</label><textarea class="textarea" id="as-summary" rows="3" placeholder="这条材料讲了什么？能给小说道具、场景或人物什么质感？"></textarea></div>' +
      '<div class="row3"><div class="field"><label>权利</label><select class="select" id="as-rights"><option value="cite-only">仅引用（cite-only）</option><option value="licensed">已获授权</option><option value="public-domain">公有领域</option><option value="open-license">开放许可</option><option value="inspiration-only">仅作灵感（不可引用）</option><option value="forbidden">禁用（不进正文）</option></select></div>' +
      '<div class="field"><label>隐私级别</label><select class="select" id="as-privacy"><option value="green">公开（green）</option><option value="amber">内部（amber）</option><option value="red">保密（red，不交给模型）</option></select></div>' +
      '<div class="field"><label>可信度</label><select class="select" id="as-cred"><option value="5">C5 最高</option><option value="4">C4 高</option><option value="3" selected>C3 中</option><option value="2">C2 中低</option><option value="1">C1 低</option></select></div></div>',
    footer: '<button class="btn" data-x="cancel">取消</button><button class="btn primary" data-x="save">保存资料</button>',
    onMount: function (m, close) {
      $('[data-x="cancel"]', m).onclick = close;
      $('[data-x="save"]', m).onclick = async function () {
        var title = $('#as-title', m).value.trim(); var summary = $('#as-summary', m).value.trim();
        if (!title || !summary) { toast('标题和摘要都要填', 'bad'); return; }
        try {
          markSaving('新资料');
          await IWCloud.db.addSource({
            project_id: S.pid, card_id: 'human-' + uid(), source_type: $('#as-type', m).value, title: title,
            creator: $('#as-creator', m).value.trim() || null, year: $('#as-year', m).value.trim() || null,
            locator: $('#as-locator', m).value.trim() || null, quote: $('#as-quote', m).value.trim() || null,
            summary: summary, credibility: parseInt($('#as-cred', m).value, 10) || 3,
            rights: $('#as-rights', m).value, privacy: $('#as-privacy', m).value, origin: 'human-cloud', tags_json: {}
          });
          close(); await loadProjectData(); renderProject(); markSaved('资料已入库'); toast('资料已入库', 'ok');
        } catch (e) { markSaveError('资料入库', e); toast('保存失败：' + IWCloud.errMsg(e), 'bad'); }
      };
    }
  });
}

/* ==========================================================================
   书稿（章节 / 版本 / 人工修订）
   ========================================================================== */
function chapterDocs(no) {
  var re = new RegExp('^第' + no + '章');
  return S.docs.filter(function (d) { return d.kind === 'chapter' && re.test(String(d.title || '')); })
    .sort(function (a, b) { return (a.version - b.version) || ((a.id || 0) - (b.id || 0)); });
}
function chapterList() {
  var chs = (S.studio && S.studio.chapters) || {};
  return Object.keys(chs).map(Number).sort(function (a, b) { return a - b; }).map(function (no) {
    var c = chs[no] || {}; return { no: no, title: c.title || ('第' + no + '章'), words: c.words || wordCount(c.content || ''), content: c.content || '', score: c.score };
  });
}
/* ---------- 书稿自动保存：本机 localStorage 即时兜底 + 云端 chapter_draft 原位更新 ---------- */
function localDraftKey(pid, no) { return 'iw_draft_' + pid + '_' + no; }
function readLocalDraft(pid, no) {
  try {
    var raw = localStorage.getItem(localDraftKey(pid, no)); if (!raw) return null;
    var o = JSON.parse(raw); return o && typeof o.content === 'string' ? o : null;
  } catch (e) { return null; }
}
function writeLocalDraft(pid, no, text) {
  try { localStorage.setItem(localDraftKey(pid, no), JSON.stringify({ content: text, at: Date.now() })); } catch (e) { /* 配额满时静默，云端草稿仍会保存 */ }
}
function clearLocalDraft(pid, no) { try { localStorage.removeItem(localDraftKey(pid, no)); } catch (e) { /* ignore */ } }

function flushDraft(pid, no, text) {
  S.draftIds = S.draftIds || {}; S.draftChains = S.draftChains || {};
  var key = pid + ':' + no;
  var words = wordCount(text);
  var run = (S.draftChains[key] || Promise.resolve()).catch(function () {}).then(async function () {
    markSaving('第' + no + '章草稿');
    var base = { project_id: pid, kind: 'chapter_draft', title: '第' + no + '章 草稿', content: text, version: 1, words: words, note: 'ch:' + no, author: userInfo().name };
    var id = S.draftIds[key];
    var row = null;
    if (id) {
      row = await IWCloud.db.updateDocument(id, { content: text, words: words, title: base.title, note: base.note, author: base.author });
    }
    if (!row) {
      row = await IWCloud.db.addDocument(base);
      if (row && row.id) S.draftIds[key] = row.id;
    }
    if (row && String(S.pid) === String(pid)) {
      S.draftDocs = S.draftDocs || {}; S.draftDocs[no] = row; S.draftIds[key] = row.id || S.draftIds[key];
    }
    markSaved('第' + no + '章草稿已自动保存');
    if (String(S.pid) === String(pid) && S.msEditing) {
      var el = $('#ms-draft-state');
      if (el) el.textContent = '草稿已自动存云端 · ' + _hhmm(Date.now()) + '（再点「保存为新版本」才会定版）';
    }
  }).catch(function (e) {
    markSaveError('草稿自动保存', e);
    if (String(S.pid) === String(pid)) {
      var el2 = $('#ms-draft-state');
      if (el2) el2.textContent = '云端草稿保存失败，已留在本机；请检查网络后继续输入重试';
    }
  });
  S.draftChains[key] = run;
  return run;
}
function scheduleDraftSave(no, text) {
  var pid = S.pid; if (!pid) return;
  var key = pid + ':' + no;
  writeLocalDraft(pid, no, text);
  S.draftTimers = S.draftTimers || {};
  if (S.draftTimers[no]) clearTimeout(S.draftTimers[no]);
  var el = $('#ms-draft-state');
  if (el) el.textContent = '已存本机 ' + _hhmm(Date.now()) + ' · 正在同步云端草稿…';
  S.draftTimers[no] = setTimeout(function () {
    S.draftTimers[no] = null;
    flushDraft(pid, no, text);
  }, 1800);
}
async function discardDraft(no) {
  var pid = S.pid; if (!pid) return;
  var key = pid + ':' + no;
  S.draftIds = S.draftIds || {}; S.draftChains = S.draftChains || {};
  if (S.draftTimers && S.draftTimers[no]) { clearTimeout(S.draftTimers[no]); S.draftTimers[no] = null; }
  try { if (S.draftChains[key]) await S.draftChains[key]; } catch (e) { /* ignore */ }
  var id = S.draftIds[key] || (S.draftDocs && S.draftDocs[no] && S.draftDocs[no].id);
  if (id) { try { await IWCloud.db.deleteDocument(id); } catch (e) { /* 已删或网络失败：本地也会清掉，旧草稿不会覆盖新稿 */ } }
  delete S.draftIds[key];
  if (S.draftDocs) delete S.draftDocs[no];
  clearLocalDraft(pid, no);
}

function renderManuscriptTab(root) {
  var list = chapterList();
  if (!list.length) {
    root.innerHTML = '<div class="card"><div class="ms-empty empty"><div class="big">稿</div><div class="t">纸还白着</div>' +
      '<div class="d">' + (S.running ? '主笔沈砚正在构思第 1 章，写完会出现在这里。' : (S.studio && S.studio.phase && S.studio.phase !== 'idle' ? '写作还没进行到章节，点右上角「继续未完成的会」接着开会。' : '先去「圆桌会议」敲钟开会，编辑部会从选题一路写到成稿。')) + '</div></div></div>';
    return;
  }
  if (!S.activeChapter || !list.some(function (c) { return c.no === S.activeChapter; })) S.activeChapter = list[0].no;
  var cur = list.filter(function (c) { return c.no === S.activeChapter; })[0];
  var docs = chapterDocs(cur.no);
  var latest = docs[docs.length - 1] || null;
  var viewDoc = null;
  var wanted = S.chapterView[cur.no];
  if (wanted && wanted !== 'latest') viewDoc = docs.filter(function (d) { return String(d.id) === String(wanted); })[0] || null;
  if (!viewDoc) viewDoc = latest;
  var content = viewDoc ? viewDoc.content : cur.content;
  var listHtml = list.map(function (c) {
    var rv = (S.studio.reviews && S.studio.reviews.chapter && S.studio.reviews.chapter[c.no]) || null;
    return '<button class="ms-item ' + (c.no === S.activeChapter ? 'on' : '') + '" data-ch="' + c.no + '">' +
      '<span class="no">' + (c.no < 10 ? '0' : '') + c.no + '</span><span style="flex:1;min-width:0">' +
        '<span class="tt">' + esc(c.title) + '</span>' +
        '<span class="mm"><span>' + fmtNum(c.words) + ' 字</span>' + (rv ? '<span>·</span><span style="color:var(--red)">责编 ' + rv.score + ' 分</span>' : '') + '</span>' +
      '</span></button>';
  }).join('');
  var versionChips = docs.map(function (d, i) {
    var isLatest = i === docs.length - 1;
    var on = viewDoc && String(viewDoc.id) === String(d.id);
    var note = d.note || ('v' + d.version);
    return '<button class="vchip ' + (on ? 'on ' : '') + (isLatest ? 'latest' : '') + '" data-ver="' + d.id + '" title="' + esc((d.author || '') + ' · ' + fmtTime(d.created_at)) + '">v' + d.version + ' · ' + esc(note) + (isLatest ? ' · 最新' : '') + '</button>';
  }).join('');
  var viewNote = viewDoc ? ('作者：' + (viewDoc.author || '—') + ' · ' + fmtTime(viewDoc.created_at) + (viewDoc.note ? ' · ' + viewDoc.note : '')) : '';
  var isLive = !!(S.chapterLive && S.chapterLive.no === cur.no);
  var liveAgent = isLive ? ag(S.chapterLive.agentId) : null;
  var liveNow = isLive ? ('<span style="color:var(--red);font-weight:600">● ' + esc(liveAgent.name + ' 正在写第 ' + cur.no + ' 章') + '</span> · <span id="ms-live-count">…</span>') : null;

  /* 编辑态：优先恢复未发布的草稿（本机最新，其次云端），再退回已定版正文 */
  var editVal = viewDoc ? viewDoc.content : content;
  var hasDraft = false; var draftInfo = '';
  if (S.msEditing && !isLive) {
    var cd = S.draftDocs && S.draftDocs[cur.no];
    var ld = readLocalDraft(S.pid, cur.no);
    var dText = null, dAt = 0, dSrc = '';
    if (cd && typeof cd.content === 'string' && cd.content !== editVal) { dText = cd.content; dSrc = '云端'; }
    if (ld && typeof ld.content === 'string' && ld.content !== editVal && (!dText || (ld.at || 0) >= dAt)) { dText = ld.content; dSrc = '本机'; dAt = ld.at || 0; }
    if (dText != null) { editVal = dText; hasDraft = true; draftInfo = dSrc + '草稿' + (dAt ? ' · ' + fmtTime(new Date(dAt).toISOString()).slice(5) : ''); }
  }

  root.innerHTML =
    '<div class="ms-grid">' +
      '<aside class="ms-list">' + listHtml +
        '<div style="padding:9px 9px 4px;font-size:11px;color:var(--muted);line-height:1.6;border-top:1px dashed var(--line-2);margin-top:4px">每一章都保留了主笔初稿、责编退改、润色统稿与人工修订的版本。</div>' +
      '</aside>' +
      '<section class="ms-main">' +
        '<div class="ms-toolbar">' +
          '<div class="ms-versions">' + (versionChips || '<span class="small muted">暂无版本</span>') + '</div>' +
          '<div class="ms-chapter-ops">' +
            (isLive ? '<span class="small muted">落笔中，写完自动定版…</span>'
              : S.msEditing
                ? '<button class="btn sm" id="ms-cancel">取消</button><button class="btn primary sm" id="ms-save">保存为新版本</button>'
                : '<button class="btn sm" id="ms-edit"' + (S.running ? ' disabled' : '') + '>✎ 手工修订</button>') +
          '</div>' +
        '</div>' +
        '<div class="ms-note">' + (isLive ? liveNow : (esc(viewNote || '') + (viewDoc && viewDoc.words ? ' · ' + fmtNum(viewDoc.words) + ' 字' : ''))) + '</div>' +
        ((S.msEditing && !isLive && hasDraft) ? '<div class="draft-banner"><span>↺ 已恢复未发布的自动保存草稿（' + esc(draftInfo) + '）</span><button class="btn sm" id="ms-discard" style="margin-left:auto">丢弃草稿</button></div>' : '') +
        '<div class="ms-paper" id="ms-paper">' +
          (isLive
            ? '<div class="prose" id="ms-live-text">' + mdToHtml(typeof displayChapterLive === 'function' ? displayChapterLive(S.chapterLive) : (S.chapterLive.raw || '')) + '</div>'
            : S.msEditing
              ? '<textarea class="ms-paper-edit" id="ms-text" spellcheck="false">' + esc(editVal) + '</textarea>'
              : '<div class="prose">' + mdToHtml(content || '（本章还没有内容）') + '</div>') +
        '</div>' +
        (S.msEditing && !isLive ? '<div class="ms-note" id="ms-draft-state" style="margin-top:10px">输入即自动保存草稿到本机并同步云端 · 需要定版请点「保存为新版本」</div>' : '') +
      '</section>' +
    '</div>';

  $$('[data-ch]', root).forEach(function (b) { b.onclick = function () { S.activeChapter = Number(b.dataset.ch); S.chapterView[S.activeChapter] = null; S.msEditing = false; renderTabBody(); }; });
  $$('[data-ver]', root).forEach(function (b) { b.onclick = function () { S.chapterView[S.activeChapter] = b.dataset.ver; S.msEditing = false; renderTabBody(); }; });
  var editB = $('#ms-edit'); if (editB) editB.onclick = function () { S.msEditing = true; renderTabBody(); };
  var cancelB = $('#ms-cancel'); if (cancelB) cancelB.onclick = function () { S.msEditing = false; renderTabBody(); toast('已返回定版正文；未发布的修改仍保留在草稿里', '', 3600); };
  var discardB = $('#ms-discard'); if (discardB) discardB.onclick = async function () {
    var ok = await confirmBox('丢弃自动保存的草稿？', '丢弃后，这次未定版的修改会从本机与云端草稿中清除，正文回到最近一次「保存为新版本」的内容。', '丢弃草稿', true);
    if (!ok) return;
    await discardDraft(cur.no);
    S.msEditing = false; renderTabBody(); toast('草稿已丢弃', 'ok');
  };
  var ta = $('#ms-text');
  if (ta) {
    ta.addEventListener('input', function () { scheduleDraftSave(cur.no, ta.value); });
    setTimeout(function () { try { ta.focus(); } catch (e) { /* ignore */ } }, 0);
  }
  var saveB = $('#ms-save'); if (saveB) saveB.onclick = async function () {
    var text = $('#ms-text').value;
    if (!text.trim()) { toast('正文不能为空', 'bad'); return; }
    saveB.disabled = true; saveB.innerHTML = '<span class="spin"></span> 正在保存…';
    markSaving('第' + cur.no + '章人工修订');
    try {
      var nextVer = (latest ? latest.version : (cur.no ? 1 : 0)) + 1;
      var title = '第' + cur.no + '章 ' + (cur.title || '').replace(/^第\d+章\s*/, '');
      var wc = wordCount(text);
      await IWCloud.db.addDocument({ project_id: S.pid, kind: 'chapter', title: title.slice(0, 80), content: text, version: nextVer, words: wc, note: '人工修订', author: userInfo().name });
      S.studio.chapters[cur.no] = Object.assign({}, S.studio.chapters[cur.no] || {}, { content: text, words: wc });
      S.msEditing = false;
      await saveStudio();
      await discardDraft(cur.no);
      await loadProjectData();
      var updated = S.studio.chapters[cur.no]; if (updated) updated.content = text;
      markSaved('第' + cur.no + '章人工修订已定版');
      renderProject(); toast('已保存为新版本 v' + nextVer + '，草稿已清理', 'ok');
    } catch (e) { markSaveError('人工修订保存', e); saveB.disabled = false; saveB.textContent = '保存为新版本'; toast('保存失败：' + IWCloud.errMsg(e), 'bad'); }
  };
}

/* ==========================================================================
   会审
   ========================================================================== */
function radarSvg(scores) {
  var dims = ['结构', '人物', '语言', '张力', '原创', '克制'];
  var cx = 125, cy = 112, R = 78, n = dims.length;
  var pt = function (i, r) { var ang = -Math.PI / 2 + i * 2 * Math.PI / n; return [cx + Math.cos(ang) * r, cy + Math.sin(ang) * r]; };
  var rings = [0.25, 0.5, 0.75, 1].map(function (k) {
    var p = []; for (var i = 0; i < n; i++) { var q = pt(i, R * k); p.push(q[0].toFixed(1) + ',' + q[1].toFixed(1)); }
    return '<polygon points="' + p.join(' ') + '" fill="none" stroke="rgba(255,255,255,.12)" stroke-width="1"/>';
  }).join('');
  var axes = ''; var labels = ''; var pts = [];
  for (var i = 0; i < n; i++) {
    var e = pt(i, R); axes += '<line x1="' + cx + '" y1="' + cy + '" x2="' + e[0].toFixed(1) + '" y2="' + e[1].toFixed(1) + '" stroke="rgba(255,255,255,.1)" stroke-width="1"/>';
    var v = Math.max(0, Math.min(100, Number(scores[dims[i]]) || 0));
    var q = pt(i, R * v / 100); pts.push(q[0].toFixed(1) + ',' + q[1].toFixed(1));
    var lb = pt(i, R + 22);
    labels += '<text x="' + lb[0].toFixed(1) + '" y="' + (lb[1] + 4).toFixed(1) + '" text-anchor="middle" font-size="10.5" fill="#cfc2ad" font-family="PingFang SC,sans-serif">' + dims[i] + ' ' + (Number(scores[dims[i]]) || 0) + '</text>';
  }
  return '<svg class="radar" viewBox="0 0 250 224">' + rings + axes +
    '<polygon points="' + pts.join(' ') + '" fill="rgba(213,120,92,.32)" stroke="#e08a6d" stroke-width="2" stroke-linejoin="round"/>' +
    pts.map(function (p) { var xy = p.split(','); return '<circle cx="' + xy[0] + '" cy="' + xy[1] + '" r="2.6" fill="#f4c3ad"/>'; }).join('') + labels + '</svg>';
}
function renderReviewTab(root) {
  var rv = (S.studio.reviews && S.studio.reviews.final) || null;
  if (!rv) {
    root.innerHTML = '<div class="card"><div class="empty"><div class="big">审</div><div class="t">会审还没开始</div>' +
      '<div class="d">所有章节写完后，责编白露、灵感师星野、采风员闻汐会逐章会审全书，主笔答辩，总编定调。会审记录、六维评分与未决争论都会显示在这里。</div>' +
      (S.running ? '' : '<div class="mt16"><button class="btn" id="rv-goto">去圆桌会议看看进度 →</button></div>') + '</div></div>';
    var g = $('#rv-goto'); if (g) g.onclick = function () { switchTab('roundtable'); };
    return;
  }
  var critic = rv.critic || {}; var muse = rv.muse || {}; var scout = rv.scout || {}; var editor = rv.editor || {};
  var scores = critic.scores || {}; var avg = Number(critic.score) || 0;
  var issues = critic.top_issues || [];
  var chs = Object.keys((S.studio.reviews && S.studio.reviews.chapter) || {}).map(Number).sort(function (a, b) { return a - b; });
  var chHtml = chs.map(function (no) {
    var cr = S.studio.reviews.chapter[no]; var ch = (S.studio.chapters || {})[no] || {};
    return '<details class="chapter-review"><summary><span class="chev">▶</span>第 ' + no + ' 章 ' + esc(ch.title || '') + '<span class="sc">' + (cr.score || '—') + '</span></summary>' +
      '<div class="cr-body">' +
        (cr.bright ? '<div class="bright">最亮的地方：' + esc(cr.bright) + '</div>' : '') +
        (cr.issues || []).map(function (it, i) {
          return '<div class="issue-item"><span class="ii-no">' + (i + 1) + '</span><div><div class="ii-q">' + (it.quote ? '“' + esc(it.quote) + '”' : '（整体）') + '</div>' +
            '<div class="ii-p">' + esc(it.problem || '') + '</div>' + (it.fix ? '<div class="ii-f"><b>改法：</b>' + esc(it.fix) + '</div>' : '') + '</div></div>';
        }).join('') +
        (cr.must_fix ? '<div class="issue-item" style="border-color:var(--red-line);background:var(--red-soft)"><span class="ii-no">必</span><div><div class="ii-p"><b>修改重点：</b>' + esc(cr.must_fix) + '</div></div></div>' : '') +
      '</div></details>';
  }).join('');
  var decHtml = (S.studio.decisions || []).map(function (d) {
    return '<div class="dc-mini"><b>' + esc(d.title || '拍板') + '</b><span class="ans">✓ ' + esc(d.answerLabel || d.answer || '') + '</span><div class="muted" style="margin-top:2px">' + esc(d.chosenReason || '') + '</div></div>';
  }).join('');
  root.innerHTML =
    '<div class="rv-grid">' +
      '<div>' +
        '<div class="rv-scorecard">' +
          '<div class="sk">责编终审 · 综合评分</div>' +
          '<div class="bigscore">' + (avg ? avg.toFixed(1) : '—') + '<small>/ 100</small></div>' +
          radarSvg(scores) +
          '<div class="sverdict">' + esc(critic.verdict || '') + '</div>' +
        '</div>' +
        (editor.editor_note ? '<div class="rv-card" style="margin-top:12px"><div class="rv-h"><span class="av" style="background:' + AGENTS.editor.color + '">' + AGENTS.editor.seal + '</span><b>总编 · 墨衡</b><span class="rr">终审意见</span><span class="badge ' + (editor.pass ? 'b-green' : 'b-amber') + '" style="margin-left:auto">' + (editor.pass ? '准予付印' : '退回修改') + '</span></div>' +
          '<div class="rv-body">' + esc(editor.editor_note) + '</div>' +
          (editor.blurb ? '<div class="rv-subh">腰封推荐语</div><div class="rv-body" style="font-size:15px">「' + esc(editor.blurb) + '」</div>' : '') + '</div>' : '') +
        '<div class="rv-card" style="margin-top:12px"><div class="rv-h"><b style="font-family:var(--serif);font-size:14px;letter-spacing:.06em">逐章责编批注</b><span class="rr">' + chs.length + ' 章</span></div>' + (chHtml || '<div class="small muted">暂无逐章批注</div>') + '</div>' +
      '</div>' +
      '<div>' +
        '<div class="rv-card"><div class="rv-h"><span class="av" style="background:' + AGENTS.critic.color + '">' + AGENTS.critic.seal + '</span><b>白露 · 责编</b><span class="rr">挑刺与评分</span><span class="rs">' + (avg ? avg.toFixed(1) : '—') + '</span></div>' +
          (critic.best_line ? '<div class="rv-subh">全书最亮的一句</div><div class="rv-body" style="font-size:14.5px">“' + esc(critic.best_line) + '”</div>' : '') +
          (issues.length ? '<div class="rv-subh">仍可打磨之处</div>' + issues.map(function (it, i) {
            return '<div class="issue-item"><span class="ii-no">' + (i + 1) + '</span><div>' + (it.quote ? '<div class="ii-q">“' + esc(it.quote) + '”</div>' : '') + '<div class="ii-p">' + esc(typeof it === 'string' ? it : (it.problem || '')) + '</div>' + (it.fix ? '<div class="ii-f"><b>改法：</b>' + esc(it.fix) + '</div>' : '') + '</div></div>';
          }).join('') : '') +
        '</div>' +
        '<div class="rv-card"><div class="rv-h"><span class="av" style="background:' + AGENTS.muse.color + '">' + AGENTS.muse.seal + '</span><b>星野 · 灵感师</b><span class="rr">灵魂与记忆点</span><span class="rs gold">' + (Number(muse.originality) || '—') + '</span></div>' +
          (muse.delight ? '<div class="rv-subh">惊喜之处</div><div class="rv-body">' + esc(muse.delight) + '</div>' : '') +
          (muse.regret ? '<div class="rv-subh">遗憾之处</div><div class="rv-body">' + esc(muse.regret) + '</div>' : '') +
        '</div>' +
        '<div class="rv-card"><div class="rv-h"><span class="av" style="background:' + AGENTS.scout.color + '">' + AGENTS.scout.seal + '</span><b>闻汐 · 采风员</b><span class="rr">事实与素材核查</span><span class="rs ' + (scout.risk === '高' ? '' : 'green') + '" style="font-size:16px">风险 ' + esc(scout.risk || '—') + '</span></div>' +
          (scout.note ? '<div class="rv-body">' + esc(scout.note) + '</div>' : '') +
          ((scout.unverified || []).length ? '<div class="rv-subh">需作者核实</div>' + scout.unverified.map(function (u) { return '<div class="issue-item"><span class="ii-no">?</span><div>' + esc(typeof u === 'string' ? u : JSON.stringify(u)) + '</div></div>'; }).join('') : '') +
          ((scout.misused || []).length ? '<div class="rv-subh">素材使用提醒</div>' + scout.misused.map(function (u) { return '<div class="issue-item"><span class="ii-no">!</span><div>' + esc(typeof u === 'string' ? u : JSON.stringify(u)) + '</div></div>'; }).join('') : '') +
        '</div>' +
        (decHtml ? '<div class="rv-card"><div class="rv-h"><b style="font-family:var(--serif);font-size:14px;letter-spacing:.06em">会上拍板记录</b></div>' + decHtml + '</div>' : '') +
      '</div>' +
    '</div>';
}

/* ==========================================================================
   付印
   ========================================================================== */
function latestDoc(kind) {
  var list = S.docs.filter(function (d) { return d.kind === kind; });
  list.sort(function (a, b) { return ((b.version || 0) - (a.version || 0)) || ((b.id || 0) - (a.id || 0)); });
  return list[0] || null;
}
function renderDeliverTab(root) {
  var final = latestDoc('final');
  if (!final) {
    root.innerHTML = '<div class="card"><div class="empty"><div class="big">印</div><div class="t">书还没下印厂</div>' +
      '<div class="d">编辑部写完所有章节并通过会审后，会在这里装帧成书：含编辑手记、腰封、采风手记、合规核验、AI 生成标识，并可直接导出 Word / Markdown / 网页 / 纯文本或整书备份。</div>' +
      (S.running ? '<div class="small muted mt12">编辑部正在工作，进度见圆桌会议。</div>' : '<div class="mt16"><button class="btn" id="dl-goto">去圆桌会议 →</button></div>') + '</div></div>';
    var g = $('#dl-goto'); if (g) g.onclick = function () { switchTab('roundtable'); };
    return;
  }
  var p = S.project; var brief = p.brief || {}; var metrics = p.metrics || {}; var checks = metrics.compliance_checks || S.studio.checks || [];
  var hard = checks.filter(function (c) { return !c.advisory; }); var soft = checks.filter(function (c) { return c.advisory; });
  var hardOk = hard.filter(function (c) { return c.passed; }).length;
  var chkHtml = checks.map(function (c) {
    var cls = c.advisory ? 'soft' : (c.passed ? 'pass' : 'fail');
    return '<div class="chk-row ' + cls + '"><span class="chk-ic">' + (c.advisory ? 'i' : c.passed ? '✓' : '✕') + '</span><div><div class="ck-n">' + esc(c.name) + (c.advisory ? ' <span class="small muted">（提示，不构成合规结论）</span>' : '') + '</div><div class="ck-d">' + esc(c.detail || '') + '</div></div></div>';
  }).join('');
  var shareLabel = (typeof navigator !== 'undefined' && navigator.share) ? '调用系统分享面板，把书名与腰封发给朋友；也可用于存到备忘录/笔记。' : '当前浏览器不支持系统分享：会复制书名与腰封，方便贴到手机、社区或笔记软件。';
  root.innerHTML =
    '<div class="dl-banner">' +
      '<div><div class="dlb-t">《' + esc(p.title || '未命名') + '》</div>' +
        '<div class="dlb-s">' + esc(brief.genre || '小说') + ' · ' + fmtNum(final.words || p.words || 0) + ' 字 · 终稿 v' + final.version + ' · ' + fmtTime(final.created_at) +
        (S.studio.blurb ? '<br>「' + esc(S.studio.blurb) + '」' : '') + '</div></div>' +
      '<div class="dlb-actions"><button class="btn line sm" id="dl-copy">复制全文</button><button class="btn line sm" id="dl-docx">下载 Word</button><button class="btn line sm" id="dl-print">打印 / 存 PDF</button></div>' +
    '</div>' +
    '<div class="dl-grid">' +
      '<article class="dl-paper" id="dl-paper"><div class="prose">' + mdToHtml(final.content) + '</div></article>' +
      '<aside>' +
        '<div class="card chk"><div class="card-h"><h3>付印核验</h3><span class="sub">硬检查 ' + hardOk + '/' + hard.length + (soft.length ? ' · 提示 ' + soft.length + ' 项' : '') + '</span></div>' + (chkHtml || '<div class="small muted">无核验记录</div>') +
          '<div class="footnote mt12">硬检查为确定性规则（字数、章节、AI 标识、素材使用），提示项（原创性、待核实事实）不构成合规结论，请作者与法务自行复核。</div></div>' +
        '<div class="card mt12"><div class="card-h"><h3>成书信息</h3></div><div class="kv">' +
          '<span class="k">书名</span><span>' + esc(p.title || '') + '</span>' +
          '<span class="k">类型</span><span>' + esc(brief.genre || '—') + '</span>' +
          '<span class="k">计划</span><span>' + ((brief.chapters || 0) + ' 章 · 每章约 ' + (brief.target_words || 0) + ' 字') + '</span>' +
          '<span class="k">实际</span><span>' + fmtNum(final.words || 0) + ' 字</span>' +
          '<span class="k">综合评分</span><span>' + (metrics.score ? Number(metrics.score).toFixed(1) + ' / 100' : '—') + '</span>' +
          '<span class="k">模型用量</span><span>' + fmtNum(S.tokens || 0) + ' tokens</span>' +
          '<span class="k">署名</span><span>' + esc((S.settings && S.settings.pen_name) || userInfo().name) + '</span>' +
        '</div></div>' +
        '<div class="card mt12"><div class="card-h"><h3>导出与交付</h3><span class="sub">把成书带走</span></div>' +
          '<div class="exp-grid">' +
            '<button class="exp-item" id="ex-md" type="button"><span class="ei-ic">MD</span><span><b>Markdown</b><small>保留标题、引文与编辑手记，方便继续改</small></span></button>' +
            '<button class="exp-item" id="ex-docx" type="button"><span class="ei-ic">W</span><span><b>Word .docx</b><small>宋体排版、章标题与首行缩进，可直接交稿或打印</small></span></button>' +
            '<button class="exp-item" id="ex-html" type="button"><span class="ei-ic">HT</span><span><b>网页 .html</b><small>单文件精排，离线可读，也可在浏览器里另存 PDF</small></span></button>' +
            '<button class="exp-item" id="ex-txt" type="button"><span class="ei-ic">TXT</span><span><b>纯文本 .txt</b><small>去掉标记，适合贴进任何软件</small></span></button>' +
            '<button class="exp-item" id="ex-share" type="button"><span class="ei-ic">↗</span><span><b>分享</b><small>' + shareLabel + '</small></span></button>' +
            '<button class="exp-item" id="ex-backup" type="button"><span class="ei-ic">⇪</span><span><b>整书备份 .json</b><small>含章节版本、资料、会议与状态，可在书桌恢复</small></span></button>' +
          '</div>' +
          '<div class="footnote mt10">导出全部在浏览器本机生成，不上传第三方。备份可在书桌「从备份恢复」里还原成一本新书；日常改动已自动存云端。</div></div>' +
      '</aside>' +
    '</div>';

  var safeName = String(p.title || '成书').replace(/[\\/:*?"<>|]+/g, '_').slice(0, 60) || '成书';
  function bind(id, fn) { var b = $('#' + id); if (b) b.onclick = fn; }
  function copyAll() {
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(final.content).then(function () { toast('已复制全文', 'ok'); }, function () { toast('复制失败，请手动选择正文', 'bad'); });
    else toast('当前浏览器不支持一键复制，请手动选择正文', '');
  }
  function doMd() { downloadText(safeName + '.md', final.content, 'text/markdown;charset=utf-8'); toast('Markdown 已下载', 'ok'); }
  function doTxt() { downloadText(safeName + '.txt', final.content.replace(/^[#>*_`]+ ?/gm, ''), 'text/plain;charset=utf-8'); toast('纯文本已下载', 'ok'); }
  function doDocx() {
    if (typeof downloadDocx !== 'function') { toast('导出模块尚未加载，请刷新页面', 'bad'); return; }
    try { markSaving('导出 Word'); downloadDocx(safeName + '.docx', p.title || '成书', final.content); markSaved('导出 Word 成书'); toast('Word 文档已生成并开始下载', 'ok'); }
    catch (e) { markSaveError('导出 Word', e); toast('导出 Word 失败：' + IWCloud.errMsg(e), 'bad'); }
  }
  function doHtml() {
    if (typeof downloadBookHtml !== 'function') { toast('导出模块尚未加载，请刷新页面', 'bad'); return; }
    try { markSaving('导出网页'); downloadBookHtml(safeName + '.html', p.title || '成书', final.content, S.studio.blurb || ''); markSaved('导出网页成书'); toast('网页版已生成并开始下载', 'ok'); }
    catch (e) { markSaveError('导出网页', e); toast('导出失败：' + IWCloud.errMsg(e), 'bad'); }
  }
  function doShare() { if (typeof shareBook === 'function') shareBook(); else toast('分享模块尚未加载', 'bad'); }
  function doBackup() { if (typeof exportProjectBackup === 'function') exportProjectBackup(S.pid, S.project); else toast('备份模块尚未加载', 'bad'); }

  bind('dl-copy', copyAll); bind('dl-docx', doDocx); bind('dl-print', function () { window.print(); });
  bind('ex-md', doMd); bind('ex-txt', doTxt); bind('ex-docx', doDocx); bind('ex-html', doHtml); bind('ex-share', doShare); bind('ex-backup', doBackup);
}
function downloadText(name, text, mime) {
  var blob = new Blob([text], { type: mime || 'text/plain;charset=utf-8' });
  var a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = name;
  document.body.appendChild(a); a.click();
  setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 500);
}

/* ==========================================================================
   设置（署名 / 标识渠道 / 六个岗位绑定模型）
   ========================================================================== */
function renderSettings() {
  var view = $('#view'); view.className = '';
  var prefs = S.settings || {};
  var avatars = AGENT_ORDER.map(function (id) {
    var a = AGENTS[id]; var cur = (S.agentModels[id] || (prefs.agent_models && prefs.agent_models[id]) || '');
    var opts = '<option value=""' + (!cur || cur === 'auto' ? ' selected' : '') + '>自动分配（按岗位气质挑不同模型）</option>' +
      (S.models || []).map(function (m) { return '<option value="' + esc(m.id) + '"' + (cur === m.id ? ' selected' : '') + '>' + esc((m.name || m.id) + ' · ' + m.id) + '</option>'; }).join('');
    return '<div class="bind-row"><span class="bav" style="background:' + a.color + '">' + a.seal + '</span>' +
      '<div class="binfo"><b>' + a.name + ' · ' + a.role + '</b><small>' + esc(a.tagline) + ' — 信条：' + esc(a.creed) + '</small></div>' +
      '<select class="select" data-bind="' + id + '">' + opts + '</select></div>';
  }).join('');
  view.innerHTML =
    '<div class="page-head"><div><h2>设置</h2><div class="sub" style="margin-top:6px">署名、AI 标识渠道，以及六个岗位各自用哪个云端模型。默认由合笔按岗位气质分配成不同家族的模型——让圆桌上有真正的不同口音。</div></div></div>' +
    '<div class="grid g2">' +
      '<div class="card"><div class="card-h"><h3>写作者与署名</h3></div>' +
        '<div class="field"><label>署名（发表时使用，可留空）</label><input class="input" id="st-pen" placeholder="如：林晚" value="' + esc(prefs.pen_name || '') + '"></div>' +
        '<div class="field"><label>默认偏好类型</label><select class="select" id="st-genre">' + GENRES.map(function (g) { return '<option' + (prefs.genre === g ? ' selected' : '') + '>' + esc(g) + '</option>'; }).join('') + '</select></div>' +
        '<div class="field"><label>AI 生成内容标识渠道</label><select class="select" id="st-channel">' +
          '<option value="default"' + (!prefs.label_channel || prefs.label_channel === 'default' ? ' selected' : '') + '>默认（公开出版物式说明）</option>' +
          '<option value="internal"' + (prefs.label_channel === 'internal' ? ' selected' : '') + '>内部资料（简式标识）</option>' +
          '<option value="public_account"' + (prefs.label_channel === 'public_account' ? ' selected' : '') + '>公开发布 / 自媒体（含人工审阅声明）</option></select>' +
          '<div class="hint">标识文案为通用占位，不构成法律意见；正式发表请按当地规定核对。</div></div>' +
        '<button class="btn primary" id="st-save">保存设置</button></div>' +
      '<div class="card"><div class="card-h"><h3>编辑部席位与模型</h3><span class="sub">改动在下一轮会议生效</span></div>' + avatars +
        '<div class="footnote mt8">同一轮会议里，不同岗位调用你选定的模型；若某模型不可用会自动回退。所有调用都通过云服务免密钥完成，不暴露密钥。</div></div>' +
    '</div>' +
    '<div class="card mt16"><div class="card-h"><h3>当前可用的云端模型</h3><span class="sub" id="mdl-sub">' + (S.models.length ? '共 ' + S.models.length + ' 个' : '尚未读取') + '</span><button class="btn ghost sm right" id="st-reload">刷新列表</button></div>' +
      '<div class="model-grid" id="model-list">' + ((S.models || []).length ? S.models.map(function (m) {
        var usedBy = AGENT_ORDER.filter(function (id) { return S.agentModels[id] === m.id; }).map(function (id) { return AGENTS[id].name; });
        return '<div class="model-item ' + (usedBy.length ? 'used' : '') + '"><b>' + esc(m.name || m.id) + (usedBy.length ? ' <span class="small" style="color:var(--red);font-weight:500">· ' + usedBy.join('、') + '</span>' : '') + '</b>' +
          '<div class="mid">' + esc(m.id) + '</div>' + (m.description ? '<div class="small muted" style="margin-top:4px;line-height:1.6">' + esc(m.description) + '</div>' : '') + '</div>';
      }).join('') : '<div class="small muted">没有读取到可用模型，请刷新或确认应用已开启大模型能力。</div>') + '</div>' +
      '<div class="footnote mt10">模型调用受模型服务方条款约束；请勿在素材与提示词里放入你不愿交给第三方的保密信息（标为「保密 red」的资料不会被送入模型）。</div></div>';
  $('#st-save').onclick = async function () {
    var binds = {};
    $$('[data-bind]', view).forEach(function (sel) { binds[sel.dataset.bind] = sel.value || ''; });
    var prefsNew = Object.assign({}, S.settings, {
      pen_name: $('#st-pen').value.trim(), genre: $('#st-genre').value, label_channel: $('#st-channel').value,
      agent_models: binds,
    });
    try {
      markSaving('设置');
      await IWCloud.db.saveSettings(S.session.user.id, userInfo().name, prefsNew);
      S.settings = prefsNew; S.agentModels = computeAgentModels();
      markSaved('设置');
      toast('设置已保存', 'ok'); renderSettings();
    } catch (e) { markSaveError('设置', e); toast('保存失败：' + IWCloud.errMsg(e), 'bad'); }
  };
  $('#st-reload').onclick = async function () {
    S.models = [];
    $('#model-list').innerHTML = '<div class="small muted">正在刷新模型列表…</div>';
    await ensureModels(); S.agentModels = computeAgentModels(); renderSettings();
  };
}

/* ==========================================================================
   采风库（跨书稿）
   ========================================================================== */
async function renderLibrary() {
  var view = $('#view'); view.className = '';
  view.innerHTML = '<div class="page-head"><div><h2>采风库</h2><div class="sub" style="margin-top:6px">所有书稿的采风素材、手动资料与出处都在这里，按书稿归档。</div></div></div><div class="small muted">正在整理库房…</div>';
  try {
    var groups = await Promise.all((S.projects || []).map(function (p) {
      return IWCloud.db.listSources(p.id).then(function (list) { return { p: p, list: list || [] }; }).catch(function () { return { p: p, list: [] }; });
    }));
    var total = groups.reduce(function (a, g) { return a + g.list.length; }, 0);
    var html = groups.filter(function (g) { return g.list.length; }).map(function (g) {
      return '<div class="section-head" style="margin-top:20px"><h2 style="font-size:16px">' + esc(g.p.title) + '</h2><span class="sub">' + g.list.length + ' 条</span>' +
        '<a class="more" href="#/p/' + g.p.id + '">打开书稿 →</a></div>' +
        '<div class="src-list">' + g.list.map(function (s, i) {
          var pm = PRIV_META[s.privacy] || PRIV_META.green; var rm = RIGHTS_META[s.rights] || RIGHTS_META['cite-only'];
          return '<div class="src-card ' + (s.privacy === 'red' ? 'red ' : '') + '"><div class="src-top"><span class="src-no">' + (i + 1) + '</span><div style="flex:1;min-width:0">' +
            '<div class="src-title">' + esc(s.title) + '</div><div class="src-meta">' + [s.creator, s.year].filter(Boolean).map(esc).join(' · ') + '</div></div></div>' +
            (s.quote ? '<div class="src-quote">“' + esc(s.quote) + '”</div>' : '') + (s.summary ? '<div class="src-sum">' + esc(s.summary) + '</div>' : '') +
            '<div class="src-badges"><span class="chip">' + esc(TYPE_LABEL[s.source_type] || s.source_type) + '</span><span class="badge ' + pm.cls + '">' + pm.label + '</span><span class="badge ' + rm.cls + '">' + rm.label + '</span><span class="chip">C' + (Number(s.credibility) || 3) + '</span></div></div>';
        }).join('') + '</div>';
    }).join('');
    view.innerHTML = '<div class="page-head"><div><h2>采风库</h2><div class="sub" style="margin-top:6px">所有书稿的采风素材、手动资料与出处都在这里，按书稿归档。共 ' + total + ' 条。</div></div>' +
      '<div class="actions"><button class="btn" id="lb-refresh">刷新</button></div></div>' +
      (html || '<div class="card"><div class="empty"><div class="big">库</div><div class="t">库房还空着</div><div class="d">开写后闻汐采回的每一张素材卡都会归档在这里。</div></div></div>');
    $('#lb-refresh').onclick = function () { renderLibrary(); };
  } catch (e) { view.innerHTML = '<div class="alert bad">读取采风库失败：' + esc(IWCloud.errMsg(e)) + '</div>'; }
}

/* ==========================================================================
   时光胶囊
   ========================================================================== */
async function renderCapsules() {
  var view = $('#view'); view.className = '';
  var uidv = userInfo().id;
  var list = [];
  try { list = await IWCloud.db.listCapsules(uidv) || []; } catch (e) { list = []; }
  S.capsules = list;
  var now = Date.now();
  view.innerHTML =
    '<div class="page-head"><div><h2>时光胶囊</h2><div class="sub" style="margin-top:6px">写给未来自己或读者的一段话，可以设一个开启时间。也可以放写作目标与给自己的信。</div></div>' +
      '<div class="actions"><button class="btn primary" id="cap-new">＋ 写一封</button></div></div>' +
    (list.length ? '<div class="grid g2">' + list.map(function (c) {
      var unlock = c.unlock_at ? new Date(c.unlock_at).getTime() : 0; var locked = unlock && unlock > now;
      return '<div class="card"><div class="flex gap8"><span class="badge ' + (locked ? 'b-amber' : 'b-green') + '">' + (locked ? '未到开启时间' : '已开启') + '</span>' +
        '<span class="small muted">' + esc(({ note: '随笔', letter: '信', goal: '目标' }[c.kind] || '随笔')) + '</span>' +
        '<span class="small muted right">' + (c.unlock_at ? fmtTime(c.unlock_at) + ' 开启' : fmtTime(c.created_at)) + '</span></div>' +
        '<div style="font-family:var(--serif);font-size:17px;font-weight:700;letter-spacing:.04em;margin:10px 0 6px">' + esc(c.title) + '</div>' +
        '<div class="card-sub" style="white-space:pre-wrap">' + esc(locked ? String(c.content || '').slice(0, 40) + '……（到时间再打开）' : (c.content || '')) + '</div>' +
        '<div class="flex gap8 mt12"><button class="btn sm" data-cap-view="' + c.id + '">' + (locked ? '提前偷看' : '展开') + '</button><button class="btn ghost sm right" data-cap-del="' + c.id + '">删除</button></div></div>';
    }).join('') + '</div>' :
      '<div class="card"><div class="empty"><div class="big">✉</div><div class="t">还没有胶囊</div><div class="d">写下此刻在想什么、想对未来的读者说什么。</div></div></div>');
  $('#cap-new').onclick = function () {
    var def = new Date(Date.now() + 90 * 86400000); def.setMinutes(def.getMinutes() - def.getTimezoneOffset());
    openModal({
      title: '封一枚时光胶囊', size: 'sm',
      body: '<div class="field"><label>标题</label><input class="input" id="cp-title" placeholder="给三个月后的我"></div>' +
        '<div class="field"><label>内容</label><textarea class="textarea" id="cp-content" rows="6" placeholder="此刻在想什么、在写什么、想对未来的自己说什么…"></textarea></div>' +
        '<div class="row2"><div class="field"><label>开启时间</label><input class="input" id="cp-at" type="datetime-local" value="' + def.toISOString().slice(0, 16) + '"></div>' +
        '<div class="field"><label>类型</label><select class="select" id="cp-kind"><option value="note">随笔</option><option value="letter">信</option><option value="goal">目标</option></select></div></div>',
      footer: '<button class="btn" data-x="cancel">取消</button><button class="btn primary" data-x="save">封存</button>',
      onMount: function (m, close) {
        $('[data-x="cancel"]', m).onclick = close;
        $('[data-x="save"]', m).onclick = async function () {
          var title = $('#cp-title', m).value.trim(); var content = $('#cp-content', m).value.trim();
          if (!title || !content) { toast('标题和内容都要写', 'bad'); return; }
          try {
            var at = $('#cp-at', m).value ? new Date($('#cp-at', m).value).toISOString() : null;
            await IWCloud.db.addCapsule({ project_id: S.pid || null, title: title, content: content, kind: $('#cp-kind', m).value, unlock_at: at });
            close(); renderCapsules(); toast('已封存', 'ok');
          } catch (e) { toast('封存失败：' + IWCloud.errMsg(e), 'bad'); }
        };
      }
    });
  };
  $$('[data-cap-view]', view).forEach(function (b) {
    b.onclick = function () { var c = list.filter(function (x) { return String(x.id) === String(b.dataset.capView); })[0]; if (c) openModal({ title: c.title, size: 'sm', body: '<div class="prose" style="white-space:pre-wrap">' + esc(c.content || '') + '</div>' }); };
  });
  $$('[data-cap-del]', view).forEach(function (b) {
    b.onclick = async function () {
      var ok = await confirmBox('删除这枚胶囊？', '删除后无法恢复。', '删除', true); if (!ok) return;
      try { await IWCloud.db.deleteCapsule(b.dataset.capDel); renderCapsules(); } catch (e) { toast('删除失败：' + IWCloud.errMsg(e), 'bad'); }
    };
  });
}

/* ---------- 路由监听 & 启动 ---------- */
window.addEventListener('beforeunload', function (e) {
  var pending = !!(S.draftTimers && Object.keys(S.draftTimers).some(function (k) { return !!S.draftTimers[k]; }));
  if (pending || (S.save && S.save.state === 'saving')) { e.preventDefault(); e.returnValue = ''; return ''; }
});
window.addEventListener('hashchange', function () { if (S.ready && S.session) route(); });
document.addEventListener('DOMContentLoaded', function () { boot(); });
if (document.readyState === 'interactive' || document.readyState === 'complete') { setTimeout(function () { if (!S.ready && !S.session) boot(); }, 0); }
