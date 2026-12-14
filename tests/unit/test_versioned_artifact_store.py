from __future__ import annotations

import io
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.services.ingestion.versioned_artifact_store import (
    ArtifactStoreUnavailable,
    LocalVersionedArtifactStore,
    S3VersionedArtifactStore,
    StoredArtifact,
)


class _S3ClientError(RuntimeError):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.response = {
            "Error": {"Code": code},
            "ResponseMetadata": {"HTTPStatusCode": status},
        }


def test_local_store_rejects_a_symlinked_hash_directory_before_deleting_target(tmp_path: Path) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    reference = store.put_stream(io.BytesIO(b"referenced immutable object"))
    digest = reference.key.rsplit("/", 1)[-1]
    object_directory = store.root / "sha256" / digest[:2]
    alias_prefix = "00" if digest[:2] != "00" else "01"
    alias_directory = store.root / "sha256" / alias_prefix
    alias_directory.symlink_to(object_directory, target_is_directory=True)
    alias_key = f"sha256/{alias_prefix}/{digest}"

    with pytest.raises(ValueError, match="invalid_history_artifact_key"):
        store.delete_object(alias_key)
    with pytest.raises(ValueError, match="invalid_history_artifact_key"):
        list(store.iter_objects())

    assert store.verify(reference.key, reference.sha256, reference.size_bytes)


class _MemoryS3Client:
    def __init__(
        self,
        *,
        corrupt_upload: bool = False,
        fail_upload: bool = False,
        fail_readback: bool = False,
    ) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.metadata: dict[tuple[str, str], dict[str, str]] = {}
        self.put_count = 0
        self.head_count = 0
        self.corrupt_upload = corrupt_upload
        self.fail_upload = fail_upload
        self.fail_readback = fail_readback
        self.delete_count = 0

    def put_object(self, **kwargs: Any) -> None:
        self.put_count += 1
        if self.fail_upload:
            raise RuntimeError("simulated upload failure")
        body = kwargs["Body"].read()
        if self.corrupt_upload:
            body += b"corrupt"
        object_key = (kwargs["Bucket"], kwargs["Key"])
        self.objects[object_key] = body
        self.metadata[object_key] = kwargs.get("Metadata", {})

    def head_object(self, **kwargs: Any) -> dict[str, Any]:
        self.head_count += 1
        object_key = (kwargs["Bucket"], kwargs["Key"])
        body = self.objects.get(object_key)
        if body is None:
            raise _S3ClientError("NoSuchKey", 404)
        return {"ContentLength": len(body), "Metadata": self.metadata.get(object_key, {})}

    def get_object(self, **kwargs: Any) -> dict[str, io.BytesIO]:
        if self.fail_readback:
            raise RuntimeError("simulated readback failure")
        return {"Body": io.BytesIO(self.objects[(kwargs["Bucket"], kwargs["Key"])])}

    def delete_object(self, **kwargs: Any) -> None:
        self.delete_count += 1
        self.objects.pop((kwargs["Bucket"], kwargs["Key"]), None)


class _ConditionalMemoryS3Client(_MemoryS3Client):
    def __init__(self, *, reject_conditional: bool = False) -> None:
        super().__init__()
        self.reject_conditional = reject_conditional
        self.meta = SimpleNamespace(
            service_model=SimpleNamespace(
                operation_model=lambda _name: SimpleNamespace(
                    input_shape=SimpleNamespace(members={"IfNoneMatch": object()})
                )
            )
        )

    def put_object(self, **kwargs: Any) -> None:
        object_key = (kwargs["Bucket"], kwargs["Key"])
        if kwargs.get("IfNoneMatch") == "*" and self.reject_conditional:
            raise _S3ClientError("NotImplemented", 501)
        if kwargs.get("IfNoneMatch") == "*" and object_key in self.objects:
            raise _S3ClientError("PreconditionFailed", 412)
        super().put_object(**kwargs)


def test_s3_artifact_write_verifies_the_uploaded_bytes() -> None:
    client = _MemoryS3Client()
    store = S3VersionedArtifactStore(client, bucket="history", prefix="ingestion-history")

    reference = store.put_stream(io.BytesIO(b"immutable payload"), content_type="application/json")

    assert reference.sha256
    assert reference.size_bytes == len(b"immutable payload")
    assert store.verify(reference.key, reference.sha256, reference.size_bytes)
    assert reference.key.startswith("ingestion-history/sha256/")


def test_s3_artifact_write_reuses_existing_digest_key_with_head_fallback() -> None:
    client = _MemoryS3Client()
    store = S3VersionedArtifactStore(client, bucket="history")

    first = store.put_stream(io.BytesIO(b"same immutable payload"))
    second = store.put_stream(io.BytesIO(b"same immutable payload"))

    assert second == first
    assert client.put_count == 1
    assert client.head_count == 2


def test_s3_artifact_write_uses_conditional_put_to_reuse_existing_digest_key() -> None:
    client = _ConditionalMemoryS3Client()
    store = S3VersionedArtifactStore(client, bucket="history")

    first = store.put_stream(io.BytesIO(b"same immutable payload"))
    second = store.put_stream(io.BytesIO(b"same immutable payload"))

    assert second == first
    assert client.put_count == 1
    assert client.head_count == 0


def test_s3_artifact_write_falls_back_when_endpoint_rejects_conditional_put() -> None:
    client = _ConditionalMemoryS3Client(reject_conditional=True)
    store = S3VersionedArtifactStore(client, bucket="history")

    first = store.put_stream(io.BytesIO(b"same immutable payload"))
    second = store.put_stream(io.BytesIO(b"same immutable payload"))

    assert second == first
    assert client.put_count == 1
    assert client.head_count == 2


def test_s3_artifact_write_rejects_corruption_at_an_existing_digest_key() -> None:
    client = _MemoryS3Client()
    store = S3VersionedArtifactStore(client, bucket="history")
    reference = store.put_stream(io.BytesIO(b"immutable payload"))
    client.objects[("history", reference.key)] = b"corrupted payload"

    with pytest.raises(ArtifactStoreUnavailable, match="history_s3_existing_artifact_invalid"):
        store.put_stream(io.BytesIO(b"immutable payload"))

    assert client.put_count == 1


def test_s3_artifact_write_rejects_a_corrupt_uploaded_object() -> None:
    client = _MemoryS3Client(corrupt_upload=True)
    store = S3VersionedArtifactStore(client, bucket="history")

    with pytest.raises(ArtifactStoreUnavailable, match="history_s3_put_verification_failed"):
        store.put_stream(io.BytesIO(b"immutable payload"))


@pytest.mark.parametrize("damage", ["missing", "corrupted"])
def test_s3_verify_rejects_missing_or_corrupted_artifacts(damage: str) -> None:
    client = _MemoryS3Client()
    store = S3VersionedArtifactStore(client, bucket="history")
    reference = store.put_stream(io.BytesIO(b"immutable payload"))

    if damage == "missing":
        del client.objects[("history", reference.key)]
    else:
        client.objects[("history", reference.key)] = b"corrupted payload"

    assert not store.verify(reference.key, reference.sha256, reference.size_bytes)


def test_s3_artifact_write_surfaces_upload_failure() -> None:
    store = S3VersionedArtifactStore(_MemoryS3Client(fail_upload=True), bucket="history")

    with pytest.raises(ArtifactStoreUnavailable, match="history_s3_put_failed"):
        store.put_stream(io.BytesIO(b"immutable payload"))


def test_s3_artifact_write_surfaces_readback_failure() -> None:
    store = S3VersionedArtifactStore(_MemoryS3Client(fail_readback=True), bucket="history")

    with pytest.raises(ArtifactStoreUnavailable, match="history_s3_put_verification_failed"):
        store.put_stream(io.BytesIO(b"immutable payload"))


class _PaginatedMemoryS3Client(_MemoryS3Client):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[dict[str, Any]] = []
        self.version_requests: list[dict[str, Any]] = []
        self.deleted: list[tuple[str, str, str]] = []
        self.delete_batches: list[int] = []
        self.pages: dict[str | None, dict[str, Any]] = {}
        self.version_pages: dict[tuple[str | None, str | None], dict[str, Any]] = {}

    def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]:
        token = kwargs.get("ContinuationToken")
        self.requests.append(kwargs)
        return self.pages[token]

    def list_object_versions(self, **kwargs: Any) -> dict[str, Any]:
        markers = (kwargs.get("KeyMarker"), kwargs.get("VersionIdMarker"))
        self.version_requests.append(kwargs)
        return self.version_pages[markers]

    def delete_objects(self, **kwargs: Any) -> dict[str, Any]:
        self.delete_batches.append(len(kwargs["Delete"]["Objects"]))
        for item in kwargs["Delete"]["Objects"]:
            self.deleted.append((kwargs["Bucket"], item["Key"], item["VersionId"]))
        return {"Deleted": kwargs["Delete"]["Objects"]}


class _VersionListingUnsupportedClient(_MemoryS3Client):
    def list_object_versions(self, **kwargs: Any) -> dict[str, Any]:
        raise _S3ClientError("NotImplemented", 501)


class _VersionListingDeniedClient(_VersionListingUnsupportedClient):
    def list_object_versions(self, **kwargs: Any) -> dict[str, Any]:
        raise _S3ClientError("AccessDenied", 403)


def test_s3_inventory_and_version_deletion_follow_paginated_markers_and_exact_keys() -> None:
    client = _PaginatedMemoryS3Client()
    store = S3VersionedArtifactStore(client, bucket="history", prefix="ingestion-history")
    first = store.put_stream(io.BytesIO(b"first"))
    second = store.put_stream(io.BytesIO(b"second"))
    modified = datetime(2026, 12, 1, tzinfo=UTC)
    client.pages = {
        None: {
            "Contents": [{"Key": first.key, "Size": first.size_bytes, "LastModified": modified}],
            "IsTruncated": True,
            "NextContinuationToken": "page-2",
        },
        "page-2": {
            "Contents": [{"Key": second.key, "Size": second.size_bytes, "LastModified": modified}],
            "IsTruncated": False,
        },
    }
    client.version_pages = {
        (None, None): {
            "Versions": [
                {"Key": first.key, "VersionId": "v2"},
                {"Key": f"{first.key}/child", "VersionId": "unrelated"},
            ],
            "DeleteMarkers": [{"Key": first.key, "VersionId": "marker"}],
            "IsTruncated": True,
            "NextKeyMarker": first.key,
            "NextVersionIdMarker": "v2",
        },
        (first.key, "v2"): {
            "Versions": [{"Key": first.key, "VersionId": "v1"}],
            "DeleteMarkers": [],
            "IsTruncated": False,
        },
    }

    objects = list(store.iter_objects())

    assert objects == [
        StoredArtifact(first.key, first.size_bytes, modified),
        StoredArtifact(second.key, second.size_bytes, modified),
    ]
    assert len(client.requests) == 2
    assert client.requests[0]["Prefix"] == "ingestion-history/sha256/"
    assert client.requests[1]["ContinuationToken"] == "page-2"
    store.delete_object(first.key)
    assert client.version_requests[0]["Prefix"] == first.key
    assert client.version_requests[1]["VersionIdMarker"] == "v2"
    assert client.deleted == [
        ("history", first.key, "v2"),
        ("history", first.key, "marker"),
        ("history", first.key, "v1"),
    ]


def test_s3_version_deletion_spools_inventory_and_deletes_in_bounded_batches() -> None:
    client = _PaginatedMemoryS3Client()
    store = S3VersionedArtifactStore(client, bucket="history")
    reference = store.put_stream(io.BytesIO(b"immutable object"))
    versions = [
        {"Key": reference.key, "VersionId": f"v{index:04d}"}
        for index in range(1001)
    ]
    client.version_pages = {
        (None, None): {"Versions": versions, "DeleteMarkers": [], "IsTruncated": False}
    }

    store.delete_object(reference.key)

    assert client.delete_batches == [1000, 1]
    assert len(client.deleted) == 1001


def test_s3_version_deletion_finishes_inventory_before_deleting() -> None:
    client = _PaginatedMemoryS3Client()
    store = S3VersionedArtifactStore(client, bucket="history")
    reference = store.put_stream(io.BytesIO(b"immutable object"))
    client.version_pages = {
        (None, None): {
            "Versions": [{"Key": reference.key, "VersionId": "v1"}],
            "DeleteMarkers": [],
            "IsTruncated": True,
            "NextKeyMarker": reference.key,
            "NextVersionIdMarker": "v1",
        }
    }

    with pytest.raises(ArtifactStoreUnavailable, match="history_s3_list_versions_failed"):
        store.delete_object(reference.key)

    assert client.deleted == []


def test_s3_delete_falls_back_to_delete_object_when_version_listing_is_unsupported() -> None:
    client = _VersionListingUnsupportedClient()
    store = S3VersionedArtifactStore(client, bucket="history")
    reference = store.put_stream(io.BytesIO(b"unversioned object"))

    store.delete_object(reference.key)

    assert client.delete_count == 1
    assert not store.verify(reference.key, reference.sha256, reference.size_bytes)


def test_s3_delete_does_not_fall_back_on_version_listing_permission_errors() -> None:
    client = _VersionListingDeniedClient()
    store = S3VersionedArtifactStore(client, bucket="history")
    reference = store.put_stream(io.BytesIO(b"must remain"))

    with pytest.raises(ArtifactStoreUnavailable, match="history_s3_list_versions_failed"):
        store.delete_object(reference.key)

    assert client.delete_count == 0
    assert store.verify(reference.key, reference.sha256, reference.size_bytes)
