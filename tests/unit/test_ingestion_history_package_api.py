from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.ingestion import (
    IngestionHistoryHead,
    IngestionHistoryPackageHead,
    IngestionHistoryPackageMember,
    IngestionHistoryPackageMemberVersion,
    IngestionHistoryPackageVersion,
    IngestionHistoryVersion,
    IngestionRun,
)
from app.services.ingestion.history_package_api import (
    get_history_package,
    iter_history_package_changes,
    list_current_history_member_references,
    list_current_history_member_references_for_file,
    list_current_history_package_references,
    list_history_member_references_for_run,
    list_history_packages,
    list_history_references_for_runs,
)


def _package(
    db: Session,
    *,
    run: IngestionRun,
    members: list[tuple[str, str]],
    parent: IngestionHistoryPackageVersion | None = None,
    counts: tuple[int, int, int, int] = (0, 0, 0, 0),
    complete: bool = True,
) -> IngestionHistoryPackageVersion:
    package = IngestionHistoryPackageVersion(
        scope_key="a" * 64,
        tipo_fonte="dfp",
        ano=2024,
        arquivo_logico="dfp_2024.zip",
        ingestion_run_id=run.id,
        parent_version_id=None if parent is None else parent.id,
        source_sha256=run.id.hex[:32].ljust(64, "a"),
        contract_version="package-inventory-v1",
        coverage_status="complete" if complete else "partial",
        coverage_message=None if complete else "partial inventory",
        status="published" if complete else "partial",
        manifest_key=f"private/{run.id}.json",
        manifest_sha256="b" * 64,
        manifest_size_bytes=123,
        member_count=len(members),
        complete_member_count=len(members) if complete else 0,
        added_member_count=counts[0],
        removed_member_count=counts[1],
        updated_member_count=counts[2],
        unchanged_member_count=counts[3],
    )
    db.add(package)
    db.flush()
    for member_name, sha256 in members:
        db.add(
            IngestionHistoryPackageMember(
                package_version_id=package.id,
                member_name=member_name,
                member_sha256=sha256,
                size_bytes=10,
                header=["id", "value"],
                status="captured",
                coverage_status="complete",
            )
        )
    db.flush()
    return package


def _run(db: Session) -> IngestionRun:
    run = IngestionRun(tipo_fonte="dfp", ano=2024, status="sucesso", phase="complete")
    db.add(run)
    db.flush()
    return run


def test_package_list_and_detail_publish_only_public_manifest_fields(db_session: Session) -> None:
    package = _package(
        db_session,
        run=_run(db_session),
        members=[("dfp_a.csv", "c" * 64)],
    )
    db_session.commit()

    page = list_history_packages(db_session, file_id="dfp:2024:dfp_2024.zip")
    assert page["total"] == 1
    item = page["items"][0]
    assert item["resource_type"] == "package"
    assert item["file_id"] == "dfp:2024:dfp_2024.zip"
    assert item["inventory_included"] is False
    assert item["members"] == []
    assert "manifest_key" not in item
    detail = get_history_package(db_session, str(package.id))
    assert detail is not None
    assert detail["inventory_included"] is True
    assert detail["members"][0]["member_name"] == "dfp_a.csv"
    assert "manifest_key" not in detail


def test_operational_history_references_link_run_package_and_reused_member_projection(db_session: Session) -> None:
    previous_run = _run(db_session)
    current_run = _run(db_session)
    package = _package(
        db_session,
        run=current_run,
        members=[("dfp_a.csv", "c" * 64)],
    )
    version = IngestionHistoryVersion(
        scope_key="d" * 64,
        tipo_fonte="dfp",
        ano=2024,
        arquivo_logico="dfp_2024.zip",
        membro="dfp_a.csv",
        dataset="dfp_a",
        row_kind="normalized",
        ingestion_run_id=previous_run.id,
        source_sha256="c" * 64,
        contract_version="history-v1",
        identity_strategy="natural_key",
        is_base_snapshot=True,
        coverage_status="complete",
        status="published",
        manifest_key="private/member.json",
        manifest_sha256="e" * 64,
        manifest_size_bytes=42,
        row_count=1,
    )
    db_session.add(version)
    db_session.flush()
    package_member = db_session.scalar(
        select(IngestionHistoryPackageMember).where(
            IngestionHistoryPackageMember.package_version_id == package.id
        )
    )
    assert package_member is not None
    db_session.add(
        IngestionHistoryPackageMemberVersion(
            package_member_id=package_member.id,
            history_version_id=version.id,
        )
    )
    db_session.add(
        IngestionHistoryPackageHead(
            scope_key="a" * 64,
            tipo_fonte="dfp",
            ano=2024,
            arquivo_logico="dfp_2024.zip",
            latest_version_id=package.id,
        )
    )
    db_session.add(
        IngestionHistoryHead(
            scope_key="d" * 64,
            tipo_fonte="dfp",
            ano=2024,
            arquivo_logico="dfp_2024.zip",
            membro="dfp_a.csv",
            row_kind="normalized",
            latest_version_id=version.id,
        )
    )
    db_session.commit()

    package_refs = list_history_references_for_runs(db_session, [str(current_run.id)])
    assert package_refs[str(current_run.id)][0]["href"] == f"/ingestion/historico/pacotes/{package.id}"
    assert package_refs[str(current_run.id)][0]["coverage_complete"] is True
    standalone_refs = list_history_references_for_runs(db_session, [str(previous_run.id)])
    assert standalone_refs[str(previous_run.id)][0]["resource_type"] == "member"
    assert standalone_refs[str(previous_run.id)][0]["id"] == str(version.id)

    member_refs = list_history_member_references_for_run(db_session, str(current_run.id), ["dfp_a.csv"])
    assert member_refs["dfp_a.csv"][0]["id"] == str(version.id)
    assert member_refs["dfp_a.csv"][0]["href"] == f"/ingestion/historico/versoes/{version.id}"

    scope = ("dfp", 2024, "dfp_2024.zip")
    current_packages = list_current_history_package_references(db_session, [scope])
    assert current_packages[scope][0]["id"] == str(package.id)
    member_scope = (*scope, "dfp_a.csv")
    current_members = list_current_history_member_references(db_session, [member_scope])
    assert current_members[member_scope][0]["id"] == str(version.id)
    standalone_file_members = list_current_history_member_references_for_file(db_session, [scope])
    assert standalone_file_members[scope][0]["id"] == str(version.id)


def test_package_structural_diff_is_filtered_and_cursor_paginates(db_session: Session) -> None:
    base = _package(
        db_session,
        run=_run(db_session),
        members=[("a.csv", "a" * 64), ("gone.csv", "b" * 64)],
    )
    target = _package(
        db_session,
        run=_run(db_session),
        parent=base,
        members=[("a.csv", "c" * 64), ("new.csv", "d" * 64)],
        counts=(1, 1, 1, 0),
    )
    db_session.commit()

    first = iter_history_package_changes(db_session, str(target.id), limit=1)
    assert first["total"] == 3
    assert first["summary"] == {"added": 1, "removed": 1, "updated": 1, "unchanged": 0}
    assert first["next_cursor"] is not None
    second = iter_history_package_changes(
        db_session,
        str(target.id),
        cursor=first["next_cursor"],
        limit=1,
    )
    assert first["items"][0]["member_name"] != second["items"][0]["member_name"]

    filtered = iter_history_package_changes(
        db_session,
        str(target.id),
        change_type="removed",
    )
    assert [item["member_name"] for item in filtered["items"]] == ["gone.csv"]


def test_package_diff_rejects_partial_and_invalid_cursor(db_session: Session) -> None:
    base = _package(db_session, run=_run(db_session), members=[("a.csv", "a" * 64)])
    complete_target = _package(db_session, run=_run(db_session), parent=base, members=[("a.csv", "a" * 64)])
    target = _package(
        db_session,
        run=_run(db_session),
        parent=base,
        members=[("b.csv", "b" * 64)],
        complete=False,
    )
    db_session.commit()

    with pytest.raises(ValueError, match="cobertura_historica_incompleta"):
        iter_history_package_changes(db_session, str(target.id))
    with pytest.raises(ValueError, match="cursor_historico_invalido"):
        iter_history_package_changes(db_session, str(complete_target.id), cursor="not-a-valid-cursor")


def test_package_diff_explicit_base_must_be_ancestor(db_session: Session) -> None:
    first = _package(db_session, run=_run(db_session), members=[])
    second = _package(db_session, run=_run(db_session), members=[], parent=first)
    unrelated = _package(db_session, run=_run(db_session), members=[])
    db_session.commit()

    with pytest.raises(ValueError, match="versoes_incompativeis"):
        iter_history_package_changes(db_session, str(second.id), base_package_id=str(unrelated.id))
