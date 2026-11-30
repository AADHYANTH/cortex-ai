"""Regression tests for the Phase 8 security sweep."""

from urllib.parse import unquote

import pytest

from tests.test_api import DOC, _upload


async def test_folder_sync_rejects_roots_outside_allowlist(client, auth):
    from app.core.config import get_settings
    from app.services.sync import FolderConnector, SyncError

    connector = FolderConnector(
        type("S", (), {"connector": "folder", "config": {"root": "/etc"}})()
    )
    with pytest.raises(SyncError):
        connector.list_items()
    # The storage dir itself stays allowed.
    inside = FolderConnector(
        type(
            "S",
            (),
            {"connector": "folder", "config": {"root": str(get_settings().storage_dir)}},
        )()
    )
    try:
        inside.list_items()
    except SyncError as exc:
        assert "not found" in str(exc)  # allowed root, missing folder is fine


async def test_export_filename_never_injects_headers(client, auth):
    uploaded = await _upload(client, auth)
    assert uploaded.status_code == 201, uploaded.text
    document = uploaded.json()

    response = await client.get(f"/api/v1/documents/{document['id']}/export", headers=auth)
    assert response.status_code == 200
    disposition = response.headers["content-disposition"]
    header_value = disposition.split("filename=", 1)[1].strip('"')
    # A CRLF or quote in the title must not reach the raw header value.
    assert "\r" not in disposition and "\n" not in disposition
    assert '"' not in header_value
    for forbidden in (" ", "\r", "\n", '"', ";"):
        assert forbidden not in header_value, header_value


async def test_security_headers_on_api_responses(client, auth):
    response = await client.get("/api/v1/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"


async def test_uploaded_document_content_is_not_rendered_as_html(client, auth):
    malicious = DOC.replace("design", "design<script>alert(1)</script>")
    uploaded = await _upload(client, auth, content=malicious, mime="text/html")
    assert uploaded.status_code == 201, uploaded.text
    document = uploaded.json()
    fetched = await client.get(f"/api/v1/documents/{document['id']}", headers=auth)
    assert fetched.status_code == 200
    # Stored verbatim as data; the API never serves it with text/html.
    assert fetched.headers["content-type"].startswith("application/json")
    assert unquote(fetched.text)
