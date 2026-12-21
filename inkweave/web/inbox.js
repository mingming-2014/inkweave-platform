/* ==========================================================================
   InkWeave 合笔 · 小说工坊 3.1 —— 收纳台 / 导出与备份（原生 JS，无构建）
   灵感从哪儿来：随手记 / 浏览器剪藏 / 文件 / 图片 / 笔记软件 / 手机与社区
   - 所有导入都在浏览器本机解析（TXT/MD/HTML/JSON/CSV/DOCX），再写入用户私有云表 sources
   - 图片与长文原件放云端私有存储；卡片用短期签名地址显示
   - 成书导出：Markdown / 纯文本 / HTML / Word(.docx) / 整书备份(.json) / 系统分享
   ========================================================================== */
'use strict';

var INBOX_CHANNELS = [
  { id: 'note', label: '随手记', sub: '自己输入', icon: '✎', color: '#6a4c8c',
    desc: '一句话念头、人物小传、听来的一句方言、梦里的场景。想到就写，标题留空会自动从正文提。', go: '写一条 →' },
  { id: 'clip', label: '浏览器剪藏', sub: '网页 / 公众号 / 论坛', icon: '✂', color: '#3b5675',
    desc: '把看到的文章、帖子、评论贴进来；也可以把「收藏到合笔」拖到书签栏，在任意网页一键剪藏标题、链接和选中段落。', go: '剪藏一条 →' },
  { id: 'file', label: '上传文件', sub: 'TXT / MD / HTML / JSON / CSV / DOCX', icon: '▤', color: '#443d33',
    desc: '拖进文件或一次选多个：纯文本、Markdown、网页、JSON、CSV 表格、Word .docx 都在本机解析成素材卡，每条都有标题与摘要。', go: '选择文件 →' },
  { id: 'notes', label: '笔记软件', sub: 'Obsidian / Notion / Flomo / 印象笔记', icon: '▦', color: '#9a6518',
    desc: '不用绑定账号：把笔记导出的 Markdown、HTML、CSV 或整个笔记文件夹（如 Obsidian vault）拖进来，自动拆成一条条灵感。', go: '导入笔记 →' },
  { id: 'image', label: '图片', sub: '截图 / 照片 / 聊天里的图', icon: '▣', color: '#2f6b5c',
    desc: '街景、老照片、手绘地图、聊天截图都可以收。图片存到你的云端私有目录，卡片上直接看缩略图，可补一句画面说明。', go: '添加图片 →' },
  { id: 'mobile', label: '手机 · 社区', sub: '手机速记 / 朋友群聊 / 社区帖子', icon: '☏', color: '#b0392a',
    desc: '把手机备忘录、朋友在群里讲的故事、社区帖子的内容粘贴进来，记下谁说的、在哪儿看到的；同一账号在手机浏览器也能打开本页。', go: '收一条 →' }
];

function inboxChannelMeta(id) {
  var l = INBOX_CHANNELS.filter(function (c) { return c.id === id; })[0];
  return l || { id: id, label: id, icon: '·', color: '#7c7465' };
}
function inboxSelect(id, pairs, selected) {
  return '<select class="select" id="' + id + '">' + pairs.map(function (p) {
    return '<option value="' + esc(p[0]) + '"' + (String(p[0]) === String(selected) ? ' selected' : '') + '>' + esc(p[1]) + '</option>';
  }).join('') + '</select>';
}
var INBOX_PRIVACY = [['green', '公开（可给模型与成书引用）'], ['amber', '内部（可给模型，不公开）'], ['red', '保密（不交给模型）']];
var INBOX_RIGHTS = [['inspiration-only', '仅作灵感（不可当事实引用）'], ['cite-only', '仅引用（短引）'], ['licensed', '已获授权'], ['public-domain', '公有领域'], ['open-license', '开放许可'], ['forbidden', '禁用（不进正文）']];
var INBOX_CRED = [['5', 'C5 最高'], ['4', 'C4 高'], ['3', 'C3 中'], ['2', 'C2 中低'], ['1', 'C1 低']];
var INBOX_TYPES = Object.keys(TYPE_LABEL).map(function (k) { return [k, TYPE_LABEL[k]]; });

function inboxProjectField(pid, id) {
  if (!S.projects || S.projects.length <= 1) return '';
  return '<div class="ib-pick-proj"><span>收进书稿</span><select class="select" id="' + id + '">' +
    S.projects.map(function (p) { return '<option value="' + esc(p.id) + '"' + (String(p.id) === String(pid) ? ' selected' : '') + '>' + esc(p.title || '未命名新书') + '</option>'; }).join('') +
    '</select><span>收进来的会出现在那本书的「采风·资料」里</span></div>';
}
function inboxPidFromModal(m, id) {
  var el = $('#' + id, m);
  if (el && el.value) return String(el.value);
  if (S.inboxPid && S.projects.some(function (p) { return String(p.id) === String(S.inboxPid); })) return String(S.inboxPid);
  if (S.projects && S.projects.length) return String(S.projects[0].id);
  return '';
}
function inboxBookTitle(pid) {
  var p = (S.projects || []).filter(function (x) { return String(x.id) === String(pid); })[0];
  return p ? (p.title || '未命名新书') : '书稿';
}
function inboxNormTags(v) {
  if (!v) return [];
  var arr = Array.isArray(v) ? v : String(v).split(/[,，、\s#]+/);
  var out = [];
  arr.forEach(function (x) { x = String(x || '').trim().replace(/^#/, ''); if (x && out.indexOf(x) < 0) out.push(x); });
  return out;
}
function inboxAutoTitle(text, fallback) {
  var t = String(text || '').replace(/\s+/g, ' ').trim();
  if (!t) return fallback || '未命名灵感';
  return t.length > 26 ? t.slice(0, 26) + '…' : t;
}

/* ------------------------------------------------------------------ 写入 sources */
async function inboxAddSource(pid, data) {
  var t = data.meta || {};
  var payload = {
    project_id: pid,
    card_id: data.card_id || ((data.channel || 'note') + '-' + Date.now().toString(36) + '-' + uid()),
    source_type: data.source_type || 'other',
    title: String(data.title || '未命名灵感').slice(0, 140),
    creator: data.creator || null, year: data.year || null, publisher: data.publisher || null, locator: data.locator || null,
    url: safeHref(data.url) || null,
    quote: data.quote ? String(data.quote).slice(0, 400) : null,
    summary: String(data.summary || '').slice(0, 12000),
    credibility: Math.max(1, Math.min(5, parseInt(data.credibility, 10) || 3)),
    rights: data.rights || 'inspiration-only',
    privacy: data.privacy || 'amber',
    origin: 'inbox:' + (data.channel || 'note'),
    tags_json: Object.assign({ tags: data.tags || [], need_verify: !!data.need_verify, imported_at: new Date().toISOString() }, t)
  };
  return await IWCloud.db.addSource(payload);
}
async function loadInboxSources(pid) {
  var list = await IWCloud.db.listSources(pid);
  return (list || []).map(function (x) {
    var t = x.tags_json;
    if (typeof t === 'string') { try { t = JSON.parse(t); } catch (e) { t = {}; } }
    x.tags_json = (t && typeof t === 'object') ? t : {};
    return x;
  }).sort(function (a, b) { return String(b.created_at || '').localeCompare(String(a.created_at || '')) || ((Number(b.id) || 0) - (Number(a.id) || 0)); });
}
async function reloadInbox(pid) {
  pid = String(pid || S.inboxPid || '');
  if (!pid) return;
  try {
    var list = await loadInboxSources(pid);
    if (String(S.inboxPid) === pid) { S.inboxSources = list; paintInboxList(); }
  } catch (e) { toast('刷新收纳台失败：' + IWCloud.errMsg(e), 'bad'); }
}
async function afterInboxSave(pid) {
  pid = String(pid || '');
  if (!pid) return;
  S.inboxPid = pid;
  var cur = (location.hash || '').replace(/^#\//, '').split('/')[0] || '';
  if (cur === 'inbox') await reloadInbox(pid);
  if (String(S.pid) === pid) {
    try { S.sources = await loadInboxSources(pid); } catch (e) { /* 下次进入项目会重新加载 */ }
  }
}

/* ------------------------------------------------------------------ 收纳台页面 */
function bookmarkletHref() {
  var base = location.origin + location.pathname;
  return "javascript:(function(){var t=document.title||'',u=location.href,s='';try{s=(window.getSelection&&String(window.getSelection()))||''}catch(e){}if(!s){var m=document.querySelector('meta[name=\"description\"],meta[property=\"og:description\"]');s=(m&&m.content)||''}window.open('" + base + "#/clip?title='+encodeURIComponent(t)+'&url='+encodeURIComponent(u)+'&text='+encodeURIComponent(String(s).slice(0,1500)),'_blank')})()";
}
function renderInbox() {
  var view = $('#view'); if (!view) return; view.className = '';
  var tt = $('#top-title'); if (tt) tt.textContent = pageTitle('inbox');
  var crumb = $('#crumb'); if (crumb) crumb.innerHTML = '';
  $$('.nav-item[data-nav]').forEach(function (b) { b.classList.toggle('on', b.dataset.nav === 'inbox'); });

  if (!S.projects || !S.projects.length) {
    view.innerHTML = '<div class="page-head"><div><h2>收纳台</h2><div class="sub" style="margin-top:6px">把散落各处的灵感收进一本书里：笔记软件、手机速记、朋友社区、浏览器剪藏、自己的文件与图片。</div></div></div>' +
      '<div class="card"><div class="empty"><div class="big">纳</div><div class="t">先有一本书，才有地方收灵感</div><div class="d">开一本新书（哪怕还没想好写什么），收纳台就会把每一条灵感归档到它的「采风·资料」里，写的时候直接取用。已有备份也可以先恢复。</div>' +
      '<div class="mt16 flex gap8" style="justify-content:center;flex-wrap:wrap"><button class="btn primary" id="ib-newbook">＋ 开一本新书</button><button class="btn" id="ib-restore-empty">⇪ 从备份恢复</button></div></div></div>';
    var nb = $('#ib-newbook'); if (nb) nb.onclick = function () { newBookDialog(); };
    var re = $('#ib-restore-empty'); if (re) re.onclick = function () { openRestoreBackup(); };
    return;
  }
  if (!S.inboxPid || !S.projects.some(function (p) { return String(p.id) === String(S.inboxPid); })) {
    S.inboxPid = (S.pid && S.projects.some(function (p) { return String(p.id) === String(S.pid); })) ? S.pid : S.projects[0].id;
  }
  var pid = String(S.inboxPid);
  var projOpts = S.projects.map(function (p) { return '<option value="' + esc(p.id) + '"' + (String(p.id) === pid ? ' selected' : '') + '>' + esc(p.title || '未命名新书') + (p.words ? '（' + fmtNum(p.words) + ' 字）' : '') + '</option>'; }).join('');
  var tiles = INBOX_CHANNELS.map(function (c) {
    return '<button class="ib-tile" type="button" data-ib-ch="' + c.id + '">' +
      '<div class="it-top"><span class="it-ic" style="background:' + c.color + '">' + c.icon + '</span><div><h4>' + esc(c.label) + '</h4><div class="it-sub">' + esc(c.sub) + '</div></div></div>' +
      '<p>' + esc(c.desc) + '</p><span class="it-go">' + esc(c.go) + '</span></button>';
  }).join('');
  view.innerHTML =
    '<div class="page-head"><div><h2>收纳台</h2><div class="sub" style="margin-top:6px">把散落各处的灵感收进一本书里。这里不是孤立的资料夹：每一条都会直接成为编辑部的采风素材，写进后续的选题、灵感与正文。</div></div>' +
      '<div class="actions"><span class="ib-pick-proj" style="margin:0"><span>当前书稿</span><select class="select" id="ib-project">' + projOpts + '</select></span>' +
      '<button class="btn sm" id="ib-export-csv" title="把当前书稿的所有资料导出为 CSV">导出素材清单</button></div></div>' +
    '<section class="ib-hero"><h3>灵感从哪儿来，都能接进来</h3>' +
      '<p>不用把想法先抄进别处：自己的随手记、手机里的备忘录、朋友在社区里讲的故事、浏览器里看到的文章、笔记软件导出的文件、相册里的截图，都能在这里收成带出处的素材卡。标好隐私与权利——标「保密」的内容不会交给模型，标「仅灵感」的内容不会被当事实引用。</p>' +
      '<div class="ib-flow"><span class="fl">笔记软件</span><span class="arr">→</span><span class="fl">手机 / 社区</span><span class="arr">→</span><span class="fl">浏览器剪藏</span><span class="arr">→</span><span class="fl">文件 / 图片</span><span class="arr">→</span><span class="fl" style="background:var(--red-soft);border-color:var(--red-line);color:var(--red-deep)">收纳台 · 素材卡</span><span class="arr">→</span><span class="fl">编辑部选题 · 灵感 · 正文</span></div>' +
      '<div class="ib-tools"><a class="btn sm" id="ib-bm" href="' + esc(bookmarkletHref()) + '" title="按住拖到浏览器书签栏">🖇 收藏到合笔（拖到书签栏）</a>' +
        '<button class="btn sm" id="ib-copy-link" type="button">复制速记链接</button><button class="btn ghost sm" id="ib-help" type="button">接入说明 / 怎么从笔记软件导出</button>' +
        '<span class="ib-hint">书签小工具在任意网页点一下，就会带着标题、链接和选中文字打开剪藏面板。</span></div></section>' +
    '<div class="ib-grid">' + tiles + '</div>' +
    '<div class="ib-list-head"><h2>已收纳的灵感</h2><span class="sub" id="ib-stats">正在读取…</span>' +
      '<div class="ib-filters" id="ib-filters"></div><input class="ib-search" id="ib-search" type="search" placeholder="搜标题、内容、标签…" value="' + esc(S.inboxQuery || '') + '"></div>' +
    '<div id="ib-list"><div class="small muted" style="padding:12px 4px">正在翻收纳箱…</div></div>';

  $('#ib-project').onchange = function () { S.inboxPid = this.value; S.inboxChannel = 'all'; S.inboxQuery = ''; renderInbox(); };
  var csvB = $('#ib-export-csv'); if (csvB) csvB.onclick = function () { exportSourcesCsv(pid); };
  $$('.ib-tile', view).forEach(function (b) { b.onclick = function () { openInboxChannel(b.dataset.ibCh, pid); }; });
  var copyB = $('#ib-copy-link'); if (copyB) copyB.onclick = function () {
    var url = location.origin + location.pathname + '#/inbox';
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(url).then(function () { toast('速记链接已复制：在手机上打开同一账号即可继续收灵感', 'ok', 3600); }, function () { toast('复制失败，请手动复制地址栏链接：' + url, '', 5000); });
    else toast('请手动复制：' + url, '', 5000);
  };
  var helpB = $('#ib-help'); if (helpB) helpB.onclick = openInboxHelp;
  $('#ib-filters').addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('[data-ib-filter]') : null; if (!b) return;
    S.inboxChannel = b.dataset.ibFilter; paintInboxList();
  });
  var searchEl = $('#ib-search');
  if (searchEl) searchEl.addEventListener('input', function () { S.inboxQuery = searchEl.value || ''; paintInboxList(); });
  loadInboxSources(pid).then(function (list) {
    if (String(S.inboxPid) !== pid) return;
    S.inboxSources = list; paintInboxList();
  }).catch(function (e) {
    var el = $('#ib-list'); if (el) el.innerHTML = '<div class="alert bad"><span class="ic">!</span><span>读取收纳箱失败：' + esc(IWCloud.errMsg(e)) + '</span></div>';
  });
}

function paintInboxList() {
  var pid = String(S.inboxPid || '');
  var all = S.inboxSources || [];
  var counts = {}; all.forEach(function (s) { var c = sourceChannel(s); counts[c] = (counts[c] || 0) + 1; });
  var listEl = $('#ib-list'); if (!listEl) return;
  var order = ['note', 'clip', 'file', 'image', 'notes', 'mobile', 'scout', 'manual'];
  var fHtml = '<button class="chip ' + (S.inboxChannel === 'all' ? 'on' : '') + '" data-ib-filter="all">全部 <span class="n">' + all.length + '</span></button>' +
    order.filter(function (c) { return counts[c]; }).map(function (c) {
      var m = CHANNEL_META[c] || CHANNEL_META.manual;
      return '<button class="chip ' + (S.inboxChannel === c ? 'on' : '') + '" data-ib-filter="' + c + '">' + esc(m.label) + ' <span class="n">' + counts[c] + '</span></button>';
    }).join('');
  var fEl = $('#ib-filters'); if (fEl) fEl.innerHTML = fHtml;
  var imgCount = 0, fileCount = 0, clipCount = 0;
  all.forEach(function (s) { var t = sourceMeta(s); if (t.file) { if (/^image\//i.test(String(t.file.mime || ''))) imgCount++; else fileCount++; } if (sourceChannel(s) === 'clip' || s.url) clipCount++; });
  var st = $('#ib-stats'); if (st) st.innerHTML = '共 ' + all.length + ' 条 · 图片 ' + imgCount + ' · 文件 ' + fileCount + ' · 带链接 ' + clipCount + ' · 收进《' + esc(inboxBookTitle(pid)) + '》';

  var ch = S.inboxChannel || 'all'; var q = String(S.inboxQuery || '').trim().toLowerCase();
  var list = all.filter(function (s) {
    if (ch !== 'all' && sourceChannel(s) !== ch) return false;
    if (!q) return true;
    var t = sourceMeta(s); var hay = [s.title, s.summary, s.quote, s.creator, s.url, (t.tags || []).join(' '), (CHANNEL_META[sourceChannel(s)] || {}).label].join(' ').toLowerCase();
    return hay.indexOf(q) >= 0;
  });
  if (!list.length) {
    listEl.innerHTML = '<div class="ib-empty"><b>' + (all.length ? '没有符合条件的灵感' : '收纳箱还空着') + '</b>' +
      (all.length ? '换个筛选或搜索词试试。' : '从上面的六个入口收第一条吧：一句话想法、一条剪藏、一张截图，或者导入你的笔记文件夹。') + '</div>';
    return;
  }
  listEl.innerHTML = '<div class="src-list">' + list.map(function (s, i) { return sourceCardHtml(s, i); }).join('') + '</div>';
  bindSourceActions(listEl, list, {
    canDelete: function () { return true; },
    afterDelete: async function () { await reloadInbox(pid); }
  });
}

function openInboxChannel(ch, pid) {
  if (ch === 'note' || ch === 'mobile') openInboxNoteModal(ch, { pid: pid });
  else if (ch === 'clip') openInboxClipModal({ pid: pid });
  else openInboxFileModal(ch, { pid: pid });
}
function openInboxHelp() {
  openModal({
    title: '怎么把外面的灵感接进来', size: 'wide',
    body:
      '<div class="ib-steps">' +
        '<li><b>笔记软件（Obsidian / Notion / Flomo / 印象笔记）</b>：不用绑定账号。Obsidian 直接选整个 vault 文件夹；Notion 导出 Markdown &amp; CSV 后把压缩包解压再选文件夹；Flomo 导出 CSV/HTML；印象笔记导出 HTML。进入「笔记软件」入口拖入即可。</li>' +
        '<li><b>手机 / 社区</b>：把手机备忘录、微信群聊、豆瓣/小红书/论坛帖子复制下来，进「手机·社区」粘贴，填上谁说的、在哪儿看到的。若部署在你能用手机访问的地址，同一账号打开「收纳台」即可直接速记。</li>' +
        '<li><b>浏览器</b>：把本页「收藏到合笔」按钮拖到书签栏。在任意网页点一下，会打开新标签页的剪藏面板，自动带入标题、链接和选中的文字；也可以在「浏览器剪藏」里直接贴 URL 与正文（整页 HTML 也能识别）。</li>' +
        '<li><b>文件</b>：支持 TXT / Markdown / HTML / JSON / CSV / DOCX；PDF 暂不能直接读取，请复制正文到「剪藏」。</li>' +
        '<li><b>图片</b>：拖入或 Ctrl/⌘+V 粘贴截图，图片存到你的云端私有目录；点卡片缩略图可放大看。</li>' +
        '<li><b>隐私与权利</b>：导入时可统一设置，默认是「内部 + 仅作灵感」。标「保密」的素材不会交给模型；标「禁用」的不会进正文。成书末尾会列「采风手记与素材致谢」。</li>' +
      '</div>' +
      '<div class="alert mt16"><span class="ic">✦</span><span>解析全部在浏览器本机完成，文件不会上传到第三方解析服务；只有收进素材卡的文本与原件存入你自己的云空间。</span></div>',
    footer: '<button class="btn" data-x="close2">知道了</button>',
    onMount: function (m, close) { $('[data-x="close2"]', m).onclick = close; }
  });
}

/* ------------------------------------------------------------------ 随手记 / 手机社区 */
function openInboxNoteModal(channel, opts) {
  opts = opts || {}; channel = channel === 'mobile' ? 'mobile' : 'note';
  if (!S.projects || !S.projects.length) { toast('先开一本新书，才有地方收灵感', ''); newBookDialog(); return; }
  var pid = String(opts.pid || S.inboxPid || S.projects[0].id);
  var pre = opts.prefill || {};
  var isMobile = channel === 'mobile';
  var body = inboxProjectField(pid, 'ibn-pid') +
    '<div class="row2"><div class="field"><label>标题（留空自动从正文第一句取）</label><input class="input" id="ibn-title" maxlength="120" placeholder="' + (isMobile ? '朋友讲的那个故事 / 帖子标题' : '一句话概括这条灵感') + '" value="' + esc(pre.title || '') + '"></div>' +
    '<div class="field"><label>' + (isMobile ? '谁说的 / 哪个社区' : '来源类型') + '</label>' +
      (isMobile ? '<input class="input" id="ibn-creator" maxlength="80" placeholder="如：老周 / 豆瓣小组 / 小红书" value="' + esc(pre.creator || '') + '">' : inboxSelect('ibn-type', INBOX_TYPES, pre.source_type || 'other')) + '</div></div>' +
    (isMobile ? '<div class="row2"><div class="field"><label>链接（可选）</label><input class="input" id="ibn-url" placeholder="https://…" value="' + esc(pre.url || '') + '"></div>' +
      '<div class="field"><label>在哪看到的</label><input class="input" id="ibn-locator" maxlength="80" placeholder="如：家族群 / 豆瓣小组 / 朋友饭桌" value="' + esc(pre.locator || '') + '"></div></div>' : '') +
    '<div class="field"><label>内容 *</label><textarea class="textarea" id="ibn-summary" rows="6" maxlength="12000" placeholder="' + (isMobile ? '把手机备忘录、群聊故事、社区帖子内容粘贴在这里…' : '想法、画面、人物原型、听来的细节、一句方言…越具体越好。') + '">' + esc(pre.summary || '') + '</textarea>' +
      '<div class="hint">这段文字会成为素材卡的摘要；' + (isMobile ? '标注来源比匿名转述更有用。' : '以后搜得到、编辑部写的时候也能取用。') + '</div></div>' +
    '<div class="row3"><div class="field"><label>隐私级别</label>' + inboxSelect('ibn-privacy', INBOX_PRIVACY, pre.privacy || 'amber') + '</div>' +
    '<div class="field"><label>权利</label>' + inboxSelect('ibn-rights', INBOX_RIGHTS, pre.rights || 'inspiration-only') + '</div>' +
    '<div class="field"><label>可信度</label>' + inboxSelect('ibn-cred', INBOX_CRED, String(pre.credibility || 3)) + '</div></div>' +
    '<div class="field"><label>标签（空格或逗号分开）</label><input class="input" id="ibn-tags" placeholder="如：地名 方言 人物原型" value="' + esc((pre.tags || []).join(' ')) + '">' +
      '<label class="checkline" style="margin-top:8px"><input type="checkbox" id="ibn-nv" ' + (pre.need_verify ? 'checked' : '') + '> 这条内容需要我之后再核实（会写进成书的「待核实事项」）</label></div>';
  openModal({
    title: isMobile ? '收一条手机 / 社区里的灵感' : '随手记一条灵感', size: 'wide', body: body,
    footer: '<button class="btn" data-x="cancel">取消</button><button class="btn primary" data-x="save">收进采风资料</button>',
    onMount: function (m, close) {
      $('[data-x="cancel"]', m).onclick = close;
      $('[data-x="save"]', m).onclick = async function () {
        var btn = $('[data-x="save"]', m);
        var summary = $('#ibn-summary', m).value.trim();
        if (!summary) { toast('先写点内容再收', 'bad'); return; }
        var title = $('#ibn-title', m).value.trim() || inboxAutoTitle(summary, isMobile ? '社区见闻' : '随手记');
        var targetPid = inboxPidFromModal(m, 'ibn-pid') || pid;
        var payload = {
          channel: channel, source_type: isMobile ? 'other' : $('#ibn-type', m).value,
          title: title, summary: summary,
          creator: isMobile ? ($('#ibn-creator', m).value.trim() || null) : null,
          locator: isMobile ? ($('#ibn-locator', m).value.trim() || null) : null,
          url: isMobile ? ($('#ibn-url', m).value.trim() || '') : '',
          tags: inboxNormTags($('#ibn-tags', m).value), need_verify: $('#ibn-nv', m).checked,
          privacy: $('#ibn-privacy', m).value, rights: $('#ibn-rights', m).value, credibility: $('#ibn-cred', m).value,
          meta: isMobile ? { app: $('#ibn-creator', m).value.trim() ? '手机 / 社区' : '手机速记' } : {}
        };
        if (btn.disabled) return; btn.disabled = true; btn.innerHTML = '<span class="spin"></span> 正在收…';
        markSaving('收纳灵感');
        try {
          await inboxAddSource(targetPid, payload);
          markSaved('收纳了一条' + (isMobile ? '手机/社区灵感' : '随手记'));
          close(); await afterInboxSave(targetPid);
          toast('已收进《' + inboxBookTitle(targetPid) + '》的采风资料', 'ok');
        } catch (e) { markSaveError('收纳灵感', e); btn.disabled = false; btn.textContent = '收进采风资料'; toast('保存失败：' + IWCloud.errMsg(e), 'bad'); }
      };
    }
  });
}

/* ------------------------------------------------------------------ 浏览器剪藏 */
function guessSourceType(url) {
  var u = String(url || '').toLowerCase();
  if (/douban|zhihu|tieba|bbs|forum|weibo|xiaohongshu|reddit|v2ex/.test(u)) return 'forum';
  if (/news|paper|daily|36kr|thepaper/.test(u)) return 'newspaper';
  if (/book|douban\.com\/book/.test(u)) return 'book';
  return 'web';
}
function openInboxClipModal(opts) {
  opts = opts || {};
  if (!S.projects || !S.projects.length) { toast('先开一本新书，才有地方收剪藏', ''); newBookDialog(); return; }
  var pid = String(opts.pid || S.inboxPid || S.projects[0].id);
  var pre = opts.prefill || {};
  var body = inboxProjectField(pid, 'ibc-pid') +
    '<div class="field"><label>网页链接（可选）</label><input class="input" id="ibc-url" placeholder="https://… 粘贴浏览器地址栏的链接" value="' + esc(pre.url || '') + '"></div>' +
    '<div class="field"><label>标题（留空自动识别）</label><input class="input" id="ibc-title" maxlength="140" placeholder="文章 / 帖子 / 页面标题" value="' + esc(pre.title || '') + '"></div>' +
    '<div class="field"><div class="flex gap8 wrap" style="margin-bottom:5px"><label style="font-size:12.5px;font-weight:600;color:var(--ink-2);margin-right:auto">正文 / 选中的段落（也可以贴整页 HTML）</label>' +
      '<button class="btn sm" type="button" id="ibc-paste">从剪贴板粘贴</button><button class="btn sm" type="button" id="ibc-parse">识别标题与正文</button></div>' +
      '<textarea class="textarea" id="ibc-text" rows="8" maxlength="12000" placeholder="把网页正文、帖子内容或选中段落粘贴在这里；如果复制的是整页 HTML，点「识别标题与正文」自动提取。">' + esc(pre.text || '') + '</textarea>' +
      '<div class="hint" id="ibc-stat">只填链接也可以收藏；想要正文被写作用上，请把正文一起贴进来（浏览器出于安全通常不允许网页直接跨站抓正文）。</div></div>' +
    '<div class="row3"><div class="field"><label>隐私级别</label>' + inboxSelect('ibc-privacy', INBOX_PRIVACY, pre.privacy || 'green') + '</div>' +
    '<div class="field"><label>权利</label>' + inboxSelect('ibc-rights', INBOX_RIGHTS, pre.rights || 'cite-only') + '</div>' +
    '<div class="field"><label>可信度</label>' + inboxSelect('ibc-cred', INBOX_CRED, String(pre.credibility || 3)) + '</div></div>' +
    '<div class="field"><label>标签（空格或逗号分开）</label><input class="input" id="ibc-tags" placeholder="如：旧城改造 码头 口述史" value="' + esc((pre.tags || []).join(' ')) + '">' +
      '<label class="checkline" style="margin-top:8px"><input type="checkbox" id="ibc-nv"> 内容需要核实（媒体/帖子未必可靠）</label></div>';
  openModal({
    title: '剪藏网页 / 帖子', size: 'wide', body: body,
    footer: '<button class="btn" data-x="cancel">取消</button><button class="btn primary" data-x="save">收进采风资料</button>',
    onMount: function (m, close) {
      var textEl = $('#ibc-text', m), titleEl = $('#ibc-title', m), urlEl = $('#ibc-url', m), statEl = $('#ibc-stat', m);
      function stat() {
        var t = textEl.value.trim();
        if (!statEl) return;
        statEl.textContent = t ? ('已填 ' + fmtNum(t.length) + ' 字符' + (urlEl.value.trim() ? ' · 会一并记下来源链接' : '')) : '只填链接也可以收藏；想要正文被写作用上，请把正文一起贴进来。';
      }
      textEl.addEventListener('input', stat); stat();
      $('[data-x="cancel"]', m).onclick = close;
      var pasteB = $('#ibc-paste', m); if (pasteB) pasteB.onclick = async function () {
        try {
          if (!navigator.clipboard || !navigator.clipboard.readText) throw new Error('当前浏览器不支持读取剪贴板');
          var txt = await navigator.clipboard.readText();
          if (!txt) { toast('剪贴板是空的', ''); return; }
          textEl.value = txt.slice(0, 12000); stat(); toast('已从剪贴板粘贴；若是一整页 HTML 可点「识别标题与正文」', 'ok');
        } catch (e) { toast((e && e.message) || '读取剪贴板失败，请直接在文本框里 Ctrl/⌘+V 粘贴', 'bad'); }
      };
      var parseB = $('#ibc-parse', m); if (parseB) parseB.onclick = function () {
        var raw = textEl.value.trim(); if (!raw) { toast('先把内容贴进来再识别', ''); return; }
        if (/<[a-z][\s\S]*>/i.test(raw)) {
          var h = htmlToText(raw);
          if (h.title && !titleEl.value.trim()) titleEl.value = h.title.slice(0, 140);
          if (h.url && !urlEl.value.trim()) urlEl.value = h.url;
          if (h.text) { textEl.value = h.text.slice(0, 12000); stat(); toast('已从 HTML 提取正文' + (h.title ? '与标题' : ''), 'ok'); return; }
        }
        var lines = raw.split(/\n+/).map(function (x) { return x.trim(); }).filter(Boolean);
        if (!titleEl.value.trim() && lines.length) { titleEl.value = clipText(lines[0], 36); }
        textEl.value = raw.replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n'); stat(); toast('已整理正文与标题', 'ok');
      };
      $('[data-x="save"]', m).onclick = async function () {
        var btn = $('[data-x="save"]', m);
        var url = safeHref(urlEl.value.trim()); var rawUrl = urlEl.value.trim();
        var text = textEl.value.trim();
        if (rawUrl && !url) { toast('链接要以 http:// 或 https:// 开头', 'bad'); return; }
        if (!url && !text) { toast('至少填一个链接，或者把正文贴进来', 'bad'); return; }
        if (btn.disabled) return; btn.disabled = true; btn.innerHTML = '<span class="spin"></span> 正在收…';
        var title = titleEl.value.trim();
        if (!title) {
          var host = ''; try { host = url ? new URL(url).hostname.replace(/^www\./, '') : ''; } catch (e) { host = ''; }
          title = inboxAutoTitle(text, host || '剪藏的网页');
        }
        if (btn.disabled && false) return;
        var targetPid = inboxPidFromModal(m, 'ibc-pid') || pid;
        var summary = text || ('网页收藏：' + (url || ''));
        var meta = { app: '浏览器剪藏' }; try { if (url) meta.site = new URL(url).hostname.replace(/^www\./, ''); } catch (e) { /* ignore */ }
        markSaving('剪藏');
        try {
          await inboxAddSource(targetPid, {
            channel: 'clip', source_type: guessSourceType(url), title: title, summary: summary, url: url || '',
            tags: inboxNormTags($('#ibc-tags', m).value), need_verify: $('#ibc-nv', m).checked,
            privacy: $('#ibc-privacy', m).value, rights: $('#ibc-rights', m).value, credibility: $('#ibc-cred', m).value, meta: meta
          });
          markSaved('剪藏了一条网页/帖子');
          close(); await afterInboxSave(targetPid);
          toast('已剪藏进《' + inboxBookTitle(targetPid) + '》', 'ok');
        } catch (e) { markSaveError('剪藏', e); btn.disabled = false; btn.textContent = '收进采风资料'; toast('保存失败：' + IWCloud.errMsg(e), 'bad'); }
      };
    }
  });
}
function openInboxClip(prefill) {
  if (!S.projects || !S.projects.length) {
    openModal({
      title: '先开一本书，再剪藏', size: 'sm',
      body: '<div class="card-sub">这条剪藏来自浏览器，需要存进一本具体的书里。先开一本新书（之后再点一次书签小工具即可）。</div>',
      footer: '<button class="btn" data-x="c">取消</button><button class="btn primary" data-x="nb">＋ 开一本新书</button>',
      onMount: function (m, close) { $('[data-x="c"]', m).onclick = close; $('[data-x="nb"]', m).onclick = function () { close(); newBookDialog(); }; }
    });
    return;
  }
  var pid = (S.inboxPid && S.projects.some(function (p) { return String(p.id) === String(S.inboxPid); })) ? S.inboxPid : S.projects[0].id;
  openInboxClipModal({ pid: pid, prefill: prefill || {} });
}

/* ------------------------------------------------------------------ 文件 / 笔记 / 图片 本地解析 */
function inboxFileExt(name) { var m = /\.([a-z0-9]+)$/i.exec(String(name || '')); return m ? m[1].toLowerCase() : ''; }
function readFileBuffer(file) {
  if (file && typeof file.arrayBuffer === 'function') return file.arrayBuffer();
  return new Promise(function (resolve, reject) {
    var fr = new FileReader();
    fr.onload = function () { resolve(fr.result); };
    fr.onerror = function () { reject(fr.error || new Error('读取文件失败')); };
    fr.readAsArrayBuffer(file);
  });
}
async function readFileText(file) {
  var buf = await readFileBuffer(file); var u8 = new Uint8Array(buf);
  var txt = new TextDecoder('utf-8').decode(u8);
  var bad = (txt.match(/\uFFFD/g) || []).length;
  if (bad > 3 && bad / Math.max(1, txt.length) > 0.02) {
    try { var gbk = new TextDecoder('gbk').decode(u8); if (gbk) txt = gbk; } catch (e) { /* 浏览器不支持 gbk 时保留 utf-8 */ }
  }
  return txt.replace(/^\uFEFF/, '');
}
async function unzipEntry(buffer, targetName) {
  var dv = new DataView(buffer), u8 = new Uint8Array(buffer);
  var eocd = -1;
  for (var i = dv.byteLength - 22; i >= Math.max(0, dv.byteLength - 65558); i--) {
    if (dv.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
  }
  if (eocd < 0) throw new Error('不是有效的 docx 文件（缺少 zip 结尾）');
  var total = dv.getUint16(eocd + 10, true), p = dv.getUint32(eocd + 16, true);
  for (var k = 0; k < total; k++) {
    if (dv.getUint32(p, true) !== 0x02014b50) break;
    var method = dv.getUint16(p + 10, true), compSize = dv.getUint32(p + 20, true);
    var nameLen = dv.getUint16(p + 28, true), extraLen = dv.getUint16(p + 30, true), commentLen = dv.getUint16(p + 32, true);
    var localOff = dv.getUint32(p + 42, true);
    var nm = new TextDecoder('utf-8').decode(u8.subarray(p + 46, p + 46 + nameLen));
    if (nm === targetName) {
      var lNameLen = dv.getUint16(localOff + 26, true), lExtraLen = dv.getUint16(localOff + 28, true);
      var start = localOff + 30 + lNameLen + lExtraLen; var comp = u8.subarray(start, start + compSize);
      if (method === 0) return comp;
      if (method === 8) {
        if (typeof DecompressionStream === 'undefined') throw new Error('当前浏览器不支持解压 Word 文档，请另存为 txt/md 后导入');
        var stream = new Blob([comp]).stream().pipeThrough(new DecompressionStream('deflate-raw'));
        return new Uint8Array(await new Response(stream).arrayBuffer());
      }
      throw new Error('该 docx 使用了暂不支持的压缩方式');
    }
    p += 46 + nameLen + extraLen + commentLen;
  }
  throw new Error('docx 内没有找到正文 document.xml');
}
async function extractDocxText(file) {
  var buf = await readFileBuffer(file);
  var bytes = await unzipEntry(buf, 'word/document.xml');
  var xml = new TextDecoder('utf-8').decode(bytes);
  var doc = new DOMParser().parseFromString(xml, 'application/xml');
  if (doc.getElementsByTagName('parsererror').length) throw new Error('docx 正文 XML 解析失败');
  var paras = doc.getElementsByTagName('w:p'); var out = [];
  for (var i = 0; i < paras.length; i++) {
    var texts = paras[i].getElementsByTagName('w:t'); var line = '';
    for (var j = 0; j < texts.length; j++) line += texts[j].textContent || '';
    out.push(line);
  }
  return out.join('\n').replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
}
function inboxStripFrontmatter(text) {
  var meta = {}; var body = String(text || '');
  if (/^---\s*\n/.test(body)) {
    var end = body.indexOf('\n---', 4);
    if (end > 0) {
      var fm = body.slice(4, end); body = body.slice(end + 4).replace(/^\s*\n/, '');
      var lastKey = null;
      fm.split('\n').forEach(function (line) {
        var li = /^\s*-\s+(.*)$/.exec(line);
        if (li && lastKey) { if (!Array.isArray(meta[lastKey])) meta[lastKey] = []; meta[lastKey].push(li[1].trim().replace(/^['"]|['"]$/g, '')); return; }
        var m = /^([^:#][^:]*):\s*(.*)$/.exec(line);
        if (m) {
          lastKey = m[1].trim().toLowerCase(); var v = m[2].trim();
          if (!v) { meta[lastKey] = ''; return; }
          if (/^\[.*\]$/.test(v)) { try { v = JSON.parse(v.replace(/'/g, '"')); } catch (e) { v = v.slice(1, -1).split(',').map(function (x) { return x.trim().replace(/^['"]|['"]$/g, ''); }).filter(Boolean); } }
          else v = v.replace(/^['"]|['"]$/g, '');
          meta[lastKey] = v;
        } else if (line.trim() && lastKey && !/^\s/.test(line)) lastKey = null;
      });
    }
  }
  return { meta: meta, body: body };
}
function htmlToText(html) {
  var doc = new DOMParser().parseFromString(String(html || ''), 'text/html');
  var tEl = doc.querySelector('title'); var title = tEl ? String(tEl.textContent || '').trim() : '';
  if (!title) { var ogt = doc.querySelector('meta[property="og:title"]'); if (ogt) title = String(ogt.getAttribute('content') || '').trim(); }
  var dEl = doc.querySelector('meta[name="description"],meta[property="og:description"]');
  var desc = dEl ? String(dEl.getAttribute('content') || '').trim() : '';
  var uEl = doc.querySelector('meta[property="og:url"]'); var url = uEl ? String(uEl.getAttribute('content') || '').trim() : '';
  var root = doc.body || doc.documentElement; if (!root) return { title: title, description: desc, text: desc, url: url };
  try { root = root.cloneNode(true); } catch (e) { /* ignore */ }
  Array.prototype.forEach.call(root.querySelectorAll('script,style,noscript,iframe,svg,nav,header,footer,aside,form,button,select,template'), function (n) { if (n.parentNode) n.parentNode.removeChild(n); });
  var lines = [];
  Array.prototype.forEach.call(root.querySelectorAll('h1,h2,h3,h4,h5,h6,p,li,blockquote,pre,tr'), function (el) {
    if (el.tagName === 'P' && el.closest && el.closest('li')) return;
    var tx = String(el.textContent || '').replace(/\s+/g, ' ').trim(); if (!tx) return;
    if (el.tagName === 'LI') tx = '• ' + tx; else if (el.tagName === 'BLOCKQUOTE') tx = '> ' + tx;
    if (lines.length && lines[lines.length - 1] === tx) return;
    lines.push(tx);
  });
  var text = lines.join('\n').replace(/\n{3,}/g, '\n\n').trim();
  if (!text) text = String(root.textContent || '').replace(/[ \t]+/g, ' ').replace(/\n\s*\n+/g, '\n\n').trim();
  return { title: title, description: desc, text: text, url: url };
}
function inboxParseJson(name, text) {
  var obj; try { obj = JSON.parse(text); } catch (e) { throw new Error('不是合法的 JSON'); }
  var arr = [];
  if (Array.isArray(obj)) arr = obj;
  else if (obj && typeof obj === 'object') {
    var keys = ['notes', 'memos', 'items', 'data', 'list', 'records', 'entries', 'cards', 'docs'];
    for (var i = 0; i < keys.length; i++) { if (Array.isArray(obj[keys[i]])) { arr = obj[keys[i]]; break; } }
    if (!arr.length && (obj.content || obj.text || obj.note || obj.title || obj.markdown || obj.memo)) arr = [obj];
    if (!arr.length) arr = [{ title: name, content: text }];
  }
  if (!arr.length) return [];
  var truncated = arr.length > 200; arr = arr.slice(0, 200);
  var out = arr.map(function (it, idx) {
    if (typeof it === 'string') return { title: name + ' #' + (idx + 1), summary: it, quote: '', tags: [], source_type: 'other', meta: {} };
    if (!it || typeof it !== 'object') return { title: name + ' #' + (idx + 1), summary: String(it), quote: '', tags: [], source_type: 'other', meta: {} };
    var content = it.content || it.text || it.note || it.markdown || it.body || it.memo || it.summary || it.description || '';
    if (!content) content = JSON.stringify(it);
    var title = it.title || it.name || it.heading || inboxAutoTitle(content, name + ' #' + (idx + 1));
    var dateStr = String(it.created_at || it.createdAt || it.date || it.time || ''); var ym = /(\d{4})/.exec(dateStr);
    var tags = inboxNormTags(it.tags || it.tag || it.labels || it.categories);
    return {
      title: String(title).slice(0, 120), summary: String(content), quote: '', creator: String(it.author || it.creator || it.user || '').trim(),
      year: ym ? ym[1] : '', url: safeHref(it.url || it.link || it.source_url || ''), tags: tags, source_type: it.type === 'web' ? 'web' : 'other',
      meta: it.source ? { app: String(it.source) } : {}
    };
  });
  if (truncated) out.truncated = true;
  return out;
}
function inboxParseCsvRows(text) {
  var rows = [], row = [], cur = '', inQ = false;
  for (var i = 0; i < text.length; i++) {
    var c = text[i];
    if (inQ) {
      if (c === '"') { if (text[i + 1] === '"') { cur += '"'; i++; } else inQ = false; }
      else cur += c;
    } else if (c === '"') inQ = true;
    else if (c === ',') { row.push(cur); cur = ''; }
    else if (c === '\n') { row.push(cur); rows.push(row); row = []; cur = ''; }
    else if (c !== '\r') cur += c;
  }
  if (cur.length || row.length) { row.push(cur); rows.push(row); }
  return rows.filter(function (r) { return r.some(function (x) { return String(x).trim() !== ''; }); });
}
function inboxParseCsv(name, text) {
  var rows = inboxParseCsvRows(text); if (!rows.length) return [];
  var head = rows[0].map(function (h) { return String(h || '').trim().toLowerCase(); });
  var body = rows.slice(1); if (!body.length) return [];
  function find(names) {
    for (var i = 0; i < head.length; i++) for (var j = 0; j < names.length; j++) if (head[i] === names[j] || head[i].indexOf(names[j]) >= 0) return i;
    return -1;
  }
  var iContent = find(['content', '正文', '内容', '笔记', '想法', 'memo', 'text', 'markdown', 'body', '摘要', 'summary']);
  var iTitle = find(['title', '标题', 'name', '名称']); var iTags = find(['tags', '标签', 'tag']);
  var iDate = find(['created_at', 'created', 'date', '时间', '日期']); var iUrl = find(['url', 'link', '链接', 'source_url']); var iAuthor = find(['author', '作者', 'creator', 'user']);
  if (iContent === iTitle && iContent >= 0) iContent = -1;
  var trunc = body.length > 250; body = body.slice(0, 250);
  var out = body.map(function (r, idx) {
    var content = iContent >= 0 ? String(r[iContent] || '') : '';
    if (!content.trim()) content = head.map(function (h, i) { return r[i] ? (h ? h + '：' + r[i] : r[i]) : ''; }).filter(Boolean).join('\n');
    if (!content.trim()) return null;
    var title = (iTitle >= 0 && r[iTitle]) ? String(r[iTitle]) : inboxAutoTitle(content, name + ' #' + (idx + 1));
    var dateStr = iDate >= 0 ? String(r[iDate] || '') : ''; var ym = /(\d{4})/.exec(dateStr);
    return {
      title: title.slice(0, 120), summary: content, quote: '', creator: iAuthor >= 0 ? String(r[iAuthor] || '') : '',
      year: ym ? ym[1] : '', url: safeHref((iUrl >= 0 && r[iUrl]) || ''), tags: iTags >= 0 ? inboxNormTags(r[iTags]) : [], source_type: 'other', meta: {}
    };
  }).filter(Boolean);
  if (trunc) out.truncated = true;
  return out;
}
async function parseFileToRecords(file) {
  var ext = inboxFileExt(file.name), base = String(file.name || '未命名').split('/').pop().replace(/\.[^.]+$/, '');
  if (ext === 'docx') {
    var dx = await extractDocxText(file);
    if (!dx) throw new Error('Word 文档里没有可读正文');
    var dl = dx.split('\n'); var dTitle = (dl[0] || '').trim().slice(0, 80) || base; var dBody = dl.slice(1).join('\n').trim() || dx;
    return [{ title: dTitle, summary: dBody, quote: '', tags: [], source_type: 'other', meta: { source_file: file.name } }];
  }
  var raw = await readFileText(file);
  if (!raw.trim()) throw new Error('文件是空的');
  if (ext === 'html' || ext === 'htm') {
    var h = htmlToText(raw);
    var hText = h.text || h.description;
    if (!hText) throw new Error('网页文件里没有可读正文');
    return [{ title: (h.title || base).slice(0, 120), summary: hText, quote: '', tags: [], source_type: 'web', url: h.url || '', meta: { source_file: file.name } }];
  }
  if (ext === 'md' || ext === 'markdown') {
    var fm = inboxStripFrontmatter(raw); var body = fm.body.trim(); var fmMeta = fm.meta || {};
    var title = String(fmMeta.title || '').trim();
    if (!title) {
      var hm = /^#\s+(.+)$/m.exec(body);
      if (hm) { title = hm[1].trim(); if (body.indexOf(hm[0]) === 0) body = body.slice(hm[0].length).replace(/^\s*\n?/, ''); }
    }
    if (!title) title = base;
    if (!body) body = raw.trim();
    var urlM = /\[[^\]]*\]\((https?:\/\/[^)\s]+)\)/.exec(body);
    var ds = String(fmMeta.date || fmMeta.created || fmMeta.created_at || fmMeta.updated || ''); var ym = /(\d{4})/.exec(ds);
    return [{
      title: title.slice(0, 120), summary: body, quote: '', creator: String(fmMeta.author || fmMeta.creator || fmMeta.by || '').trim(), year: ym ? ym[1] : '',
      url: safeHref(fmMeta.url || fmMeta.source || fmMeta.link || (urlM && urlM[1]) || ''), tags: inboxNormTags(fmMeta.tags || fmMeta.tag || fmMeta.categories || fmMeta.category),
      source_type: fmMeta.type === 'web' ? 'web' : 'other', meta: fmMeta.source ? { app: String(fmMeta.source) } : {}
    }];
  }
  if (ext === 'json') return inboxParseJson(base, raw);
  if (ext === 'csv') return inboxParseCsv(base, raw);
  /* txt 等其他纯文本 */
  var lines = raw.replace(/\r\n/g, '\n').split('\n'); var first = '';
  for (var i = 0; i < lines.length; i++) { if (lines[i].trim()) { first = lines[i].trim(); break; } }
  var ttl = base || inboxAutoTitle(first, '文本灵感'); var txtBody = raw.trim();
  if (first && first.length <= 40 && first !== base && txtBody.indexOf(first) === 0) {
    var rest = txtBody.slice(first.length).replace(/^\s*\n?/, '');
    if (rest.trim().length > 20) { ttl = first.replace(/^#+\s*/, ''); txtBody = rest.trim(); }
  }
  return [{ title: ttl.slice(0, 120), summary: txtBody, quote: '', tags: [], source_type: 'other', meta: {} }];
}

/* 原文件存到云端私有目录（仅长文、docx、html 需要保留原文；失败不阻断） */
async function inboxUploadOriginal(pid, file) {
  if (!file || !IWCloud.storage || typeof IWCloud.storage.uploadSource !== 'function') return null;
  var uidv = S.session && S.session.user && S.session.user.id; if (!uidv) return null;
  try {
    var path = await IWCloud.storage.uploadSource(uidv, pid, file);
    if (!path) return null;
    var ext = inboxFileExt(file.name); var mime = file.type || ({ md: 'text/markdown', markdown: 'text/markdown', txt: 'text/plain', html: 'text/html', htm: 'text/html', json: 'application/json', csv: 'text/csv', docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }[ext] || 'application/octet-stream');
    return { path: path, name: String(file.name || '附件').split('/').pop(), mime: mime, size: file.size || 0 };
  } catch (e) { return null; }
}

/* ------------------------------------------------------------------ 上传文件 / 图片 弹窗 */
function openInboxFileModal(kind, opts) {
  opts = opts || {};
  if (!S.projects || !S.projects.length) { toast('先开一本新书，才有地方收素材', ''); newBookDialog(); return; }
  kind = kind === 'image' ? 'image' : (kind === 'notes' ? 'notes' : 'file');
  var isImg = kind === 'image'; var isNotes = kind === 'notes';
  var pid = String(opts.pid || S.inboxPid || S.projects[0].id);
  var banner = isImg
    ? '<div class="alert brand" style="margin-bottom:12px"><span class="ic">▣</span><span>支持 JPG / PNG / WebP / GIF 等图片。图片会上传到你的云端私有目录（只有你自己能取到），卡片上直接显示缩略图；可给每张图补一句说明。</span></div>'
    : isNotes
      ? '<div class="alert brand" style="margin-bottom:12px"><span class="ic">▦</span><span>不用绑定账号：直接导入笔记软件导出的 <b>Markdown / HTML / CSV / JSON</b>，或点下面「选择整个笔记文件夹」选 Obsidian vault、Notion 导出目录等。每个文件 / 每条笔记会拆成一张素材卡。</span></div>'
      : '<div class="alert" style="margin-bottom:12px"><span class="ic">▤</span><span>支持 TXT / Markdown / HTML / JSON / CSV / Word .docx，全部在浏览器本机解析；PDF 暂不能直接读取，请复制正文到「浏览器剪藏」。</span></div>';
  var body = inboxProjectField(pid, 'ibf-pid') + banner +
    '<div class="ib-drop" id="ibf-drop"><div class="id-t">' + (isImg ? '拖图片到这里，或点击选择' : '拖文件到这里，或点击选择') + '</div>' +
      '<div class="id-d">' + (isImg ? '可一次选多张；也可以复制截图后在弹窗外 Ctrl/⌘+V 再点下方按钮' : '可一次选多个文件' + (isNotes ? '，或选择整个笔记文件夹' : '') + '；单个文件建议不超过 4MB') + '</div>' +
      '<input type="file" id="ibf-input" ' + (isImg ? 'accept="image/*" multiple' : 'multiple accept=".txt,.md,.markdown,.html,.htm,.json,.csv,.docx"') + '></div>' +
    (isNotes ? '<div class="ib-picked"><button class="btn sm" type="button" id="ibf-folder-btn">▸ 选择整个笔记文件夹（Obsidian vault 等）</button><input type="file" id="ibf-folder" webkitdirectory directory multiple style="display:none"></div>' : '') +
    (isImg ? '<div class="ib-picked"><button class="btn sm" type="button" id="ibf-clip-btn">从剪贴板粘贴图片</button><span class="muted">本页按 Ctrl/⌘+V 也可粘贴截图</span></div>' : '') +
    '<div class="ib-picked" id="ibf-picked">还没有选择文件</div>' +
    '<div class="ib-prev-list" id="ibf-prev"></div>' +
    '<div class="ib-import-opts" id="ibf-opts" style="display:none">' +
      '<div class="row3"><div class="field"><label>统一隐私级别</label>' + inboxSelect('ibf-privacy', INBOX_PRIVACY, 'amber') + '</div>' +
      '<div class="field"><label>统一权利</label>' + inboxSelect('ibf-rights', INBOX_RIGHTS, 'inspiration-only') + '</div>' +
      '<div class="field"><label>统一可信度</label>' + inboxSelect('ibf-cred', INBOX_CRED, '3') + '</div></div>' +
      '<div class="field"><label>统一标签（可选，空格或逗号分开）</label><input class="input" id="ibf-tags" placeholder="如：旧笔记 灵感 待整理"></div>' +
      '<div class="ib-note" id="ibf-note"></div></div>';
  openModal({
    title: isImg ? '添加图片素材' : (isNotes ? '从笔记软件导入' : '上传文件收进灵感'), size: 'wide', body: body,
    footer: '<button class="btn" data-x="cancel">取消</button><button class="btn primary" data-x="import" id="ibf-import" disabled>收入采风</button>',
    onMount: function (m, close) { bindInboxFileModal(m, close, kind, pid); }
  });
}
function bindInboxFileModal(m, close, kind, pid) {
  var recs = []; var busy = false; var skipped = []; var parseErrors = []; var truncatedCount = 0;
  var isImg = kind === 'image'; var isNotes = kind === 'notes';
  var drop = $('#ibf-drop', m), input = $('#ibf-input', m), folderInput = $('#ibf-folder', m);
  var prev = $('#ibf-prev', m), optsBox = $('#ibf-opts', m), pickEl = $('#ibf-picked', m), noteEl = $('#ibf-note', m), importB = $('#ibf-import', m);
  function updPick() {
    if (!pickEl) return;
    if (busy) { pickEl.textContent = '正在本机解析文件，请稍候…'; return; }
    if (!recs.length) { pickEl.textContent = skipped.length || parseErrors.length ? '没有可用的内容' : '还没有选择文件'; return; }
    pickEl.innerHTML = '已解析 <b style="color:var(--ink-2)">' + recs.length + ' 条</b>' + (skipped.length ? ' · 跳过 ' + skipped.length + ' 个' : '') + (parseErrors.length ? ' · <span style="color:var(--red)">' + parseErrors.length + ' 个读取失败</span>' : '');
  }
  function updNote() {
    if (!noteEl) return;
    var msgs = [];
    if (skipped.length) msgs.push('已跳过：' + skipped.slice(0, 6).join('、') + (skipped.length > 6 ? ' 等 ' + skipped.length + ' 个' : ''));
    if (parseErrors.length) msgs.push('读取失败：' + parseErrors.slice(0, 4).join('；') + (parseErrors.length > 4 ? ' 等' : ''));
    if (truncatedCount > 0) msgs.push('部分文件条目过多，只取前 200–250 条。');
    if (recs.some(function (r) { return r.summary && r.summary.length > 12000; })) msgs.push('超长内容只保留前 1.2 万字（长文原件会尝试存入云端附件）。');
    noteEl.innerHTML = msgs.map(function (x) { return '<div>' + esc(x) + '</div>'; }).join('') + (recs.length ? '<div>所有条目会先按上面的统一隐私 / 权利 / 可信度收进来，之后可在素材卡详情里查看出处。</div>' : '');
  }
  function renderPrev() {
    optsBox.style.display = recs.length ? '' : 'none';
    importB.disabled = busy || !recs.length;
    importB.textContent = busy ? '正在收入…' : ('收入采风' + (recs.length ? '（' + recs.length + ' 条）' : ''));
    updPick(); updNote();
    if (!recs.length) { prev.innerHTML = ''; return; }
    prev.innerHTML = recs.map(function (r, i) {
      var isImage = r.kind === 'image';
      var thumb = isImage ? (r.preview ? '<img src="' + esc(r.preview) + '" alt="">' : 'IMG') : '<span>' + esc(r.badge || 'TXT') + '</span>';
      var title = isImage ? (r.file && r.file.name || '图片') : (r.title || '未命名');
      var sub = isImage ? ((r.file && r.file.size ? fmtBytes(r.file.size) : '图片') + ' · 可在下面补一句画面说明') : clipText(String(r.summary || '').replace(/\s+/g, ' '), 110);
      return '<div class="ib-prev-item" data-ip-idx="' + i + '"><span class="ip-ic">' + thumb + '</span><div class="ip-b"><div class="ip-t">' + esc(title) + '</div><div class="ip-s">' + (isImage ? esc(sub) : esc(sub)) + '</div>' +
        (isImage ? '<input class="ip-cap" data-ip-cap="' + i + '" maxlength="120" placeholder="给这张图写一句说明（可选，会作为素材摘要）" value="' + esc(r.caption || '') + '">' : '') +
        '</div><button class="ip-x" type="button" data-ip-x="' + i + '" title="移除">✕</button></div>';
    }).join('');
    $$('[data-ip-x]', prev).forEach(function (b) {
      b.onclick = function () { var idx = Number(b.dataset.ipX); recs.splice(idx, 1); renderPrev(); };
    });
    $$('[data-ip-cap]', prev).forEach(function (inp) {
      inp.oninput = function () { var idx = Number(inp.dataset.ipCap); if (recs[idx]) recs[idx].caption = inp.value; };
    });
  }
  async function addFiles(fileList) {
    var files = Array.prototype.slice.call(fileList || []);
    if (!files.length || busy) return;
    busy = true; updPick(); importB.disabled = true;
    var accepted = [];
    if (isImg) {
      files.forEach(function (f) {
        if (f.type && f.type.indexOf('image/') !== 0 && !/\.(png|jpe?g|gif|webp|bmp|avif|heic)$/i.test(f.name || '')) { skipped.push(f.name || '非图片'); return; }
        if (f.size > 12 * 1024 * 1024) { skipped.push((f.name || '图片') + '（超过 12MB）'); return; }
        accepted.push({ kind: 'image', file: f, title: (f.name || '图片').replace(/\.[^.]+$/, ''), caption: '', preview: (typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') ? URL.createObjectURL(f) : '' });
      });
      recs = recs.concat(accepted);
    } else {
      var supported = /\.(txt|md|markdown|html?|json|csv|docx)$/i;
      for (var i = 0; i < files.length; i++) {
        var f = files[i]; var nm = f.name || '未命名';
        if (nm.indexOf('.') === 0 || nm.indexOf('/') >= 0 && /(^|\/)\./.test(nm)) { continue; } // 跳过隐藏文件如 .DS_Store/.obsidian
        if (!supported.test(nm)) { skipped.push(nm); continue; }
        if (f.size > 4 * 1024 * 1024) { skipped.push(nm + '（超过 4MB）'); continue; }
        try {
          var rs = await parseFileToRecords(f);
          if (!rs || !rs.length) { skipped.push(nm + '（没有正文）'); continue; }
          var badge = (inboxFileExt(nm) || 'txt').toUpperCase().slice(0, 3);
          if (rs.truncated) truncatedCount++;
          rs.forEach(function (r) {
            r.kind = 'text'; r.badge = badge; r.sourceFile = nm;
            if (rs.length === 1) r.file = f; else r.file = null;
            if (r.summary && r.summary.length > 12000) r.summary = r.summary.slice(0, 12000);
          });
          recs = recs.concat(rs);
        } catch (e) { parseErrors.push(nm + '：' + ((e && e.message) || '解析失败')); }
        if (recs.length >= 400) { skipped.push('超出单次 400 条上限'); break; }
      }
    }
    if (recs.length > 400) { recs = recs.slice(0, 400); skipped.push('只保留前 400 条'); }
    busy = false; renderPrev();
  }
  drop.onclick = function (e) { if (e.target !== input) { try { input.click(); } catch (err) { /* ignore */ } } };
  input.onchange = function () { addFiles(input.files); input.value = ''; };
  ['dragenter', 'dragover'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); e.stopPropagation(); drop.classList.add('over'); }); });
  ['dragleave', 'dragend'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove('over'); }); });
  drop.addEventListener('drop', function (e) { e.preventDefault(); e.stopPropagation(); drop.classList.remove('over'); if (e.dataTransfer && e.dataTransfer.files) addFiles(e.dataTransfer.files); });
  var folderB = $('#ibf-folder-btn', m);
  if (folderB && folderInput) {
    folderB.onclick = function () { try { folderInput.click(); } catch (e) { /* ignore */ } };
    folderInput.onchange = function () { addFiles(folderInput.files); folderInput.value = ''; };
  }
  var clipB = $('#ibf-clip-btn', m);
  async function handlePaste(e) {
    if (!isImg || busy) return;
    var items = (e.clipboardData && e.clipboardData.items) || [];
    var fs = [];
    for (var i = 0; i < items.length; i++) { if (items[i].type && items[i].type.indexOf('image/') === 0) { var f = items[i].getAsFile(); if (f) fs.push(f); } }
    if (fs.length) { e.preventDefault(); await addFiles(fs); }
  }
  if (clipB) clipB.onclick = async function () {
    try {
      if (!navigator.clipboard || !navigator.clipboard.read) throw new Error('当前浏览器不支持读取剪贴板图片');
      var items = await navigator.clipboard.read(); var fs = [];
      for (var i = 0; i < items.length; i++) {
        var type = (items[i].types || []).filter(function (t) { return t.indexOf('image/') === 0; })[0];
        if (type) { var blob = await items[i].getType(type); var ext = (type.split('/')[1] || 'png').replace('jpeg', 'jpg'); var name = '剪贴板图片-' + Date.now() + '.' + ext; try { fs.push(new File([blob], name, { type: type })); } catch (err) { blob.name = name; fs.push(blob); } }
      }
      if (!fs.length) { toast('剪贴板里没有图片', ''); return; }
      await addFiles(fs);
    } catch (e) { toast((e && e.message) || '读取剪贴板图片失败，请直接复制图片后在页面 Ctrl/⌘+V', 'bad'); }
  };
  m.addEventListener('paste', handlePaste);

  importB.onclick = async function () {
    if (busy || !recs.length) return;
    var targetPid = inboxPidFromModal(m, 'ibf-pid') || pid;
    var privacy = $('#ibf-privacy', m).value, rights = $('#ibf-rights', m).value, cred = $('#ibf-cred', m).value;
    var batchTags = inboxNormTags($('#ibf-tags', m).value);
    busy = true; importB.disabled = true; importB.innerHTML = '<span class="spin"></span> 正在收入 0/' + recs.length + '…';
    markSaving('收纳台导入');
    var okCount = 0; var fails = [];
    for (var i = 0; i < recs.length; i++) {
      var r = recs[i];
      try {
        if (r.kind === 'image') {
          var fm = await inboxUploadOriginal(targetPid, r.file);
          if (!fm || !fm.path) throw new Error('图片上传失败（云端存储不可用或网络异常）');
          var cap = String(r.caption || '').trim();
          await inboxAddSource(targetPid, {
            channel: 'image', source_type: 'other', title: (cap || r.title || (r.file && r.file.name) || '图片素材').slice(0, 120),
            summary: cap || ('图片素材：' + ((r.file && r.file.name) || '图片') + '（' + fmtBytes((r.file && r.file.size) || 0) + '）'),
            tags: batchTags, privacy: privacy, rights: rights, credibility: cred, need_verify: false,
            meta: { file: fm, app: '收纳台 · 图片' }
          });
        } else {
          var needOriginal = r.file && (inboxFileExt(r.file.name) === 'docx' || /^html?$/i.test(inboxFileExt(r.file.name)) || String(r.summary || '').length > 8000);
          var fm2 = needOriginal ? await inboxUploadOriginal(targetPid, r.file) : null;
          var meta2 = Object.assign({}, r.meta || {});
          if (r.sourceFile) meta2.source_file = r.sourceFile;
          if (fm2) meta2.file = fm2;
          if (kind === 'notes' && !meta2.app) meta2.app = '笔记导入';
          await inboxAddSource(targetPid, {
            channel: kind === 'notes' ? 'notes' : 'file', source_type: r.source_type || 'other', title: r.title,
            summary: r.summary, quote: r.quote || '', creator: r.creator || '', year: r.year || '', url: r.url || '',
            tags: batchTags.concat(r.tags || []).filter(function (v, idx, arr) { return v && arr.indexOf(v) === idx; }),
            privacy: privacy, rights: rights, credibility: cred, need_verify: false, meta: meta2
          });
        }
        okCount++;
        importB.innerHTML = '<span class="spin"></span> 正在收入 ' + (i + 1) + '/' + recs.length + '…';
      } catch (e) { fails.push((r.title || (r.file && r.file.name) || ('第 ' + (i + 1) + ' 条')) + '：' + IWCloud.errMsg(e)); }
    }
    if (okCount) {
      markSaved('收纳台导入了 ' + okCount + ' 条');
      close(); await afterInboxSave(targetPid);
      toast('已收入《' + inboxBookTitle(targetPid) + '》' + okCount + ' 条素材' + (fails.length ? '，' + fails.length + ' 条失败（' + fails[0].slice(0, 50) + '）' : ''), fails.length ? '' : 'ok', fails.length ? 6000 : 3400);
    } else {
      busy = false; importB.disabled = false; importB.textContent = '收入采风（' + recs.length + ' 条）';
      markSaveError('收纳台导入', new Error(fails[0] || '没有条目成功'));
      toast('没有收进来：' + (fails[0] || '未知错误'), 'bad', 5000);
    }
  };
  renderPrev();
}

/* ------------------------------------------------------------------ 导出素材清单 CSV */
async function exportSourcesCsv(pid) {
  try {
    markSaving('导出素材清单');
    var list = await loadInboxSources(pid);
    var head = ['标题', '渠道', '类型', '作者/来源', '年份', '可信度', '隐私', '权利', '待核实', '标签', '链接', '摘要', '采集时间'];
    function cell(v) { v = String(v == null ? '' : v); return '"' + v.replace(/"/g, '""') + '"'; }
    var rows = [head.map(cell).join(',')];
    list.forEach(function (s) {
      var t = sourceMeta(s); var ch = CHANNEL_META[sourceChannel(s)] || CHANNEL_META.manual;
      rows.push([s.title || '', ch.label, TYPE_LABEL[s.source_type] || s.source_type || '', s.creator || '', s.year || '', s.credibility || 3,
        (PRIV_META[s.privacy] || PRIV_META.green).label, (RIGHTS_META[s.rights] || RIGHTS_META['cite-only']).label,
        (t.need_verify || (t.tags || []).indexOf('待核实') >= 0) ? '是' : '', (t.tags || []).join(' '), s.url || '', s.summary || '', fmtTime(s.created_at)].map(cell).join(','));
    });
    downloadText(inboxBookTitle(pid).replace(/[\\/:*?"<>|]+/g, '_') + '-素材清单.csv', '\uFEFF' + rows.join('\r\n'), 'text/csv;charset=utf-8');
    markSaved('素材清单已导出');
    toast('素材清单已导出（' + list.length + ' 条）', 'ok');
  } catch (e) { markSaveError('导出素材清单', e); toast('导出失败：' + IWCloud.errMsg(e), 'bad'); }
}

/* ==========================================================================
   输出：DOCX 生成（纯浏览器，自带 ZIP 写入）
   ========================================================================== */
var IWDocx = (function () {
  var CRC_TABLE = null;
  function crcTable() {
    if (CRC_TABLE) return CRC_TABLE;
    CRC_TABLE = new Uint32Array(256);
    for (var n = 0; n < 256; n++) { var c = n; for (var k = 0; k < 8; k++) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1); CRC_TABLE[n] = c >>> 0; }
    return CRC_TABLE;
  }
  function crc32(u8) {
    var t = crcTable(), c = 0xFFFFFFFF;
    for (var i = 0; i < u8.length; i++) c = t[(c ^ u8[i]) & 0xFF] ^ (c >>> 8);
    return (c ^ 0xFFFFFFFF) >>> 0;
  }
  function enc(s) { return new TextEncoder().encode(s); }
  function zipStore(files) {
    var chunks = [], central = [], offset = 0; var now = new Date();
    var dosTime = (now.getHours() << 11) | (now.getMinutes() << 5) | (now.getSeconds() >> 1);
    var dosDate = ((now.getFullYear() - 1980) << 9) | ((now.getMonth() + 1) << 5) | now.getDate();
    files.forEach(function (f) {
      var nameBytes = enc(f.name), data = f.data, crc = crc32(data), len = data.length;
      var lh = new Uint8Array(30 + nameBytes.length), v = new DataView(lh.buffer);
      v.setUint32(0, 0x04034b50, true); v.setUint16(4, 20, true); v.setUint16(6, 0x0800, true); v.setUint16(8, 0, true);
      v.setUint16(10, dosTime, true); v.setUint16(12, dosDate, true); v.setUint32(14, crc, true);
      v.setUint32(18, len, true); v.setUint32(22, len, true); v.setUint16(26, nameBytes.length, true); v.setUint16(28, 0, true);
      lh.set(nameBytes, 30);
      chunks.push(lh, data);
      var ch = new Uint8Array(46 + nameBytes.length), cv = new DataView(ch.buffer);
      cv.setUint32(0, 0x02014b50, true); cv.setUint16(4, 20, true); cv.setUint16(6, 20, true); cv.setUint16(8, 0x0800, true); cv.setUint16(10, 0, true);
      cv.setUint16(12, dosTime, true); cv.setUint16(14, dosDate, true); cv.setUint32(16, crc, true);
      cv.setUint32(20, len, true); cv.setUint32(24, len, true); cv.setUint16(28, nameBytes.length, true); cv.setUint32(42, offset, true);
      ch.set(nameBytes, 46);
      central.push(ch);
      offset += lh.length + len;
    });
    var cdSize = central.reduce(function (a, c) { return a + c.length; }, 0);
    var eocd = new Uint8Array(22), ev = new DataView(eocd.buffer);
    ev.setUint32(0, 0x06054b50, true); ev.setUint16(8, files.length, true); ev.setUint16(10, files.length, true);
    ev.setUint32(12, cdSize, true); ev.setUint32(16, offset, true);
    var out = new Uint8Array(offset + cdSize + 22), pos = 0;
    chunks.forEach(function (c) { out.set(c, pos); pos += c.length; });
    central.forEach(function (c) { out.set(c, pos); pos += c.length; });
    out.set(eocd, pos);
    return out;
  }
  function xmlEsc(t) { return String(t == null ? '' : t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'); }
  function inlineClean(t) {
    return String(t || '').replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
      .replace(/`([^`]+)`/g, '$1').replace(/\*\*([^*]+)\*\*/g, '$1').replace(/__([^_]+)__/g, '$1')
      .replace(/\*([^*\n]+)\*/g, '$1').replace(/^>\s?/, '');
  }
  function runXml(text, o) {
    o = o || {};
    var rPr = '<w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="宋体" w:cs="Times New Roman"/>' +
      (o.bold ? '<w:b/>' : '') + (o.italic ? '<w:i/>' : '') + (o.size ? '<w:sz w:val="' + o.size + '"/><w:szCs w:val="' + o.size + '"/>' : '') +
      (o.color ? '<w:color w:val="' + o.color + '"/>' : '') + '</w:rPr>';
    var parts = String(text).split('\n'); var xml = '';
    parts.forEach(function (p, i) {
      if (i) xml += '<w:r>' + rPr + '<w:br/></w:r>';
      xml += '<w:r>' + rPr + '<w:t xml:space="preserve">' + xmlEsc(p) + '</w:t></w:r>';
    });
    return xml;
  }
  function paraXml(text, s) {
    s = s || {};
    var pPr = '<w:pPr>' + (s.align ? '<w:jc w:val="' + s.align + '"/>' : '') +
      (s.firstLine ? '<w:ind w:firstLineChars="200" w:firstLine="420"/>' : (s.left ? '<w:ind w:left="' + s.left + '"/>' : '')) +
      '<w:spacing w:line="' + (s.line || 360) + '" w:lineRule="auto" w:before="' + (s.before || 0) + '" w:after="' + (s.after == null ? 120 : s.after) + '"/></w:pPr>';
    if (!text) return '<w:p>' + pPr + '</w:p>';
    return '<w:p>' + pPr + runXml(text, s.run || {}) + '</w:p>';
  }
  function markdownToBody(md) {
    var lines = String(md || '').replace(/\r\n/g, '\n').split('\n'); var xml = []; var inCode = false, code = [];
    function flushCode() { if (code.length) { xml.push(paraXml(code.join('\n'), { left: 420, line: 300, after: 80, run: { size: 20, color: '555555' } })); code = []; } }
    for (var i = 0; i < lines.length; i++) {
      var ln = lines[i];
      if (/^```/.test(ln)) { if (inCode) { flushCode(); inCode = false; } else inCode = true; continue; }
      if (inCode) { code.push(ln); continue; }
      var h = /^(#{1,4})\s+(.*)$/.exec(ln);
      if (h) {
        var lv = h[1].length, tx = inlineClean(h[2]);
        if (lv === 1) xml.push(paraXml(tx, { align: 'center', before: 120, after: 280, line: 300, run: { bold: true, size: 40 } }));
        else if (lv === 2) xml.push(paraXml(tx, { align: 'center', before: 280, after: 180, line: 320, run: { bold: true, size: 32 } }));
        else if (lv === 3) xml.push(paraXml(tx, { before: 200, after: 100, line: 320, run: { bold: true, size: 28 } }));
        else xml.push(paraXml(tx, { before: 160, after: 80, line: 320, run: { bold: true, size: 26 } }));
        continue;
      }
      if (/^\s*[-*_]{3,}\s*$/.test(ln)) { xml.push(paraXml('', { after: 80 })); continue; }
      if (!ln.trim()) { xml.push(paraXml('', { after: 60 })); continue; }
      var q = /^>\s?(.*)$/.exec(ln);
      if (q) { xml.push(paraXml(inlineClean(q[1]), { left: 420, after: 80, line: 340, run: { italic: true, size: 24, color: '555555' } })); continue; }
      var li = /^\s*([-*+])\s+(.*)$/.exec(ln);
      if (li) { xml.push(paraXml('• ' + inlineClean(li[2]), { left: 420, after: 60, line: 340, run: { size: 24 } })); continue; }
      var oli = /^\s*(\d+)[.)、]\s+(.*)$/.exec(ln);
      if (oli) { xml.push(paraXml(oli[1] + '. ' + inlineClean(oli[2]), { left: 420, after: 60, line: 340, run: { size: 24 } })); continue; }
      xml.push(paraXml(inlineClean(ln), { firstLine: true, after: 100, line: 360, run: { size: 24 } }));
    }
    flushCode();
    return xml.join('');
  }
  function build(title, md) {
    var body = markdownToBody(md);
    var docXml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' + body +
      '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="851" w:footer="992" w:gutter="0"/></w:sectPr>' +
      '</w:body></w:document>';
    var contentTypes = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' +
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
      '<Default Extension="xml" ContentType="application/xml"/>' +
      '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>' +
      '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>' +
      '</Types>';
    var rels = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
      '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>' +
      '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>' +
      '</Relationships>';
    var core = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">' +
      '<dc:title>' + xmlEsc(title || '未命名') + '</dc:title><dc:creator>InkWeave 合笔</dc:creator>' +
      '<dcterms:created xsi:type="dcterms:W3CDTF">' + new Date().toISOString().replace(/\.\d+Z$/, 'Z') + '</dcterms:created></cp:coreProperties>';
    return zipStore([
      { name: '[Content_Types].xml', data: enc(contentTypes) },
      { name: '_rels/.rels', data: enc(rels) },
      { name: 'docProps/core.xml', data: enc(core) },
      { name: 'word/document.xml', data: enc(docXml) }
    ]);
  }
  return { build: build, markdownToBody: markdownToBody, zipStore: zipStore, crc32: crc32 };
})();

function downloadBlob(name, blob) {
  var a = document.createElement('a'); var url = URL.createObjectURL(blob);
  a.href = url; a.download = name; document.body.appendChild(a); a.click();
  setTimeout(function () { URL.revokeObjectURL(url); if (a.parentNode) a.remove(); }, 800);
}
function downloadDocx(name, title, md) {
  var bytes = IWDocx.build(title, md);
  var blob = new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' });
  downloadBlob(name, blob);
}
function buildStandaloneHtml(title, md, blurb) {
  var css = 'html,body{margin:0;padding:0;background:#f5f1e8;color:#211d18}' +
    'body{font-family:"Songti SC","Noto Serif SC","Source Han Serif SC","STSong","SimSun",Georgia,serif;line-height:2.05;font-size:17px}' +
    '.book{max-width:760px;margin:0 auto;padding:56px 46px 80px;background:#fffdf8;border-left:1px solid #e3dccd;border-right:1px solid #e3dccd;min-height:100vh;box-shadow:0 0 60px rgba(33,29,24,.08)}' +
    '.blurb{font-size:14px;color:#7c7465;letter-spacing:.04em;border-left:3px solid #b0392a;padding:4px 0 4px 12px;margin:0 0 26px;line-height:1.9}' +
    'h1{font-size:30px;text-align:center;letter-spacing:.12em;line-height:1.4;margin:10px 0 28px;font-weight:700}' +
    'h2{font-size:21px;margin:40px 0 18px;letter-spacing:.08em;font-weight:700;padding-bottom:8px;border-bottom:1px solid #ede7da}' +
    'h3{font-size:18px;margin:26px 0 12px} p{margin:0 0 14px;text-indent:2em}' +
    'blockquote{margin:14px 0;padding:8px 15px;border-left:3px solid #d8b2a7;background:#faf7f0;font-size:15px;color:#4b4237;text-indent:0}' +
    'ul,ol{padding-left:24px} li{margin:4px 0} hr{border:0;border-top:1px solid #e3dccd;margin:26px 0}' +
    'pre{background:#24201b;color:#efe6d6;padding:12px;border-radius:8px;overflow:auto;font-size:12.5px;font-family:ui-monospace,Menlo,monospace;line-height:1.7;text-indent:0}' +
    'code{font-family:ui-monospace,Menlo,monospace;font-size:.9em;background:#f0ece4;padding:1px 5px;border-radius:4px}' +
    'table{width:100%;border-collapse:collapse;font-size:14px;font-family:-apple-system,"PingFang SC",sans-serif;margin:12px 0} th,td{border:1px solid #e3dccd;padding:6px 9px;text-align:left} th{background:#faf7f0}' +
    'a{color:#b0392a} img{max-width:100%}' +
    '.footer{margin-top:48px;padding-top:16px;border-top:1px solid #ede7da;font-size:12px;color:#a69d8c;text-align:center;font-family:-apple-system,"PingFang SC",sans-serif;text-indent:0}' +
    '@media(max-width:640px){.book{padding:26px 18px 48px;border:0}body{font-size:16px}h1{font-size:24px}}' +
    '@media print{body{background:#fff}.book{box-shadow:none;border:0;max-width:none;padding:0}}';
  return '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<title>' + esc(title || '成书') + '</title><style>' + css + '</style></head><body><main class="book">' +
    (blurb ? '<p class="blurb">' + esc(blurb) + '</p>' : '') + mdToHtml(md || '') +
    '<div class="footer">由 InkWeave 合笔 · 小说工坊导出；AI 生成内容标识见正文末尾。</div></main></body></html>';
}
function downloadBookHtml(name, title, md, blurb) { downloadText(name, buildStandaloneHtml(title, md, blurb), 'text/html;charset=utf-8'); }

/* ------------------------------------------------------------------ 分享 / 备份 / 恢复 */
async function shareBook() {
  var p = S.project || {}; var title = p.title || '成书'; var blurb = (S.studio && S.studio.blurb) || '';
  var text = '《' + title + '》' + (blurb ? '\n「' + blurb + '」' : '') + '\n—— 来自 InkWeave 合笔 · 小说工坊';
  if (typeof navigator !== 'undefined' && navigator.share) {
    try { await navigator.share({ title: title, text: text }); return; }
    catch (e) { if (e && e.name === 'AbortError') return; }
  }
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      toast('已复制书名与腰封，可粘贴到手机、社区或笔记软件', 'ok', 3600); return;
    }
  } catch (e) { /* ignore */ }
  toast(text, '', 5000);
}

async function exportProjectBackup(pid, project) {
  try {
    markSaving('整书备份');
    var uidv = (S.session && S.session.user && S.session.user.id) || '';
    var p = project || await IWCloud.db.getProject(pid);
    if (!p) throw new Error('未找到书稿');
    var sources = await IWCloud.db.listSources(pid) || [];
    var docs = await IWCloud.db.listDocuments(pid) || [];
    var chats = [];
    try { chats = await IWCloud.db.listChat(pid, uidv, 1500) || []; } catch (e) { chats = []; }
    var studioDoc = docs.filter(function (d) { return d.kind === 'studio'; }).sort(function (a, b) { return (Number(b.id) || 0) - (Number(a.id) || 0); })[0] || null;
    var studioContent = studioDoc ? studioDoc.content : ((String(S.pid) === String(pid) && S.studio) ? JSON.stringify(S.studio) : null);
    var backup = {
      app: 'InkWeave', format: 'inkweave-backup', version: 1, exported_at: new Date().toISOString(),
      project: { title: p.title || '未命名', topic: p.topic || '', brief: p.brief || {}, status: p.status || 'draft', cover_color: p.cover_color || '0', words: p.words || 0, metrics: p.metrics || {} },
      studio: studioContent,
      sources: sources.map(function (s) {
        var t = s.tags_json; if (typeof t === 'string') { try { t = JSON.parse(t); } catch (e) { t = {}; } }
        return { source_type: s.source_type, title: s.title, creator: s.creator, year: s.year, publisher: s.publisher, locator: s.locator, url: s.url, quote: s.quote, summary: s.summary, credibility: s.credibility, rights: s.rights, privacy: s.privacy, tags_json: t || {}, origin: s.origin };
      }),
      documents: docs.filter(function (d) { return d.kind && d.kind !== 'studio' && d.kind !== 'chapter_draft'; }).map(function (d) {
        return { kind: d.kind, title: d.title, content: d.content, version: d.version || 1, words: d.words || 0, note: d.note, author: d.author, created_at: d.created_at };
      }),
      chats: chats.slice(-800).map(function (c) {
        var mj = c.meta_json; if (typeof mj === 'string') { try { mj = JSON.parse(mj); } catch (e) { mj = {}; } }
        return { role: c.role, content: c.content, meta_json: mj || {}, created_at: c.created_at };
      })
    };
    var name = String(p.title || '书稿').replace(/[\\/:*?"<>|]+/g, '_').slice(0, 40) + '-合笔备份.json';
    downloadText(name, JSON.stringify(backup, null, 2), 'application/json;charset=utf-8');
    markSaved('整书备份已导出');
    toast('整书备份已生成：' + backup.documents.length + ' 份文档、' + backup.sources.length + ' 条素材、' + backup.chats.length + ' 条会议实录', 'ok', 4200);
  } catch (e) { markSaveError('整书备份', e); toast('备份失败：' + IWCloud.errMsg(e), 'bad'); }
}

function openRestoreBackup() {
  if (S.running) { toast('编辑部还在工作，先停止再恢复备份', ''); return; }
  var parsed = null;
  openModal({
    title: '从整书备份恢复', size: 'wide',
    body: '<div class="alert" style="margin-bottom:12px"><span class="ic">⇪</span><span>选择之前用「导出与交付 → 整书备份 .json」下载的文件。恢复会<b>新建一本「（恢复）」书稿</b>，包含章节版本、创作圣经、审读、资料与会议实录，不会覆盖现有书稿。</span></div>' +
      '<div class="ib-drop" id="ibr-drop"><div class="id-t">点击选择备份文件，或把 .json 拖到这里</div><div class="id-d">格式：InkWeave 合笔 · 整书备份（inkweave-backup）</div><input type="file" id="ibr-input" accept=".json,application/json"></div>' +
      '<div class="ib-picked" id="ibr-picked">还没有选择文件</div>' +
      '<div id="ibr-prev"></div>',
    footer: '<button class="btn" data-x="cancel">取消</button><button class="btn primary" data-x="go" id="ibr-go" disabled>恢复为新书</button>',
    onMount: function (m, close) {
      $('[data-x="cancel"]', m).onclick = close;
      var drop = $('#ibr-drop', m), input = $('#ibr-input', m), picked = $('#ibr-picked', m), prev = $('#ibr-prev', m), go = $('#ibr-go', m);
      drop.onclick = function (e) { if (e.target !== input) { try { input.click(); } catch (err) { /* ignore */ } } };
      ['dragenter', 'dragover'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add('over'); }); });
      ['dragleave', 'dragend'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove('over'); }); });
      drop.addEventListener('drop', function (e) { e.preventDefault(); drop.classList.remove('over'); if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) loadFile(e.dataTransfer.files[0]); });
      input.onchange = function () { if (input.files && input.files[0]) loadFile(input.files[0]); };
      async function loadFile(file) {
        try {
          var txt = await readFileText(file); var obj = JSON.parse(txt);
          if (!obj || obj.app !== 'InkWeave' || obj.format !== 'inkweave-backup' || !obj.project) throw new Error('这不是合笔的整书备份文件');
          parsed = obj;
          picked.innerHTML = '已读取：<b>' + esc(file.name) + '</b>';
          prev.innerHTML = '<div class="card mt12"><div class="card-h"><h3>' + esc(obj.project.title || '未命名') + '</h3><span class="sub">导出于 ' + esc(String(obj.exported_at || '').slice(0, 19).replace('T', ' ')) + '</span></div>' +
            '<div class="kv"><span class="k">书名</span><span>' + esc(obj.project.title || '未命名') + '</span>' +
            '<span class="k">状态</span><span>' + esc((STATUS_META[obj.project.status] || STATUS_META.draft).label) + '</span>' +
            '<span class="k">章节/文档</span><span>' + ((obj.documents || []).length) + ' 份</span>' +
            '<span class="k">资料</span><span>' + ((obj.sources || []).length) + ' 条</span>' +
            '<span class="k">会议实录</span><span>' + ((obj.chats || []).length) + ' 条</span></div></div>';
          go.disabled = false;
        } catch (e) { parsed = null; go.disabled = true; prev.innerHTML = '<div class="alert bad mt12"><span class="ic">!</span><span>' + esc((e && e.message) || '读取失败') + '</span></div>'; }
      }
      go.onclick = async function () {
        if (!parsed || go.disabled) return;
        go.disabled = true; go.innerHTML = '<span class="spin"></span> 正在恢复…';
        markSaving('恢复备份');
        try {
          var newP = await restoreBackup(parsed);
          markSaved('备份已恢复为新书');
          close();
          try { var list = await IWCloud.db.listProjects(); if (list) S.projects = list; } catch (e) { /* ignore */ }
          toast('已恢复为《' + newP.title + '》', 'ok', 3600);
          S.autoStartFor = null;
          location.hash = '#/p/' + newP.id;
        } catch (e) { markSaveError('恢复备份', e); go.disabled = false; go.textContent = '恢复为新书'; toast('恢复失败：' + IWCloud.errMsg(e), 'bad', 5000); }
      };
    }
  });
}
async function restoreBackup(obj) {
  var bp = obj.project || {};
  var studioObj = null; if (obj.studio) { try { studioObj = typeof obj.studio === 'string' ? JSON.parse(obj.studio) : obj.studio; } catch (e) { studioObj = null; } }
  var phase = studioObj && studioObj.phase;
  var status = (bp.status === 'done' && phase === 'done') ? 'done' : 'draft';
  var title = ((bp.title || '恢复的书稿') + '（恢复）').slice(0, 80);
  var p = await IWCloud.db.createProject({ title: title, topic: bp.topic || '', brief: bp.brief || {}, status: status, cover_color: bp.cover_color || '0', words: bp.words || 0, metrics: bp.metrics || {} });
  if (!p || !p.id) throw new Error('创建恢复项目失败');
  var newId = p.id;
  if (obj.studio) {
    await IWCloud.db.addDocument({ project_id: newId, kind: 'studio', title: '编辑部状态', content: typeof obj.studio === 'string' ? obj.studio : JSON.stringify(obj.studio), version: 1, words: 0, note: '程序状态，勿手改', author: 'system' });
  }
  var srcs = obj.sources || [];
  for (var i = 0; i < srcs.length; i++) {
    var s = srcs[i]; if (!s || !s.title) continue;
    try {
      await IWCloud.db.addSource({
        project_id: newId, card_id: 'restore-' + uid(), source_type: s.source_type || 'other', title: String(s.title).slice(0, 140),
        creator: s.creator || null, year: s.year || null, publisher: s.publisher || null, locator: s.locator || null, url: s.url || null,
        quote: s.quote || null, summary: s.summary || '', credibility: parseInt(s.credibility, 10) || 3,
        rights: s.rights || 'cite-only', privacy: s.privacy || 'green', origin: s.origin || 'human-cloud', tags_json: s.tags_json || {}
      });
    } catch (e) { /* 单条资料恢复失败不阻塞整书 */ }
  }
  var docs = obj.documents || [];
  for (var j = 0; j < docs.length; j++) {
    var d = docs[j]; if (!d || !d.kind) continue;
    try {
      await IWCloud.db.addDocument({ project_id: newId, kind: d.kind, title: d.title || null, content: d.content || '', version: parseInt(d.version, 10) || 1, words: parseInt(d.words, 10) || 0, note: d.note || null, author: d.author || null });
    } catch (e) { /* ignore single */ }
  }
  var chats = (obj.chats || []).slice(-200);
  for (var k = 0; k < chats.length; k++) {
    var c = chats[k]; if (!c || !c.content) continue;
    var mj = c.meta_json; if (typeof mj === 'string') { try { mj = JSON.parse(mj); } catch (e) { mj = {}; } }
    try { await IWCloud.db.addChat({ project_id: newId, role: c.role === 'user' ? 'user' : 'assistant', content: c.content, meta_json: mj || {} }); } catch (e) { /* ignore single */ }
  }
  return { id: newId, title: title };
}
