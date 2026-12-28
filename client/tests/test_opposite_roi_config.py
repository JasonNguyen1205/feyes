"""Client/server ROI config round-trip tests for comparison_mode."""

import os
import sys

CLIENT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if CLIENT_ROOT not in sys.path:
    sys.path.insert(0, CLIENT_ROOT)

import app


def test_server_to_client_preserves_different_mode():
    client_roi = app.roi_from_server_format({
        "idx": 7,
        "type": 2,
        "coords": [10, 20, 80, 90],
        "device_location": 2,
        "comparison_mode": "different",
    })
    assert client_roi["comparison_mode"] == "different"


def test_client_to_server_preserves_different_mode():
    server_roi = app.roi_to_server_format({
        "roi_id": 7,
        "roi_type_name": "compare",
        "coordinates": [10, 20, 80, 90],
        "device_id": 2,
        "comparison_mode": "different",
    })
    assert server_roi["comparison_mode"] == "different"


def test_legacy_client_roi_defaults_to_match():
    server_roi = app.roi_to_server_format({
        "roi_id": 7,
        "roi_type_name": "compare",
        "coordinates": [10, 20, 80, 90],
        "device_id": 2,
    })
    assert server_roi["comparison_mode"] == "match"


def test_editor_exposes_opt_in_different_mode():
    template_path = os.path.join(CLIENT_ROOT, "templates", "roi_editor.html")
    editor_path = os.path.join(CLIENT_ROOT, "static", "roi_editor.js")
    with open(template_path, encoding="utf-8") as source:
        template = source.read()
    with open(editor_path, encoding="utf-8") as source:
        editor = source.read()
    assert 'value="match"' in template
    assert 'value="different"' in template
    assert "comparison_mode: 'match'" in editor
