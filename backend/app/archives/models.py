from app.schemas import WireModel


class DailySummary(WireModel):
    date: str
    run_count: int
    project_count: int
    cn_count: int
    global_count: int
    last_run_at: str
    md_path: str
    size_bytes: int
    project_ids: list[str]


class DailyIndex(WireModel):
    archive_dir: str
    items: list[DailySummary]


class DailyDetail(WireModel):
    date: str
    md_path: str
    updated_at: str
    project_count: int
    run_count: int
    markdown: str
    project_ids: list[str]
