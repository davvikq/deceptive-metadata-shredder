import os
import subprocess
from pathlib import Path

import pytest

from PySide6.QtWidgets import QApplication

from dms.core.models import FileReport, MetaField
from dms.core import cleanup as cleanup_module
from dms.config import get_exiftool_path
from dms.core.analyzer import analyze, verify
from dms.core.models import SpoofProfile
from dms.core import spoofer as spoofer_module
from dms.core.spoofer import (
    _existing_author_fields,
    apply_field_spoof,
    apply_smart_spoof,
    apply_spoof,
)
from dms.interfaces.gui.app import FileSession, MainWindow

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

FIXTURES = Path(__file__).parent / "fixtures"


def _field(
    key: str,
    *,
    category: str,
    sensitive: bool = True,
    value: object = "value",
    exiftool_tag: str | None = None,
    is_computed: bool = False,
) -> MetaField:
    return MetaField(
        exiftool_tag=exiftool_tag or key,
        key=key,
        label=key,
        value=value,
        category=category,
        spoofable=True,
        is_sensitive=sensitive,
        is_computed=is_computed,
    )


def _report(path: Path, fields: list[MetaField]) -> FileReport:
    return FileReport(path=path, file_type=path.suffix.lstrip(".") or "jpeg", fields=fields)


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_original_file_is_not_modified_after_spoof(tmp_path) -> None:
    source = tmp_path / "source.jpg"
    source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())
    before = source.read_bytes()
    report = analyze(source)

    result = apply_spoof(
        report,
        SpoofProfile(gps_mode="manual", gps_target=(48.8566, 2.3522), dates_mode="keep"),
    )

    assert result.exists()
    assert source.read_bytes() == before


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_output_file_contains_new_coordinates(tmp_path) -> None:
    source = tmp_path / "source.jpg"
    source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())
    report = analyze(source)

    result = apply_spoof(
        report,
        SpoofProfile(gps_mode="manual", gps_target=(48.8566, 2.3522), dates_mode="keep"),
    )
    spoofed = analyze(result).by_key()

    assert abs(float(spoofed["GPSLatitude"].value) - 48.8566) < 0.01
    assert abs(float(spoofed["GPSLongitude"].value) - 2.3522) < 0.01


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_gps_spoof_writes_consistent_time_without_zero_altitude(tmp_path) -> None:
    source = tmp_path / "source.jpg"
    source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())

    result = apply_spoof(
        analyze(source),
        SpoofProfile(gps_mode="manual", gps_target=(48.8566, 2.3522), dates_mode="shift", dates_shift_days=-400),
    )
    fields = analyze(result).by_key()

    assert "GPSDateStamp" in fields
    assert "GPSTimeStamp" in fields
    assert "GPSAltitude" not in fields
    assert "GPSAltitudeRef" not in fields
    assert fields["GPSDateStamp"].value == str(fields["DateTimeOriginal"].value).split()[0]
    gps_time = str(fields["GPSTimeStamp"].value)
    capture_time = str(fields["DateTimeOriginal"].value).split()[1][:8]
    assert gps_time == capture_time


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_gps_spoof_time_matches_kept_capture_date(tmp_path) -> None:
    source = tmp_path / "source.jpg"
    source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())

    result = apply_spoof(
        analyze(source),
        SpoofProfile(gps_mode="manual", gps_target=(48.8566, 2.3522), dates_mode="keep"),
    )
    fields = analyze(result).by_key()

    assert fields["GPSDateStamp"].value == "2024:04:18"
    assert fields["GPSTimeStamp"].value == "10:22:33"


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_smart_spoof_keeps_gps_time_in_sync_with_dates(tmp_path) -> None:
    source = tmp_path / "source.jpg"
    source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())

    result, changes, _ = apply_smart_spoof(analyze(source))
    fields = analyze(result).by_key()

    assert {"gps", "dates"} <= set(changes)
    assert "GPSAltitude" not in fields
    assert fields["GPSDateStamp"].value == str(fields["DateTimeOriginal"].value).split()[0]
    gps_time = str(fields["GPSTimeStamp"].value)
    capture_time = str(fields["DateTimeOriginal"].value).split()[1][:8]
    assert gps_time == capture_time


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_non_ascii_author_is_written_through_argfile(tmp_path) -> None:
    source = tmp_path / "source.jpg"
    source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())
    subprocess.run(
        [
            get_exiftool_path(),
            "-overwrite_original",
            "-m",
            "-EXIF:Artist=Alice",
            "-XMP-dc:Creator=Alice",
            str(source),
        ],
        check=True,
        capture_output=True,
    )

    result = apply_spoof(
        analyze(source),
        SpoofProfile(
            gps_mode="manual",
            gps_target=None,
            author="\u0418\u0432\u0430\u043d \u041f\u0435\u0442\u0440\u043e\u0432",
            dates_mode="keep",
        ),
    )
    fields = analyze(result).by_key()

    assert fields["Artist"].value == "\u0418\u0432\u0430\u043d \u041f\u0435\u0442\u0440\u043e\u0432"
    assert fields["Creator"].value == "\u0418\u0432\u0430\u043d \u041f\u0435\u0442\u0440\u043e\u0432"


def test_raw_owner_and_serial_are_spoofed_when_present(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.dng"
    source.write_bytes(b"raw-source")
    captured_writes: list[dict[str, object]] = []

    def fake_run_edits(destination, clears, writes, *, soft_fail=False):
        captured_writes.append(dict(writes))
        return True

    monkeypatch.setattr(spoofer_module, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(spoofer_module, "_run_exiftool_edits", fake_run_edits)

    report = FileReport(
        path=source,
        file_type="raw",
        fields=[
            MetaField("EXIF:OwnerName", "OwnerName", "Owner Name", "Alice", "author", True, True),
            MetaField("EXIF:SerialNumber", "SerialNumber", "Serial Number", "1234567890", "device", True, True),
            MetaField("EXIF:ImageUniqueID", "ImageUniqueID", "Image Unique ID", "abcd", "other", True, True),
        ],
    )

    result, _, _ = apply_smart_spoof(report)

    all_writes = {key: value for writes in captured_writes for key, value in writes.items()}
    assert result != source
    assert "OwnerName" in all_writes
    assert "SerialNumber" in all_writes
    assert "ImageUniqueID" in all_writes


def test_raw_original_file_is_not_modified(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.dng"
    source.write_bytes(b"raw-original")
    before = source.read_bytes()

    monkeypatch.setattr(spoofer_module, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(spoofer_module, "_run_exiftool_edits", lambda *args, **kwargs: True)

    report = FileReport(
        path=source,
        file_type="raw",
        fields=[
            MetaField("EXIF:SerialNumber", "SerialNumber", "Serial Number", "1234567890", "device", True, True),
        ],
    )

    result, _, _ = apply_smart_spoof(report)

    assert result.exists()
    assert source.read_bytes() == before


def test_smart_spoof_reports_missing_country_data(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.jpg"
    source.write_bytes(b"jpeg-data")

    monkeypatch.setattr(spoofer_module, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(spoofer_module.geo_validator, "has_country_data", lambda: False)

    report = FileReport(
        path=source,
        file_type="jpeg",
        fields=[
            MetaField("EXIF:GPSLatitude", "GPSLatitude", "GPS Latitude", 55.75, "gps", True, True),
            MetaField("EXIF:GPSLongitude", "GPSLongitude", "GPS Longitude", 37.61, "gps", True, True),
        ],
    )

    _, _, info_codes = apply_smart_spoof(report)

    assert "smart_spoof_skip_gps_no_country_data" in info_codes


def test_smart_spoof_reports_partial_device_failure(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.jpg"
    source.write_bytes(b"jpeg-data")

    def fake_run_edits(destination, clears, writes, *, soft_fail=False):
        if "Make" in writes and "Model" in writes:
            return False
        return True

    monkeypatch.setattr(spoofer_module, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(
        spoofer_module,
        "_device_updates_for_make",
        lambda make, current_model=None, report=None: {
            "Make": "Samsung",
            "Model": "Galaxy S24",
            "Software": "One UI 6",
        },
    )
    monkeypatch.setattr(spoofer_module, "_run_exiftool_edits", fake_run_edits)

    report = FileReport(
        path=source,
        file_type="jpeg",
        fields=[
            MetaField("EXIF:Make", "Make", "Device Make", "Apple", "device", True, True),
            MetaField("EXIF:Model", "Model", "Device Model", "iPhone 15", "device", True, True),
        ],
    )

    _, _, info_codes = apply_smart_spoof(report)

    assert "smart_spoof_partial_device_failed" in info_codes


# ──────────────────────────────────────────────────────────────
# BUG 1: Clean Residual must not delete spoofed device fields
# ──────────────────────────────────────────────────────────────

def test_clean_residual_does_not_delete_spoofed_device(tmp_path) -> None:
    """After device spoof, clean_residual must not remove device-category fields."""
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        original = tmp_path / "photo.jpg"
        work = tmp_path / "photo_cleaned.jpg"
        original.write_bytes(b"x")
        work.write_bytes(b"x")

        report = _report(work, [
            _field("Make", category="device", value="Apple", exiftool_tag="EXIF:Make"),
            _field("Model", category="device", value="iPhone 15", exiftool_tag="EXIF:Model"),
            _field("Software", category="device", value="17.0", exiftool_tag="EXIF:Software"),
            _field("LensModel", category="device", value="iPhone 15 back camera", exiftool_tag="EXIF:LensModel"),
            _field("SerialNumber", category="device", value="ABC123", exiftool_tag="EXIF:SerialNumber"),
            _field("HostComputer", category="device", value="iPhone 15", exiftool_tag="EXIF:HostComputer"),
            _field("CreatorTool", category="device", value="17.0", exiftool_tag="XMP:CreatorTool"),
        ])

        window.session = FileSession(
            original_path=original,
            work_path=work,
            original_report=report,
            current_report=report,
            temp_dir=tmp_path,
        )

        # Simulate device spoof: Mark Make as spoofed (expands to linked tags)
        window._record_session_changes({"Make", "Model", "Software"}, "spoofed")
        window._apply_session_states(report)

        residual = window._residual_fields(report)
        residual_keys = {field.key for field in residual}

        # No device tags should appear in residual after device spoof
        assert "Make" not in residual_keys
        assert "Model" not in residual_keys
        assert "Software" not in residual_keys
        assert "LensModel" not in residual_keys
        assert "SerialNumber" not in residual_keys
        assert "HostComputer" not in residual_keys
        assert "CreatorTool" not in residual_keys
    finally:
        window.close()


def test_clean_residual_category_protection(tmp_path) -> None:
    """Even fields not in LINKED_TAGS are protected if their category was spoofed."""
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        original = tmp_path / "photo.jpg"
        work = tmp_path / "photo_cleaned.jpg"
        original.write_bytes(b"x")
        work.write_bytes(b"x")

        report = _report(work, [
            _field("Make", category="device", value="Apple"),
            _field("UniqueCameraModel", category="device", value="Apple iPhone 15"),
            _field("GPSLatitude", category="gps", value="55.75"),
        ])

        window.session = FileSession(
            original_path=original,
            work_path=work,
            original_report=report,
            current_report=report,
            temp_dir=tmp_path,
        )

        window._record_session_changes({"Make"}, "spoofed")
        window._apply_session_states(report)

        residual = window._residual_fields(report)
        residual_keys = {field.key for field in residual}

        # UniqueCameraModel is in device category — should be protected
        assert "UniqueCameraModel" not in residual_keys
        # GPS should remain in residual (different category, not spoofed)
        assert "GPSLatitude" in residual_keys
    finally:
        window.close()


# ──────────────────────────────────────────────────────────────
# BUG 2: CreatorTool must be software name, not person name
# ──────────────────────────────────────────────────────────────

def test_creator_tool_excluded_from_author_fields() -> None:
    """_existing_author_fields must not match CreatorTool."""
    report = FileReport(
        path=Path("test.jpg"),
        file_type="jpeg",
        fields=[
            MetaField("XMP:CreatorTool", "CreatorTool", "Creator Tool", "Adobe Photoshop", "device", True, True),
            MetaField("XMP:Creator", "Creator", "Creator", "John Doe", "author", True, True),
            MetaField("EXIF:Artist", "Artist", "Artist", "John Doe", "author", True, True),
        ],
    )

    author_fields = _existing_author_fields(report)
    author_keys = {field.key for field in author_fields}

    assert "CreatorTool" not in author_keys
    assert "Creator" in author_keys
    assert "Artist" in author_keys


def test_creator_tool_is_software_not_name(tmp_path, monkeypatch) -> None:
    """Device spoof must set CreatorTool to software name, not a person's name."""
    source = tmp_path / "source.jpg"
    source.write_bytes(b"jpeg-data")
    captured_writes: list[dict[str, object]] = []

    def fake_run_edits(destination, clears, writes, *, soft_fail=False):
        captured_writes.append(dict(writes))
        return True

    monkeypatch.setattr(spoofer_module, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(spoofer_module, "_run_exiftool_edits", fake_run_edits)

    report = FileReport(
        path=source,
        file_type="jpeg",
        fields=[
            MetaField("EXIF:Make", "Make", "Device Make", "Apple", "device", True, True),
            MetaField("EXIF:Model", "Model", "Device Model", "iPhone 15", "device", True, True),
            MetaField("EXIF:Software", "Software", "Software", "17.0", "device", True, True),
            MetaField("XMP:CreatorTool", "CreatorTool", "Creator Tool", "17.0", "device", True, True),
            MetaField("XMP:Creator", "Creator", "Creator", "John Doe", "author", True, True),
        ],
    )

    apply_smart_spoof(report)

    all_writes = {key: value for batch in captured_writes for key, value in batch.items()}

    # CreatorTool should NOT contain a human name
    if "CreatorTool" in all_writes:
        assert all_writes["CreatorTool"] != "John Doe"
        # It should match the Software or device name pattern
        creator_tool = str(all_writes["CreatorTool"])
        assert any(
            keyword in creator_tool
            for keyword in ["Photoshop", "GIMP", "Lightroom", "Capture", "Canon", "Nikon", "Sony", "Samsung", "Apple"]
        ) or creator_tool == all_writes.get("Software", "")


# ──────────────────────────────────────────────────────────────
# BUG 3: Device spoof writes all necessary tags
# ──────────────────────────────────────────────────────────────

def test_device_spoof_writes_creator_tool_and_xmp(tmp_path, monkeypatch) -> None:
    """Device spoof must write CreatorTool, XMP variants when they exist."""
    source = tmp_path / "source.jpg"
    source.write_bytes(b"jpeg-data")
    captured_writes: list[dict[str, object]] = []

    def fake_run_edits(destination, clears, writes, *, soft_fail=False):
        captured_writes.append(dict(writes))
        return True

    monkeypatch.setattr(spoofer_module, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(spoofer_module, "_run_exiftool_edits", fake_run_edits)

    report = FileReport(
        path=source,
        file_type="jpeg",
        fields=[
            MetaField("EXIF:Make", "Make", "Device Make", "Apple", "device", True, True),
            MetaField("EXIF:Model", "Model", "Device Model", "iPhone 15", "device", True, True),
            MetaField("EXIF:Software", "Software", "Software", "17.0", "device", True, True),
            MetaField("EXIF:LensMake", "LensMake", "Lens Make", "Apple", "device", True, True),
            MetaField("EXIF:LensModel", "LensModel", "Lens Model", "iPhone 15 back camera", "device", True, True),
            MetaField("XMP:CreatorTool", "CreatorTool", "Creator Tool", "17.0", "device", True, True),
            MetaField("EXIF:SerialNumber", "SerialNumber", "Serial Number", "XYZ123", "device", True, True),
        ],
    )

    apply_smart_spoof(report)

    all_writes = {key: value for batch in captured_writes for key, value in batch.items()}

    # Core device tags must be written
    assert "Make" in all_writes
    assert "Model" in all_writes
    assert "Software" in all_writes
    # CreatorTool must be written during device spoof
    assert "CreatorTool" in all_writes
    # Lens tags that existed must be re-written
    assert "LensMake" in all_writes
    assert "LensModel" in all_writes
    # Serial must be replaced
    assert "SerialNumber" in all_writes


# ──────────────────────────────────────────────────────────────
# BUG 4: Face ID / Region Extensions always deleted
# ──────────────────────────────────────────────────────────────

def test_face_id_always_deleted(tmp_path, monkeypatch) -> None:
    """Region Extensions (Face ID) must be nuked via XMP block syntax;
    non-Region always-delete tags go through the shared cleanup helper."""
    import subprocess as _subprocess
    from dms.core import cleanup as cleanup_module
    from dms.core.constants import REGION_XMP_NUKE_ARGS

    source = tmp_path / "source.jpg"
    source.write_bytes(b"jpeg-data")
    captured_options: list[list[str]] = []

    def fake_cleanup_run(_exiftool, _path, options):
        captured_options.append(list(options))
        return _subprocess.CompletedProcess(options, 0, stdout="", stderr="")

    monkeypatch.setattr(spoofer_module, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(spoofer_module, "_run_exiftool_edits", lambda *args, **kwargs: True)
    monkeypatch.setattr(cleanup_module, "require_exiftool", lambda: "exiftool")
    monkeypatch.setattr(cleanup_module, "run_exiftool_with_argfile", fake_cleanup_run)
    monkeypatch.setattr(cleanup_module, "remove_exiftool_signature", lambda *args: None)

    report = FileReport(
        path=source,
        file_type="jpeg",
        fields=[
            MetaField("EXIF:Make", "Make", "Device Make", "Apple", "device", True, True),
            MetaField("XMP-mwg-rs:RegionExtensionsFaceID", "RegionExtensionsFaceID", "Face ID", "abc-123", "other", True, True, is_computed=True),
            MetaField("XMP-mwg-rs:RegionExtensionsAngleInfoRoll", "RegionExtensionsAngleInfoRoll", "Angle Roll", "0.5", "other", True, True, is_computed=True),
            MetaField("XMP-mwg-rs:RegionExtensionsConfidenceLevel", "RegionExtensionsConfidenceLevel", "Confidence", "0.99", "other", True, True, is_computed=True),
            MetaField("EXIF:AccelerationVector", "AccelerationVector", "Acceleration", "0.1 0.2 9.8", "other", True, True, is_computed=True),
        ],
    )

    apply_smart_spoof(report)

    nuke_calls = [
        options for options in captured_options
        if any(nuke_arg in options for nuke_arg in REGION_XMP_NUKE_ARGS)
    ]
    assert len(nuke_calls) >= 1, f"Expected Region nuke call, got: {captured_options}"
    nuke_args_flat = nuke_calls[0]
    assert "-XMP:RegionInfo=" in nuke_args_flat
    assert "-XMP-mwg-rs:Regions=" in nuke_args_flat

    all_options = [option for batch in captured_options for option in batch]
    assert "-EXIF:AccelerationVector=" in all_options


def test_region_area_tags_nuked_via_xmp_blocks(tmp_path, monkeypatch) -> None:
    """Region area/person tags trigger the XMP Region block nuke."""
    import subprocess as _subprocess
    from dms.core.constants import REGION_XMP_NUKE_ARGS

    source = tmp_path / "source.jpg"
    source.write_bytes(b"jpeg-data")
    captured_options: list[list[str]] = []

    def fake_cleanup_run(_exiftool, _path, options):
        captured_options.append(list(options))
        return _subprocess.CompletedProcess(options, 0, stdout="", stderr="")

    monkeypatch.setattr(spoofer_module, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(spoofer_module, "_run_exiftool_edits", lambda *args, **kwargs: True)
    monkeypatch.setattr(cleanup_module, "require_exiftool", lambda: "exiftool")
    monkeypatch.setattr(cleanup_module, "run_exiftool_with_argfile", fake_cleanup_run)
    monkeypatch.setattr(cleanup_module, "remove_exiftool_signature", lambda *args: None)

    report = FileReport(
        path=source,
        file_type="jpeg",
        fields=[
            MetaField("EXIF:Make", "Make", "Device Make", "Apple", "device", True, True),
            MetaField("XMP-mwg-rs:RegionAreaH", "RegionAreaH", "Region Area H", "0.15", "other", True, True, is_computed=True),
            MetaField("XMP-mwg-rs:RegionName", "RegionName", "Region Name", "John", "other", True, True, is_computed=True),
            MetaField("XMP-mwg-rs:RegionPersonDisplayName", "RegionPersonDisplayName", "Person", "John Doe", "other", True, True, is_computed=True),
        ],
    )

    apply_smart_spoof(report)

    nuke_calls = [
        options for options in captured_options
        if any(nuke_arg in options for nuke_arg in REGION_XMP_NUKE_ARGS)
    ]
    assert len(nuke_calls) >= 1, "Region nuke call not found"
    nuke_flat = nuke_calls[0]
    assert "-XMP:RegionInfo=" in nuke_flat
    assert "-XMP-mwg-rs:Regions=" in nuke_flat
    assert "-XMP:RegionExtensions=" in nuke_flat


def test_reports_info_code_when_region_cleanup_fails(tmp_path, monkeypatch) -> None:
    import subprocess as _subprocess
    from dms.core import cleanup as cleanup_module

    source = tmp_path / "source.jpg"
    source.write_bytes(b"jpeg-data")

    def fake_cleanup_run(_exiftool, _path, options):
        return _subprocess.CompletedProcess(options, 1, stdout="", stderr="region cleanup failed")

    monkeypatch.setattr(spoofer_module, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(spoofer_module, "_run_exiftool_edits", lambda *args, **kwargs: True)
    monkeypatch.setattr(cleanup_module, "require_exiftool", lambda: "exiftool")
    monkeypatch.setattr(cleanup_module, "run_exiftool_with_argfile", fake_cleanup_run)
    monkeypatch.setattr(cleanup_module, "remove_exiftool_signature", lambda *args: None)

    report = FileReport(
        path=source,
        file_type="jpeg",
        fields=[
            MetaField("EXIF:Make", "Make", "Device Make", "Apple", "device", True, True),
            MetaField("XMP-mwg-rs:RegionName", "RegionName", "Region Name", "John", "other", True, True, is_computed=True),
        ],
    )

    _, _, info_codes = apply_smart_spoof(report)

    assert "smart_spoof_partial_region_cleanup_failed" in info_codes


def test_reports_info_code_when_non_region_cleanup_fails(tmp_path, monkeypatch) -> None:
    import subprocess as _subprocess
    from dms.core import cleanup as cleanup_module

    source = tmp_path / "source.jpg"
    source.write_bytes(b"jpeg-data")

    def fake_cleanup_run(_exiftool, _path, options):
        if "-EXIF:AccelerationVector=" in options:
            return _subprocess.CompletedProcess(options, 1, stdout="", stderr="tag cleanup failed")
        return _subprocess.CompletedProcess(options, 0, stdout="", stderr="")

    monkeypatch.setattr(spoofer_module, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(spoofer_module, "_run_exiftool_edits", lambda *args, **kwargs: True)
    monkeypatch.setattr(cleanup_module, "require_exiftool", lambda: "exiftool")
    monkeypatch.setattr(cleanup_module, "run_exiftool_with_argfile", fake_cleanup_run)
    monkeypatch.setattr(cleanup_module, "remove_exiftool_signature", lambda *args: None)

    report = FileReport(
        path=source,
        file_type="jpeg",
        fields=[
            MetaField("EXIF:Make", "Make", "Device Make", "Apple", "device", True, True),
            MetaField("EXIF:AccelerationVector", "AccelerationVector", "Acceleration", "0.1 0.2 9.8", "other", True, True, is_computed=True),
        ],
    )

    _, _, info_codes = apply_smart_spoof(report)

    assert "smart_spoof_partial_non_region_cleanup_failed" in info_codes


def test_region_tags_excluded_from_residual(tmp_path) -> None:
    """Region tags must not appear in _residual_fields (handled separately)."""
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        original = tmp_path / "photo.jpg"
        work = tmp_path / "photo_cleaned.jpg"
        original.write_bytes(b"x")
        work.write_bytes(b"x")

        report = _report(work, [
            _field("Make", category="device", value="Apple"),
            _field("RegionAreaH", category="other", value="0.15", exiftool_tag="XMP-mwg-rs:RegionAreaH"),
            _field("RegionName", category="other", value="John", exiftool_tag="XMP-mwg-rs:RegionName"),
            _field("RegionExtensionsFaceID", category="other", value="abc", exiftool_tag="XMP-mwg-rs:RegionExtensionsFaceID"),
        ])

        window.session = FileSession(
            original_path=original,
            work_path=work,
            original_report=report,
            current_report=report,
            temp_dir=tmp_path,
        )
        window._apply_session_states(report)

        residual = window._residual_fields(report)
        residual_keys = {field.key for field in residual}

        # Region tags should NOT appear in residual — they're auto-deleted separately
        assert "RegionAreaH" not in residual_keys
        assert "RegionName" not in residual_keys
        assert "RegionExtensionsFaceID" not in residual_keys
    finally:
        window.close()


def test_always_delete_tags_marked_as_computed() -> None:
    """Fields in ALWAYS_DELETE_TAGS must have is_computed=True in analyzer output."""
    from dms.core.analyzer import _safe_append

    fields: list[MetaField] = []
    _safe_append(fields, "XMP:RegionExtensionsFaceID", "abc-123")
    assert len(fields) == 1
    assert fields[0].is_computed is True


def test_region_prefix_marked_as_computed() -> None:
    """Region-prefixed fields not in ALWAYS_DELETE_TAGS are also is_computed=True."""
    from dms.core.analyzer import _safe_append

    fields: list[MetaField] = []
    _safe_append(fields, "XMP-mwg-rs:RegionAreaH", "0.15")
    assert len(fields) == 1
    assert fields[0].is_computed is True


# ──────────────────────────────────────────────────────────────
# BUG 5: Batch _clean_residual must protect spoofed device tags
# ──────────────────────────────────────────────────────────────

def test_batch_clean_residual_protects_spoofed_device_category(tmp_path) -> None:
    """BatchWorker._clean_residual must not list device fields when device category is spoofed."""
    import copy
    from dms.interfaces.gui.app import (
        _populate_session_keys,
        _apply_states_to_report,
        _select_residual_fields,
    )

    original = tmp_path / "photo.jpg"
    work = tmp_path / "photo_cleaned.jpg"
    original.write_bytes(b"x")
    work.write_bytes(b"x")

    original_report = _report(work, [
        _field("Make", category="device", value="Apple", exiftool_tag="EXIF:Make"),
        _field("Model", category="device", value="iPhone 15", exiftool_tag="EXIF:Model"),
        _field("Software", category="device", value="17.0", exiftool_tag="EXIF:Software"),
        _field("LensModel", category="device", value="iPhone 15 cam", exiftool_tag="EXIF:LensModel"),
        _field("CreatorTool", category="device", value="17.0", exiftool_tag="XMP:CreatorTool"),
        _field("GPSLatitude", category="gps", value="55.75", exiftool_tag="EXIF:GPSLatitude"),
    ])

    spoofed_report = _report(work, [
        _field("Make", category="device", value="Samsung", exiftool_tag="EXIF:Make"),
        _field("Model", category="device", value="Galaxy S24", exiftool_tag="EXIF:Model"),
        _field("Software", category="device", value="One UI 6", exiftool_tag="EXIF:Software"),
        _field("LensModel", category="device", value="Samsung cam", exiftool_tag="EXIF:LensModel"),
        _field("CreatorTool", category="device", value="One UI 6", exiftool_tag="XMP:CreatorTool"),
        _field("GPSLatitude", category="gps", value="55.75", exiftool_tag="EXIF:GPSLatitude"),
    ])

    session = FileSession(
        original_path=original,
        work_path=work,
        original_report=copy.deepcopy(original_report),
        current_report=spoofed_report,
        temp_dir=tmp_path,
    )

    _populate_session_keys(session)
    _apply_states_to_report(session)

    assert session.spoofed_keys, "spoofed_keys should be populated after _populate_session_keys"

    residual_fields = _select_residual_fields(spoofed_report, session.spoofed_keys)
    residual_keys = {f.key for f in residual_fields}

    assert "Make" not in residual_keys, "Make should be protected (device category spoofed)"
    assert "Model" not in residual_keys, "Model should be protected"
    assert "Software" not in residual_keys, "Software should be protected"
    assert "LensModel" not in residual_keys, "LensModel should be protected"
    assert "CreatorTool" not in residual_keys, "CreatorTool should be protected"
    assert "GPSLatitude" in residual_keys, "GPSLatitude should remain residual (not spoofed)"


LOCATION_RESIDUE = {
    "City": "Springfield",
    "Sub-location": "North Wing",
    "Country-PrimaryLocationName": "Russia",
}
DEVICE_RESIDUE = {
    "XPKeywords": "private;owner",
    "OwnerName": "Alice Owner",
    "Rights": "Alice Rights",
    "Headline": "Secret Headline",
}
RESIDUE_TAGS = {
    "IPTC:City": LOCATION_RESIDUE["City"],
    "IPTC:Sub-location": LOCATION_RESIDUE["Sub-location"],
    "IPTC:Country-PrimaryLocationName": LOCATION_RESIDUE["Country-PrimaryLocationName"],
    "EXIF:XPKeywords": DEVICE_RESIDUE["XPKeywords"],
    "EXIF:OwnerName": DEVICE_RESIDUE["OwnerName"],
    "XMP:Rights": DEVICE_RESIDUE["Rights"],
    "XMP:Headline": DEVICE_RESIDUE["Headline"],
}
ALL_RESIDUE_KEYS = set(LOCATION_RESIDUE) | set(DEVICE_RESIDUE)


def _seed_residue(path: Path) -> None:
    """Write the seven leak-test fields into *path*."""

    exiftool = get_exiftool_path()
    assert exiftool, "exiftool is required for this test"
    args = [exiftool, "-overwrite_original", "-m"]
    args.extend(f"-{tag}={value}" for tag, value in RESIDUE_TAGS.items())
    args.append(str(path))
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert ALL_RESIDUE_KEYS.issubset(analyze(path).by_key()), "residue seed failed"


def _assert_residue_present(report: FileReport) -> None:
    fields = report.by_key()
    for key in ALL_RESIDUE_KEYS:
        assert key in fields, f"{key} should still be present"
    assert fields["City"].value == LOCATION_RESIDUE["City"]
    assert fields["Rights"].value == DEVICE_RESIDUE["Rights"]


def _assert_residue_gone(report: FileReport) -> None:
    fields = report.by_key()
    remaining = sorted(key for key in ALL_RESIDUE_KEYS if key in fields)
    assert not remaining, f"residual metadata survived spoof: {remaining}"


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_guided_spoof_clears_location_and_device_residue(tmp_path) -> None:
    """GPS + Galaxy S22 must clear all seven fields."""

    source = tmp_path / "source.jpg"
    source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())
    _seed_residue(source)
    _assert_residue_present(analyze(source))

    result = apply_spoof(
        analyze(source),
        SpoofProfile(
            gps_mode="manual",
            gps_target=(48.8566, 2.3522),
            device_make="Samsung",
            device_model="Galaxy S22",
            dates_mode="keep",
        ),
    )
    spoofed = analyze(result)

    assert spoofed.by_key()["Make"].value == "Samsung"
    assert spoofed.by_key()["Model"].value == "Galaxy S22"
    assert abs(float(spoofed.by_key()["GPSLatitude"].value) - 48.8566) < 0.01
    _assert_residue_gone(spoofed)


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_guided_gps_remove_clears_location_text_only(tmp_path) -> None:
    """GPS removal must drop GPS + textual location without touching device residue."""

    source = tmp_path / "source.jpg"
    source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())
    _seed_residue(source)

    result = apply_spoof(analyze(source), SpoofProfile(gps_mode="remove", dates_mode="keep"))
    fields = analyze(result).by_key()

    assert "GPSLatitude" not in fields
    assert "GPSLongitude" not in fields
    assert not (set(LOCATION_RESIDUE) & set(fields)), "GPS removal left textual location"
    assert set(DEVICE_RESIDUE).issubset(fields), "GPS removal must not touch device residue"


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_smart_spoof_clears_location_and_device_residue(tmp_path) -> None:
    source = tmp_path / "source.jpg"
    source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())
    _seed_residue(source)

    result, changes, _ = apply_smart_spoof(analyze(source))
    spoofed = analyze(result)

    assert "gps" in changes
    assert "device" in changes
    _assert_residue_gone(spoofed)


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_field_spoof_clears_matching_residue_only(tmp_path) -> None:
    """GUI field spoof: GPS clears place names, device clears owner/editorial."""

    gps_source = tmp_path / "gps.jpg"
    gps_source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())
    _seed_residue(gps_source)
    gps_report = analyze(gps_source)

    gps_result = apply_field_spoof(gps_report, gps_report.by_key()["GPSLatitude"], (48.8566, 2.3522))
    gps_fields = analyze(gps_result).by_key()
    assert not (set(LOCATION_RESIDUE) & set(gps_fields)), "GPS spoof left textual location"
    assert set(DEVICE_RESIDUE).issubset(gps_fields), "GPS spoof must not touch owner/editorial fields"

    device_source = tmp_path / "device.jpg"
    device_source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())
    _seed_residue(device_source)
    device_report = analyze(device_source)

    device_result = apply_field_spoof(
        device_report,
        device_report.by_key()["Model"],
        {"Make": "Samsung", "Model": "Galaxy S22", "Software": "14"},
    )
    device_fields = analyze(device_result).by_key()
    assert not (set(DEVICE_RESIDUE) & set(device_fields)), "device spoof left owner/editorial residue"
    assert set(LOCATION_RESIDUE).issubset(device_fields), "device spoof must not touch location fields"


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_dates_only_spoof_preserves_location_and_editorial_residue(tmp_path) -> None:
    """Control: a dates-only spoof keeps IPTC/XMP as-is (narrow blast radius)."""

    source = tmp_path / "source.jpg"
    source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())
    _seed_residue(source)
    before = analyze(source).by_key()

    result = apply_spoof(
        analyze(source),
        SpoofProfile(gps_mode="manual", gps_target=None, dates_mode="shift", dates_shift_days=-30),
    )
    after = analyze(result).by_key()

    _assert_residue_present(analyze(result))
    assert after["DateTimeOriginal"].value != before["DateTimeOriginal"].value
    assert abs(float(after["GPSLatitude"].value) - float(before["GPSLatitude"].value)) < 0.01


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_verify_flags_location_and_editorial_residue(tmp_path) -> None:
    """Newly classified fields must be visible to dms verify / residual cleanup."""

    source = tmp_path / "source.jpg"
    source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())
    _seed_residue(source)

    sensitive_keys = {field.key for field in verify(source)}
    assert ALL_RESIDUE_KEYS.issubset(sensitive_keys)

    for field in analyze(source).fields:
        if field.key in ALL_RESIDUE_KEYS:
            assert field.is_sensitive is True, f"{field.key} must be sensitive"


def test_guided_author_remove_clears_author_fields(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.jpg"
    source.write_bytes(b"jpeg-data")
    captured_writes: list[dict[str, object]] = []

    def fake_run_edits(destination, clears, writes, *, soft_fail=False):
        captured_writes.append(dict(writes))
        return True

    monkeypatch.setattr(spoofer_module, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(spoofer_module, "_run_exiftool_edits", fake_run_edits)

    report = FileReport(
        path=source,
        file_type="jpeg",
        fields=[
            MetaField("EXIF:Artist", "Artist", "Artist", "Alice", "author", True, True),
            MetaField("XMP-dc:Creator", "Creator", "Creator", "Alice", "author", True, True),
        ],
    )

    apply_spoof(
        report,
        SpoofProfile(gps_mode="manual", gps_target=None, author="", dates_mode="keep"),
    )

    all_writes = {key: value for batch in captured_writes for key, value in batch.items()}
    assert all_writes.get("EXIF:Artist") == ""
    assert all_writes.get("XMP-dc:Creator") == ""


def test_apply_spoof_writes_to_explicit_output_path(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.jpg"
    source.write_bytes(b"jpeg-data")
    target = tmp_path / "custom.jpg"

    monkeypatch.setattr(spoofer_module, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(spoofer_module, "_run_exiftool_edits", lambda *args, **kwargs: True)

    report = FileReport(path=source, file_type="jpeg", fields=[])

    result = apply_spoof(
        report,
        SpoofProfile(gps_mode="manual", gps_target=None, dates_mode="keep"),
        output_path=target,
    )

    assert result == target
    assert target.exists()


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_docx_spoof_clears_python_docx_signature_and_staggers_zip_dates(tmp_path) -> None:
    import zipfile
    from docx import Document

    source = tmp_path / "doc.docx"
    source.write_bytes((FIXTURES / "test_document.docx").read_bytes())

    result, _, _ = apply_smart_spoof(analyze(source))

    doc = Document(str(result))
    assert "python-docx" not in (doc.core_properties.comments or "").lower()
    with zipfile.ZipFile(result) as archive:
        timestamps = [info.date_time for info in archive.infolist()]
    assert not all(ts == (1980, 1, 1, 0, 0, 0) for ts in timestamps)
    assert len(set(timestamps)) > 1


def test_spoof_does_not_add_xmp_when_source_lacks_xmp() -> None:
    from dms.core.models import Device

    no_xmp_mp4 = FileReport(
        path=Path("clip.mp4"),
        file_type="mp4",
        fields=[MetaField("QuickTime:CreateDate", "CreateDate", "Create Date", "2024:01:01 00:00:00", "dates", True, True)],
    )
    mp4_tags = spoofer_module._get_date_write_tags("mp4", no_xmp_mp4)
    assert mp4_tags == ["QuickTime:CreateDate", "QuickTime:ModifyDate"]

    no_xmp_pdf = FileReport(
        path=Path("doc.pdf"),
        file_type="pdf",
        fields=[MetaField("PDF:CreateDate", "CreateDate", "Create Date", "2024:01:01 00:00:00", "dates", True, True)],
    )
    pdf_tags = spoofer_module._get_date_write_tags("pdf", no_xmp_pdf)
    assert pdf_tags == ["PDF:CreateDate", "PDF:ModifyDate"]

    device = Device(id="cam1", make="Nikon", model="D850", software="Ver.1.00", year=2017)
    no_creatortool_report = FileReport(
        path=Path("photo.jpg"),
        file_type="jpeg",
        fields=[MetaField("EXIF:Make", "Make", "Make", "Canon", "device", True, True)],
    )
    updates = spoofer_module._build_full_device_tags(device, no_creatortool_report)
    assert "CreatorTool" not in updates


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_pdf_smart_spoof_spoofs_producer_and_skips_new_xmp(tmp_path) -> None:
    source = tmp_path / "doc.pdf"
    source.write_bytes((FIXTURES / "test_document.pdf").read_bytes())

    result, _, _ = apply_smart_spoof(analyze(source))
    reloaded = analyze(result)
    fields = reloaded.by_key()

    assert fields["Producer"].value != "pypdf"
    assert not any(field.exiftool_tag.upper().startswith("XMP") for field in reloaded.fields)
    raw = result.read_bytes()
    assert b"Jane Doe" not in raw
    assert b"pypdf" not in raw


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_pdf_guided_spoof_removes_original_author_bytes(tmp_path) -> None:
    source = tmp_path / "doc.pdf"
    source.write_bytes((FIXTURES / "test_document.pdf").read_bytes())

    result = apply_spoof(
        analyze(source),
        SpoofProfile(gps_mode="manual", gps_target=None, author="Alice Smith", dates_mode="keep"),
    )

    raw = result.read_bytes()
    assert b"Jane Doe" not in raw
    assert analyze(result).by_key()["Author"].value == "Alice Smith"


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_argfile_blocks_newline_injection(tmp_path) -> None:
    source = tmp_path / "photo.jpg"
    source.write_bytes((FIXTURES / "test_with_gps.jpg").read_bytes())
    subprocess.run(
        [get_exiftool_path(), "-overwrite_original", "-EXIF:Artist=Orig", str(source)],
        check=True,
        capture_output=True,
    )

    result = apply_spoof(
        analyze(source),
        SpoofProfile(
            gps_mode="manual",
            gps_target=None,
            author="Jane\n-Copyright=Injected",
            dates_mode="keep",
        ),
    )

    fields = analyze(result).by_key()
    assert "Copyright" not in fields
    assert fields["Artist"].value == "Jane -Copyright=Injected"


def test_device_spoof_clears_makernotes_and_thumbnail() -> None:
    from dms.core.constants import DEVICE_TAGS_TO_CLEAR

    assert "MakerNotes:All" in DEVICE_TAGS_TO_CLEAR
    assert "ThumbnailImage" in DEVICE_TAGS_TO_CLEAR
    assert "PreviewImage" in DEVICE_TAGS_TO_CLEAR


def test_guided_spoof_deletes_region_and_always_delete_tags(tmp_path, monkeypatch) -> None:
    import subprocess as _subprocess
    from dms.core import cleanup as cleanup_module
    from dms.core.constants import REGION_XMP_NUKE_ARGS

    source = tmp_path / "source.jpg"
    source.write_bytes(b"jpeg-data")
    captured_options: list[list[str]] = []

    def fake_cleanup_run(_exiftool, _path, options):
        captured_options.append(list(options))
        return _subprocess.CompletedProcess(options, 0, stdout="", stderr="")

    monkeypatch.setattr(spoofer_module, "get_exiftool_path", lambda: "exiftool")
    monkeypatch.setattr(spoofer_module, "_run_exiftool_edits", lambda *args, **kwargs: True)
    monkeypatch.setattr(cleanup_module, "require_exiftool", lambda: "exiftool")
    monkeypatch.setattr(cleanup_module, "run_exiftool_with_argfile", fake_cleanup_run)
    monkeypatch.setattr(cleanup_module, "remove_exiftool_signature", lambda *args: None)

    report = FileReport(
        path=source,
        file_type="jpeg",
        fields=[
            MetaField("EXIF:Artist", "Artist", "Artist", "Alice", "author", True, True),
            MetaField("XMP-mwg-rs:RegionExtensionsFaceID", "RegionExtensionsFaceID", "Face ID", "abc-123", "other", True, True, is_computed=True),
            MetaField("EXIF:AccelerationVector", "AccelerationVector", "Acceleration", "0.1 0.2 9.8", "other", True, True, is_computed=True),
        ],
    )

    apply_spoof(report, SpoofProfile(gps_mode="manual", gps_target=None, author="Bob", dates_mode="keep"))

    assert any(any(arg in REGION_XMP_NUKE_ARGS for arg in options) for options in captured_options)
    all_options = [option for batch in captured_options for option in batch]
    assert "-EXIF:AccelerationVector=" in all_options


@pytest.mark.skipif(not get_exiftool_path(), reason="exiftool is required for spoof tests")
def test_docx_spoof_cleans_company_comments_and_tracked_changes(tmp_path) -> None:
    import zipfile
    from lxml import etree

    source = tmp_path / "authored.docx"
    rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    content_ns = "http://schemas.openxmlformats.org/package/2006/content-types"
    app_ns = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"
    with zipfile.ZipFile(FIXTURES / "test_document.docx") as original, zipfile.ZipFile(source, "w") as authored:
        for info in original.infolist():
            payload = original.read(info.filename)
            if info.filename == "word/document.xml":
                doc_text = payload.decode("utf-8").replace(
                    "</w:body>",
                    '<w:p><w:del w:id="1" w:author="Real Author"><w:r><w:delText>DELETED_SECRET</w:delText></w:r></w:del></w:p></w:body>',
                    1,
                )
                payload = doc_text.encode("utf-8")
            elif info.filename == "docProps/app.xml":
                root = etree.fromstring(payload)
                etree.SubElement(root, f"{{{app_ns}}}Company").text = "Secret Corp"
                payload = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
            elif info.filename == "_rels/.rels":
                root = etree.fromstring(payload)
                etree.SubElement(root, f"{{{rel_ns}}}Relationship", Id="rIdCustom", Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/custom-properties", Target="docProps/custom.xml")
                payload = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
            elif info.filename == "word/_rels/document.xml.rels":
                root = etree.fromstring(payload)
                etree.SubElement(root, f"{{{rel_ns}}}Relationship", Id="rIdComments", Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments", Target="comments.xml")
                payload = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
            elif info.filename == "[Content_Types].xml":
                root = etree.fromstring(payload)
                etree.SubElement(root, f"{{{content_ns}}}Override", PartName="/docProps/custom.xml", ContentType="application/vnd.openxmlformats-officedocument.custom-properties+xml")
                etree.SubElement(root, f"{{{content_ns}}}Override", PartName="/word/comments.xml", ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml")
                payload = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
            authored.writestr(info, payload)
        authored.writestr("docProps/custom.xml", '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties"><property name="Owner"><value>Real Author</value></property></Properties>')
        authored.writestr("word/comments.xml", '<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:comment w:id="0" w:author="Real Author" w:initials="RA"><w:p><w:r><w:t>Keep note</w:t></w:r></w:p></w:comment></w:comments>')

    result, _, _ = apply_smart_spoof(analyze(source))

    with zipfile.ZipFile(result) as archive:
        assert b"Secret Corp" not in archive.read("docProps/app.xml")
        assert b"Real Author" not in archive.read("docProps/custom.xml")
        assert b"Real Author" not in archive.read("word/comments.xml")
        assert b"Keep note" in archive.read("word/comments.xml")
        assert b"DELETED_SECRET" not in archive.read("word/document.xml")
