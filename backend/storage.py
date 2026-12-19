"""DICOM object storage: local disk by default, private B2/S3 when configured.

Render's filesystem is ephemeral, so the public demo stores DICOM objects in
a private Backblaze B2 bucket (S3-compatible, endpoint
``https://s3.<region>.backblazeb2.com``). Files are downloaded only to
a short-lived temporary directory for pydicom/preprocessing/preview work and
are never exposed through a public bucket URL. Local development and Docker
Compose keep the original on-disk layout.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional


@dataclass(frozen=True)
class StoredFile:
    name: str
    key: str
    size: int = 0
    modified: float = 0.0


def _region_from_endpoint(endpoint_url: Optional[str]) -> Optional[str]:
    """B2 region from https://s3.<region>.backblazeb2.com, else None."""
    if not endpoint_url:
        return None
    host = endpoint_url.split("://", 1)[-1].split("/", 1)[0]
    parts = host.split(".")
    if len(parts) == 4 and parts[0] == "s3" and parts[2:] == ["backblazeb2", "com"]:
        return parts[1]
    return None


def _first_env(*names: str) -> Optional[str]:
    for name in names:
        value = os.getenv(name)
        if value:
            # Dashboard-pasted secrets often carry a trailing newline/space;
            # a newline in the access key breaks SigV4 header signing.
            value = value.strip()
            if value:
                return value
    return None


class DicomStorage:
    """Small storage boundary used by the API for uploaded DICOM series."""

    def __init__(self, local_root: Path, client=None):
        self.local_root = Path(local_root)
        self._client = client
        backend = os.getenv("STORAGE_BACKEND", "auto").strip().lower()
        self.bucket = _first_env("S3_BUCKET")
        self.endpoint_url = _first_env("S3_ENDPOINT_URL")
        self.access_key = _first_env("AWS_ACCESS_KEY_ID")  # B2 keyID
        self.secret_key = _first_env("AWS_SECRET_ACCESS_KEY")  # B2 applicationKey
        configured = bool(
            self.bucket and self.endpoint_url and self.access_key and self.secret_key
        )
        if backend == "s3":
            if not configured and client is None:
                raise RuntimeError(
                    "STORAGE_BACKEND=s3 requires S3_BUCKET, S3_ENDPOINT_URL, "
                    "AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY."
                )
            self.remote = True
        elif backend == "local":
            self.remote = False
        elif backend == "auto":
            self.remote = configured or client is not None
        else:
            raise RuntimeError("STORAGE_BACKEND must be auto, local or s3.")

    @property
    def client(self):
        if self._client is None:
            import boto3
            from botocore.config import Config

            self._client = boto3.client(
                "s3",
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key,
                region_name=(
                    _first_env("AWS_REGION")
                    if _first_env("AWS_REGION") not in (None, "auto")
                    else _region_from_endpoint(self.endpoint_url) or "auto"
                ),
                config=Config(
                    signature_version="s3v4",
                    retries={"max_attempts": 3, "mode": "standard"},
                ),
            )
        return self._client

    @staticmethod
    def _prefix(case_id: str, series_uid: Optional[str] = None) -> str:
        prefix = f"cases/{case_id}/series/"
        return prefix + (f"{series_uid}/" if series_uid else "")

    def list_case_ids(self) -> list[str]:
        if not self.remote:
            if not self.local_root.exists():
                return []
            return [p.name for p in self.local_root.iterdir() if p.is_dir()]
        ids: list[str] = []
        token = None
        while True:
            kwargs = {"Bucket": self.bucket, "Prefix": "cases/", "Delimiter": "/"}
            if token:
                kwargs["ContinuationToken"] = token
            response = self.client.list_objects_v2(**kwargs)
            for item in response.get("CommonPrefixes", []):
                parts = item.get("Prefix", "").strip("/").split("/")
                if len(parts) == 2:
                    ids.append(parts[1])
            if not response.get("IsTruncated"):
                return ids
            token = response.get("NextContinuationToken")

    def list_series(self, case_id: str) -> dict[str, list[StoredFile]]:
        series: dict[str, list[StoredFile]] = {}
        if not self.remote:
            root = self.local_root / case_id / "series"
            if not root.exists():
                return series
            for series_dir in sorted(root.iterdir()):
                if not series_dir.is_dir():
                    continue
                files = [
                    StoredFile(
                        name=path.name,
                        key=str(path),
                        size=path.stat().st_size,
                        modified=path.stat().st_mtime,
                    )
                    for path in sorted(series_dir.iterdir(), key=lambda p: p.name)
                    if path.is_file() and path.suffix.lower() == ".dcm"
                ]
                if files:
                    series[series_dir.name] = files
            return series

        token = None
        prefix = self._prefix(case_id)
        while True:
            kwargs = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kwargs["ContinuationToken"] = token
            response = self.client.list_objects_v2(**kwargs)
            for item in response.get("Contents", []):
                key = item.get("Key", "")
                rest = key[len(prefix):]
                parts = rest.split("/")
                if len(parts) != 2 or not parts[1].lower().endswith(".dcm"):
                    continue
                modified = item.get("LastModified")
                timestamp = modified.timestamp() if hasattr(modified, "timestamp") else float(modified or 0)
                series.setdefault(parts[0], []).append(
                    StoredFile(parts[1], key, int(item.get("Size", 0)), timestamp)
                )
            if not response.get("IsTruncated"):
                break
            token = response.get("NextContinuationToken")
        for files in series.values():
            files.sort(key=lambda item: item.name)
        return dict(sorted(series.items()))

    def summary(self, case_id: str) -> tuple[Optional[str], int]:
        series = self.list_series(case_id)
        if not series:
            return None, 0
        uid = max(
            series,
            key=lambda value: max((f.modified for f in series[value]), default=0),
        )
        return uid, len(series[uid])

    def existing_names(self, case_id: str, series_uid: str) -> set[str]:
        return {f.name for f in self.list_series(case_id).get(series_uid, [])}

    def save_files(
        self, case_id: str, series_uid: str, files: list[tuple[Path, str]]
    ) -> list[str]:
        saved: list[str] = []
        if not self.remote:
            destination_dir = self.local_root / case_id / "series" / series_uid
            destination_dir.mkdir(parents=True, exist_ok=True)
            for source, name in files:
                shutil.copy2(source, destination_dir / name)
                saved.append(name)
            return saved
        for source, name in files:
            key = self._prefix(case_id, series_uid) + name
            self.client.upload_file(
                str(source),
                self.bucket,
                key,
                ExtraArgs={"ContentType": "application/dicom"},
            )
            saved.append(name)
        return saved

    @contextmanager
    def materialize(
        self, case_id: str, series_uid: Optional[str] = None
    ) -> Iterator[tuple[str, list[Path]]]:
        """Yield local paths for one series, cleaning remote downloads after."""
        series = self.list_series(case_id)
        if series_uid:
            if series_uid not in series:
                raise FileNotFoundError(series_uid)
            selected = series_uid
        else:
            if not series:
                raise FileNotFoundError(case_id)
            selected = max(
                series,
                key=lambda value: max((f.modified for f in series[value]), default=0),
            )
        files = series[selected]
        if not self.remote:
            yield selected, [Path(f.key) for f in files]
            return
        with tempfile.TemporaryDirectory(prefix="dicom-series-") as tmp:
            paths: list[Path] = []
            for item in files:
                destination = Path(tmp) / item.name
                self.client.download_file(self.bucket, item.key, str(destination))
                paths.append(destination)
            yield selected, paths
