import os
import re
from datetime import UTC, date, datetime, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def system_zone() -> tzinfo:
    override = os.environ.get("TZ")
    if override:
        try:
            return ZoneInfo(override)
        except (ValueError, ZoneInfoNotFoundError):
            pass
    if os.name == "nt":
        from tzlocal import get_localzone

        try:
            return get_localzone()
        except (LookupError, OSError):
            return datetime.now().astimezone().tzinfo or UTC
    try:
        with open("/etc/localtime", "rb") as stream:
            return ZoneInfo.from_file(stream)
    except (OSError, ValueError):
        return datetime.now().astimezone().tzinfo or UTC


def validate_day(value: str) -> str:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("日期须为 YYYY-MM-DD")
    date.fromisoformat(value)
    return value


def local_stamp(time: datetime) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")
