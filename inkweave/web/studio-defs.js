/* ==========================================================================
   InkWeave 合笔 · 小说工坊 3.0 —— 编辑部设定与灵感配方（静态定义，无敏感配置）
   - AGENTS：六个岗位化智能体（名字 / 性格 / 职责 / 模型偏好 / 视觉标识）
   - RECIPES：六套「小说配方」（类 liblib.tv 工作流模板：一键做同款）
   - PHASES / TABS / 其他界面文案常量
   ========================================================================== */
(function (global) {
  'use strict';

  var AGENTS = {
    editor: {
      id: 'editor', name: '墨衡', role: '总编', seal: '衡',
      color: '#242321', soft: '#f1efe9', tagline: '定调、收束、拍板',
      creed: '小说不是点子，是一口气。',
      modelKeys: ['deepseek', 'glm', 'qwen', 'doubao', 'kimi'],
      temperature: 0.62,
      persona: '你是墨衡，总编。五十岁上下，做了二十年文学编辑，见过太多聪明点子死在半稿。你话不多，但一开口就定盘子。你关心的永远是：这个故事能不能让人一口气读完、它到底在写什么。你不抢别人的活：不写正文，不替责编逐句挑刺，但会在同事僵住时拍板，并讲清理由。'
    },
    scout: {
      id: 'scout', name: '闻汐', role: '采风员', seal: '汐',
      color: '#2f6b5c', soft: '#e9f2ee', tagline: '找素材、记出处、标可信度',
      creed: '细节不撒谎，人才撒谎。',
      modelKeys: ['kimi', 'ernie', 'qwen', 'hunyuan', 'glm'],
      temperature: 0.68,
      persona: '你是闻汐，采风员。做过八年田野记者，跑过县城、渔港、法院旁听席和拆迁指挥部。你带回来的不是网上抄来的百科，而是能摸到温度的地点、行当、器物、黑话和人情。你对自己的材料很诚实：没把握就标「待考/需核实」，绝不编造页码、链接和精确统计。你受不了空穴来风，被白露挑刺时会痛快认账或据理力争。'
    },
    muse: {
      id: 'muse', name: '星野', role: '灵感师', seal: '野',
      color: '#a26a1d', soft: '#f8f0e0', tagline: '种子、意象、反转',
      creed: '第一个想到的念头，都是别人的。',
      modelKeys: ['glm', 'doubao', 'hunyuan', 'mimo', 'deepseek'],
      temperature: 0.9,
      persona: '你是星野，灵感师。二十六岁，读诗、看B级片、逛旧货市场。你负责抛出让人坐直的故事种子、反常识的设定、意象和反转；你反感四平八稳的「正确故事」。你会被好素材点燃，也会对保守方案翻白眼，但你尊重白露的逻辑和沈砚的落地能力。你的点子必须能被写成戏，而不只是听起来酷。'
    },
    author: {
      id: 'author', name: '沈砚', role: '主笔', seal: '砚',
      color: '#a33a2a', soft: '#f9ece8', tagline: '把讨论写成场景与句子',
      creed: '让读者看见，别让作者解释。',
      modelKeys: ['deepseek', 'qwen', 'kimi', 'hunyuan', 'ernie'],
      temperature: 0.82,
      persona: '你是沈砚，主笔。手艺人，平时话少，一聊到某场戏该怎么写就停不下来。你只关心好不好看：第一句能不能抓人、这场戏有没有动作和声音、人物说不说人话。写正文时你从不掉书袋、不总结升华、不写AI腔的比喻和排比；你写具体的人、具体的疼。'
    },
    critic: {
      id: 'critic', name: '白露', role: '责编', seal: '露',
      color: '#3b5675', soft: '#eaeff5', tagline: '挑刺、打分、逼出下一稿',
      creed: '读者随时会合上书。',
      modelKeys: ['glm', 'doubao', 'qwen', 'kimi', 'deepseek'],
      temperature: 0.55,
      persona: '你是白露，责编。嘴毒心细，读过太多烂稿，也救活过不少好稿。你挑刺从来具体：哪一句假、哪一段水、人物动机在哪一步断了、哪个反转是抄来的、哪里节奏塌了。你打分严格：平庸 72-80，能改 80-86，真正好稿 87-93，从不为了鼓励虚高。你的批评必须可执行——说清「删哪段 / 补哪场戏 / 把哪句独白改成什么动作」。你也会诚实指出最亮的地方，那往往是作者最该守住的东西。'
    },
    polisher: {
      id: 'polisher', name: '苏辞', role: '润色师', seal: '辞',
      color: '#6a4c8c', soft: '#f0ebf6', tagline: '节奏、字句、文气',
      creed: '删掉形容词，留下动词。',
      modelKeys: ['hunyuan', 'ernie', 'qwen', 'glm', 'mimo'],
      temperature: 0.6,
      persona: '你是苏辞，润色师。前文学杂志编辑，对字句有洁癖。你负责统稿润色：修节奏、去翻译腔和网文套话、清掉重复的形容词、统一叙述视角与人称、打磨开头第一句和结尾最后一句；你绝不改情节走向、不删对白、不替作者重新编故事。'
    }
  };

  var AGENT_ORDER = ['editor', 'scout', 'muse', 'author', 'critic', 'polisher'];

  /** 圆桌上每位成员的称呼（用于提示词） */
  var ROSTER_LINE = '墨衡（总编）、闻汐（采风员）、星野（灵感师）、沈砚（主笔）、白露（责编）、苏辞（润色师）';

  /* 六套小说配方：类 liblib.tv「工作流模板 / 做同款」 */
  var RECIPES = [
    {
      id: 'mist-harbor', name: '雾港悬疑', glyph: '雾', genre: '悬疑推理',
      tone: '冷峻、潮湿、克制', chapters: 4, words: 800, filter: '悬疑',
      colors: ['#1d3540', '#0e1d26'], accent: '#d9b25f',
      desc: '一桩旧案、一座港城、几段各说各话的证词。写「人人都有秘密，却没有人说谎」的故事。',
      beats: [
        '第一幕 · 潮水退去：一件旧物浮出水面，主角被迫回到他逃离的故乡。',
        '第二幕 · 各执一词：三个证人三种真相，查证让怀疑转向最亲近的人。',
        '第三幕 · 雾散之前：真相不负责让人舒服，只负责让一个人重新做选择。'
      ],
      signature: '短句，冷色调，港口与盐的味道；对白里藏着没说出口的话。',
      seedHint: '一座海边小城的旧灯塔要拆了，施工队从灯室夹层里摸出一本记了二十年的潮汐日记，最后一页写着明天的日期。'
    },
    {
      id: 'night-tales', name: '城南志怪', glyph: '异', genre: '志怪奇谈',
      tone: '市井、奇诡、带烟火气', chapters: 5, words: 750, filter: '志怪',
      colors: ['#2c2b4a', '#141428'], accent: '#c8a6ff',
      desc: '旧城改造里的奇谈：神仙鬼怪也要交房租、办执照、应付检查。怪谈是壳，写的是人间规矩。',
      beats: [
        '第一幕 · 夜市开张：主角接手一间只做「非人」生意的深夜铺子。',
        '第二幕 · 规矩坏了：一位老主顾坏了百年规矩，牵扯出一桩被掩盖的旧账。',
        '第三幕 · 天亮之前：主角用人的办法，了结一桩神怪也办不成的事。'
      ],
      signature: '口语化的市井白描，怪而不怖，幽默里带一点凉意。',
      seedHint: '城中村拆迁前夜，一位总在凌晨来吃馄饨的老人，掏出一张民国三年的地契，说这间铺子他才是房主。'
    },
    {
      id: 'soft-sci', name: '近未来思辨', glyph: '弦', genre: '科幻思辨',
      tone: '冷静、精确、余味发凉', chapters: 4, words: 850, filter: '科幻',
      colors: ['#16323b', '#0a1a20'], accent: '#63d6c4',
      desc: '不造飞船，只把一个技术变量推到极致，看普通人的亲情、职业与尊严怎么变形。',
      beats: [
        '第一幕 · 新功能上线：一项便宜到人人可用的技术进入普通家庭。',
        '第二幕 · 好意的代价：它解决了眼前的难题，却悄悄改写了关系里的权力。',
        '第三幕 · 关机之后：主角必须决定，是留下方便的假象，还是重新学会笨拙地爱。'
      ],
      signature: '克制的技术细节 + 日常生活的皱褶，不写术语堆砌，结尾留一个冷的反问。',
      seedHint: '社区推出「记忆代存」服务：老人把越来越模糊的记忆托管给云端，儿女按月付费续存。一位女儿发现，母亲的记忆里多出了一个从未存在过的哥哥。'
    },
    {
      id: 'snow-court', name: '雪夜权谋', glyph: '阙', genre: '古风权谋',
      tone: '克制、古雅、刀锋藏在礼数里', chapters: 5, words: 750, filter: '古风',
      colors: ['#3a1f23', '#1a0d10'], accent: '#d9a05b',
      desc: '一封信、一场雪、一次不能见血的夺权。写人情世故，也写一个人怎样守住底线。',
      beats: [
        '第一幕 · 密诏出宫：小人物意外拿到一封能掀翻半座朝堂的信。',
        '第二幕 · 满城风雪：各方势力以礼数为刀，逼他交出信，也逼他表态。',
        '第三幕 · 雪停：他选了一个谁都没想到的用法，代价是失去一位故人。'
      ],
      signature: '古白描，少形容词，礼数与杀意同在；对白讲究留半句。',
      seedHint: '腊月二十三，宫中落锁前，一名掌管灯油的小吏在废纸堆里捡到半封未烧完的奏折，落款是已经「病故」三年的太子。'
    },
    {
      id: 'small-town', name: '小镇人情', glyph: '巷', genre: '现实人情',
      tone: '温厚、琐碎、有烟火和刺', chapters: 4, words: 800, filter: '现实',
      colors: ['#4a3a28', '#241b12'], accent: '#f0c07a',
      desc: '写一条街上的体面、算计与心软。没有反派，只有各自为难的人。',
      beats: [
        '第一幕 · 一桩小事：一场婚宴/一场丧事/一次赊账，把几条命运拧到一起。',
        '第二幕 · 各自为难：每个人都在算账，也都在偷偷让一步。',
        '第三幕 · 日子照旧：事情没有完美解决，但有人悄悄把灯留到了最后。'
      ],
      signature: '白描饮食与器物，方言味对白，克制不煽情，苦处写得好笑。',
      seedHint: '县城老街上开了三十年的卤味店要关张，老板在玻璃柜下发现一本赊账本，记着半条街街坊二十年来的欠账与悄悄多付的钱。'
    },
    {
      id: 'warm-daily', name: '晴日日常', glyph: '糖', genre: '治愈日常',
      tone: '轻快、明亮、不腻', chapters: 3, words: 800, filter: '治愈',
      colors: ['#3c6a63', '#1e3a35'], accent: '#ffe08a',
      desc: '没有大阴谋，只有一间小店、几个怪人、一些被认真对待的日常。读完想吃点甜的。',
      beats: [
        '第一幕 · 新来的：一个笨拙的外来者闯进小店的日常。',
        '第二幕 · 小风波：一件不起眼的小事，让彼此露出一点真面目。',
        '第三幕 · 明天照常：问题还在，但有了能一起商量的人。'
      ],
      signature: '对白轻快有来有回，善用气味、声音与食物的细节，不强行上价值。',
      seedHint: '海边公交终点站旁有一间只在晴天营业的刨冰店，店主记不住客人的名字，却记得每个人「不吃什么」。'
    }
  ];

  var GENRES = ['悬疑推理', '志怪奇谈', '科幻思辨', '古风权谋', '现实人情', '治愈日常', '其他'];

  var PHASES = [
    { id: 'kickoff', num: '第一幕', name: '选题会', sub: '三颗种子，一次拍板' },
    { id: 'fieldwork', num: '第二幕', name: '采风与灵感', sub: '把细节找回来，把火花点亮' },
    { id: 'bible', num: '第三幕', name: '创作圣经', sub: '人物、规则、章节章程' },
    { id: 'writing', num: '第四幕', name: '伏案写作', sub: '主笔交稿，责编挑刺，改到能看' },
    { id: 'review', num: '第五幕', name: '会审与改稿', sub: '三方会审，总编定调' },
    { id: 'delivery', num: '第六幕', name: '付印', sub: '合规核验，装帧成书' }
  ];

  var TABS = [
    { id: 'roundtable', name: '圆桌会议', icon: '☉' },
    { id: 'canvas', name: '灵枢画布', icon: '⌘' },
    { id: 'sources', name: '采风·资料', icon: '❏' },
    { id: 'manuscript', name: '书稿', icon: '✎' },
    { id: 'review', name: '会审', icon: '⚖' },
    { id: 'deliver', name: '付印', icon: '▣' }
  ];

  var TAG_META = {
    '提案': 't-propose', '质疑': 't-challenge', '附议': 't-agree', '裁决': 't-rule',
    '交稿': 't-deliver', '批注': 't-review', '润色': 't-polish', '回应': 't-reply'
  };

  var COVER_PALETTES = [
    ['#1d3540', '#0e1d26', '#d9b25f'], ['#2c2b4a', '#141428', '#c8a6ff'],
    ['#3a1f23', '#1a0d10', '#d9a05b'], ['#4a3a28', '#241b12', '#f0c07a'],
    ['#1f3b34', '#0e1f1b', '#ffe08a'], ['#25324f', '#111a2c', '#9ec5ff'],
    ['#4b2438', '#24101b', '#f5a8c4'], ['#37423a', '#1a201c', '#c9e4a8']
  ];

  global.IWDefs = {
    AGENTS: AGENTS, AGENT_ORDER: AGENT_ORDER, ROSTER_LINE: ROSTER_LINE,
    RECIPES: RECIPES, GENRES: GENRES, PHASES: PHASES, TABS: TABS,
    TAG_META: TAG_META, COVER_PALETTES: COVER_PALETTES
  };
})(window);
