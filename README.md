# Local Video Store

This repository contains a small Python service for storing uploaded video files on a local server. Other websites can upload videos over HTTP, and the service automatically deletes videos when they expire or when disk/storage limits are reached.

## Should you use existing software instead?

If you want an off-the-shelf tool, consider these first:

- **MinIO**: S3-compatible object storage with lifecycle rules. Good when your other sites already know how to upload to S3.
- **SeaweedFS**: Lightweight distributed file/object storage with TTL support.
- **Nextcloud**: Full file-management UI with WebDAV uploads, but heavier than a simple upload API.
- **rclone serve / SFTP / WebDAV servers**: Useful for simple file transfer, but lifecycle cleanup usually needs extra scripting.

Use this Python service when you want a small HTTP upload API that you control, simple API-key auth, local filesystem storage, and cleanup rules tailored for video retention.

## Features

- `POST /videos` multipart upload endpoint for video files.
- `GET /videos` metadata listing.
- `GET /videos/{id}/download` download endpoint.
- `DELETE /videos/{id}` manual deletion.
- `POST /cleanup` manual cleanup trigger.
- Configurable default retention period, for example 30 days.
- Optional per-upload `ttl_days` query parameter.
- Deletes oldest videos when total stored video size exceeds a configured limit.
- Deletes oldest videos when disk free space falls below a configured threshold.
- SQLite metadata database.
- Optional `X-API-Key` authentication.
- Optional CORS configuration for browser-based uploads from your websites.

## Quick start

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[test]"

export VIDEO_API_KEY="replace-with-a-long-random-secret"
export VIDEO_RETENTION_DAYS=30
export VIDEO_STORAGE_DIR="./data/videos"
export VIDEO_DATABASE_PATH="./data/videos.db"

uvicorn video_store.main:app --host 0.0.0.0 --port 8080
```

Upload from another website/server:

```bash
curl -X POST "http://localhost:8080/videos?ttl_days=30" \
  -H "X-API-Key: replace-with-a-long-random-secret" \
  -F "file=@/path/to/video.mp4;type=video/mp4"
```

List videos:

```bash
curl -H "X-API-Key: replace-with-a-long-random-secret" \
  "http://localhost:8080/videos"
```

Download:

```bash
curl -L -H "X-API-Key: replace-with-a-long-random-secret" \
  "http://localhost:8080/videos/<video-id>/download" \
  -o video.mp4
```

## Configuration

All configuration is done with environment variables:

| Variable | Default | Description |
| --- | --- | --- |
| `VIDEO_API_KEY` | unset | If set, all video routes require `X-API-Key`. Set this in production. |
| `VIDEO_DATA_DIR` | `./data` | Base data directory used when specific paths are not set. |
| `VIDEO_STORAGE_DIR` | `./data/videos` | Directory where uploaded video files are stored. |
| `VIDEO_DATABASE_PATH` | `./data/videos.db` | SQLite metadata database path. |
| `VIDEO_RETENTION_DAYS` | `30` | Default number of days before videos expire. Set `0` to disable age-based expiry. |
| `VIDEO_MAX_UPLOAD_BYTES` | `10GiB` | Maximum accepted upload size. Use `disabled` to disable. |
| `VIDEO_MAX_STORAGE_BYTES` | unset | Maximum total size of stored videos. When exceeded, oldest videos are deleted. Examples: `500GB`, `2TiB`. |
| `VIDEO_MIN_FREE_BYTES` | `5GiB` | Minimum free disk space to preserve. If free space drops below this, oldest videos are deleted. Use `disabled` to disable. |
| `VIDEO_CLEANUP_INTERVAL_SECONDS` | `3600` | How often background cleanup runs. Cleanup also runs on startup and after uploads. |
| `VIDEO_ALLOWED_ORIGINS` | unset | Comma-separated CORS origins, for example `https://example.com,https://admin.example.com`. |

## Docker

Build and run:

```bash
docker build -t local-video-store .
docker run --rm -p 8080:8080 \
  -e VIDEO_API_KEY="replace-with-a-long-random-secret" \
  -e VIDEO_RETENTION_DAYS=30 \
  -e VIDEO_MAX_STORAGE_BYTES=500GB \
  -e VIDEO_MIN_FREE_BYTES=20GB \
  -v "$PWD/data:/app/data" \
  local-video-store
```

Or use Docker Compose:

```bash
VIDEO_API_KEY="replace-with-a-long-random-secret" docker compose up --build
```

## Browser upload example

```html
<input id="video" type="file" accept="video/*" />
<button onclick="uploadVideo()">Upload</button>

<script>
async function uploadVideo() {
  const file = document.getElementById("video").files[0];
  const form = new FormData();
  form.append("file", file);

  const response = await fetch("http://your-local-server:8080/videos?ttl_days=30", {
    method: "POST",
    headers: { "X-API-Key": "replace-with-a-long-random-secret" },
    body: form
  });

  if (!response.ok) {
    throw new Error(await response.text());
  }

  console.log(await response.json());
}
</script>
```

If you upload directly from a browser, set `VIDEO_ALLOWED_ORIGINS` to your website origin.

## API summary

- `GET /health`: public health check.
- `POST /videos?ttl_days=30`: upload a video file using multipart field name `file`.
- `GET /videos?limit=100&offset=0`: list metadata.
- `GET /videos/{id}`: get metadata for one video.
- `GET /videos/{id}/download`: download the file.
- `DELETE /videos/{id}`: delete one file and metadata record.
- `POST /cleanup`: run cleanup immediately.

## Tests

```bash
pip install -e ".[test]"
pytest
```
