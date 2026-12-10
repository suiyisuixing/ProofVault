import { IntelligenceRecord, ScheduleRule } from "../types/intelligence";

export const DEFAULT_TOPICS = [
  "全部课题",
  "前沿论文迭代",
  "RAG / 证据核验",
  "AI Agent / 爬虫",
  "多模态 / 语音文档",
  "数据网关 / 安全"
];

export const PREVIEW_SCHEDULES: ScheduleRule[] = [
  {
    id: "sched_daily_global",
    name: "每日 08:30 全球赛事获奖与 GitHub 高潜项目巡航",
    region: "all",
    topics: ["RAG / 证据核验", "AI Agent / 爬虫"],
    cronExpr: "30 8 * * *",
    enabled: true,
    lastRunAt: "2026-12-09 08:30",
    nextRunAt: "2026-12-10 08:30"
  },
  {
    id: "sched_evening_cn",
    name: "每日 20:00 国内高校竞赛公示页（含 PDF）与开源仓库专项巡检",
    region: "cn",
    topics: ["多模态 / 语音文档", "RAG / 证据核验"],
    cronExpr: "0 20 * * *",
    enabled: true,
    lastRunAt: "2026-12-08 20:00",
    nextRunAt: "2026-12-09 20:00"
  }
];

export const PREVIEW_RECORDS: IntelligenceRecord[] = [
  {
    id: "paper-longcite-v2",
    section: "papers",
    region: "global",
    regionLabel: "海外信源 · Global",
    topic: "前沿论文迭代",
    name: "LongCite-Verify v2：长上下文检索增强生成的句级细粒度归因与幻觉消融",
    subtitle: "arXiv 2611.08421 · v1 → v2 重大修订版（新增百万上下文基准与开源评测仓）",
    summary:
      "这篇论文针对百万词级文档问答中的隐式拼凑幻觉问题，提出了无需额外微调主模型的双向句级跨度对齐算法。本次 v2 版本相比初版新增了法律与金融双栏表格实测对比，并正式开源了完整复现代码库。",
    award: {
      shortEvent: "",
      event: "",
      track: "",
      tier: "",
      year: "2026",
      org: "MIT & Stanford NLP"
    },
    github: {
      hasRepo: true,
      repo: "longcite-lab/longcite-verify",
      url: "https://github.com/longcite-lab/longcite-verify",
      stars: 1840,
      starsDelta: "+520 / 7d",
      forks: 142,
      issues: 9,
      license: "Apache-2.0",
      stack: ["Python", "PyTorch", "vLLM"],
      lastCommit: "12 小时前",
      postAwardActive: true,
      vitalityNote: "随论文 v2 同步更新评测脚本"
    },
    paper: {
      arxivId: "2611.08421",
      version: "v2",
      previousVersion: "v1",
      isUpdated: true,
      authors: ["Elena Park", "Minghao Liu", "David Liang"],
      venue: "arXiv cs.CL · ICLR Camera-Ready Revision",
      publishedAt: "2026-11-14",
      updatedAt: "2026-12-09",
      revisionNote: "v1 → v2 更新：补充 1M 上下文延迟消融实验，引文准确率提升至 95.6%，公开评测代码。",
      pdfUrl: "https://arxiv.org/pdf/2611.08421v2",
      absUrl: "https://arxiv.org/abs/2611.08421v2",
      codeUrl: "https://github.com/longcite-lab/longcite-verify"
    },
    metrics: [
      { label: "论文版本迭代", value: "v1 → v2", refIdx: 0 },
      { label: "长文档句级归因 F1", value: "95.6%", refIdx: 0 },
      { label: "配套开源仓库 Stars", value: "1,840", refIdx: 1 }
    ],
    sources: [
      {
        title: "arXiv 2611.08421v2 论文摘要与修订记录",
        domain: "arxiv.org",
        url: "https://arxiv.org/abs/2611.08421v2",
        status: "200 OK · 版本变更已核验",
        fetchedAt: "2026-12-09 09:10",
        quote: "v2 revision: Added 1M-context latency ablation and released reproducible evaluation suite (95.6% sentence attribution F1)."
      },
      {
        title: "配套开源代码仓库 longcite-verify",
        domain: "github.com",
        url: "https://github.com/longcite-lab/longcite-verify",
        status: "200 OK · API 已对账",
        fetchedAt: "2026-12-09 09:11",
        quote: "Official code and benchmark suite for LongCite-Verify (v2 update)."
      }
    ]
  },
  {
    id: "docshield-rag",
    section: "awards",
    region: "cn",
    regionLabel: "国内信源 · CN",
    topic: "RAG / 证据核验",
    name: "DocShield-RAG",
    subtitle: "政企多模态专利与年报句级证据核验引擎",
    summary:
      "针对百页双栏扫描版专利与财报 PDF，结合版面检测、SQLite FTS5 中文三字滑窗与本地向量混合检索，将每句生成结论强制回指到原文坐标框。",
    award: {
      shortEvent: "挑战杯“人工智能+”专项赛",
      event: "第十九届“挑战杯”全国大学生课外学术科技作品竞赛",
      track: "“人工智能+”专项赛",
      tier: "全国特等奖",
      year: "2025",
      org: "高校联合团队"
    },
    github: {
      hasRepo: true,
      repo: "docshield-lab/docshield-rag",
      url: "https://github.com/docshield-lab/docshield-rag",
      stars: 3420,
      starsDelta: "+640 / 30d",
      forks: 286,
      issues: 19,
      license: "Apache-2.0",
      stack: ["Python 78%", "TypeScript 22%", "FastAPI", "SQLite FTS5", "ONNX"],
      lastCommit: "3 天前",
      postAwardActive: true,
      vitalityNote: "获奖 9 个月后仍保持每周提交（v1.6 刚发布）"
    },
    metrics: [
      { label: "复杂专利表格抽取 F1", value: "94.2%", refIdx: 1 },
      { label: "句级引文幻觉率", value: "18.7% → 1.4%", refIdx: 1 },
      { label: "单篇百页解析耗时", value: "2.8 sec", refIdx: 2 }
    ],
    sources: [
      {
        title: "赛事全国获奖名单官方公示 PDF（第 14 页）",
        domain: "tiaozhanbei.net",
        url: "https://www.tiaozhanbei.net/notice/2025-ai-special-winners.pdf#page=14",
        status: "200 OK · 本地快照已存",
        fetchedAt: "2026-12-09 08:30",
        quote: "“作品编号 AI-042：《DocShield-RAG 面向政企长文档的句级证据核验系统》，授予全国特等奖。”"
      },
      {
        title: "GitHub 仓库主页与评测基准报告 benchmark/eval.md",
        domain: "github.com",
        url: "https://github.com/docshield-lab/docshield-rag/blob/main/benchmark/eval.md",
        status: "200 OK · API 已对账",
        fetchedAt: "2026-12-09 08:31",
        quote:
          "“On 1,200 bilingual patent PDFs, table extraction F1 reaches 94.2%, while ungrounded claim rate drops from 18.7% (Naive RAG) to 1.4%.”"
      },
      {
        title: "机器之心赛事开源项目技术拆解专访",
        domain: "jiqizhixin.com",
        url: "https://www.jiqizhixin.com/articles/2025-11-docshield-rag-review",
        status: "200 OK · 本地快照已存",
        fetchedAt: "2026-12-09 08:31",
        quote: "“团队在比赛结束后并未停止维护，近期新增了前置权限白名单过滤与离线百页 2.8 秒快速解析管线。”"
      }
    ],
    curation: {
      bookmarked: true,
      rating: 5,
      notes: "句级证据核验与前置权限过滤架构非常扎实，可直接对比参考。",
      tags: ["专利核验", "混合检索"]
    }
  },
  {
    id: "crawlforge",
    section: "github",
    region: "global",
    regionLabel: "海外信源 · Global",
    topic: "AI Agent / 爬虫",
    name: "CrawlForge",
    subtitle: "零配置动态网页转干净 Markdown 与 Schema 抽取引擎",
    summary:
      "专为本地智能体打造的开源异步网页采集核心，内置无头浏览器池、反噪声正文蒸馏与严格 JSON Schema 原文偏移量绑定。",
    award: {
      shortEvent: "Devpost AI Agents Hackathon",
      event: "Global AI Agents Hackathon (Devpost)",
      track: "Developer Infrastructure Track",
      tier: "Grand Prize ($15,000)",
      year: "2026",
      org: "Open Agent Collective"
    },
    github: {
      hasRepo: true,
      repo: "crawlforge-ai/crawlforge",
      url: "https://github.com/crawlforge-ai/crawlforge",
      stars: 12850,
      starsDelta: "+2,910 / 30d",
      forks: 1120,
      issues: 44,
      license: "MIT",
      stack: ["Python 64%", "Rust 36%", "Playwright", "Pydantic v2"],
      lastCommit: "6 小时前",
      postAwardActive: true,
      vitalityNote: "高频迭代中，近 30 天合并 47 个 PR"
    },
    metrics: [
      { label: "动态渲染清洗吞吐", value: "42 pages/s", refIdx: 1 },
      { label: "LLM 抽取 Token 节省", value: "-63%", refIdx: 1 },
      { label: "HN 首页社区热度", value: "482 pts", refIdx: 2 }
    ],
    sources: [
      {
        title: "Devpost 官方黑客松获奖作品画廊",
        domain: "devpost.com",
        url: "https://devpost.com/software/crawlforge-agentic-web-extractor",
        status: "200 OK · 本地快照已存",
        fetchedAt: "2026-12-09 08:32",
        quote: "“Winner — Overall Grand Prize ($15,000): CrawlForge turns JS-heavy web apps into citation-anchored JSON schemas.”"
      },
      {
        title: "GitHub Repository & Release v1.8 Benchmarks",
        domain: "github.com",
        url: "https://github.com/crawlforge-ai/crawlforge/releases/tag/v1.8.0",
        status: "200 OK · API 已对账",
        fetchedAt: "2026-12-09 08:32",
        quote: "“Rust DOM-pruning reducer cuts prompt token consumption by 63% while sustaining 42 pages/sec on 8-core Apple Silicon.”"
      },
      {
        title: "Hacker News Show HN 讨论帖",
        domain: "news.ycombinator.com",
        url: "https://news.ycombinator.com/item?id=41982310",
        status: "200 OK · 本地快照已存",
        fetchedAt: "2026-12-09 08:33",
        quote: "“482 points, 164 comments — praised for deterministic CSS/DOM fallback when no LLM API key is configured.”"
      }
    ],
    curation: {
      bookmarked: true,
      rating: 5,
      notes: "无 LLM Key 时的确定性 DOM 降级策略非常值得借鉴。",
      tags: ["采集引擎", "MIT可商用"]
    }
  },
  {
    id: "verisql-router",
    region: "global",
    regionLabel: "海外信源 · Global",
    topic: "数据网关 / 安全",
    name: "VeriSQL-Router",
    subtitle: "自然语言转确定性 SQL 语义审计与限流网关",
    summary:
      "拦截大模型生成“语法合法但业务逻辑反转”的静默语义错误 SQL，结合执行计划沙箱干跑核验与滑动窗口速率限制。",
    award: {
      shortEvent: "Kaggle LLM Data Prize",
      event: "Kaggle LLM Data Engineering Prize",
      track: "Structured Query Verification",
      tier: "1st Place Gold Medal",
      year: "2026",
      org: "Systems Lab Zurich"
    },
    github: {
      hasRepo: true,
      repo: "verisql/verisql-router",
      url: "https://github.com/verisql/verisql-router",
      stars: 5190,
      starsDelta: "+830 / 30d",
      forks: 410,
      issues: 14,
      license: "Apache-2.0",
      stack: ["Go 58%", "Python 42%", "PostgreSQL", "SQLite"],
      lastCommit: "昨天",
      postAwardActive: true,
      vitalityNote: "赛后持续维护，刚合入 DuckDB 方言支持"
    },
    metrics: [
      { label: "Spider-Hard 执行准确率", value: "89.6%", refIdx: 0 },
      { label: "静默语义暗错拦截率", value: "93.1%", refIdx: 2 },
      { label: "网关平均转发开销", value: "4.8 ms", refIdx: 1 }
    ],
    sources: [
      {
        title: "Kaggle Competition Final Leaderboard 公示页",
        domain: "kaggle.com",
        url: "https://www.kaggle.com/competitions/llm-data-engineering-2026/leaderboard",
        status: "200 OK · 本地快照已存",
        fetchedAt: "2026-12-09 08:35",
        quote: "“Rank #1 (Gold Medal): Team VeriSQL — 0.896 execution accuracy on held-out multi-join enterprise schemas.”"
      },
      {
        title: "GitHub 仓库架构与延迟压测报告",
        domain: "github.com",
        url: "https://github.com/verisql/verisql-router",
        status: "200 OK · API 已对账",
        fetchedAt: "2026-12-09 08:35",
        quote: "“AST guard + dry-run cardinality check adds 4.8ms p95 overhead at 1,000 QPS.”"
      },
      {
        title: "arXiv 同名技术报告预印本",
        domain: "arxiv.org",
        url: "https://arxiv.org/abs/2604.08912",
        status: "200 OK · 元数据已核验",
        fetchedAt: "2026-12-09 08:36",
        quote: "“Catches 93.1% of silent semantic slot-swaps where SQL parses cleanly but computes inverted time windows.”"
      }
    ],
    curation: {
      bookmarked: false,
      rating: 4,
      notes: "",
      tags: ["语义审计", "网关"]
    }
  },
  {
    id: "edgevoice-note",
    region: "cn",
    regionLabel: "国内信源 · CN",
    topic: "多模态 / 语音文档",
    name: "EdgeVoice-Note",
    subtitle: "离线流式课堂语音转写与双链课件对齐工作台",
    summary:
      "面向全英文专业课场景的本地优先桌面软件，采用 PCM 实时落盘防崩溃切片、离线语音识别与逐字命中课件知识图谱。",
    award: {
      shortEvent: "中国大学生计算机设计大赛",
      event: "中国大学生计算机设计大赛（第 18 届）",
      track: "软件应用与开发 · 人工智能应用",
      tier: "全国一等奖",
      year: "2025",
      org: "国内高校本科团队"
    },
    github: {
      hasRepo: true,
      repo: "edgevoice/edgevoice-note",
      url: "https://github.com/edgevoice/edgevoice-note",
      stars: 2150,
      starsDelta: "+390 / 30d",
      forks: 178,
      issues: 11,
      license: "MIT",
      stack: ["Python 62%", "TypeScript 38%", "faster-whisper", "SQLite"],
      lastCommit: "2 天前",
      postAwardActive: true,
      vitalityNote: "赛后已迭代 4 个桌面发行版，社区活跃"
    },
    metrics: [
      { label: "M 系芯片离线实时率", value: "RTF 0.14", refIdx: 1 },
      { label: "异常断电音频恢复率", value: "100%", refIdx: 1 },
      { label: "B站真机演示播放量", value: "14.2 万", refIdx: 2 }
    ],
    sources: [
      {
        title: "计算机设计大赛国赛获奖作品公示公告",
        domain: "jsjds.blcu.edu.cn",
        url: "https://jsjds.blcu.edu.cn/info/2025-national-awards-list.htm",
        status: "200 OK · 本地快照已存",
        fetchedAt: "2026-12-09 08:38",
        quote: "“软件应用与开发大类全国一等奖：《EdgeVoice-Note 离线流式课堂辅助与知识对齐系统》。”"
      },
      {
        title: "GitHub 仓库 README 性能实测表",
        domain: "github.com",
        url: "https://github.com/edgevoice/edgevoice-note",
        status: "200 OK · API 已对账",
        fetchedAt: "2026-12-09 08:38",
        quote: "“Achieves 0.14x Real-Time Factor offline on Apple M2 and 100% uncommitted PCM tail recovery across forced kill tests.”"
      },
      {
        title: "Bilibili 8 分钟完整架构与真机演示视频",
        domain: "bilibili.com",
        url: "https://www.bilibili.com/video/BV1xT421z7Qm",
        status: "200 OK · 元数据已核验",
        fetchedAt: "2026-12-09 08:39",
        quote: "“播放 14.2 万 · 收藏 8,900：现场拔掉进程模拟闪退，重启后自动续转未完成音频块。”"
      }
    ],
    curation: {
      bookmarked: false,
      rating: 4,
      notes: "",
      tags: ["离线语音", "桌面端"]
    }
  },
  {
    id: "medgraph-lite",
    region: "cn",
    regionLabel: "国内信源 · CN",
    topic: "多模态 / 语音文档",
    name: "MedGraph-Lite",
    subtitle: "基层医院折叠化验单跨模态纠错与结构化归档",
    summary:
      "结合轻量级视觉矫正网络与医学指标参考区间约束规则库，对手机翻拍的褶皱化验单进行字段抽取与异常值交叉校验。",
    award: {
      shortEvent: "中国国际大学生创新大赛",
      event: "中国国际大学生创新大赛（2025）",
      track: "高教主赛道 · 本科生创意组",
      tier: "全国金奖",
      year: "2025",
      org: "医学院校交叉团队"
    },
    github: {
      hasRepo: true,
      repo: "medgraph-team/medgraph-lite",
      url: "https://github.com/medgraph-team/medgraph-lite",
      stars: 680,
      starsDelta: "+12 / 30d",
      forks: 95,
      issues: 27,
      license: "GPL-3.0",
      stack: ["Python 91%", "Vue 9%", "PaddleOCR", "4-bit LoRA"],
      lastCommit: "214 天前",
      postAwardActive: false,
      vitalityNote: "赛后休眠预警：国赛结束后无新增代码提交"
    },
    metrics: [
      { label: "褶皱化验单字段召回", value: "96.8%", refIdx: 1 },
      { label: "端侧量化显存占用", value: "3.2 GB", refIdx: 1 }
    ],
    sources: [
      {
        title: "高校官微及省教育厅国赛金奖喜报公示",
        domain: "edu.cn",
        url: "https://news.example.edu.cn/2025/1024/c1042a189320/page.htm",
        status: "200 OK · 本地快照已存",
        fetchedAt: "2026-12-09 08:40",
        quote: "“我校《MedGraph-Lite 基层医疗化验单智能纠错系统》获中国国际大学生创新大赛高教主赛道金奖。”"
      },
      {
        title: "GitHub 开源代码库（含赛后活跃度遥测）",
        domain: "github.com",
        url: "https://github.com/medgraph-team/medgraph-lite",
        status: "200 OK · API 已对账",
        fetchedAt: "2026-12-09 08:40",
        quote: "“Recall 96.8% on distorted clinical lab sheets under 3.2GB VRAM. Last commit pushed May 2026.”"
      }
    ],
    curation: {
      bookmarked: false,
      rating: 3,
      notes: "注意协议为 GPL-3.0 且赛后已停更。",
      tags: ["赛后停更样本"]
    }
  },
  {
    id: "patchhound",
    region: "global",
    regionLabel: "海外信源 · Global",
    topic: "数据网关 / 安全",
    name: "PatchHound",
    subtitle: "开源仓库 CVE 漏洞沙箱自动复现与补丁回归验证器",
    summary:
      "自动拉取安全公告与关联 GitHub Commit，在隔离容器中构建复现攻击用例并验证候选补丁是否真正阻断漏洞且不破坏既有单测。",
    award: {
      shortEvent: "DEF CON AIxCC Open Track",
      event: "DEF CON AIxCC Open Track",
      track: "Autonomous Vulnerability Repair",
      tier: "Best Open-Source Infrastructure",
      year: "2025",
      org: "TrailSec Open Lab"
    },
    github: {
      hasRepo: true,
      repo: "patchhound/patchhound",
      url: "https://github.com/patchhound/patchhound",
      stars: 7940,
      starsDelta: "+1,150 / 30d",
      forks: 620,
      issues: 23,
      license: "BSD-3-Clause",
      stack: ["Python 71%", "C 29%", "Docker SDK", "Tree-sitter"],
      lastCommit: "18 小时前",
      postAwardActive: true,
      vitalityNote: "持续活跃，每周自动同步最新 CVE 验证集"
    },
    metrics: [
      { label: "真实 CVE 修复验证通过", value: "51.4%", refIdx: 0 },
      { label: "破坏性假补丁拦截率", value: "99.2%", refIdx: 1 }
    ],
    sources: [
      {
        title: "赛事官方获奖技术榜单页",
        domain: "aicyberchallenge.com",
        url: "https://aicyberchallenge.com/open-track/2025-honorees",
        status: "200 OK · 本地快照已存",
        fetchedAt: "2026-12-09 08:42",
        quote: "“Best Open-Source Infrastructure: PatchHound — verified 51.4% end-to-end PoC reproduction and patch soundness.”"
      },
      {
        title: "GitHub 仓库与 HuggingFace 验证数据集",
        domain: "github.com",
        url: "https://github.com/patchhound/patchhound",
        status: "200 OK · API 已对账",
        fetchedAt: "2026-12-09 08:42",
        quote: "“Containerized regression gate rejects 99.2% of plausible-looking patches that fail exploit reproduction.”"
      }
    ],
    curation: {
      bookmarked: false,
      rating: 4,
      notes: "",
      tags: ["漏洞复现", "容器沙箱"]
    }
  }
];
