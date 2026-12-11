# ProofVault 公众号订阅

WeWe-RSS 在 Docker 中单独运行，服务只映射到本机回环。账号状态和 SQLite 保存在已忽略的 `.proofvault/wewe-rss/`，ProofVault 只读取标准 Feed。国内赛事官方信源也可独立采集。

1. 在 ProofVault 项目目录运行 `./scripts/wewe_rss_ctl.sh start`。
2. 运行 `./scripts/wewe_rss_ctl.sh copy-auth-code`，打开 [本机订阅管理](http://127.0.0.1:4000/dash)，输入本机管理码。在「账号管理」用微信自行扫描微信读书二维码。
3. 在「公众号源」粘贴公开微信文章分享链接以订阅对应账号，再刷新 ProofVault 的投研来源状态。

用 `./scripts/wewe_rss_ctl.sh status` 查看容器，用 `./scripts/wewe_rss_ctl.sh stop` 停止并保留订阅数据。默认 Feed 为 `http://127.0.0.1:4000/feeds/all.atom`。空源可能缺少微信读书登录、缺少订阅或仍在首次更新，界面会同时提示这些情况。Feed 状态表示目前读得到数据，不代表对微信读书账号有效期的独立验证。

`WEWE_RSS_BASE_URL` 可为后端指定其他回环端口。手工配置的公开 RSS、Atom 或 JSON Feed 支持以逗号分隔的 `WEWE_RSS_FEED_URLS`，这些地址走现有公网抓取。

## 动态公开页渲染

在项目目录初始化后端虚拟环境内的独立渲染器和 Chromium。

```sh
backend/.venv/bin/python -m pip install -r backend/requirements-render.txt
backend/.venv/bin/python -m playwright install chromium
```

运行中的原生试用包通过构建时登记的工作区虚拟环境调用渲染器。工作区移位后可重新构建试用包，或从源码运行。静态网页、接口和可直下附件继续使用轻量抓取。公开页面仍显示空壳、要求登录或拒绝自动抓取时，运行审计会记下渲染结果。

上游仓库已归档。其文档说明部分微信读书请求会通过上游的转发服务。扫码前请先阅读上游说明，账号状态只在 WeWe-RSS 卷中管理。供 ProofVault 读取的标准 Feed 不接触微信读书登录令牌。 [上游部署与转发说明](https://github.com/cooderl/wewe-rss)

## 建议订阅的公开账号

从赛事官网或机构官方网站选择其公开微信文章，核对认证主体后再添加。下表是核对方向，具体账号名称以微信页面和主办方展示为准。

| 方向 | 推荐来源 | 重点跟踪 |
| --- | --- | --- |
| 高校科创赛 | 挑战杯、中国大学生计算机设计大赛、中国国际大学生创新大赛、教育部与高校团委 | 正式获奖、分赛道公告、作品展示和附件 |
| 产业技术赛 | 阿里云天池、DataFountain、飞桨 AI Studio、华为昇腾 | 赛后名单、公开方案、团队路演与技术复盘 |
| 早期项目与创业 | 奇绩创坛、真格基金、地方创业孵化器、高校技术转移机构 | 团队公开披露、Demo Day、开源仓库或现场演示 |
| 技术媒体 | 机器之心、量子位、高校实验室与开源社区 | 项目线索、公开评测、论文或技术复盘 |

公众号内容作为线索。获奖身份仍由主办方原文和可定位的作品、奖级证据确认。
