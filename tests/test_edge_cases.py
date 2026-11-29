from pathlib import Path

import pytest
from pypdf import PdfWriter

from dms.core.analyzer import MetadataAnalysisError, analyze, verify


def _assert_unverified(path: Path) -> None:
    report = analyze(path)
    assert report.analysis_status in {"partial", "unverified"}
    with pytest.raises(MetadataAnalysisError):
        verify(path)


def test_empty_jpeg_does_not_crash_analysis(tmp_path) -> None:
    path = tmp_path / "empty.jpg"
    path.write_bytes(b"")
    _assert_unverified(path)


def test_truncated_jpeg_does_not_crash_analysis(tmp_path) -> None:
    path = tmp_path / "truncated.jpg"
    path.write_bytes(b"\xff\xd8\xff")

    report = analyze(path)

    assert report.file_type == "jpeg"
    # Either the file was parsed (possibly clean) or marked unverified; never raise.
    assert report.analysis_status in {"ok", "partial", "unverified"}


def test_empty_pdf_does_not_crash_analysis(tmp_path) -> None:
    path = tmp_path / "empty.pdf"
    path.write_bytes(b"")
    _assert_unverified(path)


def test_encrypted_pdf_does_not_false_clean(tmp_path) -> None:
    path = tmp_path / "encrypted.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.encrypt("secret")
    with path.open("wb") as stream:
        writer.write(stream)

    _assert_unverified(path)
