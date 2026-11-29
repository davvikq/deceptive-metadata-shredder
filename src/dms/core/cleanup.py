"""Shared cleanup for residual and always-delete metadata tags."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from dms.config import require_exiftool
from dms.core.constants import ALWAYS_DELETE_PREFIXES, ALWAYS_DELETE_TAGS, REGION_XMP_NUKE_ARGS
from dms.core.exiftool_tags import validate_exif_tag
from dms.core.models import MetaField
from dms.core.utils import remove_exiftool_signature, run_exiftool_with_argfile


@dataclass(slots=True)
class CleanupResult:
    region_ok: bool = True
    tags_ok: bool = True
    removed: int = 0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.region_ok and self.tags_ok


def is_always_delete_field(field: MetaField) -> bool:
    normalized = field.key.split(":")[-1].split(".")[-1]
    if normalized in ALWAYS_DELETE_TAGS:
        return True
    return any(normalized.startswith(prefix) for prefix in ALWAYS_DELETE_PREFIXES)


def is_region_field(field: MetaField) -> bool:
    normalized = field.key.split(":")[-1].split(".")[-1]
    return any(normalized.startswith(prefix) for prefix in ALWAYS_DELETE_PREFIXES)


def is_exiftool_warnings_only(stderr: str) -> bool:
    if not stderr:
        return True
    for line in stderr.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("Warning:"):
            continue
        if stripped.startswith("Error: [minor]"):
            continue
        if stripped == "Nothing to do.":
            continue
        return False
    return True


def _valid_tags(fields: list[MetaField], path: Path) -> list[str]:
    tags: list[str] = []
    for field in fields:
        try:
            tag = validate_exif_tag(field.exiftool_tag)
        except ValueError:
            logging.warning(
                "Skipping residual field: file=%s key=%s tag=%r",
                path,
                field.key,
                field.exiftool_tag,
            )
            continue
        if tag not in tags:
            tags.append(tag)
    return tags


def _run(path: Path, options: list[str]) -> tuple[bool, str | None]:
    exiftool = require_exiftool()
    result = run_exiftool_with_argfile(exiftool, path, options)
    stderr = (result.stderr or "").strip()
    if result.returncode != 0 and not is_exiftool_warnings_only(stderr):
        return False, stderr or "Failed to remove residual fields."
    return True, None


def clean_residual_tags(
    path: Path,
    fields: list[MetaField],
    *,
    always_delete_fields: list[MetaField] | None = None,
) -> CleanupResult:
    """Remove residual sensitive tags and Region/always-delete blocks from *path*.

    Region XMP structures need block-level clears; ordinary tags use ``-Tag=``.
    The ExifTool signature is removed after either pass.
    """

    always = list(always_delete_fields or [])
    region_fields = [field for field in always if is_region_field(field)]
    region_fields.extend(field for field in fields if is_region_field(field))
    standard_fields = [
        field
        for field in fields
        if not field.is_computed and not is_region_field(field)
    ]
    standard_fields.extend(field for field in always if not is_region_field(field))
    tags = _valid_tags(standard_fields, path)

    result = CleanupResult(removed=len(tags) + len({field.exiftool_tag for field in region_fields}))
    if region_fields:
        ok, error = _run(path, ["-m", *REGION_XMP_NUKE_ARGS])
        if not ok:
            result.region_ok = False
            result.error = error
            logging.error("Region cleanup failed for %s: %s", path, error)
    if tags:
        ok, error = _run(path, ["-m", *[f"-{tag}=" for tag in tags]])
        if not ok:
            result.tags_ok = False
            result.error = error
            logging.error("Residual tag cleanup failed for %s: %s", path, error)
    if region_fields or tags:
        remove_exiftool_signature(path, require_exiftool())
    return result
