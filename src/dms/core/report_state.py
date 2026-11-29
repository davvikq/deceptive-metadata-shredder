"""Report diffing, field aliases and status helpers shared by CLI and GUI."""

from __future__ import annotations

from datetime import datetime

from dms.core.models import FileReport, MetaField, parse_metadata_datetime

SYSTEM_DATE_KEYS: frozenset[str] = frozenset({"FileModifyDate", "FileAccessDate", "FileCreateDate"})


def canonical_key(value: object) -> str:
    return "".join(char.lower() for char in str(value) if char.isalnum())


def field_aliases(field: MetaField) -> set[str]:
    aliases = {
        canonical_key(field.key),
        canonical_key(field.label),
        canonical_key(field.exiftool_tag),
        canonical_key(field.exiftool_tag.split(":")[-1]),
        canonical_key(field.exiftool_tag.split(".")[-1]),
    }
    return {item for item in aliases if item}


def matches_field_keys(field: MetaField, keys: set[str]) -> bool:
    if not keys:
        return False
    qualified = {canonical_key(key) for key in keys if ":" in key}
    unqualified = {canonical_key(key) for key in keys if ":" not in key}
    if qualified and canonical_key(field.exiftool_tag) in qualified:
        return True
    if unqualified and (field_aliases(field) & unqualified):
        return True
    return False


def apply_statuses(
    report: FileReport,
    spoofed_keys: set[str] | None = None,
    removed_keys: set[str] | None = None,
) -> None:
    spoofed = set(spoofed_keys or set())
    removed = set(removed_keys or set())
    for field in report.fields:
        if matches_field_keys(field, removed):
            field.status = "removed"
        elif matches_field_keys(field, spoofed):
            field.status = "spoofed"
        else:
            field.status = "risk" if field.is_sensitive else "clean"


def report_diff(before: FileReport, after: FileReport) -> tuple[set[str], set[str]]:
    """Return field tags that actually changed and tags that disappeared."""

    after_values: dict[str, set[str]] = {}
    for field in after.fields:
        tag_id = (field.exiftool_tag or field.key).lower()
        after_values.setdefault(tag_id, set()).add(str(field.value))
    before_tags = {(field.exiftool_tag or field.key).lower() for field in before.fields}

    changed: set[str] = set()
    removed: set[str] = set()
    for field in before.fields:
        if field.is_computed or not field.is_sensitive or field.key in SYSTEM_DATE_KEYS:
            continue
        tag = field.exiftool_tag or field.key
        values = after_values.get(tag.lower())
        if values is None:
            removed.add(tag)
        elif str(field.value) not in values:
            changed.add(tag)
    for field in after.fields:
        tag = field.exiftool_tag or field.key
        if (
            tag.lower() not in before_tags
            and not field.is_computed
            and field.is_sensitive
            and field.key not in SYSTEM_DATE_KEYS
        ):
            changed.add(tag)
    return changed, removed


def effective_category(field: MetaField) -> str:
    if field.category == "gps" or field.key.startswith("GPS"):
        return "gps"
    return field.category


def changed_categories(before: FileReport, after: FileReport, keys: set[str]) -> list[str]:
    order = ["gps", "device", "author", "dates", "other"]
    present = {
        effective_category(field)
        for report in (before, after)
        for field in report.fields
        if matches_field_keys(field, keys)
    }
    return [category for category in order if category in present]


def risk_count(report: FileReport) -> int:
    return sum(
        1
        for field in report.fields
        if field.status == "risk" and field.key not in SYSTEM_DATE_KEYS
    )


def date_anchor(report: FileReport) -> datetime | None:
    """First embedded (non-filesystem) date value, or None."""

    for field in report.fields:
        if field.category != "dates" or field.key in SYSTEM_DATE_KEYS:
            continue
        parsed = parse_metadata_datetime(field.value)
        if parsed is not None:
            return parsed
    return None
