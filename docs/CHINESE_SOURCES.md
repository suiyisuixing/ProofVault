# 中文信源

## 公开订阅与公众号文章

公开订阅默认开启。在「设置 → 内容偏好 → 投研公开订阅源」可编辑地址，每行填一个公开 RSS、Atom 或 JSON Feed。留空并保存会停止订阅轮询，恢复默认会载入内置源。「投研研究」显示最近采集状态。

在「项目与名单穿透尽调」可以粘贴公开的微信文章地址。ProofVault 先用 HTTP 读取，符合动态渲染条件时再使用已安装的 Crawl4AI。成功解析时会记录公众号名称、文章标题、正文及 HTML 快照。搜狗微信用于发现公开文章链接，验证码、登录页和限流结果会跳过。

订阅内容以早期线索保存。确认比赛获奖仍需要能对应作品和奖级的官方来源。离线可从投研条目保存原始快照并核对 SHA-256。

## 可选的本地兼容接口

[wechat-article-exporter](https://github.com/wechat-article/wechat-article-exporter) 已于 2026 年 7 月 30 日停止维护，上游同步接口也已关闭。ProofVault 的适配器适用于已有可用数据或维护方已经恢复相同 API 的本地实例。

如有这样的实例，可将当前进程的 `PROOFVAULT_WECHAT_EXPORTER_URL` 设为 `http://127.0.0.1:3001`，使用 `PROOFVAULT_WECHAT_EXPORTER_ACCOUNTS` 指定要查的公众号名称，以逗号分隔。若本地实例要求认证，通过当前进程的 `PROOFVAULT_WECHAT_EXPORTER_AUTH_KEY` 设置。认证请求仅发往配置的本机环回端口，网页直采与公开订阅使用独立连接。未配置或本地服务不可达时会跳过这一通道。
