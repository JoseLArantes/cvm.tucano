from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, Engine, create_engine, inspect, text

_MIGRATIONS = Path(__file__).parents[2] / "alembic" / "versions"


def _load_migration(name: str) -> ModuleType:
    spec = spec_from_file_location(name, _MIGRATIONS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_migration(connection: Connection, name: str, function: str) -> None:
    migration = _load_migration(name)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, function)()


def _database_with_history() -> tuple[Engine, Connection]:
    engine = create_engine("sqlite:///:memory:")
    connection = engine.connect()
    connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    connection.execute(text("CREATE TABLE ingestion_runs (id CHAR(32) PRIMARY KEY)"))
    connection.execute(text("CREATE TABLE execucoes_sincronizacao (id CHAR(32) PRIMARY KEY)"))
    connection.execute(
        text(
            "CREATE TABLE ingestion_financeiro_stage_rows ("
            "id CHAR(32) PRIMARY KEY, ingestion_file_member_id CHAR(32), "
            "row_kind VARCHAR(80), hash_origem VARCHAR(64))"
        )
    )
    connection.commit()

    with connection.begin():
        _run_migration(connection, "20261204_001_add_ingestion_history_versions", "upgrade")
        connection.execute(
            text("INSERT INTO ingestion_runs (id) VALUES (:id)"),
            [{"id": "a" * 32}, {"id": "9" * 32}],
        )
        connection.execute(
            text(
                "INSERT INTO ingestion_history_versions ("
                "id,scope_key,tipo_fonte,ano,arquivo_logico,membro,dataset,row_kind,"
                "ingestion_run_id,parent_version_id,source_sha256,contract_version,"
                "identity_strategy,is_base_snapshot,coverage_status,coverage_message,status,"
                "manifest_key,manifest_sha256,manifest_size_bytes,row_count,inserted_count,"
                "removed_count,updated_count,unchanged_count) VALUES ("
                ":id,:scope,:source,2025,:file,:member,NULL,:kind,:run,:parent,:sha,:contract,"
                ":strategy,0,:coverage,NULL,:status,:key,:digest,1,0,0,0,0,0)"
            ),
            [
                {
                    "id": "b" * 32,
                    "scope": "c" * 64,
                    "source": "dfp",
                    "file": "annual.zip",
                    "member": "data.csv",
                    "kind": "demo",
                    "run": "a" * 32,
                    "parent": None,
                    "sha": "d" * 64,
                    "contract": "v1",
                    "strategy": "content_hash_multiset",
                    "coverage": "complete",
                    "status": "published",
                    "key": "k1",
                    "digest": "e" * 64,
                },
                {
                    "id": "f" * 32,
                    "scope": "c" * 64,
                    "source": "dfp",
                    "file": "annual.zip",
                    "member": "data.csv",
                    "kind": "demo",
                    "run": "9" * 32,
                    "parent": "b" * 32,
                    "sha": "1" * 64,
                    "contract": "v1",
                    "strategy": "content_hash_multiset",
                    "coverage": "complete",
                    "status": "published",
                    "key": "k2",
                    "digest": "2" * 64,
                },
            ],
        )
        connection.execute(
            text(
                "INSERT INTO ingestion_history_heads ("
                "id,scope_key,tipo_fonte,ano,arquivo_logico,membro,row_kind,latest_version_id) "
                "VALUES (:id,:scope,:source,2025,:file,:member,:kind,:version)"
            ),
            {
                "id": "3" * 32,
                "scope": "c" * 64,
                "source": "dfp",
                "file": "annual.zip",
                "member": "data.csv",
                "kind": "demo",
                "version": "f" * 32,
            },
        )
        _run_migration(connection, "20261204_002_add_history_package_manifest_refs", "upgrade")
    return engine, connection


def test_history_migration_preserves_populated_heads_with_sqlite_fks_enabled() -> None:
    engine, connection = _database_with_history()
    try:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert connection.execute(
            text("SELECT latest_version_id FROM ingestion_history_heads")
        ).scalar_one() == "f" * 32
        assert connection.execute(
            text("SELECT parent_version_id FROM ingestion_history_versions WHERE id=:id"),
            {"id": "f" * 32},
        ).scalar_one() == "b" * 32
        assert "uq_ing_history_versions_scope_run" not in {
            constraint["name"]
            for constraint in inspect(connection).get_unique_constraints("ingestion_history_versions")
        }
    finally:
        connection.close()
        engine.dispose()


def test_sqlite_downgrade_refuses_to_rebuild_persisted_history_versions() -> None:
    engine, connection = _database_with_history()
    try:
        with pytest.raises(RuntimeError, match="cannot_downgrade_sqlite_history_with_persisted_versions"):
            with connection.begin():
                _run_migration(connection, "20261204_002_add_history_package_manifest_refs", "downgrade")

        assert connection.execute(
            text("SELECT latest_version_id FROM ingestion_history_heads")
        ).scalar_one() == "f" * 32
        assert connection.execute(
            text("SELECT COUNT(*) FROM ingestion_history_versions")
        ).scalar_one() == 2
        assert "ingestion_history_package_versions" in inspect(connection).get_table_names()
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    finally:
        connection.close()
        engine.dispose()


def test_history_migration_downgrade_refuses_to_drop_package_manifests() -> None:
    engine, connection = _database_with_history()
    try:
        with connection.begin():
            connection.execute(
                text(
                    "INSERT INTO ingestion_history_package_versions ("
                    "id,scope_key,tipo_fonte,ano,arquivo_logico,ingestion_run_id,"
                    "source_sha256,contract_version,coverage_status,status,manifest_key,"
                    "manifest_sha256,manifest_size_bytes,member_count,complete_member_count,"
                    "added_member_count,removed_member_count,updated_member_count,unchanged_member_count) "
                    "VALUES (:id,:scope,:source,2025,:file,:run,:sha,:contract,:coverage,:status,"
                    ":key,:digest,1,0,0,0,0,0,0)"
                ),
                {
                    "id": "4" * 32,
                    "scope": "5" * 64,
                    "source": "dfp",
                    "file": "annual.zip",
                    "run": "a" * 32,
                    "sha": "6" * 64,
                    "contract": "package-inventory-v1",
                    "coverage": "complete",
                    "status": "published",
                    "key": "manifest-key",
                    "digest": "7" * 64,
                },
            )

        with pytest.raises(RuntimeError, match="cannot_downgrade_ingestion_history_with_package_data"):
            with connection.begin():
                _run_migration(connection, "20261204_002_add_history_package_manifest_refs", "downgrade")

        assert "ingestion_history_package_versions" in inspect(connection).get_table_names()
        assert connection.execute(
            text("SELECT COUNT(*) FROM ingestion_history_package_versions")
        ).scalar_one() == 1
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    finally:
        connection.close()
        engine.dispose()
