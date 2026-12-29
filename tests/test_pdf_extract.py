"""Tests for POST /api/documents/extract."""

import base64

from fastapi.testclient import TestClient

from forgemind.api.app import create_app


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def test_extract_markdown_and_txt(tmp_path):
    client = TestClient(create_app(tmp_path / "fm.db"))
    resp = client.post(
        "/api/documents/extract",
        json={"filename": "brief.md", "content_base64": _b64(b"# Hello\nProject rules.")},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["filename"] == "brief.md"
    assert data["pages"] == 1
    assert "Project rules." in data["text"]


def test_rejects_invalid_extension_and_fake_pdf(tmp_path):
    client = TestClient(create_app(tmp_path / "fm.db"))
    bad_ext = client.post(
        "/api/documents/extract",
        json={"filename": "malware.exe", "content_base64": _b64(b"abc")},
    )
    assert bad_ext.status_code == 400

    fake_pdf = client.post(
        "/api/documents/extract",
        json={"filename": "fake.pdf", "content_base64": _b64(b"not a pdf")},
    )
    assert fake_pdf.status_code == 400
    assert "valid PDF" in fake_pdf.json()["detail"]


def test_rejects_empty_and_binary_text_file(tmp_path):
    client = TestClient(create_app(tmp_path / "fm.db"))
    empty = client.post(
        "/api/documents/extract",
        json={"filename": "empty.txt", "content_base64": _b64(b"   ")},
    )
    assert empty.status_code == 400

    binary = client.post(
        "/api/documents/extract",
        json={"filename": "bin.txt", "content_base64": _b64(b"abc\x00def")},
    )
    assert binary.status_code == 400
