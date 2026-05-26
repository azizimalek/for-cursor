from __future__ import annotations

import time

from fastapi.testclient import TestClient

from video_store.config import Settings, parse_bytes
from video_store.database import MetadataStore, VideoRecord
from video_store.main import create_app


def make_settings(tmp_path, **overrides) -> Settings:
    values = {
        "storage_dir": tmp_path / "videos",
        "database_path": tmp_path / "videos.db",
        "api_key": "secret",
        "retention_days": 30,
        "max_upload_bytes": 1024 * 1024,
        "max_storage_bytes": None,
        "min_free_bytes": None,
        "cleanup_interval_seconds": 3600,
        "allowed_origins": [],
        "allow_unsafe_filenames": False,
    }
    values.update(overrides)
    return Settings(**values)


def test_parse_bytes_accepts_common_units():
    assert parse_bytes("10MB") == 10_000_000
    assert parse_bytes("10MiB") == 10 * 1024 * 1024
    assert parse_bytes("disabled") is None


def test_upload_list_download_and_delete(tmp_path):
    app = create_app(make_settings(tmp_path))

    with TestClient(app) as client:
        response = client.post(
            "/videos",
            headers={"X-API-Key": "secret"},
            files={"file": ("clip.mp4", b"fake-video", "video/mp4")},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["original_filename"] == "clip.mp4"
        assert body["size_bytes"] == len(b"fake-video")

        list_response = client.get("/videos", headers={"X-API-Key": "secret"})
        assert list_response.status_code == 200
        assert [item["id"] for item in list_response.json()["items"]] == [body["id"]]

        download_response = client.get(body["download_url"], headers={"X-API-Key": "secret"})
        assert download_response.status_code == 200
        assert download_response.content == b"fake-video"

        delete_response = client.delete(f"/videos/{body['id']}", headers={"X-API-Key": "secret"})
        assert delete_response.status_code == 204
        missing_response = client.get(f"/videos/{body['id']}", headers={"X-API-Key": "secret"})
        assert missing_response.status_code == 404


def test_api_key_is_required_when_configured(tmp_path):
    app = create_app(make_settings(tmp_path))

    with TestClient(app) as client:
        response = client.get("/videos")

    assert response.status_code == 401


def test_cleanup_removes_expired_files(tmp_path):
    settings = make_settings(tmp_path, retention_days=1)
    app = create_app(settings)

    with TestClient(app) as client:
        upload_response = client.post(
            "/videos?ttl_days=1",
            headers={"X-API-Key": "secret"},
            files={"file": ("old.mp4", b"old", "video/mp4")},
        )
        assert upload_response.status_code == 201
        video_id = upload_response.json()["id"]

        store = MetadataStore(settings.database_path)
        record = store.get(video_id)
        assert record is not None
        store.delete(video_id)
        expired_record = VideoRecord(
            id=record.id,
            original_filename=record.original_filename,
            stored_filename=record.stored_filename,
            content_type=record.content_type,
            size_bytes=record.size_bytes,
            uploaded_at=record.uploaded_at,
            expires_at=int(time.time()) - 1,
        )
        store.create(expired_record)

        cleanup_response = client.post("/cleanup", headers={"X-API-Key": "secret"})
        assert cleanup_response.status_code == 200
        assert cleanup_response.json()["expired_deleted"] == 1
        assert client.get(f"/videos/{video_id}", headers={"X-API-Key": "secret"}).status_code == 404


def test_quota_cleanup_deletes_oldest_first(tmp_path):
    settings = make_settings(tmp_path, max_storage_bytes=5)
    app = create_app(settings)

    with TestClient(app) as client:
        old_response = client.post(
            "/videos",
            headers={"X-API-Key": "secret"},
            files={"file": ("old.mp4", b"1111", "video/mp4")},
        )
        assert old_response.status_code == 201
        time.sleep(1)
        new_response = client.post(
            "/videos",
            headers={"X-API-Key": "secret"},
            files={"file": ("new.mp4", b"2222", "video/mp4")},
        )
        assert new_response.status_code == 201

        assert client.get(f"/videos/{old_response.json()['id']}", headers={"X-API-Key": "secret"}).status_code == 404
        assert client.get(f"/videos/{new_response.json()['id']}", headers={"X-API-Key": "secret"}).status_code == 200
