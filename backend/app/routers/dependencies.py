from typing import Annotated

from fastapi import Depends, Request

from app.config import SettingsStore
from app.db.repository import Repository


def get_repository(request: Request) -> Repository:
    return request.app.state.repository


def get_settings_store(request: Request) -> SettingsStore:
    return request.app.state.settings_store


Repo = Annotated[Repository, Depends(get_repository)]
SettingsDep = Annotated[SettingsStore, Depends(get_settings_store)]
