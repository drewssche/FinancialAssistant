from typing import Literal

IncomeBucket = Literal["regular", "additional", "other"]


def default_income_bucket(name: str) -> IncomeBucket:
    """Initial selection only. A saved selection survives renaming and regrouping."""
    key = name.strip().casefold()
    if key in {"зарплата", "заработная плата", "основная часть", "аванс", "отпускные"}:
        return "regular"
    if key in {"премия", "премия по кпи", "подработка/фриланс", "подработка", "фриланс"}:
        return "additional"
    return "other"
