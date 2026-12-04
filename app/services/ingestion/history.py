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
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.ingestion import (
    IngestionHistoryHead,
    IngestionHistoryVersion,
    IngestionRun,
    SourceArtifactSnapshot,
)
from app.services.ingestion.versioned_artifact_store import (
    ArtifactStoreUnavailable,
    LocalVersionedArtifactStore,
    S3VersionedArtifactStore,
    VersionedArtifactStore,
)

_CONTRACT_VERSION = "normalized-record-v1"
_DEFAULT_PAGE_SIZE = 100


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


def _artifact_store() -> VersionedArtifactStore:
    settings = get_settings()
    if settings.ingestion_history_storage_backend == "s3":
        bucket = settings.ingestion_history_s3_bucket or settings.radar_cvm_r2_bucket
        if not bucket:
            raise ArtifactStoreUnavailable("history_s3_bucket_unconfigured")
        try:
            import boto3

            client = boto3.client(
                "s3",
                endpoint_url=settings.ingestion_history_s3_endpoint_url
                or settings.radar_cvm_r2_endpoint_url
                or None,
                region_name=settings.ingestion_history_s3_region or settings.radar_cvm_r2_region or None,
                aws_access_key_id=(
                    settings.ingestion_history_s3_access_key_id or settings.radar_cvm_r2_access_key_id or None
                ),
                aws_secret_access_key=(
                    settings.ingestion_history_s3_secret_access_key
                    or settings.radar_cvm_r2_secret_access_key
                    or None
                ),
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


def _read_snapshot(store: VersionedArtifactStore, version: IngestionHistoryVersion) -> Iterator[dict[str, Any]]:
    if not store.verify(version.manifest_key, version.manifest_sha256, version.manifest_size_bytes):
        raise OSError("history_artifact_checksum_invalid_or_missing")
    with store.open_stream(version.manifest_key) as stream:
        with gzip.GzipFile(fileobj=stream, mode="rb") as compressed:
            for line in compressed:
                if line.strip():
                    yield json.loads(line)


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
        natural_key_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self.db = db
        self.run = run
        self.member_name = member_name
        self.row_kind = row_kind
        self.source_sha256 = source_sha256
        self.contract_version = contract_version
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
            expects_natural_key = self.politica_historico.estrategia_identidade == "natural_key"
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
        self._temp = tempfile.NamedTemporaryFile(prefix="tucano-history-", suffix=".sqlite", delete=False)
        self._temp.close()
        self._connection = sqlite3.connect(self._temp.name)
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
        natural_key_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> int:
        written = 0
        batch: list[tuple[str, str, int, str, str]] = []
        for row in rows:
            values_json = _canonical_json(row)
            content_hash = _sha256(values_json.encode("utf-8"))
            row_key_fn = natural_key_fn or self.natural_key_fn
            row_identity_strategy = "natural_key" if row_key_fn is not None else "content_hash_multiset"
            if self.identity_strategy is None:
                self.identity_strategy = row_identity_strategy
            elif self.identity_strategy != row_identity_strategy:
                raise ValueError("identity_strategy_must_be_consistent_within_history_version")
            natural_key = {"content_hash": content_hash} if row_key_fn is None else row_key_fn(row)
            natural_key_json = _canonical_json(natural_key)
            identity_hash = _sha256(natural_key_json.encode("utf-8"))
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

    def finalize(self, *, complete: bool = True, coverage_message: str | None = None) -> IngestionHistoryVersion:
        if self.db.get_bind().dialect.name == "postgresql":
            lock_id = int(self.scope_key[:15], 16)
            self.db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": lock_id})
        head = self.db.scalar(
            select(IngestionHistoryHead).where(IngestionHistoryHead.scope_key == self.scope_key).with_for_update()
        )
        parent = None
        if head is not None:
            parent = self.db.get(IngestionHistoryVersion, head.latest_version_id)
        existing = self.db.scalar(
            select(IngestionHistoryVersion).where(
                IngestionHistoryVersion.scope_key == self.scope_key,
                IngestionHistoryVersion.ingestion_run_id == self.run.id,
            )
        )
        if existing is not None:
            return existing

        temp_path = Path(self._temp.name + ".jsonl.gz")
        with temp_path.open("wb") as raw_file:
            with gzip.GzipFile(fileobj=raw_file, mode="wb", mtime=0) as compressed:
                cursor = self._connection.execute(
                    "SELECT identity_hash, content_hash, occurrence, natural_key, values_json "
                    "FROM rows ORDER BY identity_hash, content_hash, occurrence"
                )
                for identity_hash, content_hash, occurrence, natural_key, values_json in cursor:
                    payload = _canonical_json(
                        {
                            "identity_hash": identity_hash,
                            "content_hash": content_hash,
                            "occurrence": occurrence,
                            "natural_key": json.loads(natural_key),
                            "values": json.loads(values_json),
                        }
                    ).encode("utf-8") + b"\n"
                    compressed.write(payload)
        store = _artifact_store()
        with temp_path.open("rb") as artifact_stream:
            reference = store.put_stream(artifact_stream, content_type="application/gzip")
        row_count = int(self._connection.execute("SELECT COUNT(*) FROM rows").fetchone()[0])
        if complete and row_count == 0 and self.politica_historico.politica_arquivo_vazio == "partial":
            complete = False
            coverage_message = coverage_message or "empty_snapshot_not_authorized_by_source_contract"
        comparable_parent = parent
        identity_strategy = self.identity_strategy or "content_hash_multiset"
        if parent is not None and (
            parent.contract_version != self.contract_version or parent.identity_strategy != identity_strategy
        ):
            comparable_parent = None
        if not complete:
            counts = {"inserted": 0, "removed": 0, "updated": 0, "unchanged": 0}
        elif comparable_parent is not None:
            counts = self._compare_to_parent(comparable_parent, store)
        else:
            counts = {"inserted": row_count, "removed": 0, "updated": 0, "unchanged": 0}
        version = IngestionHistoryVersion(
            scope_key=self.scope_key,
            tipo_fonte=self.run.tipo_fonte,
            ano=self.run.ano,
            arquivo_logico=self.logical_file,
            membro=self.member_name,
            dataset=self.dataset,
            row_kind=self.row_kind,
            ingestion_run_id=self.run.id,
            parent_version_id=None if parent is None else parent.id,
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
        if complete:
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
        temp_path.unlink(missing_ok=True)
        return version

    def _compare_to_parent(
        self, parent: IngestionHistoryVersion, store: VersionedArtifactStore
    ) -> dict[str, int]:
        self._connection.execute(
            "CREATE TABLE previous (identity_hash TEXT NOT NULL, content_hash TEXT NOT NULL, "
            "occurrence INTEGER NOT NULL, natural_key TEXT NOT NULL, values_json TEXT NOT NULL, "
            "PRIMARY KEY (identity_hash, content_hash, occurrence))"
        )
        self._load_parent_snapshot(parent, store)
        row = self._connection.execute(
            """
            WITH content_counts AS (
                SELECT identity_hash, content_hash, SUM(current_count) AS current_count,
                       SUM(previous_count) AS previous_count
                FROM (
                    SELECT identity_hash, content_hash, COUNT(*) AS current_count, 0 AS previous_count
                    FROM rows GROUP BY identity_hash, content_hash
                    UNION ALL
                    SELECT identity_hash, content_hash, 0 AS current_count, COUNT(*) AS previous_count
                    FROM previous GROUP BY identity_hash, content_hash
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
            """
        ).fetchone()
        return {"inserted": int(row[0]), "removed": int(row[1]), "updated": int(row[2]), "unchanged": int(row[3])}

    def _load_parent_snapshot(self, parent: IngestionHistoryVersion, store: VersionedArtifactStore) -> None:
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

    def close(self) -> None:
        self._connection.close()
        try:
            os.unlink(self._temp.name)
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
        try:
            created_at_raw, version_id_raw = base64.urlsafe_b64decode(cursor.encode()).decode().split("|", 1)
            created_at = datetime.fromisoformat(created_at_raw)
            version_id = uuid.UUID(version_id_raw)
        except (ValueError, UnicodeDecodeError):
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
        raw = f"{last.created_at.isoformat()}|{last.id}".encode()
        next_cursor = base64.urlsafe_b64encode(raw).decode()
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
    after = _cursor_decode(cursor)
    store = _artifact_store()
    items: list[dict[str, Any]] = []
    has_more = False
    for row in _version_records(store, version):
        sort_key = (row["identity_hash"], row["content_hash"], int(row["occurrence"]))
        if after is not None and sort_key <= after:
            continue
        if key_filter and row["natural_key"] != key_filter:
            continue
        if len(items) >= min(max(limit, 1), 500):
            has_more = True
            break
        items.append(row)
    next_cursor = None
    if has_more and items:
        last = items[-1]
        next_cursor = _page_cursor(last["identity_hash"], last["content_hash"], int(last["occurrence"]))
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
    before_groups = iter(_group_by_identity(iter(_version_records(store, base))))
    after_groups = iter(_group_by_identity(iter(_version_records(store, version))))
    before = next(before_groups, None)
    after = next(after_groups, None)
    page_limit = min(max(limit, 1), 500)
    cursor_identity = _cursor_decode(cursor)
    after_identity = None if cursor_identity is None else cursor_identity[0]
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
                before_content = [item["content_hash"] for item in rows_before]
                after_content = [item["content_hash"] for item in rows_after]
                if before_content == after_content:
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
        next_cursor = _page_cursor(last["identity_hash"], "0" * 64, 0)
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
    natural_key_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> IngestionHistoryVersion:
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
) -> IngestionHistoryVersion:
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
