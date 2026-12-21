"""Compare class-version keys without changing their persisted representation."""

from .market_calendars import valid_date


def _page_data_day(key, row_date):
    if isinstance(key, (list, tuple)) and len(key) == 2 and key[0] == "page":
        return valid_date(row_date)
    return None


def same_class_version(a_key, a_date, b_key, b_date):
    a_day = _page_data_day(a_key, a_date)
    b_day = _page_data_day(b_key, b_date)
    return a_day == b_day if a_day and b_day else a_key == b_key


def same_scan_version(a, b):
    return same_class_version(
        a.get("version"), a.get("row_date"), b.get("version"), b.get("row_date"),
    )


def version_scope(key, row_date):
    # Only use this key in groups that also include the date.
    if data_day := _page_data_day(key, row_date):
        return ("data_day", data_day)
    return tuple(key)
