from __future__ import annotations

import argparse
import json
import sqlite3
import tempfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.ingestion import IngestionHistoryPackageVersion, IngestionHistoryVersion
from app.services.ingestion.versioned_artifact_store import (
    ArtifactStoreUnavailable,
    VersionedArtifactStore,
)

_ARTIFACT_PUBLICATION_LOCK_ID = 20261204013
_ARTIFACT_GC_MIN_GRACE = timedelta(days=1)
_HISTORY_MANIFEST_FORMAT = "tucano-ingestion-history"
_HISTORY_MANIFEST_VERSION = 2
_PACKAGE_MANIFEST_FORMAT = "tucano-ingestion-package-inventory"
_PACKAGE_MANIFEST_VERSION = 1


@dataclass(frozen=True)
class HistoryArtifactGcReport:
    dry_run: bool
    grace_period_seconds: int
    examined_objects: int
    referenced_objects: int
    orphan_objects: int
    eligible_objects: int
    protected_recent_objects: int
    eligible_bytes: int
    deleted_objects: int


def lock_history_artifact_publication(db: Session) -> None:
    """Take a shared transaction lock so GC can exclude all publishers safely."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock_shared(:lock_id)"),
            {"lock_id": _ARTIFACT_PUBLICATION_LOCK_ID},
        )


def _add_reference(
    mark_db: sqlite3.Connection,
    *,
    store: VersionedArtifactStore,
    key: Any,
    sha256: Any,
    size_bytes: Any,
) -> None:
    if not isinstance(key, str) or not isinstance(sha256, str) or not isinstance(size_bytes, int):
        raise ArtifactStoreUnavailable("history_gc_manifest_reference_invalid")
    store.validate_key(key)
    digest = key.rsplit("/", 1)[-1]
    if digest != sha256 or len(sha256) != 64 or any(char not in "0123456789abcdef" for char in sha256):
        raise ArtifactStoreUnavailable("history_gc_manifest_reference_invalid")
    mark_db.execute("INSERT OR IGNORE INTO marked_objects (artifact_key) VALUES (?)", (key,))


def _read_manifest(store: VersionedArtifactStore, key: str, sha256: str, size_bytes: int) -> Any:
    if not store.verify(key, sha256, size_bytes):
        raise ArtifactStoreUnavailable("history_gc_referenced_manifest_invalid")
    try:
        with store.open_stream(key) as stream:
            marker = stream.read(2)
        if marker == b"\x1f\x8b":
            # Before partitioned history, the manifest was the compressed snapshot itself.
            return None
        with store.open_stream(key) as stream:
            return json.load(stream)
    except ArtifactStoreUnavailable:
        raise
    except Exception as exc:
        raise ArtifactStoreUnavailable("history_gc_referenced_manifest_invalid") from exc


def _mark_reachable_artifact_keys(
    db: Session,
    store: VersionedArtifactStore,
    mark_db: sqlite3.Connection,
) -> None:
    versions_query = select(
        IngestionHistoryVersion.id,
        IngestionHistoryVersion.manifest_key,
        IngestionHistoryVersion.manifest_sha256,
        IngestionHistoryVersion.manifest_size_bytes,
    ).execution_options(yield_per=250)
    for version_id, manifest_key, manifest_sha256, manifest_size_bytes in db.execute(versions_query):
        mark_db.execute("INSERT OR IGNORE INTO history_version_ids (version_id) VALUES (?)", (str(version_id),))
        _add_reference(
            mark_db,
            store=store,
            key=manifest_key,
            sha256=manifest_sha256,
            size_bytes=manifest_size_bytes,
        )
        manifest = _read_manifest(
            store,
            manifest_key,
            manifest_sha256,
            manifest_size_bytes,
        )
        if manifest is None:
            continue
        if (
            not isinstance(manifest, dict)
            or manifest.get("format") != _HISTORY_MANIFEST_FORMAT
            or manifest.get("version") != _HISTORY_MANIFEST_VERSION
            or not isinstance(manifest.get("partitions"), dict)
        ):
            raise ArtifactStoreUnavailable("history_gc_referenced_manifest_invalid")
        for partition in manifest["partitions"].values():
            layers = partition.get("layers") if isinstance(partition, dict) else None
            if not isinstance(layers, list) or not layers:
                raise ArtifactStoreUnavailable("history_gc_referenced_manifest_invalid")
            for index, layer in enumerate(layers):
                expected_kind = "base" if index == 0 else "delta"
                if not isinstance(layer, dict) or layer.get("kind") != expected_kind:
                    raise ArtifactStoreUnavailable("history_gc_referenced_manifest_invalid")
                _add_reference(
                    mark_db,
                    store=store,
                    key=layer.get("key"),
                    sha256=layer.get("sha256"),
                    size_bytes=layer.get("size_bytes"),
                )

    packages_query = select(
        IngestionHistoryPackageVersion.manifest_key,
        IngestionHistoryPackageVersion.manifest_sha256,
        IngestionHistoryPackageVersion.manifest_size_bytes,
    ).execution_options(yield_per=250)
    for package_manifest_key, package_manifest_sha256, package_manifest_size in db.execute(packages_query):
        _add_reference(
            mark_db,
            store=store,
            key=package_manifest_key,
            sha256=package_manifest_sha256,
            size_bytes=package_manifest_size,
        )
        manifest = _read_manifest(
            store,
            package_manifest_key,
            package_manifest_sha256,
            package_manifest_size,
        )
        if (
            not isinstance(manifest, dict)
            or manifest.get("format") != _PACKAGE_MANIFEST_FORMAT
            or manifest.get("version") != _PACKAGE_MANIFEST_VERSION
            or not isinstance(manifest.get("members"), list)
        ):
            raise ArtifactStoreUnavailable("history_gc_referenced_manifest_invalid")
        for member in manifest["members"]:
            if not isinstance(member, dict) or not isinstance(member.get("history_version_ids"), list):
                raise ArtifactStoreUnavailable("history_gc_referenced_manifest_invalid")
            for raw_version_id in member["history_version_ids"]:
                try:
                    package_version_id = str(UUID(str(raw_version_id)))
                except ValueError as exc:
                    raise ArtifactStoreUnavailable("history_gc_package_reference_invalid") from exc
                mark_db.execute(
                    "INSERT OR IGNORE INTO package_version_refs (version_id) VALUES (?)",
                    (package_version_id,),
                )

    missing_package_reference = mark_db.execute(
        "SELECT p.version_id FROM package_version_refs AS p "
        "LEFT JOIN history_version_ids AS v ON v.version_id = p.version_id "
        "WHERE v.version_id IS NULL LIMIT 1"
    ).fetchone()
    if missing_package_reference is not None:
        raise ArtifactStoreUnavailable("history_gc_package_reference_invalid")


def _scan_inventory_and_plan_candidates(
    db: Session,
    store: VersionedArtifactStore,
    *,
    cutoff: datetime,
    mark_db: sqlite3.Connection,
) -> tuple[int, int, int, int, int, int]:
    mark_db.executescript(
        "CREATE TABLE marked_objects (artifact_key TEXT PRIMARY KEY);"
        "CREATE TABLE history_version_ids (version_id TEXT PRIMARY KEY);"
        "CREATE TABLE package_version_refs (version_id TEXT PRIMARY KEY);"
        "CREATE TABLE object_inventory (artifact_key TEXT PRIMARY KEY, size_bytes INTEGER NOT NULL, "
        "last_modified REAL NOT NULL);"
        "CREATE TABLE candidates (artifact_key TEXT PRIMARY KEY, size_bytes INTEGER NOT NULL);"
    )
    _mark_reachable_artifact_keys(db, store, mark_db)
    mark_db.commit()

    object_batch: list[tuple[str, int, float]] = []
    for item in store.iter_objects():
        object_batch.append((item.key, item.size_bytes, item.last_modified.timestamp()))
        if len(object_batch) >= 500:
            mark_db.executemany(
                "INSERT INTO object_inventory (artifact_key, size_bytes, last_modified) VALUES (?, ?, ?)",
                object_batch,
            )
            object_batch.clear()
    if object_batch:
        mark_db.executemany(
            "INSERT INTO object_inventory (artifact_key, size_bytes, last_modified) VALUES (?, ?, ?)",
            object_batch,
        )
    mark_db.commit()

    missing_referenced_object = mark_db.execute(
        "SELECT m.artifact_key FROM marked_objects AS m "
        "LEFT JOIN object_inventory AS o ON o.artifact_key = m.artifact_key "
        "WHERE o.artifact_key IS NULL LIMIT 1"
    ).fetchone()
    if missing_referenced_object is not None:
        raise ArtifactStoreUnavailable("history_gc_referenced_object_missing")

    cutoff_epoch = cutoff.timestamp()
    examined = int(mark_db.execute("SELECT COUNT(*) FROM object_inventory").fetchone()[0])
    referenced = int(
        mark_db.execute(
            "SELECT COUNT(*) FROM object_inventory AS o "
            "INNER JOIN marked_objects AS m ON m.artifact_key = o.artifact_key"
        ).fetchone()[0]
    )
    orphan_count = examined - referenced
    eligible_count, eligible_bytes = mark_db.execute(
        "SELECT COUNT(*), COALESCE(SUM(o.size_bytes), 0) FROM object_inventory AS o "
        "LEFT JOIN marked_objects AS m ON m.artifact_key = o.artifact_key "
        "WHERE m.artifact_key IS NULL AND o.last_modified <= ?",
        (cutoff_epoch,),
    ).fetchone()
    recent_count = orphan_count - int(eligible_count)
    mark_db.execute(
        "INSERT INTO candidates (artifact_key, size_bytes) "
        "SELECT o.artifact_key, o.size_bytes FROM object_inventory AS o "
        "LEFT JOIN marked_objects AS m ON m.artifact_key = o.artifact_key "
        "WHERE m.artifact_key IS NULL AND o.last_modified <= ?",
        (cutoff_epoch,),
    )
    mark_db.commit()
    return examined, referenced, orphan_count, int(eligible_count), recent_count, int(eligible_bytes)


def _scan_and_maybe_delete(
    db: Session,
    store: VersionedArtifactStore,
    *,
    cutoff: datetime,
    delete_candidates: bool,
) -> tuple[tuple[int, int, int, int, int, int], int]:
    with tempfile.TemporaryDirectory(prefix="tucano-history-gc-") as temp_dir:
        candidates_path = Path(temp_dir) / "inventory.sqlite"
        mark_db = sqlite3.connect(candidates_path)
        try:
            counts = _scan_inventory_and_plan_candidates(db, store, cutoff=cutoff, mark_db=mark_db)
            deleted = 0
            if delete_candidates:
                for (key,) in mark_db.execute("SELECT artifact_key FROM candidates ORDER BY artifact_key"):
                    store.delete_object(str(key))
                    deleted += 1
            return counts, deleted
        finally:
            mark_db.close()


def recolher_artefatos_historico_orfaos(
    db: Session,
    *,
    store: VersionedArtifactStore,
    grace_period: timedelta = timedelta(days=14),
    dry_run: bool = True,
    now: datetime | None = None,
) -> HistoryArtifactGcReport:
    """Report or remove unreferenced immutable history objects after a grace window.

    Executing deletion is PostgreSQL-only and requires an idle Session. The exclusive
    advisory lock excludes all history/package publishers until the reference scan and
    deletion finish. Every committed manifest is validated before the first delete.
    """
    if grace_period < _ARTIFACT_GC_MIN_GRACE:
        raise ValueError("history_gc_grace_period_must_be_at_least_one_day")
    current_time = now or datetime.now(UTC)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=UTC)
    current_time = current_time.astimezone(UTC)
    cutoff = current_time - grace_period

    if dry_run:
        counts, deleted = _scan_and_maybe_delete(
            db,
            store,
            cutoff=cutoff,
            delete_candidates=False,
        )
        examined, referenced, orphan_count, eligible_count, recent, eligible_bytes = counts
    else:
        if db.get_bind().dialect.name != "postgresql":
            raise RuntimeError("history_gc_apply_requires_postgresql")
        if db.in_transaction() or db.new or db.dirty or db.deleted:
            raise RuntimeError("history_gc_apply_requires_idle_session")
        with db.begin():
            db.execute(
                text("SELECT pg_advisory_xact_lock(:lock_id)"),
                {"lock_id": _ARTIFACT_PUBLICATION_LOCK_ID},
            )
            counts, deleted = _scan_and_maybe_delete(
                db,
                store,
                cutoff=cutoff,
                delete_candidates=True,
            )
            examined, referenced, orphan_count, eligible_count, recent, eligible_bytes = counts

    return HistoryArtifactGcReport(
        dry_run=dry_run,
        grace_period_seconds=int(grace_period.total_seconds()),
        examined_objects=examined,
        referenced_objects=referenced,
        orphan_objects=orphan_count,
        eligible_objects=eligible_count,
        protected_recent_objects=recent,
        eligible_bytes=eligible_bytes,
        deleted_objects=deleted,
    )


def _main() -> None:
    parser = argparse.ArgumentParser(description="Relatório/coleta controlada de objetos históricos órfãos.")
    parser.add_argument("--grace-days", type=int, default=14)
    parser.add_argument("--apply", action="store_true", help="Apaga órfãos antigos; por padrão apenas simula.")
    args = parser.parse_args()
    if args.grace_days < 1:
        parser.error("--grace-days precisa ser pelo menos 1")

    from app.db.session import SessionLocal
    from app.services.ingestion.history import _artifact_store

    with SessionLocal() as session:
        report = recolher_artefatos_historico_orfaos(
            session,
            store=_artifact_store(),
            grace_period=timedelta(days=args.grace_days),
            dry_run=not args.apply,
        )
    print(json.dumps(asdict(report), ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    _main()
