from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Protocol, cast


@dataclass(frozen=True)
class ArtifactReference:
    key: str
    sha256: str
    size_bytes: int
    content_type: str


class VersionedArtifactStore(Protocol):
    def put_stream(
        self,
        stream: BinaryIO | Iterable[bytes],
        *,
        content_type: str = "application/octet-stream",
    ) -> ArtifactReference: ...

    def open_stream(self, key: str) -> BinaryIO: ...

    def verify(self, key: str, expected_sha256: str, expected_size: int | None = None) -> bool: ...


class ArtifactStoreUnavailable(OSError):
    """Artifact storage cannot complete the requested operation."""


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


class LocalVersionedArtifactStore:
    """Immutable SHA-256 addressed artifacts stored below one persistent root."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.staging = self.root / ".staging"
        self.staging.mkdir(parents=True, exist_ok=True)

    def _path_for_key(self, key: str) -> Path:
        path = Path(key)
        if path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] != "sha256":
            raise ValueError("invalid_history_artifact_key")
        resolved = (self.root / path).resolve()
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
        if not key.startswith(expected_prefix) or not key[len(expected_prefix):].startswith("sha256/"):
            raise ValueError("invalid_history_artifact_key")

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
            try:
                self.client.put_object(
                    Bucket=self.bucket,
                    Key=key,
                    Body=temporary_file,
                    ContentType=content_type,
                    Metadata={"sha256": sha256, "size-bytes": str(size)},
                )
            except Exception as exc:
                raise ArtifactStoreUnavailable("history_s3_put_failed") from exc
        if not self.verify(key, sha256, size):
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
