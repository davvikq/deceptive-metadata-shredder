import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from dms.core.models import FileReport, MetaField
from dms.interfaces.gui.screens.screen_compare import compute_diff
from dms.interfaces.gui.screens.screen_batch import ScreenBatch
from dms.interfaces.gui.widgets.map_widget import MapWidget, _load_continent_outlines
from dms.interfaces.gui.widgets.spoof_editor import SpoofEditor


def _field(exiftool_tag: str, key: str, value: object) -> MetaField:
    return MetaField(
        exiftool_tag=exiftool_tag,
        key=key,
        label=key,
        value=value,
        category="other",
        spoofable=True,
        is_sensitive=True,
    )


def test_compute_diff_marks_changed_removed_and_added() -> None:
    original = FileReport(
        path=Path("a.jpg"),
        file_type="jpeg",
        fields=[_field("EXIF:Artist", "Artist", "Alice"), _field("XMP:Rights", "Rights", "Old")],
    )
    cleaned = FileReport(
        path=Path("b.jpg"),
        file_type="jpeg",
        fields=[_field("EXIF:Artist", "Artist", "Bob"), _field("XMP:Headline", "Headline", "New")],
    )

    rows = {row.label: row for row in compute_diff(original, cleaned)}

    assert rows["Artist"].status == "changed"
    assert rows["Rights"].status == "removed"
    assert rows["Headline"].status == "added"


def test_map_widget_coordinate_roundtrip_and_marker() -> None:
    app = QApplication.instance() or QApplication([])
    widget = MapWidget()
    widget.resize(400, 200)
    widget.set_position(55.75, 37.61)

    assert widget._lat == 55.75
    assert widget._lon == 37.61
    x, y = widget._geo_to_pixel(55.75, 37.61, 400, 200, widget._pan_x, widget._pan_y)
    lat, lon = widget._pixel_to_geo(x, y, 400, 200)
    assert abs(lat - 55.75) < 0.01
    assert abs(lon - 37.61) < 0.01

    widget.set_spoof_marker(48.8566, 2.3522)
    assert widget._spoof_lat == 48.8566
    assert widget._spoof_lon == 2.3522
    assert _load_continent_outlines()
    widget.deleteLater()
    app.processEvents()


def test_spoof_editor_text_mode_emits_unicode_value() -> None:
    app = QApplication.instance() or QApplication([])
    field = MetaField("EXIF:Artist", "Artist", "Artist", "Alice", "author", True, True)
    report = FileReport(path=Path("a.jpg"), file_type="jpeg", fields=[field])
    editor = SpoofEditor(lambda: "en")
    editor.set_context(report, field)

    assert editor.mode == "text"
    editor.text_edit.setText("\u0418\u0432\u0430\u043d \u041f\u0435\u0442\u0440\u043e\u0432")
    captured: list[tuple[object, object, object]] = []
    editor.applyRequested.connect(lambda *args: captured.append(args))
    editor._emit_apply()

    assert captured
    assert captured[0][1] == {"EXIF:Artist": "\u0418\u0432\u0430\u043d \u041f\u0435\u0442\u0440\u043e\u0432"}
    editor.deleteLater()
    app.processEvents()


def test_spoof_editor_gps_mode_emits_coordinates() -> None:
    app = QApplication.instance() or QApplication([])
    lat_field = MetaField("EXIF:GPSLatitude", "GPSLatitude", "GPS Latitude", "55.75", "gps", True, True)
    lon_field = MetaField("EXIF:GPSLongitude", "GPSLongitude", "GPS Longitude", "37.61", "gps", True, True)
    report = FileReport(path=Path("a.jpg"), file_type="jpeg", fields=[lat_field, lon_field])
    editor = SpoofEditor(lambda: "en")
    editor.set_context(report, lat_field)

    assert editor.mode == "gps"
    editor.lat_edit.setText("48.8566")
    editor.lon_edit.setText("2.3522")
    captured: list[tuple[object, object, object]] = []
    editor.applyRequested.connect(lambda *args: captured.append(args))
    editor._emit_apply()

    assert captured
    assert captured[0][1] == {"GPSLatitude": 48.8566, "GPSLongitude": 2.3522}
    editor.deleteLater()
    app.processEvents()


def test_batch_screen_localizes_file_count_and_mode(tmp_path) -> None:
    app = QApplication.instance() or QApplication([])
    locale = {"value": "ru"}
    screen = ScreenBatch(lambda: locale["value"])
    first = tmp_path / "a.jpg"
    second = tmp_path / "b.jpg"
    first.write_bytes(b"x")
    second.write_bytes(b"x")

    screen.set_files([first, second])
    assert screen.header_label.text() == "Файлов: 2"

    screen.remove_index(0)
    assert screen.header_label.text() == "Файлов: 1"

    locale["value"] = "zh"
    screen.refresh_locale()
    assert screen.mode_label.text() == "模式："
    screen.deleteLater()
    app.processEvents()
