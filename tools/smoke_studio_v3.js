/* v3.0 小说工坊 —— jsdom 端到端模拟冒烟（桩 IWCloud：内存云表 + 桩大模型流式发言）
 * 覆盖：登录态启动 → 开新书（自动导播）→ 选题会 5 轮 → 采风/灵感/争论 → 创作圣经 →
 *       逐章（写/批/改/验收/润色）→ 会审（四方发言）→ 拍板 → 付印核验；
 *       各页签渲染、灵枢画布节点/连线/抽屉、人工修订、@ 插话、再采一批；
 *       再开一本「圆桌拍板」模式，验证 Needs-you 拍板卡片点击（选题 + 付印）。
 */
'use strict';
const fs = require('fs');
const path = require('path');
/* 运行：NODE_PATH=<包含 jsdom 的 node_modules> node tools/smoke_studio_v3.js */
const { JSDOM, VirtualConsole } = require('jsdom');

const WEB = require('path').resolve(__dirname, '..', 'inkweave', 'web');
const errors = [];
const warnings = [];
const vc = new VirtualConsole();
vc.on('jsdomError', (e) => errors.push('jsdomError: ' + ((e && (e.stack || e.message)) || e)));
vc.on('error', (...a) => errors.push('console.error: ' + a.map(String).join(' ')));
vc.on('warn', (...a) => warnings.push(a.map(String).join(' ')));

const pageHtml = '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>smoke</title></head><body>' +
  '<div id="app" class="hidden"></div><div id="login-root"></div><div id="modal-root"></div><div id="drawer-root"></div><div id="toasts"></div>' +
  '</body></html>';
const dom = new JSDOM(pageHtml, {
  url: 'http://127.0.0.1:8766/#/home',
  runScripts: 'dangerously',
  pretendToBeVisual: true,
  virtualConsole: vc,
});
const window = dom.window;
window.addEventListener('error', (e) => errors.push('window.error: ' + ((e.error && e.error.stack) || e.message)));
window.addEventListener('unhandledrejection', (e) => errors.push('unhandledrejection: ' + ((e.reason && e.reason.stack) || e.reason)));
window.publicConfig = { endpoint: 'https://demo.example.app.workbuddy.host', publishableKey: 'wbpk_test', oauthRelayBaseUrl: 'https://relay.example/oauth' };

/* ------------------------------------------------------------------ 内存云表 */
const now = () => new Date().toISOString();
let seq = { p: 1, s: 100, d: 100, c: 100 };
const store = { projects: [], sources: [], documents: [], chats: [], settings: {}, capsules: [] };

function seedProject(p) {
  store.projects.push(Object.assign({
    owner_id: 'u1', owner_name: '写作者', topic: '', status: 'draft', cover_color: '0',
    words: 0, metrics: {}, created_at: now(), updated_at: now(),
  }, p));
}
seedProject({
  id: 'p1', title: '未命名新书', topic: '雾港',
  brief: { seed: '雾港的守夜人名册每到雨夜就多出一个陌生名字', genre: '悬疑推理', chapters: 4, target_words: 800, mode: 'auto', recipe: 'fog-harbor', tone: '冷雨里的悬疑' },
});

function clone(x) { return x == null ? x : JSON.parse(JSON.stringify(x)); }
function findProj(id) { return store.projects.filter((p) => String(p.id) === String(id))[0]; }

/* ------------------------------------------------------------------ 模型桩 */
const log = { calls: 0, unmatched: [], models: {}, jsonCalls: 0, proseCalls: 0, speechCalls: 0 };
const MODELS = [
  { id: 'deepseek-chat', name: 'DeepSeek V3' }, { id: 'deepseek-reasoner', name: 'DeepSeek R1' },
  { id: 'glm-4.5', name: 'GLM-4.5' }, { id: 'qwen3-235b', name: 'Qwen3' },
  { id: 'hunyuan-t1', name: '混元 T1' }, { id: 'kimi-k2', name: 'Kimi K2' }, { id: 'doubao-pro', name: '豆包 Pro' },
];
const CAST = ['岑九', '许照', '阿蕖', '罗四'];
const PROSE_LINES = [
  '雨落在雾港的石阶上，A把灯芯挑亮，听见码头尽头传来铁链拖过水面的声音。',
  'B没有抬头，只把那本翻旧的名册往桌面中间推了推，指尖停在一个被墨涂掉的名字上。',
  '“你确定今晚会有人来？”A问。B把窗推开一条缝，潮气卷着煤烟灌进来，墙角那只挂钟仍旧停在十三点。',
  '他们没有再说话。雨声把屋里的每一件旧物都敲得很响：账本、铜钥匙、半截蜡烛，还有门后那件不属于任何人的雨衣。',
  'A忽然想起许多年前的一个清晨，B站在同一扇门前，说这地方只收留走投无路的人，不问来处。',
  '钟摆终于动了一下。门外有人轻轻叩了三下，停一停，又叩了两下——那是只有他们两个人知道的暗号。',
  'B把名册合上，掌心压在封皮上，低声说：“别急着开门，先听清楚他的脚步声有几道。”',
  '码头的雾从窗缝里渗进来，带着咸腥和冷铁的味道。A伸手把灯罩压低，火苗在玻璃里缩成一小粒黄豆。',
  '“名册上多出来的那个名字，笔迹是新的。”B说，“墨还没干透。”',
  'A把手指按在那一行字上，纸面微微发涩，像是有人刚刚在这里停过笔，又匆匆离开。',
  '楼下传来板车碾过石子的声响，一声长，两声短。B抬眼看了看门，没有动。',
  '“他们今晚不会走正门。”A把钥匙从抽屉里摸出来，铜齿上还沾着去年冬天的蜡。',
  '雨幕里有人撑伞站着，伞骨断了一根，水顺着缺口淌成一条细线。',
  'B把桌上的旧账本翻到最后一页，那里画着一只没有指针的钟，旁边写着一个被划掉的名字。',
  '“如果来的人报得出这个名字，”B顿了顿，“就别让他进门。”',
  'A点头，把外套搭在椅背上，走到门后，耳朵贴近木板。门外安静得能听见自己的心跳。',
];
function proseLine(i, no) {
  const a = CAST[(no + i) % 4], b = CAST[(no + i + 1) % 4];
  return PROSE_LINES[i % PROSE_LINES.length].replace(/A/g, a).replace(/B/g, b);
}
function makeChapter(no, title, stage) {
  let out = '## 第' + no + '章 ' + title + '\n\n';
  for (let i = 0; i < 16; i++) out += proseLine(i + (no % 3), no) + '\n\n';
  const tails = {
    draft: '门外的人又敲了一次。这一次，只有一声。',
    revise: '门外的人又敲了一次，只有一声。A把钥匙攥紧，指节发白——他知道，名册上那个名字今晚就要自己走进来。',
    polish: '门外只余一声轻叩，像雨滴落在旧铁皮上。A攥紧钥匙，指节发白。名册上那个名字，今晚要自己走进来。',
    final: '天光落在名册封皮上，像一层薄盐。A把门打开，雾里站着的人抬起头，叫出了那个被划掉的名字。',
  };
  out += (tails[stage] || tails.draft) + '\n';
  return out;
}

function extractChapter(user) {
  let m = user.match(/第一行「## 第\s*(\d+)\s*章\s*([^」]+)」/);
  if (m) return { no: Number(m[1]), title: m[2].trim() };
  m = user.match(/写第\s*(\d+)\s*章《([^》]+)》/);
  if (m) return { no: Number(m[1]), title: m[2].trim() };
  m = user.match(/第\s*(\d+)\s*章/);
  return m ? { no: Number(m[1]), title: '无题' } : { no: 1, title: '无题' };
}

const BIBLE = {
  theme: '名字是活人被记住的唯一证据',
  tone: '冷雨、克制、短句推进',
  chapters: [
    { no: 1, title: '多出来的名字', purpose: '名册雨夜多出一个陌生名字，岑九决定不让人进门', hook: '门外的人报出了那个名字', pov: '岑九' },
    { no: 2, title: '停在十三点的钟', purpose: '修钟匠阿蕖发现停摆的钟与名册有关', hook: '钟摆自己动了', pov: '阿蕖' },
    { no: 3, title: '旧值班簿', purpose: '许照翻出旧港务局的值班簿，发现名字被涂改过', hook: '涂改的墨迹是新的', pov: '许照' },
    { no: 4, title: '认名字', purpose: '岑九开门，认出雨里的人，做出选择', hook: '结局余味：名册被合上', pov: '岑九' },
  ],
  characters: [
    { name: '岑九', role: '守夜人', want: '守住名册', secret: '名册上被划掉的是他自己', voice: '话少，爱用短句', arc: '从守门到开门' },
    { name: '许照', role: '港务员', want: '查清值班簿', secret: '他改过一笔', voice: '爱追问细节', arc: '从躲闪到坦白' },
    { name: '阿蕖', role: '修钟匠', want: '修好挂钟', secret: '她听得见钟的走时', voice: '轻，准', arc: '从旁观到介入' },
    { name: '罗四', role: '老船主', want: '当晚出海', secret: '他认得雨里的人', voice: '沙哑，爱绕弯', arc: '从沉默到作证' },
  ],
  rules: ['雾港的钟停在十三点，只有名册变动时才会走', '名册只在雨夜增页', '被划掉的名字不能当面相认'],
  motifs: ['停在十三点的挂钟', '雨衣', '名册封皮上的盐粒'],
  avoid: ['不要用失忆解释一切', '不要写超自然打斗', '不要用梦境反转'],
};

function jsonSpeech(key) {
  const map = {
    cuts: '我先去跑三个地方：老码头、修钟铺、港务局旧档。星野，你先别急着起高概念，看看哪条切口底下真有东西。',
    seeds: '闻汐的切口里，修钟铺那条最勾我。我抛三颗种子，第二个最野，白露你尽管挑。',
    critique: '我挨个说：种子1太像旧案翻新；种子2有劲，但结局最容易滑向廉价反转；种子3撑不起四章。种子2我还是看好。',
    authorPick: '白露挑得对。我最想写种子2——雨夜、名册、多出来的那个名字。我脑子里第一个画面，是有人在门外敲了三下，又停一停。',
    editor: '争到这儿差不多了。闻汐的切口保住了地方感，星野的种子2最有余味，白露的冷水让结局不落俗。书名就定《雾港第二夜》。',
    cards: '我挑了七张能用的：码头规矩、修钟行的账、旧港务局值班簿。最后一张碰了真实隐私，标红，只当氛围不引原文。',
    sparks: '闻汐那张修钟铺的素材点燃了我。我给它三颗火花，再补两个反直觉的点子，别让反转只是换个人。',
    bible: '这本书写什么、守什么、躲什么，我定了章程。四章一人推一步，每章末尾必须留一个能翻页的钩子。',
    review: '这一章我读完了。最亮的是雨夜认名字那段，但中段解释太多，得删；结尾的钩子留着，别解释它。',
    finalCritic: '全书通读完了。语言有冷雨的质感，结构四章递进清楚，最亮的是最后一章开门那一句；仍可打磨的是第三章中段的说明。',
    finalMuse: '这本书有灵魂。最让我坐直的是钟摆自己动的那一下；遗憾是第二章本来可以更野。',
    finalScout: '我把地方、行当和器物细节又核了一遍，风险低。有两处需要作者再核实，素材没有越界使用。',
    editorFinal: '综合白露的评分和闻汐的核查，这本书可以付印。我写了编辑手记和腰封，不吹牛，只留一句钩子。',
    scoutMore: '我又翻了三张出来，都是能直接当道具的细节：修钟行的铜齿、码头的歇工暗号、旧船票的印章。',
  };
  return map[key] || '';
}

function buildJson(user) {
  if (user.includes('选题会·第一步')) {
    return { key: 'cuts', data: { cuts: [
      { title: '码头守夜人名册', angle: '从谁在册、谁不在册切入', details: '雾港老码头至今有守夜人轮值，名册上记姓名与时辰，雨夜换页', need_verify: ['守夜人轮值是否仍存续'] },
      { title: '修钟行的规矩', angle: '钟为什么停在十三点', details: '旧时修钟铺修一座钟要留一枚旧齿，寓意时间有凭据', need_verify: ['修钟铺是否留旧齿'] },
      { title: '港务局旧值班簿', angle: '被涂改的墨迹', details: '值班簿修改处会盖校正章，没有章的涂改多半有问题', need_verify: ['旧值班簿是否盖校正章'] },
    ] } };
  }
  if (user.includes('选题会·第二步')) {
    return { key: 'seeds', data: { seeds: [
      { title: '名册上的陌生人', logline: '守夜人发现名册雨夜多出一个陌生名字，而全镇没人认得他。', hook: '那个名字的笔迹，和守夜人自己的一模一样。', conflict: '守夜人想守住名册，港务员想查清来历，雨里的人只想被认出来。', ending: '名册合上，名字留下了。' },
      { title: '雾港第二夜', logline: '一座只在雨夜增页的名册，逼着守夜人面对自己被划掉的过去。', hook: '名册上被墨涂掉的最后一个名字，是他自己。', conflict: '开门意味着承认自己早已被除名，不开门则要看着别人被忘掉。', ending: '他开了门，却没有人叫出他的名字。' },
      { title: '十三点的挂钟', logline: '修钟匠发现全镇的旧钟都停在十三点，只有名册变动时才走。', hook: '钟摆动的那晚，她的名字出现在扉页上。', conflict: '她想修好钟，守夜人想让它继续停着。', ending: '钟修好了，时间却开始往回走。' },
    ] } };
  }
  if (user.includes('选题会·第三步')) {
    return { key: 'critique', data: { pick: 1, rank: [1, 0, 2], critique: [
      { index: 0, verdict: '俗套', problem: '笔迹相同是好钩子，但走向太像常见的替身悬疑，撑四章会靠信息差硬拖，可以救但要换结局。' },
      { index: 1, verdict: '有劲', problem: '被除名的人守名册，这个反差够狠；但要小心结局滑向廉价的自我感动，开门那一下必须冷。' },
      { index: 2, verdict: '有劲', problem: '钟的设定太方便，容易把所有巧合都推给钟；除非把钟写成只是计时，不负责解释。' },
    ], fatal: '种子3最容易写成设定说明文，撑不起人物。' } };
  }
  if (user.includes('选题会·第四步')) {
    return { key: 'authorPick', data: { pick: 1, why: '被划掉的人在替别人守名册，这个画面本身就够写四章，而且结尾不用解释。', first_scene: '雨夜，老码头，守夜人站在门后，听门外的人敲了三下，停一停，又敲两下。' } };
  }
  if (user.includes('选题会·第五步·拍板')) {
    return { key: 'editor', data: { pick: 1, book_title: '雾港第二夜', tone_line: '冷雨里，一次不肯低头的认人', rationale: '种子2最有余味：守人者自己不在名册上，开门不是救赎，只是承认。书名取「第二夜」，因为第一夜已经发生过一次，没人记得。' } };
  }
  if (user.includes('采风·素材卡')) {
    return { key: 'cards', data: { cards: [
      { type: 'gazetteer', title: '雾港码头守夜旧规', creator: '雾港地方志编纂室', year: '1998', summary: '记载码头守夜人轮值、名册换页与雨夜歇工的旧时规矩，可作门房与暗号的场景依据。', quote: '逢雨夜换页，守夜人不得离灯。', credibility: 4, privacy: 'green', rights: 'cite-only', tags: ['码头', '守夜', '礼俗'], need_verify: false },
      { type: 'book', title: '旧时修钟行的凭据', creator: '待考', year: '待考', summary: '修钟匠修完一座钟会留一枚旧齿作为凭据，镇上的老钟铺多藏有一匣旧齿。', quote: '', credibility: 3, privacy: 'green', rights: 'cite-only', tags: ['修钟', '器物'], need_verify: true },
      { type: 'newspaper', title: '航运停摆那一年的码头', creator: '待考', year: '1987', summary: '航运停摆期间，码头靠守夜人通宵点灯维持航道标志，街坊轮流送热汤。', quote: '灯不灭，船就还记得回来的路。', credibility: 3, privacy: 'green', rights: 'cite-only', tags: ['航运', '旧闻'], need_verify: true },
      { type: 'forum', title: '老住户口中的「十三点」', creator: '待考', year: '2006', summary: '几位老住户都提到，镇上的旧挂钟曾集体停在十三点，修理后仍偶有停摆。', quote: '', credibility: 2, privacy: 'green', rights: 'inspiration-only', tags: ['挂钟', '口述'], need_verify: true },
      { type: 'book', title: '方言里的「认名字」', creator: '待考', year: '待考', summary: '雾港一带有「认名字」的说法：被人当面叫出名字，才算真正回了家。', quote: '叫得出名字，才算进得了门。', credibility: 3, privacy: 'green', rights: 'cite-only', tags: ['方言', '人情'], need_verify: true },
      { type: 'magazine', title: '雨夜敲门的三长两短', creator: '待考', year: '1992', summary: '旧时码头工人用敲门节奏辨识来人，三长两短表示自家人，值得写成一场戏。', quote: '', credibility: 2, privacy: 'green', rights: 'cite-only', tags: ['暗号', '码头'], need_verify: true },
      { type: 'internal', title: '港务局旧值班簿（保密）', creator: '未知', year: '1987', summary: '一份不该外传的内部值班记录，涉及真实在册人员的私人信息，只能作氛围参考，不可引用。', quote: '这是不该被原样搬进正文的保密引文', credibility: 4, privacy: 'red', rights: 'forbidden', tags: ['保密', '内部'], need_verify: true },
    ], verify_notes: ['旧时修钟行是否真的留旧齿作为凭据，需作者核实', '港务局旧值班簿属保密内部材料，不得引用原文'] } };
  }
  if (user.includes('灵感碰撞·火花')) {
    return { key: 'sparks', data: { sparks: [
      { image: '停在十三点的挂钟', motif: '时间只对活人走', from: '[4] 老住户口中的「十三点」', where: '贯穿', why: '每次钟摆动一下，就有人被记住或被忘掉' },
      { image: '门后那件不属于任何人的雨衣', motif: '无名者的位置', from: '[1] 雾港码头守夜旧规', where: '开头', why: '开门前先看见雨衣，悬念立刻落地成一个实物' },
      { image: '三下、停一停、两下', motif: '自家人与外人', from: '[6] 雨夜敲门的三长两短', where: '结尾', why: '敲门节奏重复两次，第二次变了节奏就翻盘' },
    ], twists: ['开门之后，门外站着的人反而叫出了守夜人的名字', '名册被划掉的名字不是被抹去，而是被写进了守夜人的位置'] } };
  }
  if (user.includes('【你的任务｜创作圣经】')) {
    return { key: 'bible', data: { bible: BIBLE } };
  }
  if (user.includes('【你的任务｜责编审读】')) {
    return { key: 'review', data: { score: 84, bright: '结尾那声轻叩不解释，留白很好，务必守住。', issues: [
      { quote: '他们没有再说话。', problem: '中段连续三段都在解释名册来历，节奏垮掉。', fix: '删掉两段说明，把来历压进一个具体动作，比如让阿蕖摸到钟后的旧齿。' },
      { quote: '“你确定今晚会有人来？”', problem: '这句对白太像交代信息，不像两个熟人说话。', fix: '改成一句带刺的短问：「你听，脚步声是不是停了一下？」' },
    ], must_fix: '删掉中段解释性段落，把名册来历压进动作与对白。' } };
  }
  if (user.includes('终审会·责编总评')) {
    return { key: 'finalCritic', data: { scores: { 结构: 84, 人物: 83, 语言: 86, 张力: 82, 原创: 85, 克制: 87 }, score: 84.5, verdict: '有冷雨的质感，结构完整，结尾克制；第三章中段仍可再压。', best_line: '门外只余一声轻叩，像雨滴落在旧铁皮上。', top_issues: [
      { quote: '第 3 章', problem: '第三章中段对值班簿的说明偏多，泄了气。', fix: '把值班簿的来历删到两句，留一个涂改动作即可。' },
      { quote: '第 2 章', problem: '修钟匠的动机交代略晚。', fix: '让阿蕖在第一次出场就碰一下钟后的旧齿。' },
    ] } };
  }
  if (user.includes('终审会·灵感师视角')) {
    return { key: 'finalMuse', data: { originality: 86, delight: '钟摆终于动了一下，却没有解释为什么——这种克制最难得。', regret: '第二章本来可以更野：让阿蕖干脆把钟拆了，别只摸旧齿。' } };
  }
  if (user.includes('终审会·采风核查')) {
    return { key: 'finalScout', data: { risk: '低', unverified: ['修钟行留旧齿的风俗需作者核实', '「三长两短」敲门暗号是否在雾港一带有据可查'], misused: [] } };
  }
  if (user.includes('终审拍板')) {
    return { key: 'editorFinal', data: { pass: true, verdict: '准予付印', editor_note: '这本书写的是被记住有多难：守夜人守着一本不属于自己的名册，最后开门认人。最值得看的是结尾那声轻叩与开门之间的一段沉默。遗憾是第三章仍偏解释。', blurb: '雨夜多出一个名字，守门的人却不在册上。' } };
  }
  if (user.includes('终审定调')) {
    return { key: 'editorFinal', data: { verdict: '准予付印', editor_note: '这本书写的是被记住有多难：守夜人守着一本不属于自己的名册，最后开门认人。最值得看的是结尾那声轻叩与开门之间的一段沉默。遗憾是第三章仍偏解释。', blurb: '雨夜多出一个名字，守门的人却不在册上。' } };
  }
  if (user.includes('再采一批')) {
    return { key: 'scoutMore', data: { cards: [
      { type: 'book', title: '修钟行的铜齿匣', creator: '待考', year: '待考', summary: '旧时修钟铺的师傅会把换下来的铜齿收进木匣，说是给时间留个凭据。', quote: '齿旧了，钟才记得自己走过。', credibility: 3, privacy: 'green', rights: 'cite-only', tags: ['修钟', '器物'], need_verify: true },
      { type: 'newspaper', title: '码头歇工的梆子声', creator: '待考', year: '1984', summary: '码头歇工以梆子为号，一长两短是收工，三长是外船靠岸。', quote: '', credibility: 3, privacy: 'green', rights: 'cite-only', tags: ['码头', '暗号'], need_verify: true },
      { type: 'gazetteer', title: '旧船票上的潮汐章', creator: '雾港档案馆', year: '1991', summary: '旧船票背面盖潮汐章，标注当日涨落时刻，是识别年代的一个小道具。', quote: '', credibility: 4, privacy: 'green', rights: 'public-domain', tags: ['船票', '年代'], need_verify: false },
    ], verify_notes: ['铜齿匣的说法来自老师傅口述，需核实'] } };
  }
  return null;
}

function detectProseStage(user) {
  if (user.includes('【你的任务｜写第') || user.includes('【你的任务｜写第 ')) return 'draft';
  if (user.includes('【你的任务｜修订】')) return 'revise';
  if (user.includes('【你的任务｜润色统稿】')) return 'polish';
  if (user.includes('【你的任务｜终审修订】')) return 'final';
  return '';
}

function buildSpeech(user) {
  let key = '', mode = '';
  if (user.includes('给闻汐和星野泼点冷水')) { key = 'debateCritic'; mode = 'critic'; }
  else if (user.includes('白露在挑你的刺')) { key = 'debateScout'; mode = 'scout'; }
  else if (user.includes('素材和火花都摆桌上了')) { key = 'debateAuthor'; mode = 'author'; }
  else if (user.includes('对比你上一轮的必改项')) key = 'verdict';
  else if (user.includes('听了三位同事的终审意见')) key = 'authorFinal';
  else if (user.includes('写作者刚才在圆桌上对你说')) { key = 'humanReply'; mode = 'human'; }
  if (!key) return null;
  const texts = {
    debateCritic: '我先泼冷水：那张「港务局旧值班簿」不能当事实用，闻汐你自己也标了保密，只配当氛围。星野的「停在十三点的钟」有点方便，别让钟替所有人背锅。真能用的是修钟行留旧齿和敲门暗号，具体、能演。',
    debateScout: '白露说得对，值班簿我当场降级为待考，不带原文，只留「墨迹是新的」这个质感。修钟行留旧齿我有把握，老师傅确实会留一枚旧齿当凭据；敲门的三长两短，我也愿意换一个更稳的说法：不写规矩，只写节奏。',
    debateAuthor: '这些我不都往小说里塞。我会写一场雨夜的「认名字」戏：岑九在门后数敲门声，许照在楼上翻值班簿，阿蕖摸到钟后的旧齿。值班簿我只用「涂改」这一个动作，原文一个字不引。',
    verdict: '上一轮的必改项改到位了：中段的解释删了，名册来历压进了阿蕖摸旧齿的动作里，节奏比初稿紧。还剩两处小毛病交给苏辞：一是「雨声把旧物敲得很响」这类句子连用两次，二是结尾那声轻叩后面可以再收半句。',
    authorFinal: '三位说的我都听进去了。责编指出的第三章说明偏多，我认；灵感师说第二章可以更野，我保留意见——阿蕖不拆钟，是因为她怕听见钟走。若再改，我先动第三章中段，把值班簿的来历再删两句。',
    humanReply: '你问到点子上了。我的看法是：先把雨夜那场戏的动机压实，别让巧合替人物做决定；要改就先改门后那段数敲门声的节奏，让它短一点、更慌一点。',
  };
  return { key, text: texts[key] || '' };
}

function buildOutput(opts) {
  const sys = String(opts.system || ''), user = String(opts.user || '');
  const isJson = sys.indexOf('<data>') >= 0;
  if (isJson) {
    log.jsonCalls++;
    const hit = buildJson(user);
    if (!hit) { log.unmatched.push('json: ' + user.slice(0, 100)); return { text: '我先说说我的看法。\n<data>{"ok":true}</data>', key: 'fallback' }; }
    const speech = jsonSpeech(hit.key) || '我把想法整理出来了，你们看看。';
    return { text: speech + '\n<data>' + JSON.stringify(hit.data) + '</data>', key: hit.key };
  }
  // 正文模式（写章节）：system 是 proseSystem
  if (sys.indexOf('写小说正文') >= 0) {
    log.proseCalls++;
    const stage = detectProseStage(user);
    const ch = extractChapter(user);
    if (!stage) { log.unmatched.push('prose-no-stage: ' + user.slice(-120)); }
    return { text: makeChapter(ch.no, ch.title || '无题', stage || 'draft'), key: 'prose-' + (stage || '?') };
  }
  // 圆桌只发言、不出 JSON
  const sp = buildSpeech(user);
  if (!sp) { log.unmatched.push('speech: ' + user.slice(-140)); return { text: '我先听到这里，等你们说完我再接。', key: 'fallback-speech' }; }
  log.speechCalls++;
  return { text: sp.text, key: sp.key };
}

function abortErr() { const e = new Error('已停止'); e.name = 'AbortError'; return e; }

function stubStream(opts, onDelta) {
  const res = buildOutput(opts);
  log.calls++;
  log.models[res.key] = (log.models[res.key] || 0) + 1;
  return new Promise((resolve, reject) => {
    if (opts.signal && opts.signal.aborted) return reject(abortErr());
    const text = res.text;
    // 分三段流式吐出，模拟真实逐字上屏；同时验证 <data> 半截标签的隐藏
    const cuts = [Math.max(1, Math.floor(text.length * 0.35)), Math.max(2, Math.floor(text.length * 0.72)), text.length];
    let i = 0, last = 0;
    const tick = () => {
      if (opts.signal && opts.signal.aborted) return reject(abortErr());
      if (i < cuts.length) {
        const chunk = text.slice(last, cuts[i]); last = cuts[i]; i++;
        if (chunk && typeof onDelta === 'function') {
          try { onDelta(chunk); } catch (e) { errors.push('onDelta 抛错: ' + (e && e.stack || e)); }
        }
        return setTimeout(tick, 0);
      }
      resolve({ text: text, usage: { prompt_tokens: 180, completion_tokens: 120, total_tokens: 300 } });
    };
    tick();
  });
}

/* ------------------------------------------------------------------ IWCloud 桩 */
const IWCloud = {
  available: () => true,
  config: () => ({ endpoint: 'https://demo.example.app.workbuddy.host', publishableKey: 'wbpk_test' }),
  errMsg: (e) => (e && (e.message || e.error_description || e.msg)) || String(e || '未知错误'),
  llmErrorInfo: (e) => ({ title: '模型调用失败', message: (e && e.message) || String(e || '') }),
  auth: {
    handleCallback: async () => null,
    getSession: async () => ({ data: { session: { user: { id: 'u1', email: 'writer@example.com', user_metadata: { name: '写作者' } } } } }),
    onChange: () => () => {}, signOut: async () => {}, sendOtp: async () => {}, verifyOtp: async () => {}, startOAuth: async () => {},
  },
  llm: {
    models: async () => clone(MODELS),
    stream: stubStream,
    complete: async (opts) => { let t = ''; await stubStream(opts, (d) => { t += d; }); return { text: t, usage: {} }; },
  },
  storage: {
    async uploadSource(uid, projectId, file) { return 'users/' + uid + '/sources/' + projectId + '/stub-' + Date.now() + '-' + Math.random().toString(36).slice(2, 7) + '-' + (file && file.name || 'file'); },
    async signedUrl(path, ttl) { return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180"><rect width="320" height="180" fill="#d9cbb6"/><text x="24" y="96" font-size="20" fill="#5a4f40">' + String(path).slice(-24) + '</text></svg>'); },
    async download(path) { return null; },
  },
  db: {
    async listProjects() { return store.projects.map(clone).sort((a, b) => String(b.updated_at).localeCompare(String(a.updated_at))); },
    async getProject(id) { return clone(findProj(id)); },
    async createProject(payload) {
      const p = Object.assign({ id: 'p' + (++seq.p), words: 0, metrics: {}, created_at: now(), updated_at: now() }, clone(payload));
      store.projects.push(p); return clone(p);
    },
    async updateProject(id, payload) {
      const p = findProj(id); if (!p) return null;
      Object.assign(p, clone(payload), { updated_at: now() }); return clone(p);
    },
    async deleteProject(id) {
      store.projects = store.projects.filter((p) => String(p.id) !== String(id));
      store.sources = store.sources.filter((s) => String(s.project_id) !== String(id));
      store.documents = store.documents.filter((d) => String(d.project_id) !== String(id));
      store.chats = store.chats.filter((c) => String(c.project_id) !== String(id));
      return 1;
    },
    async listSources(projectId) {
      return store.sources.filter((s) => String(s.project_id) === String(projectId)).map(clone)
        .sort((a, b) => (Number(a.id) || 0) - (Number(b.id) || 0));
    },
    async addSource(payload) {
      const row = Object.assign({ id: 's' + (++seq.s), created_at: now() }, clone(payload));
      store.sources.push(row); return clone(row);
    },
    async deleteSource(id) { store.sources = store.sources.filter((s) => String(s.id) !== String(id)); return 1; },
    async listDocuments(projectId, kind) {
      return store.documents.filter((d) => String(d.project_id) === String(projectId) && (!kind || d.kind === kind))
        .map(clone).sort((a, b) => ((Number(b.version) || 0) - (Number(a.version) || 0)) || ((Number(b.id) || 0) - (Number(a.id) || 0)));
    },
    async addDocument(payload) {
      const row = Object.assign({ id: 'd' + (++seq.d), created_at: now() }, clone(payload));
      store.documents.push(row); return clone(row);
    },
    async updateDocument(id, payload) {
      const row = store.documents.filter((d) => String(d.id) === String(id))[0]; if (!row) return null;
      Object.assign(row, clone(payload), { updated_at: now() }); return clone(row);
    },
    async deleteDocument(id) { store.documents = store.documents.filter((d) => String(d.id) !== String(id)); return 1; },
    async getSettings() { return clone(store.settings); },
    async saveSettings(ownerId, ownerName, prefs) { store.settings = { id: 'st1', owner_name: ownerName, prefs: clone(prefs) }; return clone(store.settings); },
    async listCapsules() { return store.capsules.map(clone); },
    async addCapsule(payload) { const row = Object.assign({ id: 'cap' + (++seq.c), created_at: now() }, clone(payload)); store.capsules.push(row); return clone(row); },
    async deleteCapsule(id) { store.capsules = store.capsules.filter((c) => String(c.id) !== String(id)); return 1; },
    async listChat(projectId, ownerId, limit) {
      const list = store.chats.filter((c) => String(c.project_id) === String(projectId)).map(clone);
      return limit ? list.slice(-limit) : list;
    },
    async addChat(payload) { const row = Object.assign({ id: 'c' + (++seq.c), created_at: now() }, clone(payload)); store.chats.push(row); return clone(row); },
    async clearChat(projectId) { store.chats = store.chats.filter((c) => String(c.project_id) !== String(projectId)); return 1; },
  },
};
window.IWCloud = IWCloud;

/* ------------------------------------------------------------------ 加载脚本（真实浏览器顺序） */
const scripts = ['studio-defs.js', 'app.js', 'studio.js', 'studio-flow.js', 'inbox.js'];
for (const name of scripts) {
  const el = window.document.createElement('script');
  el.textContent = fs.readFileSync(path.join(WEB, name), 'utf8');
  window.document.body.appendChild(el);
}

/* ------------------------------------------------------------------ 工具 */
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(fn, ms, label) {
  const t0 = Date.now();
  for (;;) {
    let v;
    try { v = fn(); } catch (e) { v = false; }
    if (v) return v;
    if (Date.now() - t0 > ms) throw new Error('等待超时: ' + label + ' | S.running=' + window.S.running + ' phase=' + (window.S.studio && window.S.studio.phase) + ' tab=' + window.S.tab + ' pending=' + !!(window.S && window.S.pendingDecision));
    await sleep(15);
  }
}
function assert(cond, msg) { if (!cond) throw new Error('断言失败：' + msg); }
function $(sel, root) { return (root || window.document).querySelector(sel); }
function $$(sel, root) { return Array.prototype.slice.call((root || window.document).querySelectorAll(sel)); }
function text(sel, root) { const el = $(sel, root); return el ? el.textContent : ''; }
const report = [];
function note(k, v) { report.push(k + ': ' + v); }

/* ------------------------------------------------------------------ 主流程 */
(async () => {
  await waitFor(() => window.S && window.S.ready === true, 8000, '应用就绪');
  assert(window.S.projects.length === 1, '应有 1 个种子项目');
  assert(!$('#app').classList.contains('hidden'), '登录后应显示应用壳');
  note('boot', '就绪，项目 1 个，视图=' + (window.location.hash || '#/home'));
  await waitFor(() => $('#view') && $('#view').innerHTML.length > 200, 4000, '首页渲染');
  assert($$('.book-card').length === 1, '书桌应有 1 本书');

  // 打开项目 p1
  window.history.replaceState(null, '', '#/p/p1');
  window.route();
  await waitFor(() => window.S.pid === 'p1' && $('#pj-run'), 5000, '打开项目页');
  await waitFor(() => window.S.tab === 'roundtable' && ($('#rt-empty-start') || $('#rt-feed')), 4000, '圆桌初始渲染');
  assert(text('.rt-empty .re-title').includes('六个人'), '空圆桌应显示六人入座引导');
  assert($$('.rt-seat').length === 6, '空圆桌应有六个席位');

  // 点击「敲钟开会 · 开写 →」真实启动（自动导播模式）
  const startBtn = $('#rt-empty-start') || $('#pj-run');
  assert(startBtn, '应有开始按钮');
  startBtn.click();
  await waitFor(() => window.S.running === true, 3000, '点击后进入运行态');
  await waitFor(() => window.S.running === false && window.S.studio.phase === 'done', 90000, '自动导播全流程跑完');

  /* ---------- 状态断言 ---------- */
  const S = window.S, st = S.studio, p = S.project, b = p.brief || {};
  assert(st.phase === 'done' && st.done.delivery, '应完成付印');
  assert(p.status === 'done', '项目状态应为 done');
  assert(st.cuts.length === 3 && st.seeds.length === 3, '选题会应产出 3 个切口与 3 颗种子');
  assert(st.critiques && st.critiques.fatal, '白露应给出质疑与最要命的一条');
  assert(st.authorPick && st.authorPick.first_scene, '沈砚应给出选择与开场画面');
  assert(st.seed && st.seed.title === '雾港第二夜', '总编应定下种子2《雾港第二夜》，实际=' + (st.seed && st.seed.title));
  assert(p.title === '雾港第二夜', '书名应被总编写回项目，实际=' + p.title);
  assert(st.sparks.length === 3 && st.twists.length === 2, '灵感师应给 3 颗火花与 2 个反转');
  assert(st.debate.length >= 2 && st.authorScenes, '应有白露挑刺→闻汐回应→沈砚落地的争论记录');
  assert(st.bible && st.bible.chapters.length === 4 && st.bible.characters.length === 4, '创作圣经应有 4 章与 4 个人物');
  assert(Object.keys(st.chapters).length === 4, '应有 4 章');
  for (let i = 1; i <= 4; i++) {
    const ch = st.chapters[i];
    assert(ch && ch.content && ch.stage === 'polished', '第' + i + '章应润色定稿，实际=' + (ch && ch.stage));
    assert(window.wordCount(ch.content) >= 500, '第' + i + '章字数应≥500，实际=' + window.wordCount(ch.content || ''));
    assert(st.reviews.chapter[i] && st.reviews.chapter[i].issues.length >= 2 && st.reviews.chapter[i].verdict, '第' + i + '章应有批注与验收');
  }
  const fr = st.reviews.final || {};
  assert(fr.critic && fr.critic.scores && fr.critic.top_issues.length >= 2, '终审应有六维评分与遗留问题');
  assert(fr.muse && fr.muse.originality === 86, '应有灵感师终审');
  assert(fr.scout && fr.scout.risk === '低', '应有采风核查');
  assert(fr.author && fr.author.speech, '应有主笔回应');
  assert(fr.editor && fr.editor.pass && fr.editor.editor_note && fr.editor.blurb, '应有总编终审定调');
  assert((st.decisions || []).length >= 1, '会上应有拍板记录');

  // 六维模型分配：每个岗位绑定不同模型（或至少 ≥5 个不同）
  const usedModels = Object.keys(st.models || {}).map((k) => st.models[k]);
  note('models', JSON.stringify(st.models));

  // 会议实录：六位编辑 + 写作者事件，多轮接话，带发言标签
  const speakers = {};
  S.rt.forEach((m) => { speakers[m.sp] = (speakers[m.sp] || 0) + 1; });
  note('speakers', JSON.stringify(speakers));
  ['editor', 'scout', 'muse', 'author', 'critic', 'polisher'].forEach((id) => assert((speakers[id] || 0) >= 2, '编辑 ' + id + ' 应至少发言 2 次，实际 ' + speakers[id]));
  const tags = {};
  S.rt.forEach((m) => { if (m.tag) tags[m.tag] = (tags[m.tag] || 0) + 1; });
  note('tags', JSON.stringify(tags));
  ['提案', '质疑', '附议', '裁决', '交稿', '批注', '润色'].forEach((t) => assert((tags[t] || 0) >= 1, '应出现发言标签「' + t + '」'));
  assert(S.rt.filter((m) => m.kind === 'artifact').length >= 8, '应有 ≥8 条交稿/裁决事件');
  assert(S.rt.some((m) => m.kind === 'artifact' && (m.content || '').includes('总编定调：准予付印')), '自动模式应有总编终审定调记录');

  // 数据库落库内容
  const docs = store.documents.filter((d) => String(d.project_id) === 'p1');
  const kindCount = {};
  docs.forEach((d) => { kindCount[d.kind] = (kindCount[d.kind] || 0) + 1; });
  note('docs', JSON.stringify(kindCount));
  assert(kindCount.bible >= 1 && kindCount.outline >= 1 && kindCount.studio >= 1, '应有圣经/大纲/编辑部状态文档');
  assert(kindCount.chapter === 12, '四章应有初稿/改稿/润色各 3 版共 12 个版本，实际 ' + (kindCount.chapter));
  assert(kindCount.review >= 5, '应有 4 章审读 + 终审会记录，实际 ' + kindCount.review);
  assert(kindCount.final === 1, '应有 1 份成书终稿');
  const finalDoc = docs.filter((d) => d.kind === 'final')[0];
  assert(finalDoc && finalDoc.content.includes('AI 辅助生成'), '终稿应含渠道 AI 标识');
  assert(finalDoc.content.includes('采风手记与素材致谢') && finalDoc.content.includes('闻汐采风'), '终稿应含采风手记与素材致谢');
  assert(finalDoc.content.includes('待作者核实的事项'), '终稿应含待作者核实事项');
  assert(finalDoc.content.includes('（一条保密素材，未进入正文，此处略）'), '保密素材应脱敏');
  assert(!finalDoc.content.includes('这是不该被原样搬进正文的保密引文'), '保密引文不得进入成书');
  assert(finalDoc.content.includes('雨落在雾港的石阶上'), '终稿应含章节正文');
  assert(finalDoc.content.indexOf('## 编辑手记') > 0, '终稿应含编辑手记');

  // 付印核验：硬检查全过、提示项存在
  const checks = (p.metrics && p.metrics.compliance_checks) || [];
  const hard = checks.filter((c) => !c.advisory), soft = checks.filter((c) => c.advisory);
  note('checks', hard.map((c) => c.id + ':' + c.passed).join(',') + ' | soft:' + soft.map((c) => c.id).join(','));
  assert(hard.length === 4 && hard.every((c) => c.passed), '四项硬检查应全部通过：' + JSON.stringify(hard));
  assert(soft.length === 4 && soft.every((c) => c.advisory), '应有四项提示项');
  assert(p.metrics.compliance_passed === true && p.metrics.score > 80, '应写入合规与综合评分');
  assert(S.tokens >= log.calls * 300, 'tokens 应累计，实际=' + S.tokens + '，调用=' + log.calls);
  assert(p.words > 1500, '项目字数应累加，实际=' + p.words);
  const sources = store.sources.filter((s) => String(s.project_id) === 'p1');
  note('sources', sources.length + ' 条（其中 red=' + sources.filter((s) => s.privacy === 'red').length + '）');
  assert(sources.length === 7 && sources.some((s) => s.privacy === 'red' && s.origin === 'agent-scout'), '应落库 7 张采风卡，含 1 张 red');
  assert(sources.every((s) => s.card_id && s.rights), '素材应有 card_id 与权利标签');
  note('calls', JSON.stringify({ calls: log.calls, json: log.jsonCalls, prose: log.proseCalls, speech: log.speechCalls }));
  note('rt', S.rt.length + ' 条消息');

  /* ---------- 重载持久化：从云端读回还原 ---------- */
  window.history.replaceState(null, '', '#/home'); window.route();
  await waitFor(() => $('#view') && $$('.book-card').length === 1, 4000, '回书桌');
  assert($('.book-card .cv-title').textContent.includes('雾港第二夜'), '书桌封面应显示总编定的书名');
  window.history.replaceState(null, '', '#/p/p1'); window.route();
  await waitFor(() => window.S.pid === 'p1' && window.S.studio.phase === 'done' && $$('.rt-msg').length > 10, 5000, '重开项目回放实录');
  note('reload', '重开项目后实录 ' + window.S.rt.length + ' 条，章节 ' + Object.keys(window.S.studio.chapters).length + ' 章');
  assert(window.S.rt.filter((m) => m.kind === 'say').length >= 20, '重载后应还原圆桌发言');

  /* ---------- 页签渲染与交互 ---------- */
  // 画布
  window.switchTab('canvas');
  await waitFor(() => $('.cv-node') && $$('.cv-node').length > 8, 4000, '画布渲染');
  const nodeCount = $$('.cv-node').length, edgeCount = $$('.cv-edge').length;
  note('canvas', '节点 ' + nodeCount + ' 个，连线 ' + edgeCount + ' 条');
  assert(nodeCount >= 1 + 7 + 3 + 1 + 1 + 4 + 1 + 1, '画布节点数应包含种子/7素材/火花/反转/圣经/4章/会审/成书，实际 ' + nodeCount);
  assert(edgeCount >= 8, '应有 ≥8 条创作流向连线');
  assert($$('.cv-col-label').length === 7, '应有 7 个列标签');
  // 点击节点打开抽屉
  window.openNodeDrawer('bible');
  await waitFor(() => $('#drawer-root .drawer'), 2000, '圣经抽屉');
  assert(text('#drawer-root .drawer-b').includes('姓名') || text('#drawer-root .drawer-b').includes('岑九'), '圣经抽屉应含人物');
  $('#dr-x').click();
  window.openNodeDrawer('ch:2');
  await waitFor(() => $('#drawer-root [data-dr-go="manuscript"]'), 2000, '章节抽屉');
  assert(text('#drawer-root .drawer-b').includes('雨落在雾港的石阶上'), '章节抽屉应显示正文');
  $('#drawer-root [data-dr-go="manuscript"]').click();
  await waitFor(() => window.S.tab === 'manuscript' && $('.ms-item'), 3000, '抽屉跳书稿页');
  // 书稿页
  assert($$('.ms-item').length === 4, '书稿页应有 4 章');
  assert($$('.vchip').length >= 3, '第 1 章应有初稿/改稿/润色多个版本，实际 ' + $$('.vchip').length);
  $$('.ms-item')[1].click();
  await waitFor(() => window.S.activeChapter === 2 && $('.ms-paper .prose'), 2000, '切换第 2 章');
  assert(text('.ms-paper').includes('雨落在雾港的石阶上'), '第 2 章应显示正文');
  // 手工修订保存为新版本
  const beforeDocs = store.documents.filter((d) => d.kind === 'chapter' && String(d.project_id) === 'p1').length;
  $('#ms-edit').click();
  await waitFor(() => $('#ms-text'), 2000, '进入修订');
  const ta = $('#ms-text'); ta.value = ta.value + '\n\n（人工修订：把结尾那声轻叩再收半句。）';
  $('#ms-save').click();
  await waitFor(() => store.documents.filter((d) => d.kind === 'chapter' && String(d.project_id) === 'p1').length === beforeDocs + 1, 3000, '手工修订落库');
  await waitFor(() => window.S.studio.chapters[2] && window.S.studio.chapters[2].content.includes('人工修订'), 3000, '手工修订写回章节');
  assert(window.S.studio.chapters[2].stage === 'polished', '人工修订不应丢失原阶段信息');
  note('manuscript', '4 章 / 版本可选 / 人工修订保存为新版本 OK');

  // 会审页
  window.switchTab('review');
  await waitFor(() => $('.rv-scorecard') && $('.radar'), 3000, '会审渲染');
  assert($$('.chapter-review').length === 4, '会审页应有 4 章批注折叠');
  assert(text('.rv-scorecard').includes('84.5'), '会审页应显示综合评分 84.5');
  assert($$('.rv-card').length >= 3, '会审页应有三方意见卡，实际 ' + $$('.rv-card').length);
  note('review', '评分 ' + text('.bigscore').trim() + ' / 4 章批注 / 三方卡');

  // 付印页
  window.switchTab('deliver');
  await waitFor(() => $('.dl-paper') && $('.chk-row'), 3000, '付印渲染');
  assert($$('.chk-row').length === 8, '付印核验应显示 8 项（4 硬 + 4 提示），实际 ' + $$('.chk-row').length);
  assert($$('.chk-row.fail').length === 0, '不应出现失败项');
  assert($$('.chk-row.soft').length === 4, '应有 4 个提示项');
  assert(text('#dl-paper').includes('AI 辅助生成') && text('#dl-paper').includes('采风手记与素材致谢'), '付印页面应显示成书与 AI 标识');
  assert(!text('#dl-paper').includes('这是不该被原样搬进正文的保密引文'), '页面成书不得出现保密引文');
  note('deliver', '成书 ' + window.wordCount(finalDoc.content) + ' 字 / 硬检查 4/4 / 提示项 4');

  // 采风页 + 请闻汐再采一批
  window.switchTab('sources');
  await waitFor(() => $$('.src-card').length === 7, 3000, '采风页');
  assert($$('.src-card.red').length === 1, '应有 1 张保密卡标红');
  const srcBefore = window.S.sources.length;
  $('#src-scout').click();
  await waitFor(() => window.S.running === true, 2000, '再采一批开始');
  await waitFor(() => window.S.running === false && window.S.sources.length >= srcBefore + 3, 8000, '再采一批完成');
  await waitFor(() => $$('.src-card').length >= 10, 3000, '采风页新卡');
  note('sources+', '再采后 ' + window.S.sources.length + ' 张');
  $('#src-add').click();
  await waitFor(() => $('#as-title'), 2000, '手动添加资料弹窗');
  $('#as-title').value = '雾港老码头口述史'; $('#as-summary').value = '码头老人讲述守夜人换灯的故事，可作场景质感。'; $('[data-x="save"]').click();
  await waitFor(() => window.S.sources.length >= srcBefore + 4, 3000, '手动资料入库');
  note('sources+', '手动添加后 ' + window.S.sources.length + ' 张');
  $('#as-title'); // noop

  // 圆桌：写作者 @白露 插话 → 白露当场回应
  window.switchTab('roundtable');
  await waitFor(() => $('#rt-in') && !$('#rt-in').disabled, 3000, '圆桌可发言');
  const rtBefore = window.S.rt.filter((m) => m.kind === 'say').length;
  $('#rt-in').value = '@白露 请再挑一次刺：第三章现在最该改哪里？';
  $('#rt-send').click();
  await waitFor(() => window.S.chatBusy === true, 2000, '插话开始');
  await waitFor(() => window.S.chatBusy === false && window.S.rt.length >= rtBefore + 2, 8000, '编辑回应插话');
  const lastSay = window.S.rt.slice().reverse().filter((m) => m.kind === 'say')[0];
  assert(lastSay.sp === 'critic' && lastSay.tag === '回应', '被 @ 的白露应回应（tag=回应），实际 sp=' + lastSay.sp + ' tag=' + lastSay.tag);
  assert(window.S.rt.some((m) => m.sp === 'human' && (m.content || '').includes('@白露')), '写作者发言应以 human 落库');
  note('humanSpeak', '插话后白露回应：' + lastSay.content.slice(0, 24) + '…');

  // 设置页 & 配方铺 & 采风库
  window.history.replaceState(null, '', '#/recipes'); window.route();
  await waitFor(() => $$('.recipe-card').length === 6, 3000, '配方铺');
  note('recipes', '6 张配方卡');
  window.history.replaceState(null, '', '#/settings'); window.route();
  await waitFor(() => $$('.bind-row').length === 6, 3000, '设置页岗位绑定');
  assert($$('.bind-row select').length === 6, '应有 6 个岗位模型绑定');
  note('settings', '6 个岗位绑定下拉');

  /* ---------- 第二本：圆桌拍板模式（Needs-you 决策卡） ---------- */
  window.history.replaceState(null, '', '#/home'); window.route();
  await waitFor(() => $('#hero-new'), 3000, '回书桌开新书');
  $('#hero-new').click();
  await waitFor(() => $('#nb-seed'), 2000, '开新书弹窗');
  $('#nb-seed').value = '一座只在雨夜开门的旧照相馆，洗出来的照片里总多出一个人';
  $('#nb-genre').value = '悬疑推理';
  $('#nb-chapters').value = '3'; $('#nb-words').value = '600'; $('#nb-mode').value = 'manual';
  $('#nb-create').click();
  await waitFor(() => window.S.running === true && window.S.project && window.S.project.brief.mode === 'manual', 5000, '新书自动开写（manual）');
  // 轮询拍板卡片：用真实点击选择
  let clicked = new Set();
  let decisionLog = [];
  const poll = setInterval(() => {
    const pd = window.S.pendingDecision;
    if (pd && !clicked.has(pd)) {
      clicked.add(pd);
      const btns = $$('#rt-decision [data-dc-opt]');
      if (!btns.length) { errors.push('有拍板但页面没渲染卡片: ' + pd.title); return; }
      let idx = 0;
      for (let i = 0; i < btns.length; i++) { if (btns[i].textContent.includes('按现稿付印') || btns[i].textContent.includes('交给总编')) { idx = i; break; } }
      decisionLog.push('「' + pd.title + '」→ ' + btns[idx].textContent.trim().slice(0, 24));
      btns[idx].click();
    }
  }, 25);
  await waitFor(() => window.S.running === false && window.S.project && window.S.project.brief.mode === 'manual' && window.S.pid !== 'p1' && window.S.studio.phase === 'done', 90000, 'manual 模式全流程');
  clearInterval(poll);
  note('manual', decisionLog.join(' | '));
  assert(decisionLog.length === 2, '圆桌拍板模式应有 2 次拍板（选题 + 付印），实际 ' + decisionLog.length);
  const st2 = window.S.studio;
  assert(st2.userFinalChoice === 'print' && st2.needRevision === false, '写作者拍板按现稿付印');
  assert((st2.decisions || []).some((d) => d.key === 'seed'), '拍板记录应有选题');
  assert((st2.decisions || []).some((d) => d.key === 'final'), '拍板记录应有付印决定');
  assert(st2.chapters[1] && st2.chapters[3] && !st2.chapters[4], 'manual 项目应为 3 章');
  const final2 = store.documents.filter((d) => d.kind === 'final' && String(d.project_id) !== 'p1')[0];
  assert(final2 && final2.content.includes('AI 辅助生成'), 'manual 项目应生成终稿');
  assert(final2.content.includes('雨落在雾港的石阶上'), 'manual 项目终稿应有 3 章正文');
  // 画布对 manual 3 章项目
  window.switchTab('canvas');
  await waitFor(() => $$('.cv-node').length >= 1 + 7 + 3 + 1 + 1 + 3 + 1 + 1, 3000, 'manual 画布');
  note('manual', '3 章成书 ' + window.wordCount(final2.content) + ' 字，画布节点 ' + $$('.cv-node').length);

  /* ================= v3.1：收纳台 / 外部接入 / 输入输出 / 保存保证 ================= */
  const inboxPid = window.S.pid;
  assert(inboxPid, '当前应在第二本书项目页');
  window.history.replaceState(null, '', '#/inbox'); window.route();
  await waitFor(() => $('#ib-list') && $$('.ib-tile').length === 6, 5000, '收纳台渲染');
  const ibSel = $('#ib-project');
  ibSel.value = inboxPid; ibSel.dispatchEvent(new window.Event('change', { bubbles: true }));
  await waitFor(() => String(window.S.inboxPid) === String(inboxPid) && $('#ib-list') && !$('#ib-list').textContent.includes('正在翻'), 5000, '收纳台切到当前书稿');
  const inboxBase = store.sources.filter((s) => String(s.project_id) === String(inboxPid)).length;
  note('inbox', '6 个入口，当前书稿已有 ' + inboxBase + ' 条素材');

  // ① 随手记
  $('.ib-tile[data-ib-ch="note"]').click();
  await waitFor(() => $('#ibn-title') && $('#ibn-summary'), 3000, '随手记弹窗');
  $('#ibn-title').value = '老码头换灯的规矩';
  $('#ibn-summary').value = '守夜人换灯前要先在门后敲三下，再听码头那边有没有回声。';
  $('#ibn-tags').value = '地名 规矩';
  $('#modal-root [data-x="save"]').click();
  await waitFor(() => store.sources.filter((s) => String(s.project_id) === String(inboxPid)).length === inboxBase + 1 && !$('#modal-root .overlay'), 4000, '随手记落库');
  const sNote = store.sources.filter((s) => String(s.project_id) === String(inboxPid)).slice(-1)[0];
  assert(sNote.origin === 'inbox:note' && sNote.privacy === 'amber' && sNote.title === '老码头换灯的规矩', '随手记字段应正确');
  assert(sNote.tags_json && sNote.tags_json.tags.indexOf('地名') >= 0, '随手记标签应保存');
  await waitFor(() => window.S.inboxSources.length === inboxBase + 1, 3000, '收纳台列表刷新');

  // ② 浏览器剪藏
  $('.ib-tile[data-ib-ch="clip"]').click();
  await waitFor(() => $('#ibc-url') && $('#ibc-text'), 3000, '剪藏弹窗');
  $('#ibc-url').value = 'https://www.douban.com/group/topic/123456/';
  $('#ibc-title').value = '雾港旧事：守夜人为什么敲三下';
  $('#ibc-text').value = '老住户说，敲门三下是告诉屋里的人：来的是自家人。停一停再敲两下，是让对方先听脚步。\n……';
  $('#modal-root [data-x="save"]').click();
  await waitFor(() => store.sources.filter((s) => String(s.project_id) === String(inboxPid)).length === inboxBase + 2 && !$('#modal-root .overlay'), 4000, '剪藏落库');
  const sClip = store.sources.filter((s) => String(s.project_id) === String(inboxPid)).slice(-1)[0];
  assert(sClip.origin === 'inbox:clip' && sClip.source_type === 'forum' && sClip.url.includes('douban.com') && sClip.summary.includes('自家人'), '剪藏字段应正确');
  await waitFor(() => window.S.inboxSources.length === inboxBase + 2, 3000, '剪藏列表刷新');

  // ③ 文件导入（Markdown）
  $('.ib-tile[data-ib-ch="file"]').click();
  await waitFor(() => $('#ibf-input'), 3000, '文件弹窗');
  const mdFile = new window.File(['# 旧码头的一夜\n\n老人说，守夜人换灯前要先敲三下钟。\n\n码头的雾从铁皮棚缝里灌进来。\n'], '码头札记.md', { type: 'text/markdown' });
  const finput = $('#ibf-input');
  Object.defineProperty(finput, 'files', { value: [mdFile], configurable: true });
  finput.dispatchEvent(new window.Event('change', { bubbles: true }));
  await waitFor(() => $$('#ibf-prev .ib-prev-item').length === 1, 5000, 'Markdown 解析预览');
  assert($('#ibf-prev .ip-t').textContent.includes('旧码头的一夜'), 'Markdown 标题应取自 H1');
  $('#ibf-tags').value = '旧笔记';
  $('#ibf-import').click();
  await waitFor(() => store.sources.filter((s) => String(s.project_id) === String(inboxPid)).length === inboxBase + 3 && !$('#modal-root .overlay'), 5000, '文件导入落库');
  const sFile = store.sources.filter((s) => String(s.project_id) === String(inboxPid)).slice(-1)[0];
  assert(sFile.origin === 'inbox:file' && sFile.title === '旧码头的一夜' && sFile.summary.includes('守夜人换灯前要先敲三下钟'), '文件导入字段应正确');
  assert(sFile.tags_json && sFile.tags_json.tags.indexOf('旧笔记') >= 0, '批量标签应合并');
  await waitFor(() => window.S.inboxSources.length === inboxBase + 3, 3000, '文件列表刷新');

  // ④ 图片导入（上传云端私有目录 + 签名地址回填）
  $('.ib-tile[data-ib-ch="image"]').click();
  await waitFor(() => $('#ibf-input'), 3000, '图片弹窗');
  const pngFile = new window.File([new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10, 1, 2, 3])], '雨夜码头.png', { type: 'image/png' });
  const iinput = $('#ibf-input');
  Object.defineProperty(iinput, 'files', { value: [pngFile], configurable: true });
  iinput.dispatchEvent(new window.Event('change', { bubbles: true }));
  await waitFor(() => $$('#ibf-prev .ib-prev-item').length === 1 && $('.ip-cap'), 4000, '图片预览');
  const capEl = $('.ip-cap'); capEl.value = '雨夜码头的路灯与湿石阶'; capEl.dispatchEvent(new window.Event('input', { bubbles: true }));
  $('#ibf-import').click();
  await waitFor(() => store.sources.filter((s) => String(s.project_id) === String(inboxPid)).length === inboxBase + 4 && !$('#modal-root .overlay'), 5000, '图片导入落库');
  const sImg = store.sources.filter((s) => String(s.project_id) === String(inboxPid)).slice(-1)[0];
  assert(sImg.origin === 'inbox:image' && sImg.title === '雨夜码头的路灯与湿石阶', '图片标题应取说明');
  assert(sImg.tags_json.file && sImg.tags_json.file.mime === 'image/png' && sImg.tags_json.file.path, '图片应存云端路径');
  await waitFor(() => window.S.inboxSources.length === inboxBase + 4, 3000, '图片列表刷新');
  await waitFor(() => { const im = $('.src-card[data-src-id="' + sImg.id + '"] .src-thumb'); return im && im.src && im.src.indexOf('data:image/svg') === 0; }, 4000, '图片签名地址回填');
  assert(window.S.mediaUrls[sImg.tags_json.file.path], '签名地址应缓存');

  // ⑤ 解析器单测：CSV / JSON / DOCX 往返 / 书签小工具
  const csvRecs = await window.parseFileToRecords(new window.File(['content,created_at,tags\n"雨夜敲门三长两短","2024-05-01","码头 暗号"\n第二行,2024-05-02,人情\n'], 'flomo.csv', { type: 'text/csv' }));
  assert(csvRecs.length === 2 && csvRecs[0].summary.includes('三长两短') && csvRecs[0].tags.indexOf('码头') >= 0 && csvRecs[0].year === '2024', 'CSV（Flomo 导出式）解析');
  const jsonRecs = await window.parseFileToRecords(new window.File([JSON.stringify({ notes: [{ title: '梦里的灯', content: '我在雾港找一盏不灭的灯', tags: ['梦'], created_at: '2023-01-02' }] })], 'memo.json', { type: 'application/json' }));
  assert(jsonRecs.length === 1 && jsonRecs[0].summary.includes('雾港') && jsonRecs[0].tags.indexOf('梦') >= 0, 'JSON 笔记解析');
  const docxBytes = window.IWDocx.build('测试书', '# 测试书\n\n## 第一章\n\n雨落在旧码头上。\n\n- 一行清单\n');
  assert(docxBytes[0] === 0x50 && docxBytes[1] === 0x4b, 'DOCX 应为 ZIP 容器');
  const docxRecs = await window.parseFileToRecords(new window.File([docxBytes], '测试书.docx', { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }));
  assert(docxRecs.length === 1 && docxRecs[0].title.includes('测试书') && docxRecs[0].summary.includes('雨落在旧码头上') && docxRecs[0].summary.includes('一行清单'), 'DOCX 导出后可重新解析（往返）');
  assert(window.bookmarkletHref().indexOf('#/clip?title=') > 0 && window.bookmarkletHref().indexOf('javascript:') === 0, '书签小工具应生成剪藏地址');

  // ⑥ 书签小工具进入的 #/clip 路由 → 预填剪藏面板 → HTML 识别
  const clipQs = new URLSearchParams({ title: '书签带来的标题', url: 'https://example.com/post/1', text: '书签带来的选中段落' }).toString();
  window.history.replaceState(null, '', '#/clip?' + clipQs); window.route();
  await waitFor(() => $('#ibc-title') && $('#ibc-title').value === '书签带来的标题', 3000, '#/clip 打开剪藏面板并预填');
  assert($('#ibc-url').value === 'https://example.com/post/1' && $('#ibc-text').value === '书签带来的选中段落', '剪藏参数应完整预填');
  $('#ibc-title').value = ''; $('#ibc-text').value = '<html><head><title>网页里的标题</title></head><body><h1>正文大标题</h1><p>第一段正文。</p></body></html>';
  $('#ibc-parse').click();
  assert($('#ibc-title').value === '网页里的标题' && $('#ibc-text').value.includes('第一段正文'), 'HTML 识别标题与正文');
  $('#modal-root [data-x="cancel"]').click();
  await waitFor(() => !$('#modal-root .overlay'), 2000, '关闭剪藏面板');

  // ⑦ 搜索 / 筛选 / 详情
  await waitFor(() => $$('#ib-list .src-card').length >= 4, 3000, '收纳台卡片列表');
  const searchEl = $('#ib-search'); searchEl.value = '旧码头的一夜'; searchEl.dispatchEvent(new window.Event('input', { bubbles: true }));
  await waitFor(() => $$('#ib-list .src-card').length === 1, 1500, '搜索过滤');
  $('[data-src-full]').click();
  await waitFor(() => $('.modal') && text('.modal').includes('守夜人换灯前要先敲三下钟'), 2500, '资料详情');
  $('#modal-root [data-x="close2"]').click();
  searchEl.value = ''; searchEl.dispatchEvent(new window.Event('input', { bubbles: true }));
  await waitFor(() => $$('#ib-list .src-card').length >= 4, 2000, '清空搜索');
  const ibFilter = $('[data-ib-filter="image"]'); assert(ibFilter, '应有图片筛选'); ibFilter.click();
  await waitFor(() => $$('#ib-list .src-card').length === 1, 2000, '图片筛选');
  $('[data-ib-filter="all"]').click();
  note('inbox', '随手记/剪藏/Markdown/图片 四类落库 + CSV/JSON/DOCX 解析 + 书签路由 + 搜索筛选详情 OK');

  // ⑧ 书稿自动保存草稿（本机 localStorage 即时 + 云端 chapter_draft 原位保存 → 再次编辑可恢复 → 定版后清理）
  window.history.replaceState(null, '', '#/p/p1'); window.route();
  await waitFor(() => window.S.pid === 'p1' && window.S.studio.phase === 'done', 6000, '回到 p1');
  window.switchTab('manuscript');
  await waitFor(() => $('#ms-edit') && $$('.ms-item').length === 4, 3000, '书稿页');
  $$('.ms-item')[0].click();
  await waitFor(() => window.S.activeChapter === 1 && $('#ms-edit'), 3000, '选第 1 章');
  $('#ms-edit').click();
  await waitFor(() => $('#ms-text'), 2000, '进入编辑态');
  const ta2 = $('#ms-text'); const draftMark = '\n\n【自动保存测试段落】门后的钟又停了。';
  ta2.value = ta2.value + draftMark; ta2.dispatchEvent(new window.Event('input', { bubbles: true }));
  const localRaw = window.localStorage.getItem('iw_draft_p1_1') || '';
  assert(localRaw.includes('自动保存测试段落'), '输入后应立即写入本机草稿');
  await waitFor(() => store.documents.some((d) => d.kind === 'chapter_draft' && String(d.project_id) === 'p1' && String(d.content || '').includes('自动保存测试段落')), 6000, '云端草稿自动保存');
  await waitFor(() => window.S.save && window.S.save.state === 'saved', 2000, '保存状态回到 saved');
  assert($('#save-state') && $('#save-state').textContent.includes('已存云端'), '顶栏保存状态应显示已存云端');
  $('#ms-cancel').click();
  await waitFor(() => $('#ms-edit') && !$('#ms-text'), 2000, '退出编辑保留草稿');
  $('#ms-edit').click();
  await waitFor(() => $('#ms-text') && $('#ms-text').value.includes('自动保存测试段落') && $('#ms-discard'), 2500, '再次进入编辑恢复草稿');
  const beforeCh = store.documents.filter((d) => d.kind === 'chapter' && String(d.project_id) === 'p1').length;
  $('#ms-save').click();
  await waitFor(() => store.documents.filter((d) => d.kind === 'chapter' && String(d.project_id) === 'p1').length === beforeCh + 1, 4000, '草稿保存为新版本');
  await waitFor(() => !store.documents.some((d) => d.kind === 'chapter_draft' && String(d.project_id) === 'p1'), 3000, '定版后清理云端草稿');
  assert(!window.localStorage.getItem('iw_draft_p1_1'), '定版后应清理本机草稿');
  note('autosave', '本机+云端草稿自动保存、恢复、定版清理 OK');

  // ⑨ 导出与交付：Markdown / TXT / HTML / Word / 整书备份 / 恢复
  window.switchTab('deliver');
  await waitFor(() => $('#ex-docx') && $('.dl-paper') && $('#dl-docx'), 3000, '付印页导出区');
  window.__downloads = [];
  window.downloadText = function (name, text2, mime) { window.__downloads.push({ name: name, text: text2, mime: mime }); };
  window.downloadBlob = function (name, blob) { window.__downloads.push({ name: name, blob: blob }); };
  $('#ex-md').click();
  await waitFor(() => window.__downloads.some((d) => /\.md$/.test(d.name)), 1500, 'Markdown 导出');
  assert(window.__downloads.filter((d) => /\.md$/.test(d.name))[0].text.indexOf('# ') === 0, 'Markdown 应保留标题');
  $('#ex-txt').click();
  await waitFor(() => window.__downloads.some((d) => /\.txt$/.test(d.name)), 1500, 'TXT 导出');
  $('#ex-html').click();
  await waitFor(() => window.__downloads.some((d) => /\.html$/.test(d.name)), 1500, 'HTML 导出');
  const htmlOut = window.__downloads.filter((d) => /\.html$/.test(d.name))[0].text;
  assert(htmlOut.indexOf('<!DOCTYPE html>') === 0 && htmlOut.includes('雨落在雾港的石阶上') && htmlOut.includes('<style>'), 'HTML 导出应为带样式的单文件');
  $('#ex-docx').click();
  await waitFor(() => window.__downloads.some((d) => d.blob && /\.docx$/.test(d.name)), 2500, 'Word 导出');
  const docxBlob = window.__downloads.filter((d) => d.blob && /\.docx$/.test(d.name))[0].blob;
  const docxOut = new Uint8Array(await new Promise((res, rej) => { const fr = new window.FileReader(); fr.onload = () => res(fr.result); fr.onerror = () => rej(fr.error); fr.readAsArrayBuffer(docxBlob); }));
  assert(docxOut[0] === 0x50 && docxOut[1] === 0x4b, '导出的 .docx 应是有效 ZIP');
  const docxRound = await window.parseFileToRecords(new window.File([docxOut], '成书.docx', { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }));
  assert(docxRound.length === 1 && docxRound[0].summary.includes('雨落在雾港的石阶上') && docxRound[0].summary.includes('AI 辅助生成'), '导出的 Word 应可读且含正文与 AI 标识');
  $('#ex-share').click();
  $('#ex-backup').click();
  await waitFor(() => window.__downloads.some((d) => /\.json$/.test(d.name) && d.text), 5000, '整书备份导出');
  const backupItem = window.__downloads.filter((d) => /\.json$/.test(d.name))[0];
  const backupObj = JSON.parse(backupItem.text);
  assert(backupObj.app === 'InkWeave' && backupObj.format === 'inkweave-backup' && backupObj.project.title === '雾港第二夜', '备份头部应正确');
  const p1Sources = store.sources.filter((s) => String(s.project_id) === 'p1').length;
  const p1Docs = store.documents.filter((d) => String(d.project_id) === 'p1' && d.kind !== 'studio' && d.kind !== 'chapter_draft').length;
  assert(backupObj.studio && backupObj.documents.length === p1Docs && backupObj.documents.length >= 15 && backupObj.sources.length === p1Sources && backupObj.sources.length >= 11 && backupObj.chats.length > 20, '备份应含状态/文档/资料/实录 (studio=' + (!!backupObj.studio) + ' docs=' + backupObj.documents.length + '/' + p1Docs + ' sources=' + backupObj.sources.length + '/' + p1Sources + ' chats=' + backupObj.chats.length + ')');
  assert(backupObj.documents.some((d) => d.kind === 'final') && !backupObj.documents.some((d) => d.kind === 'chapter_draft'), '备份应含终稿且不含临时草稿');
  const beforeProjects = store.projects.length;
  const restored = await window.restoreBackup(backupObj);
  assert(restored && restored.id && restored.title.includes('（恢复）'), '恢复应新建带（恢复）的书稿');
  const restoredDocs = store.documents.filter((d) => String(d.project_id) === String(restored.id));
  const restoredSources = store.sources.filter((s) => String(s.project_id) === String(restored.id));
  assert(store.projects.length === beforeProjects + 1, '恢复不应覆盖原书稿');
  assert(restoredDocs.filter((d) => d.kind === 'studio').length === 1 && restoredDocs.filter((d) => d.kind === 'final').length === 1, '恢复应还原编辑部状态与终稿');
  assert(restoredSources.length === backupObj.sources.length, '恢复应还原全部资料');
  window.openRestoreBackup();
  await waitFor(() => $('#ibr-input'), 2000, '恢复备份弹窗');
  $('#modal-root [data-x="cancel"]').click();
  note('exports', 'MD/TXT/HTML/Word（往返可读）导出 + 整书备份（' + backupObj.documents.length + ' 文档/' + backupObj.sources.length + ' 资料/' + backupObj.chats.length + ' 实录）+ 恢复为第 ' + store.projects.length + ' 本书 OK');

  /* ---------- 收尾断言 ---------- */
  assert(log.unmatched.length === 0, '模型桩有未匹配的提示词：' + JSON.stringify(log.unmatched));
  assert(errors.length === 0, '运行期出现 JS 错误：' + JSON.stringify(errors.slice(0, 6)));

  console.log('===== SMOKE OK =====');
  report.forEach((r) => console.log('· ' + r));
  console.log('· total_model_calls=' + log.calls + '  tokens=' + window.S.tokens);
  console.log('· unmatched=' + log.unmatched.length + '  errors=' + errors.length + '  warnings=' + warnings.length);
  if (warnings.length) console.log('warnings sample: ' + warnings.slice(0, 3).join(' | '));
  process.exit(0);
})().catch((e) => {
  console.error('===== SMOKE FAILED =====');
  console.error(e && e.stack || e);
  console.error('errors:', errors.slice(0, 8));
  console.error('unmatched:', log.unmatched.slice(0, 8));
  console.error('report so far:\n' + report.join('\n'));
  try {
    console.error('S:', JSON.stringify({ running: window.S && window.S.running, phase: window.S && window.S.studio && window.S.studio.phase, tab: window.S && window.S.tab, rt: window.S && window.S.rt && window.S.rt.length, calls: log.calls }));
  } catch (e2) { /* ignore */ }
  process.exit(1);
});
