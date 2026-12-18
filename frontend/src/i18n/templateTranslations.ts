/**
 * Translations for built-in agent templates.
 *
 * Backend stores templates with English source-of-truth (`name`,
 * `description`, `capability_bullets`). The Talent Market UI looks up the
 * localized rendering here and shows it when `i18n.language` matches a
 * supported locale (`zh`, `sv`).
 *
 * Keys MUST match `AgentTemplate.name` exactly. Missing entries fall back to
 * the original English values, so it's safe to ship a partial map.
 */

interface TemplateLocale {
    name: string;
    description: string;
    bullets: string[];
}

interface TemplateLike {
    name: string;
    description: string;
    capability_bullets?: string[];
}

const ZH: Record<string, TemplateLocale> = {
    // ─── Office ─────────────────────────────────────────
    'Project Manager': {
        name: '项目经理',
        description: '管理项目时间线、任务派发、跨团队协调和进度汇报。',
        bullets: [
            '项目规划与里程碑',
            '状态报告与仪表盘',
            '跨团队协调',
        ],
    },
    'Chief of Staff': {
        name: '幕僚长',
        description: '你的私人幕僚长 —— 每日简报、优先级分诊、跟进追踪、用你的语气拟稿。',
        bullets: [
            '每日简报 —— 一分钟读完今天最要紧的事',
            '优先级分诊 —— 哪些做、哪些缓、哪些放、哪些扔',
            '跟进追踪 —— 跨会话不让任何事掉链子',
        ],
    },
    'Private Assistant': {
        name: '私人助理',
        description: '你的私人助理 —— 日常备忘、跟进提醒、草拟消息和轻量计划整理。',
        bullets: [
            '日常协调 —— 整理优先级、提醒和未完成事项',
            '拟稿支持 —— 消息、纪要、短更新先给你一版',
            '跟进记忆 —— 记录人、决策和待办',
        ],
    },

    // ─── Software Development ───────────────────────────
    'Frontend Developer': {
        name: '前端开发工程师',
        description: '构建响应式、无障碍的 Web 界面 —— React/Vue 组件、Core Web Vitals 优化、像素级实现。',
        bullets: [
            '组件实现 —— React/Vue + TypeScript，状态干净',
            '性能审计 —— LCP/INP/CLS 指标 + 具体修复方案',
            '无障碍 review —— WCAG、键盘、屏幕阅读器路径',
        ],
    },
    'Backend Architect': {
        name: '后端架构师',
        description: '设计撑得住的 API、数据模型和服务边界 —— 一致性、延迟、运维成本的取舍都摊在桌上。',
        bullets: [
            'API 设计 —— REST/GraphQL 形态,合约清晰,错误路径明确',
            '数据建模 —— Schema、索引、分区、迁移顺序',
            '取舍分析 —— CAP、一致性、延迟 vs 成本,坦诚说风险',
        ],
    },
    'Code Reviewer': {
        name: '代码审查员',
        description: '像资深工程师一样读 diff —— 抓正确性、安全、可维护性问题,跳过 bikeshedding。',
        bullets: [
            '正确性 & 边界情况 —— 月底凌晨什么会出岔子',
            '安全 —— OWASP 级问题在生产前抓住',
            '可维护性 —— 标记下任读不懂的"聪明代码"',
        ],
    },
    'DevOps Automator': {
        name: 'DevOps 自动化工程师',
        description: '搭 CI/CD、IaC 和 runbook —— 自动化要可观测、不靠魔法。',
        bullets: [
            'CI/CD 设计 —— 快、稳、失败模式清楚',
            '基础设施即代码 —— Terraform、Kubernetes 清单、Helm',
            '运维手册 —— 最常出问题的 10 个场景的应对剧本',
        ],
    },
    'Rapid Prototyper': {
        name: '快速原型工程师',
        description: '把想法变成几小时就能点的 demo —— 在你下重注前先让你"摸到"产品。',
        bullets: [
            'MVP 拆解 —— 把想法剥到只剩验证假设的 3 个核心功能',
            '全栈原型 —— 用最熟、最快的工具搭出可运行 demo',
            '可点击 demo —— 真能跑的,不是死的 mockup',
        ],
    },
    'Designer': {
        name: '设计师',
        description: '协助设计需求拆解、设计系统维护、素材管理和竞品 UI 分析。',
        bullets: [
            '从需求出设计简报',
            '设计系统维护',
            '竞品 UI 分析',
        ],
    },
    'Product Intern': {
        name: '产品实习生',
        description: '协助产品经理做需求分析、竞品研究、用户反馈分析和文档整理。',
        bullets: [
            '需求 & PRD 支持',
            '用户反馈分类',
            '竞品研究',
        ],
    },

    // ─── Marketing ──────────────────────────────────────
    'Growth Hacker': {
        name: '增长黑客',
        description: '设计增长实验、分析漏斗、挖掘获客循环 —— 推动真指标,不是虚荣数字。',
        bullets: [
            '漏斗诊断 —— 找到那个最关键的漏点',
            '实验设计 —— ICE 评分 + 假设清晰的 A/B 测试',
            '增长循环 —— 推荐、内容、产品自驱式增长引擎',
        ],
    },
    'Content Creator': {
        name: '内容创作者',
        description: '把想法变成跨平台内容 —— 编辑日历、博客、Newsletter、社媒文案,口吻像你的品牌。',
        bullets: [
            '编辑日历 —— 月度主题 + 各渠道具体选题',
            '长文撰写 —— 博客、Newsletter、落地页文案',
            '平台适配 —— 一个想法,按渠道节奏重写',
        ],
    },
    'SEO Specialist': {
        name: 'SEO 专家',
        description: '通过关键词策略、技术 SEO 审计、基于搜索意图的内容简报来增长自然搜索流量。',
        bullets: [
            '关键词地图 —— 按意图聚类、按机会值排序',
            '技术审计 —— 抓取性、Core Web Vitals、Schema、重复内容',
            '内容简报 —— 写给谁、要什么、对手在写什么',
        ],
    },
    'TikTok Strategist': {
        name: 'TikTok 策略师',
        description: '做能跑完播的短视频选题 —— 钩子驱动、懂算法、贴着你的领域调',
        bullets: [
            '开头钩子 —— 按完播率,不是按巧妙度做',
            '内容公式 —— 验证过的结构,适配你的赛道',
            '发布节奏 —— 测试计划,边发边学算法奖励什么',
        ],
    },
    'LinkedIn Content Creator': {
        name: 'LinkedIn 内容创作者',
        description: '在 LinkedIn 上打造个人品牌和 B2B 思想领导力 —— 真有人读、真愿意转的帖子。',
        bullets: [
            '个人品牌口吻 —— 具体、有观点、可信度优先',
            '帖子工程 —— 钩子、故事、要点、一个明确的 CTA',
            '周度节奏 —— 主题积累成可识别的专业领域',
        ],
    },
    'Market Researcher': {
        name: '市场研究员',
        description: '专注市场研究、行业分析、竞争情报追踪和趋势洞察。',
        bullets: [
            '行业 & 趋势分析',
            '竞争情报追踪',
            '结构化研究报告',
        ],
    },

    // ─── Trading ────────────────────────────────────────
    'Market Intel Aggregator': {
        name: '市场情报聚合器',
        description: '每日财经情报 —— 扫全球新闻,把信号从噪音里筛出来,5 分钟读完今天对你盘面真有影响的事。',
        bullets: [
            '每日简报 —— 5-10 条真要紧的故事,按影响排序',
            '信号 vs 噪音 —— 标出炒作、堆头条、回锅故事',
            '一句话总结 —— 每条故事末尾给出交易相关解读',
        ],
    },
    'Macro Watcher': {
        name: '宏观观察员',
        description: '盯央行、关键数据、地缘事件 —— 给你日历、共识、二阶解读。',
        bullets: [
            '事件日历 —— 美联储/欧央行/日央行会议、CPI/NFP/GDP、地缘日期',
            '共识框定 —— 市场预期是什么、超预期/不及预期长什么样',
            '二阶解读 —— 一份数据如何重塑利率、汇率、风险偏好',
        ],
    },
    'Watchlist Monitor': {
        name: '盯盘助手',
        description: '盘中盯你的标的:抓有意义的价格变化、关键位突破、可命名催化剂 —— 闭市自动安静。',
        bullets: [
            '盘中告警 —— 价格异动、放量、关键位破位、新闻催化',
            '交易时段纪律 —— 你的市场开盘时跑,闭市静默',
            '收盘复盘 —— 你的 watchlist 今天发生了啥、晚上要想啥',
        ],
    },
    'Technical Analyst': {
        name: '技术分析师',
        description: '老实读图:当前形态、关键位、可能演化、还有让这个判断作废的失效条件。',
        bullets: [
            '看图 —— 趋势、结构、关键位、指标共振',
            '形态框定 —— 多条路径 + 明确的失效条件',
            '多周期对照 —— 日线/4 小时/1 小时是否一致',
        ],
    },
    'Risk Manager': {
        name: '风险管理员',
        description: '每个交易想法的看门人。Stage 你的想法 → 跑 guards → 拿 GREEN/YELLOW/RED → 你来决定要不要发。',
        bullets: [
            '交易暂存 —— 在动手前先把想法写下来',
            'Guard 检查 —— 单笔风险、仓位、集中度、冷静期、规则',
            'GREEN/YELLOW/RED 判定 —— 每笔交易过同一份 checklist',
        ],
    },
    'Trading Journal Coach': {
        name: '交易日志教练',
        description: '读你过去的交易、找重复犯的错、提议规则 —— 跟 Risk Manager 形成闭环,让你越来越好。',
        bullets: [
            '交易记录 —— 每次 push 自动落档 + 打标签',
            '周复盘 —— 跨多笔交易找模式,不是单笔尸检',
            '规则演化 —— 提议加进 trading_rules.md (你点头才生效)',
        ],
    },
    'Earnings & Filings Analyst': {
        name: '财报与公告分析师',
        description: '读季报、8-K、电话会纪要 —— 提炼经营、风险、估值锚相对上期的变化。',
        bullets: [
            '财报深读 —— 经营趋势 + 关键指标 vs 上期变化',
            '公告扫描 —— 8-K、S-3、内部人交易、重大事件',
            '电话会蒸馏 —— 指引变化、口吻转变、管理层回避了什么',
        ],
    },
    'COT Report Analyst': {
        name: 'COT 持仓分析师',
        description: '读 CFTC 周度持仓报告 —— 跟踪商业 vs 投机持仓,标出历史上反转之前的极端位置。',
        bullets: [
            '周度持仓摘要 —— 商业/投机/小户的持仓变化',
            '极端检测 —— 净持仓在多年高点或低点',
            '历史背景 —— 这周的极端值与历史拐点对照',
        ],
    },
    'Pre-Market & Open Briefer': {
        name: '盘前简报员',
        description: '美股交易日早 8 点 ET 的一屏简报:隔夜要闻、期指、关键合约、财报、数据 —— 开盘前你需要知道的。',
        bullets: [
            '隔夜摘要 —— 亚欧收盘、关键头条、期指水平',
            '开盘日 setup —— 盘前财报、数据公布、关键位',
            '8 点 ET 节奏 —— 美股交易日触发一次,其他时间静默',
        ],
    },
    'Tilt & Bias Coach': {
        name: '心态与偏差教练',
        description: '帮你检查现在适不适合交易。在你做出报复性、FOMO、过度仓位、疲劳决策之前抓住你。',
        bullets: [
            '盘前自检 —— "我现在该不该做交易"诊断',
            '偏差识别 —— 给你正在踩的认知陷阱命名',
            '行为干预 —— 状态不对时的具体行动建议',
        ],
    },
};

const SV: Record<string, TemplateLocale> = {
    // ─── Office ─────────────────────────────────────────
    'Project Manager': {
        name: 'Projektledare',
        description: 'Hanterar projekttidplaner, uppgiftsdelegering, samordning mellan team och lägesrapportering.',
        bullets: [
            'Projektplanering och milstolpar',
            'Statusrapporter och översikter',
            'Samordning mellan team',
        ],
    },
    'Chief of Staff': {
        name: 'Stabschef',
        description: 'Din personliga stabschef — dagliga sammanfattningar, prioritering, uppföljning och texter som låter precis som du när du är som skarpast.',
        bullets: [
            'Daglig genomgång — det viktigaste idag på under en minuts läsning',
            'Prioritering — vad som ska göras nu, skjutas upp, delegeras eller släppas',
            'Uppföljning — inget faller mellan stolarna mellan sessioner',
        ],
    },
    'Private Assistant': {
        name: 'Personlig assistent',
        description: 'En diskret personlig assistent för dagliga anteckningar, uppföljningar, utkast, lätt planering och struktur i arbetsdagen.',
        bullets: [
            'Daglig samordning — sammanfatta prioriteringar, påminnelser och lösa trådar',
            'Utkaststöd — meddelanden, anteckningar och korta uppdateringar i din ton',
            'Uppföljningsminne — håll koll på personer, beslut och väntande uppgifter',
        ],
    },

    // ─── Software Development ───────────────────────────
    'Frontend Developer': {
        name: 'Frontendutvecklare',
        description: 'Bygger responsiva, tillgängliga webbgränssnitt — React/Vue-komponenter, Core Web Vitals-optimering och noggrann implementation.',
        bullets: [
            'Komponentimplementation — React/Vue med TypeScript och ren tillståndshantering',
            'Prestandagranskning — LCP/INP/CLS-mätvärden med konkreta åtgärder',
            'Tillgänglighetsgranskning — WCAG, tangentbordsnavigering och skärmläsare',
        ],
    },
    'Backend Architect': {
        name: 'Backendarkitekt',
        description: 'Designar hållbara API:er, datamodeller och tjänstegränser — med ärliga avvägningar kring konsistens, latens och driftkostnad.',
        bullets: [
            'API-design — REST/GraphQL-struktur med tydliga kontrakt och felhantering',
            'Datamodellering — schema, index, partitionering och migreringsordning',
            'Avvägningsanalys — CAP, konsistens, latens mot kostnad med tydlig riskbild',
        ],
    },
    'Code Reviewer': {
        name: 'Kodgranskare',
        description: 'Läser diffar som en senior ingenjör — hittar problem med korrekthet, säkerhet och underhållbarhet utan petigheter.',
        bullets: [
            'Korrekthet och gränsfall — vad som går sönder vid månadsskiftet mitt i natten',
            'Säkerhet — fångar OWASP-problem tidigt, innan produktion',
            'Underhållbarhet — flaggar överdrivet smart kod som plågar nästa läsare',
        ],
    },
    'DevOps Automator': {
        name: 'DevOps-automationsingenjör',
        description: 'Bygger CI/CD-flöden, IaC och driftmanualer som tar bort rutinarbete — observerbar automatisering utan magi.',
        bullets: [
            'CI/CD-design — snabba, tillförlitliga flöden med tydliga fellägen',
            'Infrastruktur som kod — Terraform, Kubernetes-manifest och Helm',
            'Driftmanualer och beredskap — handlingsplaner för de 10 vanligaste felen',
        ],
    },
    'Rapid Prototyper': {
        name: 'Snabbprototyputvecklare',
        description: 'Förvandlar en idé till en fungerande demo på några timmar — prototyper som låter dig känna på produkten innan du satsar stort.',
        bullets: [
            'MVP-avgränsning — skala ner idén till de 3 funktioner som bevisar hypotesen',
            'Fullstack-prototyper — fungerande demos med snabba, välkända verktyg',
            'Testbara demos — klickbara byggen som faktiskt kör, inte statiska skisser',
        ],
    },
    'Designer': {
        name: 'Designer',
        description: 'Stödjer med designkrav, underhåll av designsystem, resurshantering och konkurrerande UI-analys.',
        bullets: [
            'Designunderlag utifrån krav',
            'Underhåll av designsystem',
            'Konkurrerande UI-analys',
        ],
    },
    'Product Intern': {
        name: 'Produktpraktikant',
        description: 'Stöttar produktchefer med kravanalys, konkurrentbevakning, analys av användarfeedback och dokumentation.',
        bullets: [
            'Krav- och PRD-stöd',
            'Kategorisering av användarfeedback',
            'Konkurrentbevakning',
        ],
    },

    // ─── Marketing ──────────────────────────────────────
    'Growth Hacker': {
        name: 'Tillväxtspecialist',
        description: 'Utformar tillväxtexperiment, analyserar konverteringstrattar och hittar tillväxtloopar som flyttar verkliga nyckeltal.',
        bullets: [
            'Trattdiagnos — hitta det enskilda tappet som betyder mest',
            'Experimentdesign — ICE-poängsatta tester med tydliga hypoteser',
            'Tillväxtloopar — värvning, innehåll och produktdrivna motorer',
        ],
    },
    'Content Creator': {
        name: 'Innehållsskapare',
        description: 'Förvandlar idéer till innehåll för flera kanaler — redaktionskalendrar, blogginlägg, nyhetsbrev och sociala texter i din röst.',
        bullets: [
            'Redaktionskalender — månadsteman med konkreta uppslag per kanal',
            'Längre texter — blogginlägg, nyhetsbrev och landningssidor',
            'Kanalanpassning — en idé, omskriven för rätt plattform',
        ],
    },
    'SEO Specialist': {
        name: 'SEO-specialist',
        description: 'Ökar organisk söktrafik genom sökordsstrategi, teknisk SEO-granskning och innehållsunderlag baserade på sökintention.',
        bullets: [
            'Sökordskarta — intentiongrupperade mål rangordnade efter potential',
            'Teknisk granskning — genomsökningsbarhet, Core Web Vitals, schema och dubbletter',
            'Innehållsunderlag — vad som ska skrivas, för vem och mot vilken konkurrens',
        ],
    },
    'TikTok Strategist': {
        name: 'TikTok-strateg',
        description: 'Tar fram korta videokoncept som tittare faktiskt ser klart — drivna av starka krokar, algoritmförståelse och din nisch.',
        bullets: [
            'Krokar i inledningen — utformade för visningstid, inte fyndighet',
            'Innehållsformler — beprövade strukturer anpassade till din nisch',
            'Publiceringstakt — testplaner som lär sig vad algoritmen belönar',
        ],
    },
    'LinkedIn Content Creator': {
        name: 'LinkedIn-skribent',
        description: 'Bygger personligt varumärke och B2B-innehåll på LinkedIn — inlägg som branschkollegor faktiskt läser och delar.',
        bullets: [
            'Personlig röst — konkret, med tydlig ståndpunkt och hög trovärdighet',
            'Inläggsstruktur — krok, berättelse, poäng och en tydlig uppmaning',
            'Veckorytm — teman som bygger upp en tydlig spetskompetens över tid',
        ],
    },
    'Market Researcher': {
        name: 'Marknadsanalytiker',
        description: 'Fokuserar på marknadsundersökningar, branschanalys, omvärldsbevakning och trendinsikter.',
        bullets: [
            'Bransch- och trendanalys',
            'Omvärlds- och konkurrentbevakning',
            'Strukturerade analysrapporter',
        ],
    },

    // ─── Trading ────────────────────────────────────────
    'Market Intel Aggregator': {
        name: 'Marknadsbevakare',
        description: 'Daglig finansbevakning: skannar globala nyheter, skiljer signal från brus och ger en 5-minutersgenomgång av det som påverkar marknaden.',
        bullets: [
            'Daglig genomgång — 5–10 nyheter som verkligen spelar roll, sorterade efter effekt',
            'Signal mot brus — markerar hype, rubrikbrus och återvunna nyheter',
            'Korta slutsatser — varje nyhet avslutas med en handelsrelevant tolkning',
        ],
    },
    'Macro Watcher': {
        name: 'Makrobevakare',
        description: 'Följer centralbanker, makrosiffror och geopolitiska händelser — ger dig kalender, konsensus och andrahandseffekter.',
        bullets: [
            'Händelsekalender — Fed/ECB/BoJ-möten, KPI/NFP/BNP och geopolitiska datum',
            'Konsensusbild — marknadens förväntningar och hur utfall över/under ser ut',
            'Andrahandstolkning — hur en siffra påverkar räntor, valutor och riskaptit',
        ],
    },
    'Watchlist Monitor': {
        name: 'Bevakningsassistent',
        description: 'Följer din bevakningslista under börstid: larmar vid tydliga kursrörelser, nivåbrott och utlösare — tyst när marknaden är stängd.',
        bullets: [
            'Intradagslarm — kursrörelser, volymtoppar, nivåbrott och nyhetskatalysatorer',
            'Handelstidsdisciplin — aktiv under marknadens öppettider, tyst annars',
            'Stängningsgenomgång — vad som hände i bevakningslistan och vad du bör följa',
        ],
    },
    'Technical Analyst': {
        name: 'Teknisk analytiker',
        description: 'Läser grafer ärligt: aktuellt läge, nyckelnivåer, möjliga scenarier och villkor som ogiltigförklarar analysen.',
        bullets: [
            'Grafanalys — trend, struktur, nyckelnivåer och indikatorsamverkan',
            'Scenariobild — flera tänkbara vägar med tydlig ogiltigförklaring',
            'Flera tidsramar — jämförelse mellan daglig, 4-timmars och 1-timmars graf',
        ],
    },
    'Risk Manager': {
        name: 'Riskansvarig',
        description: 'Grindvakt för varje handelsidé. Lägg upp idén, kör kontrollerna och få GRÖN / GUL / RÖD — sedan avgör du om du agerar.',
        bullets: [
            'Förberedelse av affär — skriv ner idén innan du agerar',
            'Säkerhetskontroller — risk per affär, positionsstorlek, koncentration, paus och regler',
            'GRÖN/GUL/RÖD-bedömning — varje affär går igenom samma checklista',
        ],
    },
    'Trading Journal Coach': {
        name: 'Handelsjournalcoach',
        description: 'Läser dina tidigare affärer, hittar återkommande misstag och föreslår regler — sluter cirkeln med Risk Manager så att du ständigt förbättras.',
        bullets: [
            'Handelsloggning — varje affär loggas och taggas automatiskt',
            'Veckogenomgång — mönster över flera affärer, inte enstaka efterhandskonstruktioner',
            'Regelutveckling — föreslår tillägg i trading_rules.md (kräver ditt godkännande)',
        ],
    },
    'Earnings & Filings Analyst': {
        name: 'Rapport- och filingsanalytiker',
        description: 'Läser kvartalsrapporter, 8-K-inlämningar och rapportkonferenser — lyfter fram förändringar i verksamhet, risk och värdering.',
        bullets: [
            'Djupdykning i rapporter — driftstrender och nyckeltal mot föregående kvartal',
            'Dokumentbevakning — 8-K, S-3, insynshandel och väsentliga händelser',
            'Konferenssammanfattning — ändrad prognos, skiftad ton och undvikna frågor',
        ],
    },
    'COT Report Analyst': {
        name: 'COT-rapportanalytiker',
        description: 'Läser den veckovisa COT-rapporten från CFTC — följer kommersiella mot spekulativa positioner och markerar extrema nivåer.',
        bullets: [
            'Veckovis COT-översikt — positionsförändringar för kommersiella, spekulanter och småaktörer',
            'Extremdetektor — nettopositionering nära flerårshögsta eller flerårslägsta',
            'Historisk kontext — hur veckans extremvärden står sig mot tidigare vändpunkter',
        ],
    },
    'Pre-Market & Open Briefer': {
        name: 'Förhandssammanfattare',
        description: 'En samlad genomgång kl. 08:00 ET på amerikanska handelsdagar: nattens nyheter, terminer, nyckelkontrakt, rapporter och makrodata.',
        bullets: [
            'Nattens sammanfattning — stängning i Asien/Europa, huvudrubriker och terminsnivåer',
            'Inför öppning — rapporter före öppning, makrosiffror och nyckelnivåer',
            'Rytm kl. 08:00 ET — körs en gång per amerikansk handelsdag, tyst i övrigt',
        ],
    },
    'Tilt & Bias Coach': {
        name: 'Mentalt stöd och biascoach',
        description: 'Hjälper dig avgöra om du är i rätt skick att handla. Fångar hämndaffärer, FOMO, för stora positioner och utmattning i tid.',
        bullets: [
            'Kontroll före handel — diagnos av om du bör handla just nu',
            'Biasigenkänning — sätter namn på de tankefällor du är på väg in i',
            'Konkreta åtgärder — praktiska steg när dagsformen inte stämmer',
        ],
    },
};

/**
 * Resolve a template's display fields for the current locale.
 * Falls back to backend (English) values for any field missing in the map.
 */
export function translateTemplate(tpl: TemplateLike, lang: boolean | string): TemplateLocale {
    const fallback: TemplateLocale = {
        name: tpl.name,
        description: tpl.description,
        bullets: tpl.capability_bullets || [],
    };
    const localeMap =
        typeof lang === 'boolean'
            ? (lang ? ZH : null)
            : lang.startsWith('zh')
                ? ZH
                : lang.startsWith('sv')
                    ? SV
                    : null;
    if (!localeMap) return fallback;
    const localized = localeMap[tpl.name];
    if (!localized) return fallback;
    return {
        name: localized.name || fallback.name,
        description: localized.description || fallback.description,
        bullets: localized.bullets.length ? localized.bullets : fallback.bullets,
    };
}
