from __future__ import annotations

import base64
import codecs
import csv
import gzip
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.ingestion import (
    IngestionHistoryHead,
    IngestionHistoryPackageHead,
    IngestionHistoryPackageMember,
    IngestionHistoryPackageMemberVersion,
    IngestionHistoryPackageObservation,
    IngestionHistoryPackageVersion,
    IngestionHistoryVersion,
    IngestionRun,
    SourceArtifactSnapshot,
)
from app.services.ingestion.history_artifact_gc import lock_history_artifact_publication
from app.services.ingestion.versioned_artifact_store import (
    ArtifactReference,
    ArtifactStoreUnavailable,
    LocalVersionedArtifactStore,
    S3VersionedArtifactStore,
    VersionedArtifactStore,
)

_CONTRACT_VERSION = "normalized-record-v1"
_DEFAULT_PAGE_SIZE = 100
_HISTORY_MANIFEST_FORMAT = "tucano-ingestion-history"
_HISTORY_MANIFEST_VERSION = 2
_PARTITION_PREFIX_LENGTH = 2
_PARTITION_DELTA_COMPACTION_COUNT = 8
_NORMALIZED_PROVENANCE_FIELDS = frozenset(
    {
        "arquivo_origem",
        "ano_origem",
        "linha_origem",
        "companhia_id",
        "hash_origem",
        "normalized_hash",
        "natural_key",
        "row_kind",
    }
)


def _as_utc(value: datetime) -> datetime:
    """Normalize SQL values from SQLite (naive) and PostgreSQL (aware) before ordering."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _canonical_json(value: Any) -> str:
    def normalize(item: Any) -> Any:
        if isinstance(item, dict):
            return {key: normalize(value) for key, value in item.items()}
        if isinstance(item, list):
            return [normalize(value) for value in item]
        if isinstance(item, tuple):
            return [normalize(value) for value in item]
        if isinstance(item, (set, frozenset)):
            normalized = [normalize(value) for value in item]
            return sorted(
                normalized,
                key=lambda value: json.dumps(
                    value,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ),
            )
        return item

    return json.dumps(normalize(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _history_value_projection(row: dict[str, Any], projection: str) -> dict[str, Any]:
    if projection != "normalized_values":
        return row
    return {key: value for key, value in row.items() if key not in _NORMALIZED_PROVENANCE_FIELDS}


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _scope_key(
    *,
    tipo_fonte: str,
    ano: int | None,
    arquivo_logico: str,
    membro: str,
    row_kind: str,
) -> str:
    value = _canonical_json([tipo_fonte, ano, arquivo_logico, membro, row_kind]).encode("utf-8")
    return _sha256(value)


def _cursor_encode(identity_hash: str, content_hash: str, occurrence: int) -> str:
    payload = f"{identity_hash}:{content_hash}:{occurrence}".encode("ascii")
    return payload.hex()


def _cursor_decode(cursor: str | None) -> tuple[str, str, int] | None:
    if not cursor:
        return None
    try:
        identity_hash, content_hash, occurrence = bytes.fromhex(cursor).decode("ascii").split(":", 2)
        return identity_hash, content_hash, int(occurrence)
    except (ValueError, UnicodeDecodeError):
        raise ValueError("cursor_historico_invalido") from None


def _page_context_cursor_encode(position: Any, *, context: dict[str, Any]) -> str:
    payload = _canonical_json({"version": 1, "context": _canonical_json(context), "position": position}).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _page_context_cursor_decode(cursor: str | None, *, context: dict[str, Any]) -> Any | None:
    if not cursor:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("cursor_historico_invalido") from None
    if payload.get("version") != 1 or payload.get("context") != _canonical_json(context):
        raise ValueError("cursor_historico_contexto_incompativel")
    if not isinstance(payload.get("position"), list):
        raise ValueError("cursor_historico_invalido")
    return payload["position"]


def _artifact_store() -> VersionedArtifactStore:
    settings = get_settings()
    if settings.ingestion_history_storage_backend == "s3":
        bucket = settings.ingestion_history_s3_bucket
        if not bucket:
            raise ArtifactStoreUnavailable("history_s3_bucket_unconfigured")
        try:
            import boto3

            client = boto3.client(
                "s3",
                endpoint_url=settings.ingestion_history_s3_endpoint_url or None,
                region_name=settings.ingestion_history_s3_region or None,
                aws_access_key_id=settings.ingestion_history_s3_access_key_id or None,
                aws_secret_access_key=settings.ingestion_history_s3_secret_access_key or None,
            )
            return S3VersionedArtifactStore(
                client,
                bucket=bucket,
                prefix=settings.ingestion_history_storage_prefix,
            )
        except ArtifactStoreUnavailable:
            raise
        except Exception as exc:
            raise ArtifactStoreUnavailable("history_s3_client_unavailable") from exc
    return LocalVersionedArtifactStore(
        str(Path(settings.storage_dir) / settings.ingestion_history_storage_prefix)
    )


def _history_enabled_for_source(tipo_fonte: str) -> bool:
    enabled_sources = getattr(get_settings(), "ingestion_history_enabled_source_set", None)
    return enabled_sources is None or tipo_fonte in enabled_sources


def _history_manifest(store: VersionedArtifactStore, version: IngestionHistoryVersion) -> dict[str, Any] | None:
    if not store.verify(version.manifest_key, version.manifest_sha256, version.manifest_size_bytes):
        raise OSError("history_artifact_checksum_invalid_or_missing")
    with store.open_stream(version.manifest_key) as stream:
        marker = stream.read(2)
    if marker == b"\x1f\x8b":
        return None
    with store.open_stream(version.manifest_key) as stream:
        try:
            manifest = json.loads(stream.read())
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise OSError("history_manifest_format_invalid") from exc
    if not isinstance(manifest, dict):
        raise OSError("history_manifest_format_invalid")
    if manifest.get("format") != _HISTORY_MANIFEST_FORMAT or manifest.get("version") != _HISTORY_MANIFEST_VERSION:
        raise OSError("history_manifest_version_unsupported")
    if not isinstance(manifest.get("partitions"), dict):
        raise OSError("history_manifest_partitions_invalid")
    return cast(dict[str, Any], manifest)


def _iter_gzip_jsonl(store: VersionedArtifactStore, layer: dict[str, Any]) -> Iterator[dict[str, Any]]:
    if not store.verify(layer["key"], layer["sha256"], int(layer["size_bytes"])):
        raise OSError("history_partition_checksum_invalid_or_missing")
    with store.open_stream(layer["key"]) as stream:
        with gzip.GzipFile(fileobj=stream, mode="rb") as compressed:
            for line in compressed:
                if line.strip():
                    try:
                        yield json.loads(line)
                    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                        raise OSError("history_partition_record_invalid") from exc


def _iter_partition_rows(store: VersionedArtifactStore, partition: dict[str, Any]) -> Iterator[dict[str, Any]]:
    layers = partition.get("layers")
    if not isinstance(layers, list) or not layers:
        raise OSError("history_partition_layers_invalid")
    if len(layers) == 1 and layers[0].get("kind") == "base":
        yield from _iter_gzip_jsonl(store, layers[0])
        return

    temp = tempfile.NamedTemporaryFile(prefix="tucano-history-partition-", suffix=".sqlite", delete=False)
    temp_path = Path(temp.name)
    temp.close()
    connection = sqlite3.connect(temp_path)
    try:
        connection.execute(
            "CREATE TABLE state (identity_hash TEXT NOT NULL, content_hash TEXT NOT NULL, "
            "occurrence INTEGER NOT NULL, natural_key TEXT NOT NULL, values_json TEXT NOT NULL, "
            "PRIMARY KEY (identity_hash, content_hash, occurrence))"
        )
        for layer in layers:
            for record in _iter_gzip_jsonl(store, layer):
                if layer.get("kind") == "base":
                    row = record
                    connection.execute(
                        "INSERT OR REPLACE INTO state VALUES (?, ?, ?, ?, ?)",
                        (
                            row["identity_hash"], row["content_hash"], int(row["occurrence"]),
                            _canonical_json(row["natural_key"]), _canonical_json(row["values"]),
                        ),
                    )
                elif layer.get("kind") == "delta":
                    op = record.get("op")
                    if op == "delete":
                        connection.execute(
                            "DELETE FROM state WHERE identity_hash=? AND content_hash=? AND occurrence=?",
                            (record["identity_hash"], record["content_hash"], int(record["occurrence"])),
                        )
                    elif op == "put":
                        row = record["row"]
                        connection.execute(
                            "INSERT OR REPLACE INTO state VALUES (?, ?, ?, ?, ?)",
                            (
                                row["identity_hash"], row["content_hash"], int(row["occurrence"]),
                                _canonical_json(row["natural_key"]), _canonical_json(row["values"]),
                            ),
                        )
                    else:
                        raise OSError("history_partition_delta_operation_invalid")
                else:
                    raise OSError("history_partition_layer_kind_invalid")
        connection.commit()
        cursor = connection.execute(
            "SELECT identity_hash, content_hash, occurrence, natural_key, values_json "
            "FROM state ORDER BY identity_hash, content_hash, occurrence"
        )
        for identity_hash, content_hash, occurrence, natural_key, values_json in cursor:
            yield {
                "identity_hash": identity_hash,
                "content_hash": content_hash,
                "occurrence": int(occurrence),
                "natural_key": json.loads(natural_key),
                "values": json.loads(values_json),
            }
    finally:
        connection.close()
        temp_path.unlink(missing_ok=True)


def _read_snapshot(store: VersionedArtifactStore, version: IngestionHistoryVersion) -> Iterator[dict[str, Any]]:
    manifest = _history_manifest(store, version)
    if manifest is None:
        with store.open_stream(version.manifest_key) as stream:
            with gzip.GzipFile(fileobj=stream, mode="rb") as compressed:
                for line in compressed:
                    if line.strip():
                        yield json.loads(line)
        return
    partitions = manifest["partitions"]
    for prefix in sorted(partitions):
        yield from _iter_partition_rows(store, partitions[prefix])


def _row_payload_from_storage(row: tuple[Any, ...]) -> dict[str, Any]:
    identity_hash, content_hash, occurrence, natural_key, values_json = row
    return {
        "identity_hash": identity_hash,
        "content_hash": content_hash,
        "occurrence": int(occurrence),
        "natural_key": json.loads(natural_key),
        "values": json.loads(values_json),
    }


def _iter_sqlite_partition(
    connection: sqlite3.Connection, table: str, prefix: str
) -> Iterator[dict[str, Any]]:
    if table not in {"rows", "previous"}:
        raise ValueError("invalid_history_staging_table")
    cursor = connection.execute(
        f"SELECT identity_hash, content_hash, occurrence, natural_key, values_json FROM {table} "
        "WHERE identity_hash >= ? AND identity_hash < ? ORDER BY identity_hash, content_hash, occurrence",
        (prefix, prefix + "g"),
    )
    for row in cursor:
        yield _row_payload_from_storage(row)


def _partition_summaries(connection: sqlite3.Connection, table: str) -> dict[str, dict[str, Any]]:
    if table not in {"rows", "previous"}:
        raise ValueError("invalid_history_staging_table")
    cursor = connection.execute(
        f"SELECT identity_hash, content_hash, occurrence, natural_key, values_json FROM {table} "
        "ORDER BY identity_hash, content_hash, occurrence"
    )
    summaries: dict[str, dict[str, Any]] = {}
    for row in cursor:
        payload = _row_payload_from_storage(row)
        prefix = payload["identity_hash"][:_PARTITION_PREFIX_LENGTH]
        summary = summaries.setdefault(
            prefix,
            {"digest": hashlib.sha256(), "row_count": 0, "min_identity_hash": payload["identity_hash"]},
        )
        summary["max_identity_hash"] = payload["identity_hash"]
        summary["digest"].update((_canonical_json(payload) + "\n").encode("utf-8"))
        summary["row_count"] += 1
    return {
        prefix: {
            "state_sha256": summary["digest"].hexdigest(),
            "row_count": summary["row_count"],
            "min_identity_hash": summary["min_identity_hash"],
            "max_identity_hash": summary["max_identity_hash"],
        }
        for prefix, summary in summaries.items()
    }


def _write_gzip_jsonl_layer(
    store: VersionedArtifactStore,
    *,
    kind: str,
    records: Iterable[dict[str, Any]],
) -> ArtifactReference:
    fd, temporary_name = tempfile.mkstemp(prefix="tucano-history-layer-", suffix=".jsonl.gz")
    temp_path = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as raw_file:
            with gzip.GzipFile(fileobj=raw_file, mode="wb", mtime=0) as compressed:
                for record in records:
                    compressed.write((_canonical_json(record) + "\n").encode("utf-8"))
            raw_file.flush()
            os.fsync(raw_file.fileno())
        with temp_path.open("rb") as stream:
            return store.put_stream(stream, content_type=f"application/x-tucano-history-{kind}+gzip")
    finally:
        temp_path.unlink(missing_ok=True)


def _layer_reference(kind: str, reference: ArtifactReference) -> dict[str, Any]:
    return {
        "kind": kind,
        "key": reference.key,
        "sha256": reference.sha256,
        "size_bytes": reference.size_bytes,
    }


def _package_scope_key(tipo_fonte: str, ano: int | None, arquivo_logico: str) -> str:
    payload = _canonical_json(["package", tipo_fonte, ano, arquivo_logico]).encode("utf-8")
    return _sha256(payload)


def _page_cursor(identity_hash: str, content_hash: str, occurrence: int) -> str:
    return _cursor_encode(identity_hash, content_hash, occurrence)


def _resolve_version(db: Session, version_id: str | uuid.UUID) -> IngestionHistoryVersion | None:
    try:
        parsed_id = version_id if isinstance(version_id, uuid.UUID) else uuid.UUID(version_id)
    except ValueError:
        return None
    return db.get(IngestionHistoryVersion, parsed_id)


def _public_version(version: IngestionHistoryVersion) -> dict[str, Any]:
    year_part = "" if version.ano is None else f":{version.ano}"
    return {
        "id": str(version.id),
        "tipo_fonte": version.tipo_fonte,
        "ano": version.ano,
        "file_id": f"{version.tipo_fonte}{year_part}:{version.arquivo_logico}",
        "arquivo_logico": version.arquivo_logico,
        "member_name": version.membro,
        "dataset": version.dataset,
        "row_kind": version.row_kind,
        "run_id": str(version.ingestion_run_id),
        "execucao_sincronizacao_id": (
            None if version.execucao_sincronizacao_id is None else str(version.execucao_sincronizacao_id)
        ),
        "parent_version_id": None if version.parent_version_id is None else str(version.parent_version_id),
        "sha256": version.source_sha256,
        "contract_version": version.contract_version,
        "identity_strategy": version.identity_strategy,
        "coverage": {
            "status": version.coverage_status,
            "complete": version.coverage_status == "complete",
            "reason": version.coverage_message,
        },
        "status": version.status,
        "is_base_snapshot": version.is_base_snapshot,
        "counts": {
            "records": version.row_count,
            "inserted": version.inserted_count,
            "removed": version.removed_count,
            "updated": version.updated_count,
            "unchanged": version.unchanged_count,
        },
        "captured_at": version.created_at,
    }


@dataclass(frozen=True)
class HistoryChange:
    change_type: str
    natural_key: dict[str, Any]
    identity_hash: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    fields: dict[str, dict[str, Any]]


@dataclass(frozen=True)
class HistoryPackageMemberInput:
    member_name: str
    sha256: str | None
    size_bytes: int | None
    header: list[str] | None
    status: str
    coverage_status: str
    history_version_ids: tuple[uuid.UUID, ...] = ()


def record_history_package(
    db: Session,
    *,
    run: IngestionRun,
    logical_file: str,
    source_sha256: str,
    members: Sequence[HistoryPackageMemberInput],
    complete: bool,
    coverage_message: str | None = None,
    contract_version: str = "package-inventory-v1",
) -> IngestionHistoryPackageVersion | None:
    """Publish the immutable package inventory and advance separate observed/current references."""
    if not _history_enabled_for_source(run.tipo_fonte):
        return None
    lock_history_artifact_publication(db)
    scope_key = _package_scope_key(run.tipo_fonte, run.ano, logical_file)
    if db.get_bind().dialect.name == "postgresql":
        lock_id = int(scope_key[:15], 16)
        db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": lock_id})

    existing_versions = db.scalars(
        select(IngestionHistoryPackageVersion)
        .where(
            IngestionHistoryPackageVersion.scope_key == scope_key,
            IngestionHistoryPackageVersion.ingestion_run_id == run.id,
        )
    ).all()

    ordered_members = sorted(members, key=lambda member: member.member_name)
    if len({member.member_name for member in ordered_members}) != len(ordered_members):
        raise ValueError("history_package_contains_duplicate_member_names")
    manifest_payload = {
        "format": "tucano-ingestion-package-inventory",
        "version": 1,
        "source": run.tipo_fonte,
        "year": run.ano,
        "logical_file": logical_file,
        "run_id": str(run.id),
        "source_sha256": source_sha256,
        "contract_version": contract_version,
        "coverage": "complete" if complete else "partial",
        "coverage_message": coverage_message,
        "members": [
            {
                "member_name": member.member_name,
                "sha256": member.sha256,
                "size_bytes": member.size_bytes,
                "header": member.header,
                "status": member.status,
                "coverage_status": member.coverage_status,
                "history_version_ids": sorted(str(version_id) for version_id in member.history_version_ids),
            }
            for member in ordered_members
        ],
    }
    manifest_bytes = _canonical_json(manifest_payload).encode("utf-8")
    manifest_sha256 = _sha256(manifest_bytes)
    same_capture = next(
        (
            item
            for item in existing_versions
            if item.source_sha256 == source_sha256
            and item.contract_version == contract_version
            and item.manifest_sha256 == manifest_sha256
        ),
        None,
    )
    existing_complete = next(
        (item for item in existing_versions if item.coverage_status == "complete"),
        None,
    )
    if complete and same_capture is not None and same_capture.coverage_status == "complete":
        return same_capture
    if not complete:
        if existing_complete is not None:
            return existing_complete
        if same_capture is not None and same_capture.coverage_status == "partial":
            return same_capture

    store = _artifact_store()
    reference = store.put_stream(
        io.BytesIO(manifest_bytes),
        content_type="application/vnd.tucano.ingestion-package+json",
    )
    head = db.scalar(
        select(IngestionHistoryPackageHead)
        .where(IngestionHistoryPackageHead.scope_key == scope_key)
        .with_for_update()
    )
    parent = None if head is None else db.get(IngestionHistoryPackageVersion, head.latest_version_id)
    parent_run = None if parent is None else db.get(IngestionRun, parent.ingestion_run_id)
    is_latest_complete = parent_run is None or _as_utc(run.started_at) >= _as_utc(parent_run.started_at)
    comparable_parent = parent if is_latest_complete else None
    complete_member_count = sum(1 for member in ordered_members if member.coverage_status == "complete")
    package_counts = {"added": 0, "removed": 0, "updated": 0, "unchanged": 0}
    if complete:
        if comparable_parent is None:
            package_counts["added"] = len(ordered_members)
        else:
            previous_members = db.scalars(
                select(IngestionHistoryPackageMember).where(
                    IngestionHistoryPackageMember.package_version_id == comparable_parent.id
                )
            ).all()
            previous_by_name = {member.member_name: member for member in previous_members}
            current_by_name = {member.member_name: member for member in ordered_members}
            package_counts["added"] = len(current_by_name.keys() - previous_by_name.keys())
            package_counts["removed"] = len(previous_by_name.keys() - current_by_name.keys())
            for member_name in current_by_name.keys() & previous_by_name.keys():
                current_member = current_by_name[member_name]
                previous_member = previous_by_name[member_name]
                if (
                    current_member.sha256 == previous_member.member_sha256
                    and current_member.header == previous_member.header
                    and current_member.status == previous_member.status
                    and current_member.coverage_status == previous_member.coverage_status
                ):
                    package_counts["unchanged"] += 1
                else:
                    package_counts["updated"] += 1
    version = IngestionHistoryPackageVersion(
        scope_key=scope_key,
        tipo_fonte=run.tipo_fonte,
        ano=run.ano,
        arquivo_logico=logical_file,
        ingestion_run_id=run.id,
        execucao_sincronizacao_id=run.execucao_sincronizacao_id,
        parent_version_id=None if comparable_parent is None else comparable_parent.id,
        source_sha256=source_sha256,
        contract_version=contract_version,
        coverage_status="complete" if complete else "partial",
        coverage_message=coverage_message,
        status="published" if complete else "partial",
        manifest_key=reference.key,
        manifest_sha256=reference.sha256,
        manifest_size_bytes=reference.size_bytes,
        member_count=len(ordered_members),
        complete_member_count=complete_member_count,
        added_member_count=package_counts["added"],
        removed_member_count=package_counts["removed"],
        updated_member_count=package_counts["updated"],
        unchanged_member_count=package_counts["unchanged"],
    )
    db.add(version)
    db.flush()
    package_members = [
        IngestionHistoryPackageMember(
            package_version_id=version.id,
            member_name=member.member_name,
            member_sha256=member.sha256,
            size_bytes=member.size_bytes,
            header=member.header,
            status=member.status,
            coverage_status=member.coverage_status,
        )
        for member in ordered_members
    ]
    db.add_all(package_members)
    db.flush()
    db.add_all(
        [
            IngestionHistoryPackageMemberVersion(
                package_member_id=package_member.id,
                history_version_id=history_version_id,
            )
            for package_member, member in zip(package_members, ordered_members, strict=True)
            for history_version_id in member.history_version_ids
        ]
    )

    observation = db.scalar(
        select(IngestionHistoryPackageObservation)
        .where(IngestionHistoryPackageObservation.scope_key == scope_key)
        .with_for_update()
    )
    observation_run = None if observation is None else db.get(IngestionRun, observation.ingestion_run_id)
    if observation is None and parent is not None:
        observation_run = parent_run
    is_latest_observation = (
        observation_run is None or run.started_at >= observation_run.started_at
    )
    if observation is None:
        observed_version = version if is_latest_observation else parent
        observed_run = run if is_latest_observation else parent_run
        assert observed_version is not None and observed_run is not None
        db.add(
            IngestionHistoryPackageObservation(
                scope_key=scope_key,
                observed_version_id=observed_version.id,
                ingestion_run_id=observed_run.id,
                source_sha256=observed_version.source_sha256,
            )
        )
    elif is_latest_observation:
        observation.observed_version_id = version.id
        observation.ingestion_run_id = run.id
        observation.source_sha256 = source_sha256
        observation.observed_at = func.now()

    if complete:
        if is_latest_complete:
            if head is None:
                db.add(
                    IngestionHistoryPackageHead(
                        scope_key=scope_key,
                        tipo_fonte=run.tipo_fonte,
                        ano=run.ano,
                        arquivo_logico=logical_file,
                        latest_version_id=version.id,
                    )
                )
            else:
                head.latest_version_id = version.id
    return version


def get_current_history_package(
    db: Session, *, tipo_fonte: str, ano: int | None, logical_file: str
) -> IngestionHistoryPackageVersion | None:
    scope_key = _package_scope_key(tipo_fonte, ano, logical_file)
    head = db.scalar(
        select(IngestionHistoryPackageHead).where(IngestionHistoryPackageHead.scope_key == scope_key)
    )
    return None if head is None else db.get(IngestionHistoryPackageVersion, head.latest_version_id)


def get_observed_history_package(
    db: Session, *, tipo_fonte: str, ano: int | None, logical_file: str
) -> IngestionHistoryPackageVersion | None:
    scope_key = _package_scope_key(tipo_fonte, ano, logical_file)
    observation = db.scalar(
        select(IngestionHistoryPackageObservation).where(
            IngestionHistoryPackageObservation.scope_key == scope_key
        )
    )
    return None if observation is None else db.get(
        IngestionHistoryPackageVersion, observation.observed_version_id
    )


def history_package_matches_source(
    db: Session,
    *,
    tipo_fonte: str,
    ano: int | None,
    logical_file: str,
    source_sha256: str,
) -> bool:
    """Return true only when the current complete package head represents these exact bytes."""
    version = get_current_history_package(
        db,
        tipo_fonte=tipo_fonte,
        ano=ano,
        logical_file=logical_file,
    )
    return (
        version is not None
        and version.coverage_status == "complete"
        and version.source_sha256 == source_sha256
    )


def list_history_package_members(
    db: Session, package_version_id: str | uuid.UUID
) -> list[dict[str, Any]]:
    try:
        parsed_id = package_version_id if isinstance(package_version_id, uuid.UUID) else uuid.UUID(package_version_id)
    except ValueError:
        raise ValueError("versao_pacote_invalida") from None
    package = db.get(IngestionHistoryPackageVersion, parsed_id)
    if package is None:
        raise ValueError("versao_pacote_nao_encontrada")
    rows = db.scalars(
        select(IngestionHistoryPackageMember)
        .where(IngestionHistoryPackageMember.package_version_id == parsed_id)
        .order_by(IngestionHistoryPackageMember.member_name)
    ).all()
    package_member_ids = [row.id for row in rows]
    links = db.execute(
        select(
            IngestionHistoryPackageMemberVersion.package_member_id,
            IngestionHistoryPackageMemberVersion.history_version_id,
        ).where(IngestionHistoryPackageMemberVersion.package_member_id.in_(package_member_ids))
    ).all() if package_member_ids else []
    versions_by_member: dict[uuid.UUID, list[str]] = {}
    for package_member_id, history_version_id in links:
        versions_by_member.setdefault(package_member_id, []).append(str(history_version_id))
    return [
        {
            "member_name": row.member_name,
            "sha256": row.member_sha256,
            "size_bytes": row.size_bytes,
            "header": row.header,
            "status": row.status,
            "coverage_status": row.coverage_status,
            "history_version_ids": sorted(versions_by_member.get(row.id, [])),
        }
        for row in rows
    ]


class HistoryWriter:
    """Stages normalized rows on disk and publishes an immutable member snapshot."""

    def __init__(
        self,
        db: Session,
        *,
        run: IngestionRun,
        member_name: str,
        row_kind: str,
        source_sha256: str,
        contract_version: str = _CONTRACT_VERSION,
        logical_file: str | None = None,
        dataset: str | None = None,
        natural_key_fn: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
    ) -> None:
        self.db = db
        self.run = run
        self._disabled = not _history_enabled_for_source(run.tipo_fonte)
        self.member_name = member_name
        self.row_kind = row_kind
        self.source_sha256 = source_sha256
        self.contract_version = contract_version
        self._temp_path: str | None = None
        if self._disabled:
            self._connection = sqlite3.connect(":memory:")
            return
        self.dataset = dataset or self._dataset_for_member()
        self.natural_key_fn = natural_key_fn
        from app.services.ingestion.source_registry import politica_historico_para_captura

        self.politica_historico = politica_historico_para_captura(
            fonte=run.tipo_fonte,
            row_kind=row_kind,
            member_name=member_name,
            ano=run.ano,
            dataset=self.dataset,
        )
        if self.politica_historico.origem == "unknown_member_fallback" and natural_key_fn is not None:
            self.politica_historico = replace(
                self.politica_historico,
                estrategia_identidade="natural_key",
                contrato_chave="adapter-provided-natural-key",
                politica_variantes="group_by_identity_without_positional_pairing",
                origem="adapter_contract",
            )
        self.identity_strategy: str | None = self.politica_historico.estrategia_identidade
        if self.politica_historico.origem != "unknown_member_fallback":
            has_natural_key = natural_key_fn is not None
            expects_natural_key = self.politica_historico.estrategia_identidade in {
                "natural_key",
                "natural_key_or_content_hash_multiset",
            }
            if has_natural_key != expects_natural_key:
                raise ValueError("history_adapter_identity_strategy_mismatches_source_registry")
            if (
                self.politica_historico.origem != "adapter_contract"
                and contract_version != self.politica_historico.versao_contrato
            ):
                raise ValueError("history_adapter_contract_version_mismatches_source_registry")
        self.logical_file = logical_file or self._logical_file_for_run()
        self.scope_key = _scope_key(
            tipo_fonte=run.tipo_fonte,
            ano=run.ano,
            arquivo_logico=self.logical_file,
            membro=member_name,
            row_kind=row_kind,
        )
        temporary_file = tempfile.NamedTemporaryFile(prefix="tucano-history-", suffix=".sqlite", delete=False)
        temporary_file.close()
        self._temp_path = temporary_file.name
        self._connection = sqlite3.connect(self._temp_path)
        self._connection.execute(
            "CREATE TABLE rows (identity_hash TEXT NOT NULL, content_hash TEXT NOT NULL, "
            "occurrence INTEGER NOT NULL, natural_key TEXT NOT NULL, values_json TEXT NOT NULL, "
            "PRIMARY KEY (identity_hash, content_hash, occurrence))"
        )
        self._connection.execute(
            "CREATE TABLE row_occurrences (identity_hash TEXT NOT NULL, content_hash TEXT NOT NULL, "
            "next_occurrence INTEGER NOT NULL, PRIMARY KEY (identity_hash, content_hash))"
        )

    def _logical_file_for_run(self) -> str:
        snapshot = self.db.scalar(
            select(SourceArtifactSnapshot).where(SourceArtifactSnapshot.ingestion_run_id == self.run.id)
        )
        filename = snapshot.source_filename if snapshot is not None else None
        if not filename:
            filename = self.member_name
        return filename

    def _dataset_for_member(self) -> str | None:
        from app.services.ingestion.source_registry import dataset_por_member_name

        dataset = dataset_por_member_name(self.run.tipo_fonte, self.member_name, self.run.ano or 0)
        return None if dataset is None else dataset.dataset

    def write_rows(
        self,
        rows: Iterable[dict[str, Any]],
        *,
        natural_key_fn: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
    ) -> int:
        if self._disabled:
            return 0
        written = 0
        batch: list[tuple[str, str, int, str, str]] = []
        for row in rows:
            projected_values = _history_value_projection(row, self.politica_historico.projecao_valores)
            values_json = _canonical_json(projected_values)
            content_hash = _sha256(values_json.encode("utf-8"))
            row_key_fn = natural_key_fn or self.natural_key_fn
            row_identity_strategy = self.politica_historico.estrategia_identidade
            if self.identity_strategy is None:
                self.identity_strategy = row_identity_strategy
            elif self.identity_strategy != row_identity_strategy:
                raise ValueError("identity_strategy_must_be_consistent_within_history_version")
            if row_identity_strategy == "natural_key_or_content_hash_multiset":
                if row_key_fn is None:
                    raise ValueError("hybrid_history_identity_requires_natural_key_adapter")
                natural_key = row_key_fn(row)
                if natural_key is None:
                    identity_kind = "content_hash_multiset"
                    natural_key = {"content_hash": content_hash}
                else:
                    identity_kind = "natural_key"
                identity_payload = {"identity_kind": identity_kind, "key": natural_key}
            else:
                natural_key = {"content_hash": content_hash} if row_key_fn is None else row_key_fn(row)
                if natural_key is None:
                    raise ValueError("natural_key_missing_for_registered_identity_strategy")
                identity_payload = natural_key
            natural_key_json = _canonical_json(natural_key)
            identity_hash = _sha256(_canonical_json(identity_payload).encode("utf-8"))
            occurrence = self._connection.execute(
                "INSERT INTO row_occurrences (identity_hash, content_hash, next_occurrence) "
                "VALUES (?, ?, 1) ON CONFLICT (identity_hash, content_hash) DO UPDATE "
                "SET next_occurrence = row_occurrences.next_occurrence + 1 "
                "RETURNING next_occurrence - 1",
                (identity_hash, content_hash),
            ).fetchone()[0]
            batch.append((identity_hash, content_hash, int(occurrence), natural_key_json, values_json))
            written += 1
            if len(batch) >= 1000:
                self._connection.executemany("INSERT INTO rows VALUES (?, ?, ?, ?, ?)", batch)
                self._connection.commit()
                batch.clear()
        if batch:
            self._connection.executemany("INSERT INTO rows VALUES (?, ?, ?, ?, ?)", batch)
            self._connection.commit()
        return written

    def finalize(
        self, *, complete: bool = True, coverage_message: str | None = None
    ) -> IngestionHistoryVersion | None:
        if self._disabled:
            return None
        lock_history_artifact_publication(self.db)
        if self.db.get_bind().dialect.name == "postgresql":
            lock_id = int(self.scope_key[:15], 16)
            self.db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": lock_id})
        head = self.db.scalar(
            select(IngestionHistoryHead).where(IngestionHistoryHead.scope_key == self.scope_key).with_for_update()
        )
        parent = None
        if head is not None:
            parent = self.db.get(IngestionHistoryVersion, head.latest_version_id)
        parent_run = None if parent is None else self.db.get(IngestionRun, parent.ingestion_run_id)
        is_latest_complete = parent_run is None or _as_utc(self.run.started_at) >= _as_utc(parent_run.started_at)
        row_count = int(self._connection.execute("SELECT COUNT(*) FROM rows").fetchone()[0])
        if complete and row_count == 0 and self.politica_historico.politica_arquivo_vazio == "partial":
            complete = False
            coverage_message = coverage_message or "empty_snapshot_not_authorized_by_source_contract"
        identity_strategy = self.identity_strategy or "content_hash_multiset"
        existing_versions = self.db.scalars(
            select(IngestionHistoryVersion)
            .where(
                IngestionHistoryVersion.scope_key == self.scope_key,
                IngestionHistoryVersion.ingestion_run_id == self.run.id,
            )
        ).all()
        same_capture = next(
            (
                item
                for item in existing_versions
                if item.source_sha256 == self.source_sha256
                and item.contract_version == self.contract_version
                and item.identity_strategy == identity_strategy
                and item.row_count == row_count
                and item.coverage_message == coverage_message
            ),
            None,
        )
        existing_complete = next(
            (item for item in existing_versions if item.coverage_status == "complete"),
            None,
        )
        if complete and same_capture is not None and same_capture.coverage_status == "complete":
            return same_capture
        if not complete:
            if existing_complete is not None:
                return existing_complete
            if same_capture is not None and same_capture.coverage_status == "partial":
                return same_capture

        store = _artifact_store()
        comparable_parent = parent if is_latest_complete else None
        if parent is not None and (
            parent.contract_version != self.contract_version or parent.identity_strategy != identity_strategy
        ):
            comparable_parent = None
        if not complete:
            comparable_parent = None
        reference, counts = self._publish_partitioned_snapshot(store, comparable_parent, complete=complete)
        version = IngestionHistoryVersion(
            scope_key=self.scope_key,
            tipo_fonte=self.run.tipo_fonte,
            ano=self.run.ano,
            arquivo_logico=self.logical_file,
            membro=self.member_name,
            dataset=self.dataset,
            row_kind=self.row_kind,
            ingestion_run_id=self.run.id,
            execucao_sincronizacao_id=self.run.execucao_sincronizacao_id,
            parent_version_id=(
                None if parent is None or not is_latest_complete else parent.id
            ),
            source_sha256=self.source_sha256,
            contract_version=self.contract_version,
            identity_strategy=identity_strategy,
            is_base_snapshot=comparable_parent is None,
            coverage_status="complete" if complete else "partial",
            coverage_message=coverage_message,
            status="published" if complete else "partial",
            manifest_key=reference.key,
            manifest_sha256=reference.sha256,
            manifest_size_bytes=reference.size_bytes,
            row_count=row_count,
            inserted_count=counts["inserted"],
            removed_count=counts["removed"],
            updated_count=counts["updated"],
            unchanged_count=counts["unchanged"],
        )
        self.db.add(version)
        self.db.flush()
        if complete and is_latest_complete:
            if head is None:
                head = IngestionHistoryHead(
                    scope_key=self.scope_key,
                    tipo_fonte=self.run.tipo_fonte,
                    ano=self.run.ano,
                    arquivo_logico=self.logical_file,
                    membro=self.member_name,
                    row_kind=self.row_kind,
                    latest_version_id=version.id,
                )
                self.db.add(head)
            else:
                head.latest_version_id = version.id
        return version

    def _ensure_previous_table(self) -> None:
        self._connection.execute(
            "CREATE TABLE IF NOT EXISTS previous (identity_hash TEXT NOT NULL, content_hash TEXT NOT NULL, "
            "occurrence INTEGER NOT NULL, natural_key TEXT NOT NULL, values_json TEXT NOT NULL, "
            "PRIMARY KEY (identity_hash, content_hash, occurrence))"
        )

    def _parent_partitions(
        self, parent: IngestionHistoryVersion, store: VersionedArtifactStore
    ) -> dict[str, dict[str, Any]]:
        manifest = _history_manifest(store, parent)
        if manifest is not None:
            return cast(dict[str, dict[str, Any]], manifest["partitions"])

        self._ensure_previous_table()
        self._connection.execute("DELETE FROM previous")
        batch: list[tuple[str, str, int, str, str]] = []
        for row in _read_snapshot(store, parent):
            batch.append(
                (
                    row["identity_hash"],
                    row["content_hash"],
                    int(row["occurrence"]),
                    _canonical_json(row["natural_key"]),
                    _canonical_json(row["values"]),
                )
            )
            if len(batch) >= 1000:
                self._connection.executemany("INSERT INTO previous VALUES (?, ?, ?, ?, ?)", batch)
                batch.clear()
        if batch:
            self._connection.executemany("INSERT INTO previous VALUES (?, ?, ?, ?, ?)", batch)
        self._connection.commit()

        summaries = _partition_summaries(self._connection, "previous")
        partitions: dict[str, dict[str, Any]] = {}
        for prefix, summary in summaries.items():
            reference = _write_gzip_jsonl_layer(
                store,
                kind="base",
                records=_iter_sqlite_partition(self._connection, "previous", prefix),
            )
            partitions[prefix] = self._partition_descriptor(summary, _layer_reference("base", reference))
        return partitions

    def _partition_descriptor(self, summary: dict[str, Any], layer: dict[str, Any]) -> dict[str, Any]:
        return {
            "state_sha256": summary["state_sha256"],
            "row_count": int(summary["row_count"]),
            "min_identity_hash": summary["min_identity_hash"],
            "max_identity_hash": summary["max_identity_hash"],
            "base_size_bytes": int(layer["size_bytes"]),
            "accumulated_delta_size_bytes": 0,
            "delta_count": 0,
            "layers": [layer],
        }

    def _load_parent_partition(
        self, store: VersionedArtifactStore, partition: dict[str, Any], prefix: str
    ) -> None:
        self._ensure_previous_table()
        self._connection.execute("DELETE FROM previous")
        batch: list[tuple[str, str, int, str, str]] = []
        for row in _iter_partition_rows(store, partition):
            if row["identity_hash"][:_PARTITION_PREFIX_LENGTH] != prefix:
                raise OSError("history_partition_key_prefix_mismatch")
            batch.append(
                (
                    row["identity_hash"],
                    row["content_hash"],
                    int(row["occurrence"]),
                    _canonical_json(row["natural_key"]),
                    _canonical_json(row["values"]),
                )
            )
            if len(batch) >= 1000:
                self._connection.executemany("INSERT INTO previous VALUES (?, ?, ?, ?, ?)", batch)
                batch.clear()
        if batch:
            self._connection.executemany("INSERT INTO previous VALUES (?, ?, ?, ?, ?)", batch)
        self._connection.commit()

    def _compare_partition(self, prefix: str) -> dict[str, int]:
        row = self._connection.execute(
            """
            WITH content_counts AS (
                SELECT identity_hash, content_hash, SUM(current_count) AS current_count,
                       SUM(previous_count) AS previous_count
                FROM (
                    SELECT identity_hash, content_hash, COUNT(*) AS current_count, 0 AS previous_count
                    FROM rows
                    WHERE identity_hash >= ? AND identity_hash < ?
                    GROUP BY identity_hash, content_hash
                    UNION ALL
                    SELECT identity_hash, content_hash, 0 AS current_count, COUNT(*) AS previous_count
                    FROM previous
                    WHERE identity_hash >= ? AND identity_hash < ?
                    GROUP BY identity_hash, content_hash
                ) AS combined
                GROUP BY identity_hash, content_hash
            ), identity_counts AS (
                SELECT identity_hash,
                       SUM(current_count) AS current_total,
                       SUM(previous_count) AS previous_total,
                       SUM(MIN(current_count, previous_count)) AS unchanged_total
                FROM content_counts
                GROUP BY identity_hash
            ), deltas AS (
                SELECT current_total - unchanged_total AS current_unmatched,
                       previous_total - unchanged_total AS previous_unmatched,
                       unchanged_total
                FROM identity_counts
            )
            SELECT
                COALESCE(SUM(current_unmatched - MIN(current_unmatched, previous_unmatched)), 0),
                COALESCE(SUM(previous_unmatched - MIN(current_unmatched, previous_unmatched)), 0),
                COALESCE(SUM(MIN(current_unmatched, previous_unmatched)), 0),
                COALESCE(SUM(unchanged_total), 0)
            FROM deltas
            """,
            (prefix, prefix + "g", prefix, prefix + "g"),
        ).fetchone()
        return {"inserted": int(row[0]), "removed": int(row[1]), "updated": int(row[2]), "unchanged": int(row[3])}

    def _delta_records(self, prefix: str) -> Iterator[dict[str, Any]]:
        current_rows = iter(_iter_sqlite_partition(self._connection, "rows", prefix))
        previous_rows = iter(_iter_sqlite_partition(self._connection, "previous", prefix))
        current = next(current_rows, None)
        previous = next(previous_rows, None)

        def key(row: dict[str, Any]) -> tuple[str, str, int]:
            return row["identity_hash"], row["content_hash"], int(row["occurrence"])

        while current is not None or previous is not None:
            if previous is None or (current is not None and key(current) < key(previous)):
                assert current is not None
                yield {"op": "put", "row": current}
                current = next(current_rows, None)
            elif current is None or key(previous) < key(current):
                assert previous is not None
                yield {
                    "op": "delete",
                    "identity_hash": previous["identity_hash"],
                    "content_hash": previous["content_hash"],
                    "occurrence": int(previous["occurrence"]),
                }
                previous = next(previous_rows, None)
            else:
                current = next(current_rows, None)
                previous = next(previous_rows, None)

    def _publish_partitioned_snapshot(
        self,
        store: VersionedArtifactStore,
        parent: IngestionHistoryVersion | None,
        *,
        complete: bool,
    ) -> tuple[ArtifactReference, dict[str, int]]:
        current_summaries = _partition_summaries(self._connection, "rows")
        previous_partitions = {} if parent is None else self._parent_partitions(parent, store)
        new_partitions: dict[str, dict[str, Any]] = {}
        counts = {"inserted": 0, "removed": 0, "updated": 0, "unchanged": 0}

        for prefix in sorted(set(current_summaries) | set(previous_partitions)):
            current_summary = current_summaries.get(prefix)
            previous_partition = previous_partitions.get(prefix)
            if current_summary is None:
                if complete and previous_partition is not None:
                    counts["removed"] += int(previous_partition["row_count"])
                continue

            if previous_partition is None:
                reference = _write_gzip_jsonl_layer(
                    store,
                    kind="base",
                    records=_iter_sqlite_partition(self._connection, "rows", prefix),
                )
                new_partitions[prefix] = self._partition_descriptor(
                    current_summary, _layer_reference("base", reference)
                )
                if complete:
                    counts["inserted"] += int(current_summary["row_count"])
                continue

            if current_summary["state_sha256"] == previous_partition["state_sha256"]:
                new_partitions[prefix] = previous_partition
                if complete:
                    counts["unchanged"] += int(current_summary["row_count"])
                continue

            self._load_parent_partition(store, previous_partition, prefix)
            if complete:
                partition_counts = self._compare_partition(prefix)
                for count_key, value in partition_counts.items():
                    counts[count_key] += value

            delta_reference = _write_gzip_jsonl_layer(
                store,
                kind="delta",
                records=self._delta_records(prefix),
            )
            previous_layers = list(previous_partition["layers"])
            delta_count = int(previous_partition.get("delta_count", max(len(previous_layers) - 1, 0))) + 1
            accumulated_delta_size = (
                int(previous_partition.get("accumulated_delta_size_bytes", 0)) + delta_reference.size_bytes
            )
            base_size = int(previous_partition["base_size_bytes"])
            compact = (
                delta_count >= _PARTITION_DELTA_COMPACTION_COUNT
                or accumulated_delta_size * 2 >= base_size
            )
            if compact:
                base_reference = _write_gzip_jsonl_layer(
                    store,
                    kind="base",
                    records=_iter_sqlite_partition(self._connection, "rows", prefix),
                )
                new_partitions[prefix] = self._partition_descriptor(
                    current_summary, _layer_reference("base", base_reference)
                )
            else:
                new_partitions[prefix] = {
                    "state_sha256": current_summary["state_sha256"],
                    "row_count": int(current_summary["row_count"]),
                    "min_identity_hash": current_summary["min_identity_hash"],
                    "max_identity_hash": current_summary["max_identity_hash"],
                    "base_size_bytes": base_size,
                    "accumulated_delta_size_bytes": accumulated_delta_size,
                    "delta_count": delta_count,
                    "layers": previous_layers + [_layer_reference("delta", delta_reference)],
                }

        if not complete:
            counts = {"inserted": 0, "removed": 0, "updated": 0, "unchanged": 0}
        manifest = {
            "format": _HISTORY_MANIFEST_FORMAT,
            "version": _HISTORY_MANIFEST_VERSION,
            "partition_prefix_length": _PARTITION_PREFIX_LENGTH,
            "partitions": new_partitions,
        }
        payload = _canonical_json(manifest).encode("utf-8")
        reference = store.put_stream(
            io.BytesIO(payload), content_type="application/vnd.tucano.ingestion-history-index+json"
        )
        return reference, counts

    def close(self) -> None:
        self._connection.close()
        if self._temp_path is not None:
            try:
                os.unlink(self._temp_path)
            except FileNotFoundError:
                pass

    def __enter__(self) -> HistoryWriter:
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()


def list_history_versions(
    db: Session,
    *,
    file_id: str | None = None,
    run_id: str | uuid.UUID | None = None,
    sha256: str | None = None,
    cursor: str | None = None,
    limit: int = _DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    query = select(IngestionHistoryVersion).order_by(
        IngestionHistoryVersion.created_at.desc(), IngestionHistoryVersion.id.desc()
    )
    if run_id:
        try:
            parsed_run_id = run_id if isinstance(run_id, uuid.UUID) else uuid.UUID(run_id)
            query = query.where(IngestionHistoryVersion.ingestion_run_id == parsed_run_id)
        except ValueError:
            raise ValueError("run_id_invalido") from None
    if sha256:
        query = query.where(IngestionHistoryVersion.source_sha256 == sha256)
    if file_id:
        parts = file_id.split(":", 2)
        if len(parts) == 3 and parts[1].isdigit():
            source, year, logical_file = parts[0], int(parts[1]), parts[2]
            query = query.where(
                IngestionHistoryVersion.tipo_fonte == source,
                IngestionHistoryVersion.ano == year,
                IngestionHistoryVersion.arquivo_logico == logical_file,
            )
        elif len(parts) == 2:
            source, logical_file = parts
            query = query.where(
                IngestionHistoryVersion.tipo_fonte == source,
                IngestionHistoryVersion.ano.is_(None),
                IngestionHistoryVersion.arquivo_logico == logical_file,
            )
        else:
            raise ValueError("file_id_invalido")
    count_query = select(func.count()).select_from(query.order_by(None).subquery())
    total = int(db.scalar(count_query) or 0)
    if cursor:
        position = _page_context_cursor_decode(
            cursor,
            context={
                "kind": "versions",
                "file_id": file_id,
                "run_id": run_id,
                "sha256": sha256,
            },
        )
        if not isinstance(position, list) or len(position) != 2:
            raise ValueError("cursor_historico_invalido")
        try:
            created_at = datetime.fromisoformat(str(position[0]))
            version_id = uuid.UUID(str(position[1]))
        except ValueError:
            raise ValueError("cursor_historico_invalido") from None
        from sqlalchemy import or_

        query = query.where(
            or_(
                IngestionHistoryVersion.created_at < created_at,
                (IngestionHistoryVersion.created_at == created_at) & (IngestionHistoryVersion.id < version_id),
            )
        )
    versions = db.scalars(query.limit(min(max(limit, 1), 500) + 1)).all()
    has_more = len(versions) > min(max(limit, 1), 500)
    versions = versions[: min(max(limit, 1), 500)]
    next_cursor = None
    if has_more and versions:
        last = versions[-1]
        next_cursor = _page_context_cursor_encode(
            [last.created_at.isoformat(), str(last.id)],
            context={
                "kind": "versions",
                "file_id": file_id,
                "run_id": run_id,
                "sha256": sha256,
            },
        )
    return {"items": [_public_version(item) for item in versions], "next_cursor": next_cursor, "total": total}


def get_history_version(db: Session, version_id: str) -> dict[str, Any] | None:
    version = _resolve_version(db, version_id)
    return None if version is None else _public_version(version)


def has_complete_member_history(
    db: Session,
    *,
    tipo_fonte: str,
    ano: int | None,
    member_names: Iterable[str],
    row_kind: str | None = None,
) -> bool:
    expected = set(member_names)
    if not expected:
        return True
    query = select(IngestionHistoryVersion.membro).where(
        IngestionHistoryVersion.tipo_fonte == tipo_fonte,
        IngestionHistoryVersion.ano == ano,
        IngestionHistoryVersion.membro.in_(expected),
        IngestionHistoryVersion.coverage_status == "complete",
    )
    if row_kind is not None:
        query = query.where(IngestionHistoryVersion.row_kind == row_kind)
    captured = set(db.scalars(query.distinct()).all())
    return expected.issubset(captured)


def _version_records(
    store: VersionedArtifactStore, version: IngestionHistoryVersion
) -> Iterator[dict[str, Any]]:
    yield from _read_snapshot(store, version)


def _iter_records_after(
    store: VersionedArtifactStore,
    version: IngestionHistoryVersion,
    *,
    after: tuple[str, str, int] | None,
    key_filter: dict[str, Any] | None,
) -> Iterator[dict[str, Any]]:
    manifest = _history_manifest(store, version)
    if manifest is None:
        candidates = _version_records(store, version)
    else:
        partitions = manifest["partitions"]
        after_prefix = None if after is None else after[0][:_PARTITION_PREFIX_LENGTH]
        key_identity = None
        if key_filter is not None:
            if version.identity_strategy == "natural_key_or_content_hash_multiset":
                if "content_hash" in key_filter:
                    key_payload = {"identity_kind": "content_hash_multiset", "key": key_filter}
                else:
                    key_payload = {"identity_kind": "natural_key", "key": key_filter}
                key_identity = _sha256(_canonical_json(key_payload).encode("utf-8"))
            else:
                key_identity = _sha256(_canonical_json(key_filter).encode("utf-8"))
        prefixes = sorted(partitions)
        if after_prefix is not None:
            assert after is not None
            after_identity = after[0]
            prefixes = [
                prefix
                for prefix in prefixes
                if prefix >= after_prefix
                and (
                    prefix != after_prefix
                    or partitions[prefix].get("max_identity_hash", after_identity) > after_identity
                )
            ]
        if key_identity is not None:
            key_prefix = key_identity[:_PARTITION_PREFIX_LENGTH]
            prefixes = [prefix for prefix in prefixes if prefix == key_prefix]
        candidates = (
            row
            for prefix in prefixes
            for row in _iter_partition_rows(store, partitions[prefix])
        )
    for row in candidates:
        sort_key = (row["identity_hash"], row["content_hash"], int(row["occurrence"]))
        if after is not None and sort_key <= after:
            continue
        if key_filter is not None and row["natural_key"] != key_filter:
            continue
        yield row


def _iter_changed_version_rows(
    store: VersionedArtifactStore,
    primary: IngestionHistoryVersion,
    other: IngestionHistoryVersion,
    *,
    after_identity: str | None,
) -> tuple[Iterator[dict[str, Any]], Iterator[dict[str, Any]]]:
    primary_manifest = _history_manifest(store, primary)
    other_manifest = _history_manifest(store, other)
    if primary_manifest is None or other_manifest is None:
        return _version_records(store, primary), _version_records(store, other)

    primary_parts = primary_manifest["partitions"]
    other_parts = other_manifest["partitions"]
    first_prefix = None if after_identity is None else after_identity[:_PARTITION_PREFIX_LENGTH]
    selected: list[tuple[str, dict[str, Any] | None, dict[str, Any] | None]] = []
    for prefix in sorted(set(primary_parts) | set(other_parts)):
        if first_prefix is not None and prefix < first_prefix:
            continue
        primary_partition = primary_parts.get(prefix)
        other_partition = other_parts.get(prefix)
        if (
            primary_partition is not None
            and other_partition is not None
            and primary_partition["state_sha256"] == other_partition["state_sha256"]
        ):
            continue
        if after_identity is not None:
            max_identity_hashes = [
                partition.get("max_identity_hash")
                for partition in (primary_partition, other_partition)
                if partition is not None
            ]
            if max_identity_hashes and all(value is not None for value in max_identity_hashes):
                if max(max_identity_hashes) <= after_identity:
                    continue
        selected.append((prefix, primary_partition, other_partition))

    def iter_selected(which: int) -> Iterator[dict[str, Any]]:
        for _prefix, primary_partition, other_partition in selected:
            partition = primary_partition if which == 0 else other_partition
            if partition is not None:
                yield from _iter_partition_rows(store, partition)

    return iter_selected(0), iter_selected(1)


def iter_history_records(
    db: Session,
    version_id: str,
    member_name: str,
    cursor: str | None = None,
    limit: int = _DEFAULT_PAGE_SIZE,
    key_filter: dict[str, Any] | None = None,
) -> dict[str, Any]:
    version = _resolve_version(db, version_id)
    if version is None or version.membro != member_name:
        return {"items": [], "next_cursor": None, "total": 0}
    context = {
        "kind": "records",
        "version_id": str(version.id),
        "member": member_name,
        "key_filter": key_filter,
    }
    position = _page_context_cursor_decode(cursor, context=context)
    if position is not None and len(position) != 3:
        raise ValueError("cursor_historico_invalido")
    after = None if position is None else (str(position[0]), str(position[1]), int(position[2]))
    store = _artifact_store()
    items: list[dict[str, Any]] = []
    has_more = False
    for row in _iter_records_after(store, version, after=after, key_filter=key_filter):
        if len(items) >= min(max(limit, 1), 500):
            has_more = True
            break
        items.append(row)
    next_cursor = None
    if has_more and items:
        last = items[-1]
        next_cursor = _page_context_cursor_encode(
            [last["identity_hash"], last["content_hash"], int(last["occurrence"])],
            context=context,
        )
    return {"items": items, "next_cursor": next_cursor, "total": version.row_count if not key_filter else None}


def _field_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    fields: dict[str, dict[str, Any]] = {}
    for key in sorted(set(before) | set(after)):
        before_present = key in before
        after_present = key in after
        before_value = before[key] if before_present else None
        after_value = after[key] if after_present else None
        if not before_present or not after_present:
            fields[key] = {
                "before": before_value if before_present else {"$missing": True},
                "after": after_value if after_present else {"$missing": True},
            }
        elif isinstance(before_value, dict) and isinstance(after_value, dict):
            nested = _field_diff(before_value, after_value)
            fields.update({f"{key}.{path}": value for path, value in nested.items()})
        elif before_value != after_value:
            fields[key] = {"before": before_value, "after": after_value}
    return fields


def _group_by_identity(rows: Iterator[dict[str, Any]]) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    current_identity: str | None = None
    group: list[dict[str, Any]] = []
    for row in rows:
        identity = row["identity_hash"]
        if current_identity is not None and current_identity != identity:
            yield current_identity, group
            group = []
        current_identity = identity
        group.append(row)
    if current_identity is not None:
        yield current_identity, group


def _uses_content_occurrence_identity(rows: list[dict[str, Any]], strategy: str) -> bool:
    if strategy == "content_hash_multiset":
        return True
    if strategy != "natural_key_or_content_hash_multiset" or not rows:
        return False
    return all(row["natural_key"] == {"content_hash": row["content_hash"]} for row in rows)


def iter_history_changes(
    db: Session,
    version_id: str,
    member_name: str,
    base_version_id: str | None = None,
    cursor: str | None = None,
    limit: int = _DEFAULT_PAGE_SIZE,
    change_type: str | None = None,
    key_filter: dict[str, Any] | None = None,
) -> dict[str, Any]:
    version = _resolve_version(db, version_id)
    if version is None or version.membro != member_name:
        return {"items": [], "next_cursor": None, "total": 0}
    if base_version_id is None:
        if version.parent_version_id is None or version.is_base_snapshot:
            raise ValueError("base_historica_ausente")
        base = db.get(IngestionHistoryVersion, version.parent_version_id)
    else:
        base = _resolve_version(db, base_version_id)
    if base is None:
        raise ValueError("versao_base_nao_encontrada")
    if base.scope_key != version.scope_key:
        raise ValueError("versoes_incompativeis")
    ancestor_id = version.parent_version_id
    ancestors: set[uuid.UUID] = set()
    while ancestor_id is not None and ancestor_id not in ancestors:
        if ancestor_id == base.id:
            break
        ancestors.add(ancestor_id)
        ancestor = db.get(IngestionHistoryVersion, ancestor_id)
        ancestor_id = None if ancestor is None else ancestor.parent_version_id
    if ancestor_id != base.id:
        raise ValueError("versoes_incompativeis")
    if base.contract_version != version.contract_version:
        raise ValueError("contratos_de_comparacao_incompativeis")
    if base.identity_strategy != version.identity_strategy:
        raise ValueError("estrategias_de_identidade_incompativeis")
    if version.coverage_status != "complete" or base.coverage_status != "complete":
        raise ValueError("cobertura_historica_incompleta")
    if change_type == "added":
        change_type = "inserted"
    if change_type not in (None, "inserted", "removed", "updated", "variants_changed"):
        raise ValueError("tipo_de_alteracao_invalido")

    store = _artifact_store()
    context = {
        "kind": "changes",
        "version_id": str(version.id),
        "base_version_id": str(base.id),
        "member": member_name,
        "change_type": change_type,
        "key_filter": key_filter,
    }
    cursor_position = _page_context_cursor_decode(cursor, context=context)
    if cursor_position is not None and len(cursor_position) != 1:
        raise ValueError("cursor_historico_invalido")
    after_identity = None if cursor_position is None else str(cursor_position[0])
    before_rows, after_rows = _iter_changed_version_rows(
        store, base, version, after_identity=after_identity
    )
    before_groups = iter(_group_by_identity(before_rows))
    after_groups = iter(_group_by_identity(after_rows))
    before = next(before_groups, None)
    after = next(after_groups, None)
    page_limit = min(max(limit, 1), 500)
    changes: list[dict[str, Any]] = []
    has_more = False

    def emit(change: dict[str, Any]) -> None:
        nonlocal has_more
        if after_identity is not None and change["identity_hash"] <= after_identity:
            return
        if change_type is not None and change["change_type"] != change_type:
            return
        if key_filter is not None and change["natural_key"] != key_filter:
            return
        changes.append(change)
        if len(changes) > page_limit:
            has_more = True

    while before is not None or after is not None:
        if has_more:
            break
        if after is None or (before is not None and before[0] < after[0]):
            assert before is not None
            identity, rows_before = before
            rows_after: list[dict[str, Any]] = []
            before = next(before_groups, None)
            change = "removed"
        elif before is None or after[0] < before[0]:
            assert after is not None
            identity, rows_after = after
            rows_before = []
            after = next(after_groups, None)
            change = "inserted"
        else:
            identity = before[0]
            rows_before, rows_after = before[1], after[1]
            before, after = next(before_groups, None), next(after_groups, None)
            if len(rows_before) == len(rows_after) == 1:
                fields = _field_diff(rows_before[0]["values"], rows_after[0]["values"])
                if not fields:
                    continue
                change = "updated"
                emit({
                    "change_type": change,
                    "identity_hash": identity,
                    "natural_key": rows_after[0]["natural_key"],
                    "before": rows_before[0]["values"],
                    "after": rows_after[0]["values"],
                    "fields": fields,
                })
                continue
            else:
                occurrence_identity = _uses_content_occurrence_identity(
                    rows_before, version.identity_strategy
                ) and _uses_content_occurrence_identity(rows_after, version.identity_strategy)
                before_content = [item["content_hash"] for item in rows_before]
                after_content = [item["content_hash"] for item in rows_after]
                if before_content == after_content:
                    continue
                if occurrence_identity:
                    if len(rows_before) > len(rows_after):
                        removed_rows = rows_before[len(rows_after):]
                        emit({
                            "change_type": "removed",
                            "identity_hash": identity,
                            "natural_key": removed_rows[0]["natural_key"],
                            "before": [item["values"] for item in removed_rows],
                            "after": None,
                            "fields": {},
                        })
                    else:
                        inserted_rows = rows_after[len(rows_before):]
                        emit({
                            "change_type": "inserted",
                            "identity_hash": identity,
                            "natural_key": inserted_rows[0]["natural_key"],
                            "before": None,
                            "after": [item["values"] for item in inserted_rows],
                            "fields": {},
                        })
                    continue
                change = "variants_changed"
                emit({
                    "change_type": change,
                    "identity_hash": identity,
                    "natural_key": rows_after[0]["natural_key"] if rows_after else rows_before[0]["natural_key"],
                    "before": [item["values"] for item in rows_before],
                    "after": [item["values"] for item in rows_after],
                    "fields": {},
                })
                continue
        source_rows = rows_before if change == "removed" else rows_after
        emit({
            "change_type": change,
            "identity_hash": identity,
            "natural_key": source_rows[0]["natural_key"],
            "before": [row["values"] for row in rows_before] or None,
            "after": [row["values"] for row in rows_after] or None,
            "fields": {},
        })
    page = changes[:page_limit]
    next_cursor = None
    if has_more and page:
        last = page[-1]
        next_cursor = _page_context_cursor_encode(
            [last["identity_hash"]],
            context=context,
        )
    return {"items": page, "next_cursor": next_cursor, "total": None}


def record_history_rows(
    db: Session,
    *,
    run: IngestionRun,
    member_name: str,
    row_kind: str,
    rows: Iterable[dict[str, Any]],
    source_sha256: str,
    contract_version: str = _CONTRACT_VERSION,
    complete: bool = True,
    coverage_message: str | None = None,
    logical_file: str | None = None,
    natural_key_fn: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
) -> IngestionHistoryVersion | None:
    with HistoryWriter(
        db,
        run=run,
        member_name=member_name,
        row_kind=row_kind,
        source_sha256=source_sha256,
        contract_version=contract_version,
        logical_file=logical_file,
        natural_key_fn=natural_key_fn,
    ) as writer:
        writer.write_rows(rows)
        return writer.finalize(complete=complete, coverage_message=coverage_message)


def record_raw_csv_history(
    db: Session,
    *,
    run: IngestionRun,
    member_name: str,
    payload: bytes,
    source_sha256: str,
    logical_file: str | None = None,
) -> IngestionHistoryVersion | None:
    if not _history_enabled_for_source(run.tipo_fonte):
        return None
    from app.services.ingestion.staging import DEFAULT_CSV_DELIMITER

    decoder = codecs.getincrementaldecoder("utf-8-sig")()
    try:
        for offset in range(0, len(payload), 1024 * 1024):
            decoder.decode(payload[offset : offset + 1024 * 1024], final=offset + 1024 * 1024 >= len(payload))
        encoding = "utf-8-sig"
    except UnicodeDecodeError:
        encoding = "latin1"

    def rows() -> Iterator[dict[str, Any]]:
        with io.TextIOWrapper(io.BytesIO(payload), encoding=encoding, newline="") as stream:
            reader = csv.reader(stream, delimiter=DEFAULT_CSV_DELIMITER, strict=False)
            header = next(reader, None)
            if header is None:
                return
            yield {"record_type": "header", "fields": header}
            for values in reader:
                if len(values) == len(header) and len(set(header)) == len(header):
                    fields: dict[str, str] | list[str] = dict(zip(header, values, strict=True))
                else:
                    fields = values
                yield {"record_type": "row", "fields": fields}

    return record_history_rows(
        db,
        run=run,
        member_name=member_name,
        row_kind="raw_csv",
        rows=rows(),
        source_sha256=source_sha256,
        contract_version="raw-csv-v1",
        logical_file=logical_file,
    )
