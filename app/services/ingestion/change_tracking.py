from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import delete, select, text, true
from sqlalchemy.orm import Session

from app.models.ingestion import (
    IngestionFile,
    IngestionFileMember,
    IngestionFinanceiroStageRow,
    IngestionRow,
    IngestionRun,
)
from app.services.ingestion.dedup import STATUSS_REAPROVEITAVEIS_EXECUCAO
from app.services.ingestion.normalized_artifacts import read_normalized_hashes


def _analyze_postgresql_reconcile_scope(db: Session, *, model: type[Any]) -> None:
    bind = db.get_bind()
    if bind.dialect.name != "postgresql":
        return

    quote = bind.dialect.identifier_preparer.quote
    stage_table = IngestionFinanceiroStageRow.__tablename__
    stage_columns = (
        "ingestion_run_id",
        "ingestion_file_member_id",
        "row_kind",
        "artifact_uri",
        "arquivo_origem",
        "ano_origem",
        "hash_origem",
    )
    target_columns = ("arquivo_origem", "ano_origem", "tipo_formulario", "hash_origem")
    existing_target_columns = [column for column in target_columns if column in model.__table__.columns]

    db.execute(
        text(
            f"ANALYZE {quote(model.__tablename__)} "
            f"({', '.join(quote(column) for column in existing_target_columns)})"
        )
    )
    db.execute(
        text(f"ANALYZE {quote(stage_table)} ({', '.join(quote(column) for column in stage_columns)})")
    )


def empty_change_summary() -> dict[str, Any]:
    return {
        "member_added": [],
        "member_removed": [],
        "required_member_missing": [],
        "optional_member_missing": [],
        "header_changed": [],
        "schema_changed": [],
        "row_count_changed": [],
        "delivery_index_changed": [],
    }


def previous_successful_members(
    db: Session,
    *,
    tipo_fonte: str,
    ano: int | None,
    current_run_id: Any,
) -> dict[str, IngestionFileMember]:
    previous_run = db.scalar(
        select(IngestionRun)
        .where(
            IngestionRun.tipo_fonte == tipo_fonte,
            IngestionRun.ano == ano,
            IngestionRun.status.in_(STATUSS_REAPROVEITAVEIS_EXECUCAO),
            IngestionRun.id != current_run_id,
        )
        .order_by(IngestionRun.started_at.desc())
        .limit(1)
    )
    if previous_run is None:
        return {}
    members = (
        db.execute(
            select(IngestionFileMember)
            .join(IngestionFile, IngestionFile.id == IngestionFileMember.ingestion_file_id)
            .where(IngestionFile.ingestion_run_id == previous_run.id)
        )
        .scalars()
        .all()
    )
    return {member.member_name: member for member in members}


def finalize_member_change_summary(
    *,
    current_member_names: Iterable[str],
    previous_members: dict[str, IngestionFileMember],
    required_members: set[str],
    optional_members: set[str],
    change_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    summary = empty_change_summary() if change_summary is None else dict(change_summary)
    current_names = set(current_member_names)
    previous_names = set(previous_members)
    summary["member_added"] = sorted(current_names - previous_names)
    summary["member_removed"] = sorted(previous_names - current_names)
    summary["required_member_missing"] = sorted(required_members - current_names)
    summary["optional_member_missing"] = sorted(optional_members - current_names)
    return summary


def compare_member_with_previous(
    *,
    member: IngestionFileMember,
    previous_members: dict[str, IngestionFileMember],
    change_summary: dict[str, Any],
) -> dict[str, Any]:
    previous_member = previous_members.get(member.member_name)
    if previous_member is None:
        return change_summary

    summary = dict(change_summary)
    header_changed = list(summary.get("header_changed", []))
    schema_changed = list(summary.get("schema_changed", []))

    if list(previous_member.header or []) != list(member.header or []):
        header_changed.append(
            {
                "member_name": member.member_name,
                "before": list(previous_member.header or []),
                "after": list(member.header or []),
            }
        )

    if (
        previous_member.schema_status != member.schema_status
        or (previous_member.schema_message or None) != (member.schema_message or None)
    ):
        schema_changed.append(
            {
                "member_name": member.member_name,
                "before_status": previous_member.schema_status,
                "after_status": member.schema_status,
                "before_message": previous_member.schema_message,
                "after_message": member.schema_message,
            }
        )

    if previous_member.row_count != member.row_count:
        row_count_changed = list(summary.get("row_count_changed", []))
        row_count_changed.append(
            {
                "member_name": member.member_name,
                "before": previous_member.row_count,
                "after": member.row_count,
            }
        )
        summary["row_count_changed"] = row_count_changed

    summary["header_changed"] = header_changed
    summary["schema_changed"] = schema_changed
    return summary


def reconcile_promoted_rows(
    db: Session,
    *,
    model: type[Any],
    ingestion_run_id: Any,
    ingestion_file_member_id: Any,
    arquivo_origem: str,
    ano_origem: int | None,
    row_kinds: set[str],
    normalized_artifact_uri: str | None = None,
    use_typed_staging: bool = False,
) -> int:
    if not row_kinds:
        return 0
    db.flush()
    extra_filters = []
    if hasattr(model, "tipo_formulario"):
        nome_lower = arquivo_origem.lower()
        if "dfp" in nome_lower:
            extra_filters.append(model.tipo_formulario == "DFP")
        elif "itr" in nome_lower:
            extra_filters.append(model.tipo_formulario == "ITR")

    if normalized_artifact_uri is not None and use_typed_staging:
        _analyze_postgresql_reconcile_scope(db, model=model)
        current_row_match = (
            select(1)
            .select_from(IngestionFinanceiroStageRow)
            .where(
                IngestionFinanceiroStageRow.ingestion_run_id == ingestion_run_id,
                IngestionFinanceiroStageRow.ingestion_file_member_id == ingestion_file_member_id,
                IngestionFinanceiroStageRow.artifact_uri == normalized_artifact_uri,
                IngestionFinanceiroStageRow.arquivo_origem == arquivo_origem,
                IngestionFinanceiroStageRow.ano_origem == ano_origem,
                IngestionFinanceiroStageRow.row_kind.in_(sorted(row_kinds)),
                IngestionFinanceiroStageRow.hash_origem == model.hash_origem,
            )
            .correlate(model)
            .exists()
        )
        deleted = db.execute(
            delete(model).where(
                model.arquivo_origem == arquivo_origem,
                model.ano_origem == ano_origem,
                *extra_filters,
                ~current_row_match,
            )
        )
        rowcount = getattr(deleted, "rowcount", None)
        return int(rowcount if rowcount is not None else 0)

    if normalized_artifact_uri is not None:
        current_hashes = read_normalized_hashes(artifact_uri=normalized_artifact_uri)
        deleted = db.execute(
            delete(model).where(
                model.arquivo_origem == arquivo_origem,
                model.ano_origem == ano_origem,
                *extra_filters,
                model.hash_origem.not_in(sorted(current_hashes)) if current_hashes else true(),
            )
        )
        rowcount = getattr(deleted, "rowcount", None)
        return int(rowcount if rowcount is not None else 0)

    current_hashes_subquery = (
        select(IngestionRow.normalized_hash)
        .where(
            IngestionRow.ingestion_file_member_id == ingestion_file_member_id,
            IngestionRow.validation_status == "valid",
            IngestionRow.normalized_hash.is_not(None),
        )
        .distinct()
    )
    if row_kinds:
        current_hashes_subquery = current_hashes_subquery.where(
            IngestionRow.row_kind.in_(sorted(row_kinds))
        )

    deleted = db.execute(
        delete(model).where(
            model.arquivo_origem == arquivo_origem,
            model.ano_origem == ano_origem,
            *extra_filters,
            model.hash_origem.not_in(current_hashes_subquery),
        )
    )
    rowcount = getattr(deleted, "rowcount", None)
    return int(rowcount if rowcount is not None else 0)
