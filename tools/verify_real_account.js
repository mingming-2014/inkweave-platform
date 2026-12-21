#!/usr/bin/env node
/* ==========================================================================
   InkWeave 合笔 v2.0 · 真实账号端到端验收脚本
   --------------------------------------------------------------------------
   用法：
     node tools/verify_real_account.js send  <邮箱或11位手机号>
       真实调用云端 sendOtp，把验证码发到该邮箱/手机号（凭证只存本机 .verify，不打印）
     node tools/verify_real_account.js login <邮箱或11位手机号> <验证码>
       1) 真实 verifyOtp 换取会话（.verify/session.json，权限 600，不打印 token）
       2) 用 jsdom 载入 http://127.0.0.1:8765/ 真页面，检查匿名守卫（未登录只看登录层）
       3) 在页面的会话存储里放入真实会话，用页面自己的登录后引导（bootAfterAuth → route → renderShell）
          真实拉工作区、渲染应用壳
       4) 真实模型目录 + 真实模型调用（带 system 消息）
       5) 走真实弹窗「新建写作项目」→ 真实写库 → 真实流水线 startWriting() 全链
       6) 真实改设置并回读、真实写时光胶囊并回读
       7) 真实退出登录，确认会话清空、匿名查询/模型调用被拒
       8) 输出可复核摘要（项目 id、字数、评分、合规项、JS 错误）
     node tools/verify_real_account.js cleanup <项目id>
       清理验收产生的项目（删其来源/文档/对话，再删项目本身）
   依赖：jsdom 在 /tmp/iwtest/node_modules（可用 IW_JSDOM 指定）。本脚本不进产品包，
        仅用于真实环境验收；不属于运行时依赖。
   ========================================================================== */
'use strict';

var fs = require('fs');
var path = require('path');

var ROOT = path.resolve(__dirname, '..');
var PUB = JSON.parse(fs.readFileSync(path.join(ROOT, 'inkweave.public.json'), 'utf8'));
var ENDPOINT = PUB.endpoint;
var KEY = PUB.publishableKey;
var FORM_ORIGIN = 'https://inkweave-71736.app.workbuddy.host';
var BASE = process.env.INKWEAVE_BASE || 'http://127.0.0.1:8766/';
var JSDOM_PATH = process.env.IW_JSDOM || '/tmp/iwtest/node_modules/jsdom';
var STATE_DIR = path.join(ROOT, '.verify');
var SESSION_FILE = path.join(STATE_DIR, 'session.json');
var PENDING_FILE = path.join(STATE_DIR, 'pending.json');

function log(msg) { console.log('[' + new Date().toISOString().slice(11, 19) + '] ' + msg); }
function die(msg) { console.error('FAIL: ' + msg); process.exit(1); }
function readJson(p) { try { return JSON.parse(fs.readFileSync(p, 'utf8')); } catch (e) { return null; } }
function writeJson(p, v) { fs.mkdirSync(path.dirname(p), { recursive: true }); fs.writeFileSync(p, JSON.stringify(v, null, 1), { mode: 0o600 }); }

/* ------------------------------------------------------------------ 真数据面直连（仅验收观测用） */
async function cloud(method, p, body, token) {
  var headers = { 'x-wb-webapp-access-key': KEY, 'content-type': 'application/json', origin: FORM_ORIGIN };
  if (token) headers.authorization = 'Bearer ' + token;
  var r = await fetch(ENDPOINT + p, { method: method, headers: headers, body: body === undefined ? undefined : JSON.stringify(body) });
  var text = await r.text();
  var data; try { data = JSON.parse(text); } catch (e) { data = text; }
  return { status: r.status, data: data };
}

/* ------------------------------------------------------------------ send */
async function cmdSend(id) {
  var isEmail = /@/.test(id);
  var body = isEmail ? { email: id, usage: 'email' } : { phone_number: '+86 ' + id, target: 'ANY' };
  var res = await cloud('POST', '/.cloud/auth/v1/verification', body, null);
  if (res.status !== 200) die('sendOtp 失败 HTTP ' + res.status + ' :: ' + JSON.stringify(res.data).slice(0, 300));
  var d = res.data || {};
  if (!d.verification_id) die('sendOtp 未返回 verification_id :: ' + JSON.stringify(d).slice(0, 300));
  writeJson(PENDING_FILE, { id: id, isEmail: isEmail, verificationId: d.verification_id, isExistingUser: d.is_user === true, at: Date.now() });
  log('已向' + (isEmail ? '邮箱' : '手机号') + '发出真实验证码（verification_id 已存本机，不打印全文）。请把收到的验证码作为下一步参数。');
}

/* ------------------------------------------------------------------ login */
async function cmdLogin(id, code) {
  var pending = readJson(PENDING_FILE);
  if (!pending || pending.id !== id) die('没有与 ' + id + ' 对应的待验证记录，请先执行 send ' + id);
  if (Date.now() - pending.at > 15 * 60 * 1000) die('验证码可能已过期，请重新 send');

  // 与 SDK verifyOtp 完全相同的两步：verify → 已有用户 signIn / 新用户 signUp
  var v = await cloud('POST', '/.cloud/auth/v1/verification/verify', { verification_id: pending.verificationId, verification_code: code }, null);
  if (v.status !== 200) die('验证码校验失败 HTTP ' + v.status + ' :: ' + JSON.stringify(v.data).slice(0, 300));
  var vt = (v.data || {}).verification_token;
  if (!vt) die('verify 未返回 verification_token');

  var isExisting = !!(v.data && v.data.is_user === true) || pending.isExistingUser;
  var username = pending.isEmail ? id : '+86 ' + id;
  var payloadSess = isExisting
    ? { username: username, verification_token: vt }
    : (pending.isEmail ? { email: id, verification_token: vt } : { phone: '+86 ' + id, verification_token: vt });
  var s = await cloud('POST', isExisting ? '/.cloud/auth/v1/signin' : '/.cloud/auth/v1/signup', payloadSess, null);
  if (s.status !== 200) die((isExisting ? 'signin' : 'signup') + ' 失败 HTTP ' + s.status + ' :: ' + JSON.stringify(s.data).slice(0, 400));
  var d = s.data || {};
  if (!d.access_token || !d.refresh_token) die('未返回会话令牌 :: ' + JSON.stringify(d).slice(0, 300));
  fs.unlinkSync(PENDING_FILE);
  var sess = { accessToken: d.access_token, refreshToken: d.refresh_token, expiresAt: Date.now() + (Number(d.expires_in) || 3600) * 1000 };
  writeJson(SESSION_FILE, sess);
  log('真实会话已建立（token 不打印；只存本机 .verify/session.json，权限 600）');

  var me = await cloud('GET', '/.cloud/auth/v1/user/me', undefined, d.access_token);
  if (me.status !== 200) die('user/me 失败 HTTP ' + me.status + ' :: ' + JSON.stringify(me.data).slice(0, 300));
  var u = me.data || {};
  log('身份确认：sub=' + String(u.sub || u.id || '').slice(0, 8) + '…（' + (isExisting ? '已有账户登录' : '新账户已创建') + '）');

  var r = await runDomE2E(sess);
  process.exit(r.ok ? 0 : 1);
}

/* ------------------------------------------------------------------ 真页面 E2E（jsdom） */
async function runDomE2E(sess) {
  var JSDOM = require(JSDOM_PATH).JSDOM;
  var errors = [];
  var dom = await JSDOM.fromURL(BASE, {
    resources: 'usable', runScripts: 'dangerously', pretendToBeVisual: true,
    beforeParse: function (w) {
      w.fetch = function (u, o) { return fetch(new URL(u, w.location.href), o); };
      w.addEventListener('error', function (e) { errors.push('ERR ' + (e.message || e.error)); });
      w.addEventListener('unhandledrejection', function (e) { errors.push('REJ ' + ((e.reason && e.reason.message) || e.reason)); });
    }
  });
  var w = dom.window, doc = w.document;
  var wait = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  var waitFor = async function (fn, timeout, label) {
    var t0 = Date.now();
    while (Date.now() - t0 < timeout) {
      var val = fn();
      if (val) return val;
      await wait(300);
    }
    errors.push('等待超时：' + (label || 'waitFor'));
    return null;
  };
  await wait(2000);

  // 1) 匿名守卫：未登录只显示登录层
  var loginCard = doc.querySelector('#login-root .login-card');
  var loginText = doc.querySelector('#login-root') ? doc.querySelector('#login-root').textContent : '';
  log('1. 匿名守卫：登录层显示=' + !!loginCard + '，应用壳隐藏=' + doc.getElementById('app').classList.contains('hidden') + '，登录文案=' + /InkWeave 合笔/.test(loginText) + '/' + /邮箱登录/.test(loginText) + '/' + /微信授权登录/.test(loginText));
  if (!loginCard) errors.push('匿名访问未显示登录层');

  // 2) 真实 publicConfig 已注入、SDK 已加载
  var pc = w.publicConfig || {};
  var pcOk = !!pc.endpoint && /^wbpk_/.test(pc.publishableKey || '') && !!pc.oauthRelayBaseUrl;
  log('2. 页面引导：publicConfig 注入完整=' + pcOk + '，SDK 全局=' + !!(w.WorkBuddyCloud && w.WorkBuddyCloud.createWorkBuddyCloud) + '，IWCloud.available()=' + w.IWCloud.available());

  // 3) 放入真实会话（与 SDK 的 SessionStore 同一存储位置/结构），走页面自己的登录后引导
  var sessionKey = 'workbuddy-cloud.session.' + pc.publishableKey;
  w.localStorage.setItem(sessionKey, JSON.stringify(sess));
  await w.bootAfterAuth();
  w.S.ready = true;
  w.route();
  await waitFor(function () { return doc.querySelector('#app:not(.hidden) .sidebar'); }, 20000, '应用壳渲染');
  var shellShown = !!doc.querySelector('#app:not(.hidden) .sidebar');
  var uid = (w.S && w.S.session && w.S.session.user && w.S.session.user.id) || '';
  log('3. 会话恢复：bootAfterAuth → 真实 getSession → 应用壳=' + shellShown + '，已登录用户 sub=' + String(uid).slice(0, 8) + '…，工作区项目 ' + ((w.S && w.S.projects) || []).length + ' 个');
  if (!shellShown) errors.push('会话恢复后应用壳未渲染');
  if (!uid) errors.push('会话中无用户 id');
  if (!w.IWCloud.available()) errors.push('IWCloud 不可用');

  // 4) 真实模型目录与真实模型调用
  var models = [];
  try { models = await w.IWCloud.llm.models(); } catch (e) { errors.push('models 失败: ' + e.message); }
  log('4. 模型目录：' + models.length + ' 个可用模型' + (models.length ? '（' + models.slice(0, 4).map(function (m) { return m.id || m.name; }).join('、') + '…）' : ''));
  if (!models.length) errors.push('模型目录为空');

  var replyText = '';
  try {
    var r1 = await w.IWCloud.llm.complete({ model: 'auto', system: '你是验收助手。只回复四个汉字。', user: '请回复：真实在线', temperature: 0 });
    replyText = String((r1 && r1.text) || '');
    log('5. 真实模型调用：返回 ' + replyText.length + ' 字 → “' + replyText.slice(0, 40).replace(/\s+/g, ' ') + '”，usage=' + JSON.stringify((r1 && r1.usage) || null).slice(0, 140));
    if (!replyText) errors.push('模型返回为空');
  } catch (e) { errors.push('真实模型调用失败: ' + (e.code || '') + ' ' + e.message); }

  // 6) 真实弹窗流程：新建写作项目 → 创建并开始写作（点页面按钮，不是直接调库）
  var projId = null;
  var topic = '社区小店的数字化生存';
  try {
    var before = ((w.S && w.S.projects) || []).length;
    var nb = doc.getElementById('btn-new') || doc.getElementById('btn-new2');
    if (!nb) die('未找到「新建」按钮');
    nb.onclick();
    await waitFor(function () { return doc.getElementById('np-topic'); }, 3000, '新建弹窗');
    doc.getElementById('np-topic').value = topic;
    doc.getElementById('np-title').value = '真实登录验收-' + new Date().toISOString().slice(5, 16).replace(/[:T]/g, '');
    var gw = doc.getElementById('np-words'); if (gw) gw.value = '800';
    var ga = doc.getElementById('np-audience'); if (ga) ga.value = '关注城市商业的普通读者';
    var gq = doc.getElementById('np-question'); if (gq) gq.value = '数字化对社区小店到底是减负还是新的负担？';
    var gm = doc.getElementById('np-materials');
    if (gm) gm.value = '社区小店数字化账本 | 接入线上账本后，每晚对账从四十分钟压到十分钟 | 报纸';
    var createBtn = doc.querySelector('#modal-root [data-x="create"]');
    if (!createBtn) die('未找到「创建并开始写作」按钮');
    createBtn.onclick();
    await waitFor(function () { return w.S && w.S.pid && w.S.project; }, 15000, '项目创建');
    projId = w.S && w.S.pid;
    log('6. 新建项目弹窗→真实写库：项目 id=' + (projId != null ? String(projId).slice(-6) + '…' : 'null') + '，项目数 ' + before + '→' + (w.S.projects || []).length + '，状态=' + (w.S.project && w.S.project.status));
    if (projId == null) errors.push('新建项目后未进入项目页');
  } catch (e) { errors.push('新建项目失败: ' + (e && e.message)); }

  // 7) 真实流水线：等它跑完（最多 12 分钟）
  if (projId != null) {
    var startedAt = Date.now();
    try {
      await w.openProject(projId);
      w.S.tab = 'write'; w.renderProject();
      await waitFor(function () { return doc.getElementById('wr-start'); }, 5000, '写作页签');
      await wait(800);
      // 若创建时未自动开跑（状态仍 writing 但 running 为真则已开跑），手动点一次
      if (w.S.running !== true) {
        var s2 = doc.getElementById('wr-start'); if (s2) s2.onclick();
        await wait(800);
      }
      var deadline = Date.now() + 12 * 60 * 1000;
      var lastLog = 0;
      while (Date.now() < deadline) {
        await wait(3000);
        var arr = (w.S && w.S.runLog) || [];
        for (var i = lastLog; i < arr.length; i++) console.log('     · ' + arr[i]);
        lastLog = arr.length;
        if (w.S && w.S.running === false) {
          await wait(1500);
          if (w.S.running === false) break;
        }
      }
      if (w.S.running === true) errors.push('写作 12 分钟未结束');
      var docs = (w.S && w.S.docs) || [];
      var kinds = docs.map(function (d) { return d.kind + ':' + d.version; });
      var finalDoc = docs.filter(function (d) { return d.kind === 'final'; })[0];
      var proj = await w.IWCloud.db.getProject(projId);
      var checksArr = (proj && proj.metrics && proj.metrics.compliance_checks) || [];
      var hard = checksArr.filter(function (c) { return !c.advisory; });
      log('7. 真实写作流水线：耗时 ' + Math.round((Date.now() - startedAt) / 1000) + 's；产物 ' + kinds.join(' / '));
      log('   来源 ' + ((w.S.sources || []).length) + ' 条；终稿 ' + (finalDoc ? finalDoc.words + ' 字（' + finalDoc.title + '）' : '无') + '；项目状态=' + (proj && proj.status) + '；综合评分=' + (proj && proj.metrics && proj.metrics.score));
      log('   合规硬检查 ' + hard.filter(function (c) { return c.passed; }).length + '/' + hard.length + '：' + hard.map(function (c) { return (c.passed ? '✓' : '✘') + c.name; }).join(' ') + '；软信号：' + checksArr.filter(function (c) { return c.advisory; }).map(function (c) { return c.name; }).join('、'));
      if (finalDoc) {
        var head = String(finalDoc.content || '').slice(0, 160).replace(/\s+/g, ' ');
        log('   终稿开头：' + head + '…');
        if (!/AI/.test(finalDoc.content || '')) errors.push('终稿未含 AI 生成标识');
      } else errors.push('未生成终稿');
      if (!docs.filter(function (d) { return d.kind === 'review'; }).length) errors.push('无评审记录');
      if (!docs.filter(function (d) { return d.kind === 'outline'; }).length) errors.push('无大纲');
      if (!docs.filter(function (d) { return d.kind === 'draft'; }).length) errors.push('无初稿');
    } catch (e) { errors.push('写作流水线异常: ' + (e && e.message)); }
  }

  // 8) 真实改设置并回读 + 真实写时光胶囊并回读
  try {
    await w.IWCloud.db.saveSettings(uid, '验收员', { label_channel: 'internal', pen_name: '验收员' });
    var st = await w.IWCloud.db.getSettings(uid);
    log('8. 设置写入回读：label_channel=' + JSON.stringify(st && st.prefs && st.prefs.label_channel) + '，署名=' + JSON.stringify(st && st.owner_name));
    var cap = await w.IWCloud.db.addCapsule({ title: '验收胶囊', content: '真实账号验收留痕', kind: 'note', unlock_at: null });
    var caps = await w.IWCloud.db.listCapsules(uid);
    log('   时光胶囊：新增=' + (cap && cap.id ? '成功' : '失败') + '，列表 ' + caps.length + ' 条');
    if (cap && cap.id) await w.IWCloud.db.deleteCapsule(cap.id);
  } catch (e) { errors.push('设置/胶囊失败: ' + e.message); }

  // 9) 退出登录 → 会话清空 → 匿名查询/模型被拒
  try {
    var so = await w.IWCloud.auth.signOut();
    var gs = await w.IWCloud.auth.getSession();
    var after = gs && (gs.data && (gs.data.session || gs.data));
    var afterUser = after && after.user;
    log('9. 退出登录：signOut error=' + (so && so.error ? JSON.stringify(so.error).slice(0, 80) : 'null') + '，退出后 getSession 用户=' + (afterUser ? '仍有(异常)' : '无(正常)'));
    if (afterUser) errors.push('退出后仍有会话');
    var anonList = await w.IWCloud.db.listProjects();
    var llmErr = '';
    try { await w.IWCloud.llm.complete({ model: 'auto', system: 'x', user: 'hi' }); } catch (e) { llmErr = (e && (e.code || e.message)) || 'error'; }
    log('   退出后匿名查询：listProjects 返回 ' + (Array.isArray(anonList) ? anonList.length + ' 条' : JSON.stringify(anonList).slice(0, 80)) + '；匿名模型调用：' + (llmErr ? '被拒（' + llmErr + '）' : '未被拒(异常)'));
    if (Array.isArray(anonList) && anonList.length) errors.push('退出后仍能读到数据');
    if (!llmErr) errors.push('退出后仍能调用模型');
  } catch (e) { errors.push('退出登录失败: ' + e.message); }

  errors = errors.filter(function (e) { return !/ResizeObserver/.test(e); });
  log('== 验收摘要 ==');
  log('项目 id: ' + projId);
  log('JS 错误/未处理拒绝: ' + (errors.length ? errors.join(' | ') : '0'));
  log('结论: ' + (errors.length === 0 && !!replyText && projId != null ? '通过' : '存在未通过项，见上'));
  try { w.close(); } catch (e) { /* ignore */ }
  return { ok: errors.length === 0 && !!replyText && projId != null, projId: projId };
}

/* ------------------------------------------------------------------ cleanup */
async function cmdCleanup(pid) {
  var sess = readJson(SESSION_FILE);
  if (!sess) die('没有本地会话，请先 login');
  var r = await cloud('GET', '/.cloud/database/rest/projects?id=eq.' + encodeURIComponent(pid) + '&select=id,title', undefined, sess.accessToken);
  if (r.status !== 200) die('读取项目失败 HTTP ' + r.status + ' :: ' + JSON.stringify(r.data).slice(0, 200));
  var row = Array.isArray(r.data) ? r.data[0] : null;
  if (!row) die('未找到项目 ' + pid + '（可能已被清理或不属于当前账号）');
  for (var table of ['sources', 'documents', 'chat_messages']) {
    var d = await cloud('DELETE', '/.cloud/database/rest/' + table + '?project_id=eq.' + encodeURIComponent(pid), undefined, sess.accessToken);
    log('清理 ' + table + ' HTTP ' + d.status);
  }
  var dd = await cloud('DELETE', '/.cloud/database/rest/projects?id=eq.' + encodeURIComponent(pid), undefined, sess.accessToken);
  log('删除项目 HTTP ' + dd.status);
}

(async function () {
  var a = process.argv.slice(2);
  try {
    if (a[0] === 'send') return await cmdSend(a[1]);
    if (a[0] === 'login') return await cmdLogin(a[1], a[2]);
    if (a[0] === 'cleanup') return await cmdCleanup(a[1]);
    console.log('用法: send <邮箱|手机号> | login <邮箱|手机号> <验证码> | cleanup <项目id>');
  } catch (e) { die(e && e.stack || String(e)); }
})();
