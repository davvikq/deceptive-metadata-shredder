"""Session state shared by the GUI batch screens and tests."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from dms.core.models import FileReport
from dms.core.report_state import canonical_key, field_aliases

LINKED_TAGS = {
    "datetimeoriginal": ["datetimeoriginal", "subsectimeoriginal", "capturedat"],
    "createdate": ["datecreated", "creationdate", "capturedat", "xmpdatecreated"],
    "modifydate": ["modifiedat", "pdfmodified", "metadatadate"],
    "gpsdatetime": ["gpsdatestamp", "gpstimestamp", "gpsdatetime"],
    "gpslatitude": ["gpsposition", "gpslatituderef", "gpslongituderef", "gpslongitude", "gpsaltitude", "gpsaltituderef"],
    "make": ["devicemake", "devicemodel", "lensmodel", "lensid", "lensmake", "creatortool", "software", "model"],
    "author": ["creator", "artist", "xmpcreator", "dccreator"],
    # exiftool updates FileModify/Access/Create together — link keys for UI state.
    "filemodifydate": ["fileaccessdate", "filecreatedate"],
    "datecreated": ["createdate", "creationdate", "capturedat", "xmpdatecreated"],
}


@dataclass(slots=True)
class FileSession:
    """Original path, temp work copy, and before/after reports."""

    original_path: Path
    work_path: Path
    original_report: FileReport
    current_report: FileReport
    spoofed_keys: set[str] = field(default_factory=set)
    removed_keys: set[str] = field(default_factory=set)
    temp_dir: Path | None = None
    is_modified: bool = False
    spoofed_dates_anchor: datetime | None = None
    output_suffix: str = "cleaned"


def expand_linked_keys(key: str) -> set[str]:
    canonical = canonical_key(key)
    expanded = {canonical}
    for source, linked in LINKED_TAGS.items():
        linked_set = {canonical_key(item) for item in linked}
        if canonical == source or canonical in linked_set:
            expanded.add(source)
            expanded.update(linked_set)
    return expanded


def record_change(session: FileSession, key: str, state: str) -> None:
    target = session.spoofed_keys if state == "spoofed" else session.removed_keys
    other = session.removed_keys if state == "spoofed" else session.spoofed_keys
    for expanded in expand_linked_keys(key):
        target.add(expanded)
        other.discard(expanded)


def populate_session_keys(session: FileSession) -> None:
    original_by_key = {f.key: str(f.value) for f in session.original_report.fields}
    current_by_key = {f.key: str(f.value) for f in session.current_report.fields}
    session.spoofed_keys.clear()
    session.removed_keys.clear()
    for key, orig_val in original_by_key.items():
        cur_val = current_by_key.get(key)
        if cur_val is None:
            record_change(session, key, "removed")
        elif orig_val != cur_val:
            record_change(session, key, "spoofed")


def apply_states_to_report(session: FileSession) -> None:
    for field in session.current_report.fields:
        aliases = field_aliases(field)
        if aliases & session.removed_keys:
            field.status = "removed"
        elif aliases & session.spoofed_keys:
            field.status = "spoofed"
        else:
            field.status = "risk" if field.is_sensitive else "clean"


def plan_batch_destinations(sessions: list[FileSession], output_dir: Path) -> list[tuple[FileSession, Path]]:
    planned: list[tuple[FileSession, Path]] = []
    used: set[str] = set()
    for session in sessions:
        orig = session.original_path
        suffix = session.output_suffix or "cleaned"
        candidate = output_dir / f"{orig.stem}_{suffix}{orig.suffix}"
        counter = 2
        while candidate.name.lower() in used:
            candidate = output_dir / f"{orig.stem}_{counter}_{suffix}{orig.suffix}"
            counter += 1
        used.add(candidate.name.lower())
        planned.append((session, candidate))
    return planned
