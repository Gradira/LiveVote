from typing import Optional

from models import Setting


def set_setting(key: str, value: str) -> None:
    Setting.insert(key=key, value=value).on_conflict(
        conflict_target=[Setting.key],
        update={Setting.value: value},
    ).execute()


def get_setting(key: str, default: Optional[str] = None) -> Optional[str]:
    try:
        return Setting.get(Setting.key == key).value
    except Setting.DoesNotExist:
        return default
