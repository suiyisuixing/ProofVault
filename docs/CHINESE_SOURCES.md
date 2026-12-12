# 中文信源

## 公开订阅与公众号文章

公开订阅默认开启。在「设置 → 内容偏好 → 投研公开订阅源」可编辑地址，每行填一个公开 RSS、Atom 或 JSON Feed。留空并保存会停止订阅轮询，恢复默认会载入内置源。「投研研究」显示最近采集状态。

自定义列表可点击「合并最新预设」加入缺少的默认源，现有地址继续保留。「逐源状态」显示 HTTP 状态、采集耗时、可解析篇数及失败原因。每个源有独立短超时，已返回的条目会先交给入库。

| 来源 | 关注内容 |
| --- | --- |
| [量子位](https://www.qbitai.com/feed) | AI 实验室、论文、模型与开源项目 |
| [HelloGitHub](https://hellogithub.com/rss) | 华语开源项目发现 |
| [V2EX 创意](https://www.v2ex.com/feed/tab/creative.xml) | 开发者自荐项目与工具 |
| [阮一峰的网络日志](https://www.ruanyifeng.com/blog/atom.xml) | 周刊中的软件工具和开源项目 |
| [36氪订阅](https://www.36kr.com/feed) | 早期创业与融资线索 |
| [Hugging Face Daily Papers 公开镜像](https://raw.githubusercontent.com/huangboming/huggingface-daily-paper-feed/refs/heads/main/feed.xml) | 热门论文及明确附带的代码链接 |
| [arXiv AI、CL、CV、RO](https://rss.arxiv.org/rss/cs.AI+cs.CL+cs.CV+cs.RO) | AI、语言、视觉与机器人近期论文 |
| [开源中国](https://www.oschina.net/news/rss)、[Gitee 官方博客](https://blog.gitee.com/feed)、[InfoQ](https://www.infoq.cn/feed)、[Solidot](https://www.solidot.org/index.rss) | 开源生态、技术实践与开发工具 |

订阅可用性会随网络和站点变化。论文流中的地区标记表示来源，团队归属需要另行核验。

在「项目与名单穿透尽调」可以粘贴公开的微信文章地址。ProofVault 先用 HTTP 读取，符合动态渲染条件时再使用已安装的 Crawl4AI。成功解析时会记录公众号名称、文章标题、正文及 HTML 快照。搜狗微信用于发现公开文章链接，验证码、登录页和限流结果会跳过。

订阅正文明确列出的 GitHub／Gitee 地址会显示在投研卡片上，可直接打开项目尽调。仓库入口保留「候选待核实」状态。离线可从投研条目保存原始快照并核对 SHA-256。

## 国内开源赛场与获奖仓反查

更新投研时，ProofVault 会读取魔搭社区、天池和飞桨的公开方案，核对可访问的代码目录后保存赛场、仓库与实现快照。GitHub 和 Gitee 反查会检索仓库中披露的赛事及奖级，并检查公开源码。仓库自述的名次保留为待核验；仓库有公开提交时会记录实际提交时间。获奖确认和赛后活跃度沿用官方结果、获奖日期与仓库归属的交叉核验。

## 可选的本地兼容接口

[wechat-article-exporter](https://github.com/wechat-article/wechat-article-exporter) 已于 2026 年 7 月 30 日停止维护，上游同步接口也已关闭。ProofVault 的适配器适用于已有可用数据或维护方已经恢复相同 API 的本地实例。

如有这样的实例，可将当前进程的 `PROOFVAULT_WECHAT_EXPORTER_URL` 设为 `http://127.0.0.1:3001`，使用 `PROOFVAULT_WECHAT_EXPORTER_ACCOUNTS` 指定要查的公众号名称，以逗号分隔。若本地实例要求认证，通过当前进程的 `PROOFVAULT_WECHAT_EXPORTER_AUTH_KEY` 设置。认证请求仅发往配置的本机环回端口，网页直采与公开订阅使用独立连接。未配置或本地服务不可达时会跳过这一通道。
