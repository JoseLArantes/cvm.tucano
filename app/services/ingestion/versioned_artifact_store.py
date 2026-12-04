from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO, Protocol, cast


@dataclass(frozen=True)
class ArtifactReference:
    key: str
    sha256: str
    size_bytes: int
    content_type: str


@dataclass(frozen=True)
class StoredArtifact:
    key: str
    size_bytes: int
    last_modified: datetime


class VersionedArtifactStore(Protocol):
    def put_stream(
        self,
        stream: BinaryIO | Iterable[bytes],
        *,
        content_type: str = "application/octet-stream",
    ) -> ArtifactReference: ...

    def open_stream(self, key: str) -> BinaryIO: ...

    def verify(self, key: str, expected_sha256: str, expected_size: int | None = None) -> bool: ...

    def validate_key(self, key: str) -> None: ...

    def iter_objects(self) -> Iterator[StoredArtifact]: ...

    def delete_object(self, key: str) -> None: ...


class ArtifactStoreUnavailable(OSError):
    """Artifact storage cannot complete the requested operation."""


def _s3_error_details(exc: Exception) -> tuple[str | None, int | None]:
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return None, None
    error = response.get("Error")
    metadata = response.get("ResponseMetadata")
    code = error.get("Code") if isinstance(error, dict) else None
    status = metadata.get("HTTPStatusCode") if isinstance(metadata, dict) else None
    return (str(code) if code is not None else None, status if isinstance(status, int) else None)


def _s3_not_found(exc: Exception) -> bool:
    code, status = _s3_error_details(exc)
    return status == 404 or code in {"404", "NoSuchKey", "NotFound"}


def _s3_version_listing_unsupported(exc: Exception) -> bool:
    code, status = _s3_error_details(exc)
    return status == 501 or code in {"NotImplemented", "UnsupportedOperation"}


def _iter_chunks(stream: BinaryIO | Iterable[bytes], chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
    if hasattr(stream, "read"):
        source = stream
        while chunk := source.read(chunk_size):
            if not isinstance(chunk, bytes):
                raise TypeError("artifact_stream_must_yield_bytes")
            yield chunk
        return

    for chunk in stream:
        if not isinstance(chunk, bytes):
            raise TypeError("artifact_stream_must_yield_bytes")
        if chunk:
            yield chunk


def _hash_stream(stream: BinaryIO) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while chunk := stream.read(1024 * 1024):
        digest.update(chunk)
        size += len(chunk)
    return digest.hexdigest(), size


def _content_key(digest: str) -> str:
    return f"sha256/{digest[:2]}/{digest}"


def _validate_content_key(key: str) -> None:
    parts = key.split("/")
    if (
        len(parts) != 3
        or parts[0] != "sha256"
        or len(parts[1]) != 2
        or len(parts[2]) != 64
        or parts[2][:2] != parts[1]
        or any(char not in "0123456789abcdef" for char in parts[2])
    ):
        raise ValueError("invalid_history_artifact_key")


class LocalVersionedArtifactStore:
    """Immutable SHA-256 addressed artifacts stored below one persistent root."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.staging = self.root / ".staging"
        self.staging.mkdir(parents=True, exist_ok=True)

    def _path_for_key(self, key: str) -> Path:
        _validate_content_key(key)
        path = Path(key)
        if path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] != "sha256":
            raise ValueError("invalid_history_artifact_key")
        candidate = self.root
        for part in path.parts:
            candidate = candidate / part
            if candidate.is_symlink():
                raise ValueError("invalid_history_artifact_key")
        resolved = candidate.resolve()
        if self.root.resolve() not in resolved.parents:
            raise ValueError("invalid_history_artifact_key")
        return resolved

    def put_stream(
        self,
        stream: BinaryIO | Iterable[bytes],
        *,
        content_type: str = "application/octet-stream",
    ) -> ArtifactReference:
        fd, temporary_name = tempfile.mkstemp(prefix="artifact-", dir=self.staging)
        temporary_path = Path(temporary_name)
        digest = hashlib.sha256()
        size = 0
        try:
            with os.fdopen(fd, "wb") as temporary_file:
                for chunk in _iter_chunks(stream):
                    temporary_file.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())

            sha256 = digest.hexdigest()
            key = _content_key(sha256)
            destination = self._path_for_key(key)
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(temporary_path, destination)
            except FileExistsError as exc:
                if not self.verify(key, sha256, size):
                    raise OSError("history_artifact_checksum_conflict") from exc
            return ArtifactReference(key, sha256, size, content_type)
        finally:
            temporary_path.unlink(missing_ok=True)

    def open_stream(self, key: str) -> BinaryIO:
        return self._path_for_key(key).open("rb")

    def verify(self, key: str, expected_sha256: str, expected_size: int | None = None) -> bool:
        try:
            with self.open_stream(key) as stream:
                actual_sha256, actual_size = _hash_stream(stream)
        except OSError:
            return False
        return actual_sha256 == expected_sha256 and (expected_size is None or actual_size == expected_size)

    def validate_key(self, key: str) -> None:
        self._path_for_key(key)

    def iter_objects(self) -> Iterator[StoredArtifact]:
        objects_root = self.root / "sha256"
        if not objects_root.exists():
            return
        for path in objects_root.glob("*/*"):
            if path.is_symlink():
                raise ArtifactStoreUnavailable("history_local_symlink_in_object_namespace")
            if not path.is_file():
                continue
            key = path.relative_to(self.root).as_posix()
            self.validate_key(key)
            stat = path.stat()
            yield StoredArtifact(
                key=key,
                size_bytes=stat.st_size,
                last_modified=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
            )

    def delete_object(self, key: str) -> None:
        self._path_for_key(key).unlink(missing_ok=True)


class S3VersionedArtifactStore:
    """S3-compatible immutable store using an injected boto3 client."""

    def __init__(self, client: Any, *, bucket: str, prefix: str = "ingestion-history/") -> None:
        if not bucket:
            raise ValueError("history_artifact_bucket_required")
        self.client = client
        self.bucket = bucket
        self.prefix = prefix.strip("/")

    def _key_for_digest(self, digest: str) -> str:
        key = _content_key(digest)
        return f"{self.prefix}/{key}" if self.prefix else key

    def _validate_key(self, key: str) -> None:
        if ".." in Path(key).parts or Path(key).is_absolute():
            raise ValueError("invalid_history_artifact_key")
        expected_prefix = f"{self.prefix}/" if self.prefix else ""
        if not key.startswith(expected_prefix):
            raise ValueError("invalid_history_artifact_key")
        _validate_content_key(key[len(expected_prefix):])

    def _supports_conditional_put(self) -> bool:
        try:
            operation = self.client.meta.service_model.operation_model("PutObject")
            return "IfNoneMatch" in operation.input_shape.members
        except (AttributeError, KeyError, TypeError):
            return False

    @staticmethod
    def _s3_error_details(exc: Exception) -> tuple[str | None, int | None]:
        response = getattr(exc, "response", None)
        if not isinstance(response, dict):
            return None, None
        error = response.get("Error", {})
        metadata = response.get("ResponseMetadata", {})
        code = error.get("Code") if isinstance(error, dict) else None
        status = metadata.get("HTTPStatusCode") if isinstance(metadata, dict) else None
        return (str(code) if code is not None else None, status if isinstance(status, int) else None)

    def _reuse_existing_object(
        self,
        *,
        key: str,
        sha256: str,
        size_bytes: int,
    ) -> bool:
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=key)
        except AttributeError as exc:
            raise ArtifactStoreUnavailable("history_s3_head_unavailable") from exc
        except Exception as exc:
            code, status = self._s3_error_details(exc)
            if status == 404 or code in {"404", "NoSuchKey", "NotFound"}:
                return False
            if status == 403 or code == "AccessDenied":
                raise ArtifactStoreUnavailable("history_s3_head_forbidden") from exc
            raise ArtifactStoreUnavailable("history_s3_head_failed") from exc

        content_length = response.get("ContentLength")
        if content_length != size_bytes or not self.verify(key, sha256, size_bytes):
            raise ArtifactStoreUnavailable("history_s3_existing_artifact_invalid")
        return True

    def _put_object_if_absent(
        self,
        temporary_file: BinaryIO,
        *,
        key: str,
        sha256: str,
        size_bytes: int,
        content_type: str,
    ) -> bool:
        request: dict[str, Any] = {
            "Bucket": self.bucket,
            "Key": key,
            "Body": temporary_file,
            "ContentType": content_type,
            "Metadata": {"sha256": sha256, "size-bytes": str(size_bytes)},
        }
        conditional_put = self._supports_conditional_put()
        if conditional_put:
            request["IfNoneMatch"] = "*"
            for attempt in range(2):
                temporary_file.seek(0)
                try:
                    self.client.put_object(**request)
                    return False
                except Exception as exc:
                    code, status = self._s3_error_details(exc)
                    if status == 412 or code == "PreconditionFailed":
                        if self.verify(key, sha256, size_bytes):
                            return True
                        raise ArtifactStoreUnavailable("history_s3_existing_artifact_invalid") from exc
                    if status == 409 or code == "ConditionalRequestConflict":
                        if self.verify(key, sha256, size_bytes):
                            return True
                        if attempt == 0:
                            continue
                        raise ArtifactStoreUnavailable("history_s3_put_conflict") from exc
                    if status == 501 or code in {"NotImplemented", "UnsupportedOperation"}:
                        request.pop("IfNoneMatch")
                        break
                    raise ArtifactStoreUnavailable("history_s3_put_failed") from exc

        if self._reuse_existing_object(key=key, sha256=sha256, size_bytes=size_bytes):
            return True
        temporary_file.seek(0)
        try:
            self.client.put_object(**request)
        except Exception as exc:
            raise ArtifactStoreUnavailable("history_s3_put_failed") from exc
        return False

    def put_stream(
        self,
        stream: BinaryIO | Iterable[bytes],
        *,
        content_type: str = "application/octet-stream",
    ) -> ArtifactReference:
        digest = hashlib.sha256()
        size = 0
        with tempfile.TemporaryFile(mode="w+b") as temporary_file:
            for chunk in _iter_chunks(stream):
                temporary_file.write(chunk)
                digest.update(chunk)
                size += len(chunk)
            temporary_file.seek(0)
            sha256 = digest.hexdigest()
            key = self._key_for_digest(sha256)
            reused = self._put_object_if_absent(
                temporary_file,
                key=key,
                sha256=sha256,
                size_bytes=size,
                content_type=content_type,
            )
        if not reused and not self.verify(key, sha256, size):
            raise ArtifactStoreUnavailable("history_s3_put_verification_failed")
        return ArtifactReference(key, sha256, size, content_type)

    def open_stream(self, key: str) -> BinaryIO:
        self._validate_key(key)
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
        except Exception as exc:
            raise ArtifactStoreUnavailable("history_s3_get_failed") from exc
        return cast(BinaryIO, response["Body"])

    def verify(self, key: str, expected_sha256: str, expected_size: int | None = None) -> bool:
        try:
            with self.open_stream(key) as stream:
                actual_sha256, actual_size = _hash_stream(stream)
        except Exception:
            return False
        return actual_sha256 == expected_sha256 and (expected_size is None or actual_size == expected_size)

    def validate_key(self, key: str) -> None:
        self._validate_key(key)

    def iter_objects(self) -> Iterator[StoredArtifact]:
        prefix = f"{self.prefix}/sha256/" if self.prefix else "sha256/"
        continuation_token: str | None = None
        while True:
            request: dict[str, Any] = {"Bucket": self.bucket, "Prefix": prefix}
            if continuation_token is not None:
                request["ContinuationToken"] = continuation_token
            try:
                page = self.client.list_objects_v2(**request)
            except Exception as exc:
                raise ArtifactStoreUnavailable("history_s3_list_failed") from exc
            for item in page.get("Contents", []):
                key = str(item["Key"])
                self.validate_key(key)
                last_modified = item.get("LastModified")
                if not isinstance(last_modified, datetime):
                    raise ArtifactStoreUnavailable("history_s3_object_timestamp_missing")
                if last_modified.tzinfo is None:
                    last_modified = last_modified.replace(tzinfo=UTC)
                yield StoredArtifact(
                    key=key,
                    size_bytes=int(item["Size"]),
                    last_modified=last_modified.astimezone(UTC),
                )
            if not page.get("IsTruncated", False):
                return
            continuation_token = page.get("NextContinuationToken")
            if not continuation_token:
                raise ArtifactStoreUnavailable("history_s3_continuation_token_missing")

    def delete_object(self, key: str) -> None:
        self._validate_key(key)
        with tempfile.NamedTemporaryFile(prefix="history-s3-delete-", suffix=".sqlite3", delete=False) as temporary:
            inventory_path = Path(temporary.name)
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(inventory_path)
            connection.execute(
                "CREATE TABLE versions (sequence INTEGER PRIMARY KEY AUTOINCREMENT, version_id TEXT UNIQUE)"
            )
            connection.execute(
                "CREATE TABLE markers (key_marker TEXT NOT NULL, version_id_marker TEXT NOT NULL, "
                "PRIMARY KEY (key_marker, version_id_marker)) WITHOUT ROWID"
            )
            key_marker: str | None = None
            version_id_marker: str | None = None
            version_listing_unsupported = False
            while True:
                request: dict[str, Any] = {"Bucket": self.bucket, "Prefix": key}
                if key_marker is not None:
                    request["KeyMarker"] = key_marker
                if version_id_marker is not None:
                    request["VersionIdMarker"] = version_id_marker
                try:
                    page = self.client.list_object_versions(**request)
                except Exception as exc:
                    if (
                        key_marker is None
                        and version_id_marker is None
                        and _s3_version_listing_unsupported(exc)
                    ):
                        version_listing_unsupported = True
                        break
                    raise ArtifactStoreUnavailable("history_s3_list_versions_failed") from exc
                for collection in ("Versions", "DeleteMarkers"):
                    for item in page.get(collection, []):
                        if item.get("Key") != key:
                            continue
                        version_id = item.get("VersionId")
                        if not isinstance(version_id, str) or not version_id:
                            raise ArtifactStoreUnavailable("history_s3_version_id_missing")
                        connection.execute(
                            "INSERT OR IGNORE INTO versions (version_id) VALUES (?)", (version_id,)
                        )
                if not page.get("IsTruncated", False):
                    break
                next_key_marker = page.get("NextKeyMarker")
                next_version_id_marker = page.get("NextVersionIdMarker")
                if not isinstance(next_key_marker, str) or not next_key_marker:
                    raise ArtifactStoreUnavailable("history_s3_version_continuation_marker_missing")
                marker_values = (next_key_marker, next_version_id_marker or "")
                try:
                    connection.execute(
                        "INSERT INTO markers (key_marker, version_id_marker) VALUES (?, ?)",
                        marker_values,
                    )
                except sqlite3.IntegrityError as exc:
                    raise ArtifactStoreUnavailable("history_s3_version_marker_repeated") from exc
                key_marker = next_key_marker
                version_id_marker = next_version_id_marker
            if version_listing_unsupported:
                connection.close()
                connection = None
                inventory_path.unlink(missing_ok=True)
                self._delete_unversioned_object(key)
                return
            connection.commit()
        except Exception as exc:
            if connection is not None:
                connection.close()
            inventory_path.unlink(missing_ok=True)
            if isinstance(exc, ArtifactStoreUnavailable):
                raise
            raise ArtifactStoreUnavailable("history_s3_list_versions_failed") from exc
        try:
            assert connection is not None
            last_sequence = 0
            while True:
                rows = connection.execute(
                    "SELECT sequence, version_id FROM versions WHERE sequence > ? ORDER BY sequence LIMIT 1000",
                    (last_sequence,),
                ).fetchall()
                if not rows:
                    break
                batch = [{"Key": key, "VersionId": row[1]} for row in rows]
                try:
                    result = self.client.delete_objects(
                        Bucket=self.bucket,
                        Delete={"Objects": batch, "Quiet": True},
                    )
                except Exception as exc:
                    raise ArtifactStoreUnavailable("history_s3_delete_failed") from exc
                if result.get("Errors"):
                    raise ArtifactStoreUnavailable("history_s3_delete_failed")
                last_sequence = rows[-1][0]
        finally:
            if connection is not None:
                connection.close()
            inventory_path.unlink(missing_ok=True)

    def _delete_unversioned_object(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except Exception as exc:
            raise ArtifactStoreUnavailable("history_s3_delete_failed") from exc

        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
        except Exception as exc:
            if _s3_not_found(exc):
                return
            raise ArtifactStoreUnavailable("history_s3_delete_verification_failed") from exc
        raise ArtifactStoreUnavailable("history_s3_delete_verification_failed")
