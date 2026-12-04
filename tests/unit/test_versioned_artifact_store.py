from __future__ import annotations

import hashlib
import io
from typing import Any

import pytest

from app.services.ingestion.versioned_artifact_store import (
    LocalVersionedArtifactStore,
    S3VersionedArtifactStore,
)


def test_local_store_writes_stream_to_immutable_content_address(tmp_path: Any) -> None:
    store = LocalVersionedArtifactStore(tmp_path)
    content = b'{"key":"company-1","value":"A"}\n'

    first = store.put_stream([content[:10], content[10:]], content_type="application/x-ndjson")
    second = store.put_stream(io.BytesIO(content), content_type="application/x-ndjson")

    assert first == second
    assert first.sha256 == hashlib.sha256(content).hexdigest()
    assert first.size_bytes == len(content)
    assert first.key == f"sha256/{first.sha256[:2]}/{first.sha256}"
    assert store.verify(first.key, first.sha256, first.size_bytes)
    assert not store.verify(first.key, "0" * 64)
    with store.open_stream(first.key) as stored:
        assert stored.read() == content


def test_local_store_rejects_paths_outside_content_address_space(tmp_path: Any) -> None:
    store = LocalVersionedArtifactStore(tmp_path)

    with pytest.raises(ValueError, match="invalid_history_artifact_key"):
        store.open_stream("../outside")


class _FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(self, **kwargs: Any) -> None:
        self.objects[(kwargs["Bucket"], kwargs["Key"])] = kwargs["Body"].read()

    def get_object(self, **kwargs: Any) -> dict[str, io.BytesIO]:
        return {"Body": io.BytesIO(self.objects[(kwargs["Bucket"], kwargs["Key"])])}


def test_s3_store_uses_injected_client_and_verifies_object_bytes() -> None:
    client = _FakeS3Client()
    store = S3VersionedArtifactStore(client, bucket="history", prefix="versions")
    content = b"snapshot\n"

    reference = store.put_stream([content], content_type="application/x-ndjson")

    assert reference.key == f"versions/sha256/{reference.sha256[:2]}/{reference.sha256}"
    assert reference.size_bytes == len(content)
    assert store.verify(reference.key, reference.sha256, reference.size_bytes)
    assert not store.verify(reference.key, reference.sha256, reference.size_bytes + 1)

    with store.open_stream(reference.key) as stored:
        assert stored.read() == content

    with pytest.raises(ValueError, match="invalid_history_artifact_key"):
        store.open_stream("unrelated/object")
