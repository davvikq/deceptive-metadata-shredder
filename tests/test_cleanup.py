import subprocess
from pathlib import Path

from dms.core import cleanup
from dms.core.constants import REGION_XMP_NUKE_ARGS
from dms.core.models import MetaField


def _field(tag: str, key: str, *, computed: bool = False) -> MetaField:
    return MetaField(tag, key, key, "value", "other", True, True, is_computed=computed)


def test_clean_residual_tags_centralizes_region_and_tag_cleanup(tmp_path, monkeypatch) -> None:
    target = tmp_path / "photo.jpg"
    target.write_bytes(b"jpg")
    calls: list[list[str]] = []
    signatures: list[Path] = []

    def fake_run(_exiftool: str, _path: Path, options: list[str]):
        calls.append(list(options))
        return subprocess.CompletedProcess(options, 0, stdout="", stderr="")

    monkeypatch.setattr(cleanup, "require_exiftool", lambda: "exiftool")
    monkeypatch.setattr(cleanup, "run_exiftool_with_argfile", fake_run)
    monkeypatch.setattr(cleanup, "remove_exiftool_signature", lambda path, _exiftool: signatures.append(path))

    result = cleanup.clean_residual_tags(
        target,
        [_field("XMP:Rights", "Rights"), _field("XMP:Rights", "Rights")],
        always_delete_fields=[
            _field("XMP-mwg-rs:RegionName", "RegionName", computed=True),
            _field("EXIF:AccelerationVector", "AccelerationVector", computed=True),
        ],
    )

    assert result.ok
    assert result.removed == 3
    assert signatures == [target]
    assert len(calls) == 2
    region_call, tag_call = calls
    assert "-m" in region_call
    assert all(arg in region_call for arg in REGION_XMP_NUKE_ARGS)
    assert tag_call.count("-XMP:Rights=") == 1
    assert "-EXIF:AccelerationVector=" in tag_call


def test_clean_residual_tags_reports_region_and_tag_failures(tmp_path, monkeypatch) -> None:
    target = tmp_path / "photo.jpg"
    target.write_bytes(b"jpg")

    def fake_run(_exiftool: str, _path: Path, options: list[str]):
        if any(arg in options for arg in REGION_XMP_NUKE_ARGS):
            return subprocess.CompletedProcess(options, 1, stdout="", stderr="region failed")
        return subprocess.CompletedProcess(options, 1, stdout="", stderr="tags failed")

    monkeypatch.setattr(cleanup, "require_exiftool", lambda: "exiftool")
    monkeypatch.setattr(cleanup, "run_exiftool_with_argfile", fake_run)
    monkeypatch.setattr(cleanup, "remove_exiftool_signature", lambda *args: None)

    result = cleanup.clean_residual_tags(
        target,
        [_field("XMP:Rights", "Rights")],
        always_delete_fields=[_field("XMP-mwg-rs:RegionName", "RegionName", computed=True)],
    )

    assert not result.region_ok
    assert not result.tags_ok
    assert result.error == "tags failed"


def test_clean_residual_tags_accepts_minor_warnings(tmp_path, monkeypatch) -> None:
    target = tmp_path / "photo.jpg"
    target.write_bytes(b"jpg")

    monkeypatch.setattr(cleanup, "require_exiftool", lambda: "exiftool")
    monkeypatch.setattr(
        cleanup,
        "run_exiftool_with_argfile",
        lambda *args: subprocess.CompletedProcess(args, 1, stdout="", stderr="Warning: minor issue"),
    )
    monkeypatch.setattr(cleanup, "remove_exiftool_signature", lambda *args: None)

    result = cleanup.clean_residual_tags(target, [_field("XMP:Rights", "Rights")])

    assert result.ok


def test_always_delete_and_region_helpers() -> None:
    assert cleanup.is_always_delete_field(_field("XMP-mwg-rs:RegionName", "RegionName"))
    assert cleanup.is_always_delete_field(_field("EXIF:AccelerationVector", "AccelerationVector"))
    assert cleanup.is_region_field(_field("XMP-mwg-rs:RegionName", "RegionName"))
    assert not cleanup.is_region_field(_field("EXIF:AccelerationVector", "AccelerationVector"))
    assert not cleanup.is_always_delete_field(_field("XMP:Rights", "Rights"))
