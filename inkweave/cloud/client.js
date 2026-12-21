/* ==========================================================================
   InkWeave 合笔 · 云服务接入层（WorkBuddy Cloud Service）
   - 运行时用 window.publicConfig 初始化 SDK（由服务端 /public-config.js 注入，源自云服务 publicConfig）
   - 本地单机运行时没有 publicConfig 时，所有云端功能按「未开通 / 不可用」处理并给出明确提示，
     自动退回本机的 mock 生成，不做任何假装落库的事。
   - 这里只放认证、数据库、对象存储、LLM 的薄封装；业务页面通过 window.IWCloud 使用。
   ========================================================================== */
(function (global) {
  'use strict';

  function getConfig() {
    var pc = global.publicConfig || null;
    if (!pc || !pc.endpoint || !pc.publishableKey) return null;
    return pc;
  }
  function sdkFactory() {
    return global.WorkBuddyCloud && typeof global.WorkBuddyCloud.createWorkBuddyCloud === 'function'
      ? global.WorkBuddyCloud.createWorkBuddyCloud : null;
  }
  function available() {
    return !!(getConfig() && sdkFactory());
  }

  var _cloud = null;
  function cloud() {
    if (_cloud) return _cloud;
    var pc = getConfig(); var factory = sdkFactory();
    if (!pc || !factory) return null;
    // 只从 publicConfig 取 endpoint / publishableKey / oauthRelayBaseUrl，不硬编码、不从 location 或环境变量推导
    _cloud = factory({
      endpoint: pc.endpoint,
      oauthRelayBaseUrl: pc.oauthRelayBaseUrl,
      publishableKey: pc.publishableKey,
    });
    return _cloud;
  }

  function errMsg(err, fallback) {
    if (!err) return fallback || '操作失败，请稍后重试';
    if (typeof err === 'string') return err;
    return err.message || (err.error && err.error.message) || fallback || '操作失败，请稍后重试';
  }

  /* ------------------------------------------------------------------ 认证 */
  var auth = {
    available: available,
    async getSession() {
      var c = cloud(); if (!c) return { data: null, error: { message: '云服务未连接' } };
      try { return await c.auth.getSession(); } catch (e) { return { data: null, error: { message: errMsg(e) } }; }
    },
    async getUser() {
      var c = cloud(); if (!c) return { data: null, error: { message: '云服务未连接' } };
      try { return await c.auth.getUser(); } catch (e) { return { data: null, error: { message: errMsg(e) } }; }
    },
    async sendOtp(identifier) {
      var c = cloud(); if (!c) return { data: null, error: { message: '云服务未连接' } };
      try { return await c.auth.sendOtp(identifier); } catch (e) { return { data: null, error: { message: errMsg(e) } }; }
    },
    async verifyOtp(payload) {
      var c = cloud(); if (!c) return { data: null, error: { message: '云服务未连接' } };
      try { return await c.auth.verifyOtp(payload); } catch (e) { return { data: null, error: { message: errMsg(e) } }; }
    },
    async signOut() {
      var c = cloud(); if (!c) return { data: null, error: null };
      try { return await c.auth.signOut(); } catch (e) { return { data: null, error: { message: errMsg(e) } }; }
    },
    onChange(cb) {
      var c = cloud(); if (!c || !c.auth.onAuthStateChange) return function () {};
      try { return c.auth.onAuthStateChange(function (event, session) { cb(event, session); }); } catch (e) { return function () {}; }
    },
    /** 启动第三方登录（WorkBuddy 账号 / 微信）。必须同标签页跳转，才能带上本地的 PKCE 校验串。 */
    async startOAuth(provider) {
      var c = cloud(); if (!c) return { error: '云服务未连接' };
      var back = new URL(global.location.href);
      back.pathname = '/';
      ['code', 'state', 'provider', 'error', 'error_description'].forEach(function (k) { back.searchParams.delete(k); });
      try {
        var res = await c.auth.signInWithOAuth({ provider: provider, redirectTo: back.toString() });
        if (res.error) return { error: errMsg(res.error) };
        global.location.assign(res.data.url);
        return { ok: true };
      } catch (e) { return { error: errMsg(e) }; }
    },
    /**
     * 启动时的回调分派：有 code/error 时按 provider 只调用一个回调处理函数；普通访问返回 null 表示走正常会话恢复。
     */
    async handleCallback() {
      var c = cloud(); if (!c) return null;
      var url = new URL(global.location.href);
      var hasCode = url.searchParams.has('code'); var hasErr = url.searchParams.has('error');
      if (!hasCode && !hasErr) return null;
      var provider = url.searchParams.get('provider');
      if (provider !== 'workbuddy' && provider !== 'wechat') {
        return { error: '授权回调缺少有效的登录方式，请重新登录。' };
      }
      // 若页面没有 provider 参数但有 code，则按 state 存在与否猜测无意义 —— 必须由平台 Relay 带上 provider
      var fn = provider === 'workbuddy' ? c.auth.handleWorkBuddyCallback : c.auth.handleWechatWebCallback;
      if (typeof fn !== 'function') return { error: '当前 SDK 版本不支持该登录方式，请刷新页面或稍后再试。' };
      try {
        var res = await fn.call(c.auth);
        if (res.error) return { error: errMsg(res.error) };
        // 登录成功或回调已被处理：清掉回调查询参数（保留业务参数）
        for (const k of ['code', 'state', 'provider', 'error', 'error_description']) url.searchParams.delete(k);
        global.history.replaceState(null, '', url.pathname + url.search + url.hash);
        return { session: res.data || null };
      } catch (e) { return { error: errMsg(e) }; }
    },
  };

  /* ------------------------------------------------------------------ 数据表 */
  function db() { var c = cloud(); return c ? c.database : null; }
  function unwrap(res) {
    if (res && res.error) { var e = new Error(errMsg(res.error)); e.pgCode = res.error.code; throw e; }
    return res ? res.data : null;
  }

  async function dbGetSettings(ownerId) {
    var res = await db().from('settings').select('*').eq('owner_id', ownerId).maybeSingle();
    if (res.error) return null;
    return res.data || null;
  }

  var store = {
    async listProjects() {
      var data = unwrap(await db().from('projects').select('*').order('updated_at', { ascending: false }));
      return data || [];
    },
    async getProject(id) {
      var res = await db().from('projects').select('*').eq('id', id).maybeSingle();
      if (res.error) throw new Error(errMsg(res.error));
      return res.data || null;
    },
    async createProject(payload) {
      var rows = unwrap(await db().from('projects').insert(payload).select());
      return (rows && rows[0]) || null;
    },
    async updateProject(id, payload) {
      var rows = unwrap(await db().from('projects').update(payload).eq('id', id).select());
      return (rows && rows[0]) || null;
    },
    async deleteProject(id) {
      // 先取文档与来源 id（级联删除由外键完成；这里显式删一次更稳妥）
      await db().from('documents').delete().eq('project_id', id);
      await db().from('sources').delete().eq('project_id', id);
      var rows = unwrap(await db().from('projects').delete().eq('id', id).select());
      return Array.isArray(rows) ? rows.length : 0;
    },
    async listSources(projectId) {
      var data = unwrap(await db().from('sources').select('*').eq('project_id', projectId).order('created_at', { ascending: true }));
      return data || [];
    },
    async addSource(payload) {
      var rows = unwrap(await db().from('sources').insert(payload).select());
      return (rows && rows[0]) || null;
    },
    async deleteSource(id) {
      var rows = unwrap(await db().from('sources').delete().eq('id', id).select());
      return Array.isArray(rows) ? rows.length : 0;
    },
    async listDocuments(projectId, kind) {
      var q = db().from('documents').select('*').eq('project_id', projectId);
      if (kind) q = q.eq('kind', kind);
      var data = unwrap(await q.order('version', { ascending: false }).order('created_at', { ascending: false }));
      return data || [];
    },
    async addDocument(payload) {
      var rows = unwrap(await db().from('documents').insert(payload).select());
      return (rows && rows[0]) || null;
    },
    async updateDocument(id, payload) {
      var rows = unwrap(await db().from('documents').update(payload).eq('id', id).select());
      return (rows && rows[0]) || null;
    },
    async deleteDocument(id) {
      var rows = unwrap(await db().from('documents').delete().eq('id', id).select());
      return Array.isArray(rows) ? rows.length : 0;
    },
    async getSettings(ownerId) {
      return dbGetSettings(ownerId);
    },
    async saveSettings(ownerId, ownerName, prefs) {
      // 先查再 upsert（settings.owner_id 唯一）
      var existing = await dbGetSettings(ownerId);
      var payload = { prefs: prefs, owner_name: ownerName || null };
      if (existing) {
        var rows = unwrap(await db().from('settings').update(payload).eq('id', existing.id).select());
        return (rows && rows[0]) || null;
      }
      var rows2 = unwrap(await db().from('settings').insert(payload).select());
      return (rows2 && rows2[0]) || null;
    },
    async listCapsules(ownerId) {
      var data = unwrap(await db().from('timecapsules').select('*').eq('owner_id', ownerId).order('created_at', { ascending: false }));
      return data || [];
    },
    async addCapsule(payload) {
      var rows = unwrap(await db().from('timecapsules').insert(payload).select());
      return (rows && rows[0]) || null;
    },
    async deleteCapsule(id) {
      var rows = unwrap(await db().from('timecapsules').delete().eq('id', id).select());
      return Array.isArray(rows) ? rows.length : 0;
    },
    async listChat(projectId, ownerId, limit) {
      var q = db().from('chat_messages').select('*').eq('owner_id', ownerId);
      if (projectId) q = q.eq('project_id', projectId);
      var data = unwrap(await q.order('created_at', { ascending: true }).limit(limit || 60));
      return data || [];
    },
    async addChat(payload) {
      var rows = unwrap(await db().from('chat_messages').insert(payload).select());
      return (rows && rows[0]) || null;
    },
    async clearChat(projectId, ownerId) {
      await db().from('chat_messages').delete().eq('owner_id', ownerId).eq('project_id', projectId);
    },
  };

  /* ------------------------------------------------------------------ 文件存储 */
  var storage = {
    /** 上传项目资料附件到用户私有目录 users/<uid>/sources/…，返回可长期使用的私有路径 */
    async uploadSource(uid, projectId, file) {
      var c = cloud(); if (!c) throw new Error('云服务未连接');
      var ext = (file.name && file.name.includes('.') ? file.name.split('.').pop().toLowerCase() : 'bin');
      if (!/^[a-z0-9]{1,8}$/.test(ext)) ext = 'bin';
      var path = c.storage.userPath(uid, 'sources/' + projectId + '/' + Date.now() + '-' + Math.random().toString(36).slice(2, 8) + '.' + ext);
      var res = await c.storage.upload(path, file, { contentType: file.type || 'application/octet-stream', upsert: false });
      if (res.error) throw new Error(errMsg(res.error));
      return path;
    },
    async signedUrl(path, ttl) {
      var c = cloud(); if (!c) throw new Error('云服务未连接');
      var res = await c.storage.createSignedUrl(path, ttl || 600);
      if (res.error) throw new Error(errMsg(res.error));
      return (res.data && (res.data.url || res.data.signedUrl || res.data)) || '';
    },
    async download(path) {
      var c = cloud(); if (!c) throw new Error('云服务未连接');
      var res = await c.storage.download(path);
      if (res && res.error) throw new Error(errMsg(res.error));
      return res;
    },
  };

  /* ------------------------------------------------------------------ 免密钥大模型 */
  var llm = {
    async models() {
      var c = cloud(); if (!c) return [];
      try {
        var list = await c.llm.models.list();
        return (list || []).filter(function (m) { return m && m.disabled !== true && m.enabled !== false; });
      } catch (e) { return []; }
    },
    /**
     * 流式问答：逐段回调 onDelta(textChunk)，完成后返回 { text, usage }。
     * opts: { model, system, user, temperature, history?, signal? }
     * 支持 AbortSignal：中止时抛出 name==='AbortError' 的错误。
     */
    async stream(opts, onDelta) {
      var c = cloud(); if (!c) { var e = new Error('云服务未连接'); e.code = 'cloud_unavailable'; throw e; }
      opts = opts || {};
      var signal = opts.signal || null;
      if (signal && signal.aborted) { var ae = new Error('已停止'); ae.name = 'AbortError'; throw ae; }
      var messages = [{ role: 'system', content: opts.system || '你是一个严谨、克制的中文写作助手。只输出被要求的内容。' }];
      (opts.history || []).forEach(function (m) { if (m && (m.role === 'user' || m.role === 'assistant') && m.content) messages.push({ role: m.role, content: String(m.content) }); });
      messages.push({ role: 'user', content: String(opts.user || '') });
      var text = ''; var usage = null;
      var modelId = opts.model && opts.model !== 'auto' ? opts.model : 'auto';
      var args = { model: modelId, messages: messages, stream: true, stream_options: { include_usage: true } };
      if (typeof opts.temperature === 'number') args.temperature = opts.temperature;
      if (signal) args.signal = signal;
      try {
        for await (const chunk of c.llm.chat.completions.create(args)) {
          if (signal && signal.aborted) { var ab = new Error('已停止'); ab.name = 'AbortError'; throw ab; }
          var delta = chunk && chunk.choices && chunk.choices[0] && chunk.choices[0].delta;
          if (delta && delta.content) {
            text += delta.content;
            if (typeof onDelta === 'function') { try { onDelta(delta.content); } catch (cbErr) { /* 渲染回调异常不影响取流 */ } }
          }
          if (chunk && chunk.usage) usage = chunk.usage;
        }
      } catch (err) {
        if (err && err.name === 'AbortError') throw err;
        var eout = new Error(errMsg(err, '模型调用失败'));
        eout.code = (err && (err.code || (err.error && err.error.code))) || 'llm_error';
        eout.requestId = err && err.requestId;
        throw eout;
      }
      return { text: text.trim(), usage: usage };
    },
    /** 一次性问答（内部走 stream，累积全文后返回）。 */
    async complete(opts) {
      return llm.stream(opts);
    },
  };

  /** 把 llm 错误翻译成用户能看懂的提示与下一步动作 */
  function llmErrorInfo(err) {
    var code = (err && err.code) || '';
    if (code === 'login_required' || /未登录|login/i.test(code)) return { title: '需要登录后才能调用 AI', action: 'login', message: '云端模型仅向已登录用户开放。请先登录再试。' };
    if (code === 'capability_disabled') return { title: 'AI 能力未开启', action: 'none', message: '应用尚未开启云端大模型能力，请联系应用管理员在建控台启用。' };
    if (code === 'model_not_granted') return { title: '模型未授权', action: 'none', message: '所选模型未对本应用开放，请换一个模型后重试。' };
    if (code === 'quota_rate_limited') return { title: '调用太频繁', action: 'retry', message: '当前请求过多，请稍等片刻再试。' };
    if (/^quota_/.test(code)) return { title: '额度已用尽', action: 'none', message: '应用的大模型额度不足，请联系管理员处理。' };
    if (/^gateway_|^model_/.test(code)) return { title: '模型服务暂时不可用', action: 'retry', message: '模型服务暂时不可用，请稍后重试。' };
    if (/^request_/.test(code)) return { title: '请求参数有误', action: 'none', message: '请求未被模型接受，请调整内容后重试。' };
    if (/^auth_/.test(code)) return { title: '应用凭证校验失败', action: 'none', message: '应用凭证校验失败，请联系应用管理员。' };
    if (code === 'cloud_unavailable') return { title: '云服务未连接', action: 'none', message: '当前版本未连接云服务，AI 功能不可用。' };
    return { title: 'AI 调用失败', action: 'retry', message: errMsg(err, '请稍后重试') };
  }

  global.IWCloud = {
    available: available,
    config: getConfig,
    client: cloud,
    auth: auth,
    db: store,
    storage: storage,
    llm: llm,
    llmErrorInfo: llmErrorInfo,
    errMsg: errMsg,
  };
})(window);
