import re
from urllib.parse import urlsplit

from app.fetching import FetchError
from app.provenance_gate import repo_identity

PORTAL_TITLE = re.compile(r"每日大赛|竞赛门户|赛事门户|(?:赛事|竞赛|比赛)(?:平台|导航|汇总|聚合|信息网|资讯)|大赛官网|在线创意挑战")
PORTAL_NAV = re.compile(r"赛事日历|竞赛日历|赛事分类|赛事大全|赛事资讯|竞赛列表|最新赛事|热门赛事|报名入口")
PROJECT_NAME = re.compile(r"(?:参赛作品|作品|项目)名称\s*[:：]\s*[^，。；:：]{2,100}|《[^》]{2,100}》")
AWARD_TIER = re.compile(r"特等奖|一等奖|二等奖|三等奖|金奖|银奖|铜奖|冠军")
REPO_MENTION = re.compile(r"https?://(?:www\.)?(?:github\.com|gitee\.com)/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class PortalHomepage(FetchError):
    pass


def check_portal_home(url: str, title: str, text: str, links: list[str]) -> None:
    if urlsplit(url).path not in {"", "/", "/index.html", "/index.htm"}:
        return
    if not (PORTAL_TITLE.search(title) or len(set(PORTAL_NAV.findall(text))) >= 2):
        return
    if (PROJECT_NAME.search(text) or AWARD_TIER.search(text) or REPO_MENTION.search(text)
            or any(repo_identity(link) for link in links)):
        return
    raise PortalHomepage("泛赛事门户导航首页，非具体获奖项目", status_code=200)
