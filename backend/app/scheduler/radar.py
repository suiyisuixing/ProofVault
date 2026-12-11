import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from croniter import CroniterBadCronError, CroniterBadDateError, croniter

from app.db.repository import Repository
from app.local_time import system_zone
from app.orchestrator.collection import CollectionRunner
from app.schemas import ScheduleRule

if TYPE_CHECKING:
    from app.leaderboard.models import BoardQuery
    from app.leaderboard.service import GithubLeaderboard
    from app.updater.service import Updater
    from app.research.service import ResearchService
    from app.workspace.service import Workspace

LOGGER = logging.getLogger(__name__)
TIME_FORMAT = "%Y-%m-%d %H:%M"

DEFAULT_RULES = (
    ScheduleRule(
        id="sched_daily_global", name="每日 08:30 全球赛事获奖与 GitHub 高潜项目巡航",
        region="all", topics=["AI Agent / 爬虫", "RAG / 证据核验"], cron_expr="30 8 * * *",
    ),
    ScheduleRule(
        id="sched_daily_cn", name="每日 20:00 国内高校竞赛公示与开源仓库专项巡检",
        region="cn", topics=["RAG / 证据核验", "多模态 / 语音文档"], cron_expr="0 20 * * *",
        enabled=False,
    ),
)


def next_occurrence(rule: ScheduleRule, now: datetime) -> datetime | None:
    if not rule.enabled:
        return None
    try:
        return croniter(rule.cron_expr, now).get_next(datetime)
    except (CroniterBadCronError, CroniterBadDateError):
        return None


def latest_occurrence(rule: ScheduleRule, now: datetime) -> datetime | None:
    minute = now.replace(second=0, microsecond=0)
    try:
        # croniter's previous match is exclusive. An exact-minute boot also
        # owes the current slot because the subsequent next match is tomorrow.
        return croniter(rule.cron_expr, minute + timedelta(seconds=1)).get_prev(datetime)
    except (CroniterBadCronError, CroniterBadDateError):
        return None


def schedule_view(rule: ScheduleRule, now: datetime) -> ScheduleRule:
    next_time = next_occurrence(rule, now)
    return rule.model_copy(update={"next_run_at": next_time.strftime(TIME_FORMAT) if next_time else ""})


@dataclass(frozen=True)
class Occurrence:
    expression: str
    due_at: datetime | None


class RadarScheduler:
    def __init__(
        self, repository: Repository, collector: CollectionRunner,
        *, clock: Callable[[], datetime] | None = None, leaderboard: "GithubLeaderboard | None" = None,
        updater: "Updater | None" = None,
        research: "ResearchService | None" = None,
        workspace: "Workspace | None" = None,
    ):
        self.repository = repository
        self.collector = collector
        self.leaderboard = leaderboard
        self.updater = updater
        self.research = research
        self.workspace = workspace
        self.last_watch_check: datetime | None = None
        self.watching: asyncio.Task | None = None
        self.last_subscription_poll: datetime | None = None
        self.polling_subscriptions: asyncio.Task | None = None
        self.refreshing: asyncio.Task | None = None
        self.checking_update: asyncio.Task | None = None
        zone = system_zone()
        self.clock = clock or (lambda: datetime.now(zone))
        self.pending: dict[str, Occurrence] = {}
        self.running: set[asyncio.Task] = set()
        self.collection_slots = asyncio.Semaphore(2)
        self.stopping = asyncio.Event()
        self.loop: asyncio.Task | None = None

    async def start(self) -> None:
        await self.tick(recover=True)
        self.loop = asyncio.create_task(self.run())

    async def stop(self) -> None:
        self.stopping.set()
        if self.loop is not None:
            await self.loop
        if self.running:
            await asyncio.gather(*self.running, return_exceptions=True)

    async def run(self) -> None:
        while not self.stopping.is_set():
            try:
                await asyncio.wait_for(self.stopping.wait(), timeout=0.5)
            except TimeoutError:
                try:
                    await self.tick()
                except Exception as error:
                    LOGGER.warning("定时雷达轮询失败（%s）", type(error).__name__)

    def refresh_rule(self, rule: ScheduleRule, now: datetime) -> None:
        if not rule.enabled:
            self.pending.pop(rule.id, None)
            return
        current = self.pending.get(rule.id)
        if current is None or current.expression != rule.cron_expr:
            self.pending[rule.id] = Occurrence(rule.cron_expr, next_occurrence(rule, now))

    async def tick(self, *, recover: bool = False) -> None:
        if self.stopping.is_set():
            return
        rules = await asyncio.to_thread(self.repository.list_schedules)
        now = self.clock()
        if (self.workspace and (self.watching is None or self.watching.done())
                and (self.last_watch_check is None or now - self.last_watch_check >= timedelta(minutes=1))):
            self.last_watch_check = now
            if await asyncio.to_thread(self.workspace.has_due, now):
                self.watching = asyncio.create_task(self.refresh_watchlist())
                self.running.add(self.watching)
                self.watching.add_done_callback(self.running.discard)
        if (self.research and (self.polling_subscriptions is None or self.polling_subscriptions.done())
                and (self.last_subscription_poll is None
                     or now - self.last_subscription_poll >= timedelta(minutes=5))):
            self.last_subscription_poll = now
            self.polling_subscriptions = asyncio.create_task(self.refresh_subscriptions())
            self.running.add(self.polling_subscriptions)
            self.polling_subscriptions.add_done_callback(self.running.discard)
        if (self.updater and (self.checking_update is None or self.checking_update.done())
                and await asyncio.to_thread(self.updater.due, now)):
            self.checking_update = asyncio.create_task(asyncio.to_thread(self.updater.check, automatic=True))
            self.running.add(self.checking_update)
            self.checking_update.add_done_callback(self.running.discard)
        if self.leaderboard and (self.refreshing is None or self.refreshing.done()):
            queries = await asyncio.to_thread(self.leaderboard.automatic_queries, now)
            if queries:
                self.refreshing = asyncio.create_task(self.refresh_leaderboard(queries))
                self.running.add(self.refreshing)
                self.refreshing.add_done_callback(self.running.discard)
        enabled = {rule.id: rule for rule in rules if rule.enabled}
        self.pending = {key: event for key, event in self.pending.items() if key in enabled}
        for key, rule in enabled.items():
            if self.stopping.is_set():
                return
            previous = self.pending.get(key)
            if previous is None or previous.expression != rule.cron_expr:
                self.refresh_rule(rule, now)
                missed = latest_occurrence(rule, now) if recover else None
                if missed is None:
                    continue
                dispatch = await asyncio.to_thread(
                    self.repository.start_schedule_job, key, now=now, expected_cron=rule.cron_expr,
                    scheduled_for=missed,
                )
            elif previous.due_at is None or previous.due_at.astimezone(UTC) > now.astimezone(UTC):
                continue
            else:
                dispatch = await asyncio.to_thread(
                    self.repository.start_schedule_job, key, now=now, expected_cron=rule.cron_expr,
                )
                if self.pending.get(key) is previous:
                    self.pending[key] = Occurrence(rule.cron_expr, next_occurrence(rule, now))
            if dispatch and dispatch.created:
                task = asyncio.create_task(self.run_job(dispatch.job_id))
                self.running.add(task)
                task.add_done_callback(self.running.discard)

    async def run_job(self, job_id: str) -> None:
        async with self.collection_slots:
            try:
                await asyncio.to_thread(self.collector.run, job_id)
            except Exception as error:
                LOGGER.error("定时采集任务 %s 执行失败（%s）", job_id, type(error).__name__)
                await asyncio.to_thread(self.collector.final, job_id, [], "定时执行失败", success=False)

    async def refresh_leaderboard(self, queries: "list[BoardQuery]") -> None:
        try:
            await asyncio.to_thread(self.leaderboard.refresh_boards, queries, automatic=True)
        except Exception as error:
            LOGGER.warning("榜单自动刷新失败（%s）", type(error).__name__)

    async def refresh_subscriptions(self) -> None:
        try:
            await asyncio.to_thread(self.research.poll_subscriptions)
        except Exception as error:
            LOGGER.warning("订阅轮询失败（%s）", type(error).__name__)

    async def refresh_watchlist(self) -> None:
        try:
            await asyncio.to_thread(self.workspace.refresh, automatic=True)
        except Exception as error:
            LOGGER.warning("盯盘到期复测失败（%s）", type(error).__name__)
