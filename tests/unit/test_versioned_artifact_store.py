from __future__ import annotations

import io
from typing import Any

import pytest

from app.services.ingestion.versioned_artifact_store import (
    ArtifactStoreUnavailable,
    S3VersionedArtifactStore,
)


class _MemoryS3Client:
    def __init__(
        self,
        *,
        corrupt_upload: bool = False,
        fail_upload: bool = False,
        fail_readback: bool = False,
    ) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.corrupt_upload = corrupt_upload
        self.fail_upload = fail_upload
        self.fail_readback = fail_readback

    def put_object(self, **kwargs: Any) -> None:
        if self.fail_upload:
            raise RuntimeError("simulated upload failure")
        body = kwargs["Body"].read()
        if self.corrupt_upload:
            body += b"corrupt"
        self.objects[(kwargs["Bucket"], kwargs["Key"])] = body

    def get_object(self, **kwargs: Any) -> dict[str, io.BytesIO]:
        if self.fail_readback:
            raise RuntimeError("simulated readback failure")
        return {"Body": io.BytesIO(self.objects[(kwargs["Bucket"], kwargs["Key"])])}


def test_s3_artifact_write_verifies_the_uploaded_bytes() -> None:
    client = _MemoryS3Client()
    store = S3VersionedArtifactStore(client, bucket="history", prefix="ingestion-history")

    reference = store.put_stream(io.BytesIO(b"immutable payload"), content_type="application/json")

    assert reference.sha256
    assert reference.size_bytes == len(b"immutable payload")
    assert store.verify(reference.key, reference.sha256, reference.size_bytes)
    assert reference.key.startswith("ingestion-history/sha256/")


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
