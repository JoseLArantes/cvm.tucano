"""Read-only queries over immutable package-history manifests."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models.ingestion import (
    IngestionHistoryHead,
    IngestionHistoryPackageHead,
    IngestionHistoryPackageMember,
    IngestionHistoryPackageMemberVersion,
    IngestionHistoryPackageVersion,
    IngestionHistoryVersion,
)
from app.services.ingestion.history import (
    _page_context_cursor_decode,
    _page_context_cursor_encode,
    _public_version,
    get_history_version,
    list_history_package_members,
)


def _parse_file_id(file_id: str) -> tuple[str, int | None, str]:
    parts = file_id.split(":", 2)
    if len(parts) == 3 and parts[1].isdigit():
        return parts[0], int(parts[1]), parts[2]
    if len(parts) == 2:
        return parts[0], None, parts[1]
    raise ValueError("file_id_invalido")


def _public_package(
    db: Session, package: IngestionHistoryPackageVersion, *, include_members: bool = False
) -> dict[str, Any]:
    year_part = "" if package.ano is None else f":{package.ano}"
    members = list_history_package_members(db, package.id) if include_members else []
    return {
        "resource_type": "package",
        "id": str(package.id),
        "file_id": f"{package.tipo_fonte}{year_part}:{package.arquivo_logico}",
        "tipo_fonte": package.tipo_fonte,
        "ano": package.ano,
        "logical_file": package.arquivo_logico,
        "run_id": str(package.ingestion_run_id),
        "execucao_sincronizacao_id": (
            None if package.execucao_sincronizacao_id is None else str(package.execucao_sincronizacao_id)
        ),
        "sha256": package.source_sha256,
        "contract_version": package.contract_version,
        "captured_at": package.created_at,
        "base_version_id": None if package.parent_version_id is None else str(package.parent_version_id),
        "coverage": {
            "status": package.coverage_status,
            "complete": package.coverage_status == "complete",
            "reason": package.coverage_message,
            "expected_members": [member["member_name"] for member in members],
            "captured_members": [member["member_name"] for member in members if member["sha256"] is not None],
        },
        "member_count": package.member_count,
        "complete_member_count": package.complete_member_count,
        "inventory_included": include_members,
        "members": members,
        "change_summary": _adjacent_package_summary(package),
        "status": package.status,
    }


def _package_reference(package: IngestionHistoryPackageVersion) -> dict[str, Any]:
    year_part = "" if package.ano is None else f":{package.ano}"
    file_id = f"{package.tipo_fonte}{year_part}:{package.arquivo_logico}"
    return {
        "resource_type": "package",
        "id": str(package.id),
        "href": f"/ingestion/historico/pacotes/{package.id}",
        "file_id": file_id,
        "member_name": None,
        "row_kind": None,
        "sha256": package.source_sha256,
        "coverage_status": package.coverage_status,
        "coverage_complete": package.coverage_status == "complete",
        "coverage_reason": package.coverage_message,
    }


def _member_reference(version: IngestionHistoryVersion) -> dict[str, Any]:
    year_part = "" if version.ano is None else f":{version.ano}"
    file_id = f"{version.tipo_fonte}{year_part}:{version.arquivo_logico}"
    return {
        "resource_type": "member",
        "id": str(version.id),
        "href": f"/ingestion/historico/versoes/{version.id}",
        "file_id": file_id,
        "member_name": version.membro,
        "row_kind": version.row_kind,
        "sha256": version.source_sha256,
        "coverage_status": version.coverage_status,
        "coverage_complete": version.coverage_status == "complete",
        "coverage_reason": version.coverage_message,
    }


def list_history_references_for_runs(
    db: Session, run_ids: list[str]
) -> dict[str, list[dict[str, Any]]]:
    """Return package manifests and standalone member versions for runs in bounded queries."""
    parsed_ids = [uuid.UUID(run_id) for run_id in set(run_ids)]
    if not parsed_ids:
        return {}
    packages = db.scalars(
        select(IngestionHistoryPackageVersion)
        .where(IngestionHistoryPackageVersion.ingestion_run_id.in_(parsed_ids))
        .order_by(IngestionHistoryPackageVersion.created_at.desc(), IngestionHistoryPackageVersion.id.desc())
    ).all()
    result: dict[str, list[dict[str, Any]]] = {}
    for package in packages:
        result.setdefault(str(package.ingestion_run_id), []).append(_package_reference(package))
    linked_to_run_package = (
        select(IngestionHistoryPackageMemberVersion.history_version_id)
        .join(
            IngestionHistoryPackageMember,
            IngestionHistoryPackageMember.id == IngestionHistoryPackageMemberVersion.package_member_id,
        )
        .join(
            IngestionHistoryPackageVersion,
            IngestionHistoryPackageVersion.id == IngestionHistoryPackageMember.package_version_id,
        )
        .where(
            IngestionHistoryPackageMemberVersion.history_version_id == IngestionHistoryVersion.id,
            IngestionHistoryPackageVersion.ingestion_run_id.in_(parsed_ids),
        )
        .exists()
    )
    standalone_versions = db.scalars(
        select(IngestionHistoryVersion)
        .where(
            IngestionHistoryVersion.ingestion_run_id.in_(parsed_ids),
            ~linked_to_run_package,
        )
        .order_by(IngestionHistoryVersion.created_at.desc(), IngestionHistoryVersion.id.desc())
    ).all()
    for version in standalone_versions:
        result.setdefault(str(version.ingestion_run_id), []).append(_member_reference(version))
    return result


def list_current_history_package_references(
    db: Session,
    scopes: list[tuple[str, int | None, str]],
) -> dict[tuple[str, int | None, str], list[dict[str, Any]]]:
    """Return each file's current complete package head for a page of logical files."""
    unique_scopes = list(dict.fromkeys(scopes))
    if not unique_scopes:
        return {}
    predicates = [
        and_(
            IngestionHistoryPackageHead.tipo_fonte == source,
            IngestionHistoryPackageHead.ano.is_(None)
            if year is None
            else IngestionHistoryPackageHead.ano == year,
            IngestionHistoryPackageHead.arquivo_logico == logical_file,
        )
        for source, year, logical_file in unique_scopes
    ]
    rows = db.execute(
        select(IngestionHistoryPackageHead, IngestionHistoryPackageVersion)
        .join(
            IngestionHistoryPackageVersion,
            IngestionHistoryPackageVersion.id == IngestionHistoryPackageHead.latest_version_id,
        )
        .where(or_(*predicates))
    ).all()
    return {
        (head.tipo_fonte, head.ano, head.arquivo_logico): [_package_reference(package)]
        for head, package in rows
    }


def list_current_history_member_references_for_file(
    db: Session,
    scopes: list[tuple[str, int | None, str]],
) -> dict[tuple[str, int | None, str], list[dict[str, Any]]]:
    """Return complete current member versions for simple non-package source files."""
    unique_scopes = list(dict.fromkeys(scopes))
    if not unique_scopes:
        return {}
    predicates = [
        and_(
            IngestionHistoryHead.tipo_fonte == source,
            IngestionHistoryHead.ano.is_(None) if year is None else IngestionHistoryHead.ano == year,
            IngestionHistoryHead.arquivo_logico == logical_file,
        )
        for source, year, logical_file in unique_scopes
    ]
    rows = db.execute(
        select(IngestionHistoryHead, IngestionHistoryVersion)
        .join(IngestionHistoryVersion, IngestionHistoryVersion.id == IngestionHistoryHead.latest_version_id)
        .where(or_(*predicates))
        .order_by(
            IngestionHistoryHead.tipo_fonte.asc(),
            IngestionHistoryHead.ano.asc(),
            IngestionHistoryHead.arquivo_logico.asc(),
            IngestionHistoryHead.membro.asc(),
            IngestionHistoryHead.row_kind.asc(),
        )
    ).all()
    result: dict[tuple[str, int | None, str], list[dict[str, Any]]] = {}
    for _head, version in rows:
        key = (version.tipo_fonte, version.ano, version.arquivo_logico)
        result.setdefault(key, []).append(_member_reference(version))
    return result


def list_current_history_member_references(
    db: Session,
    scopes: list[tuple[str, int | None, str, str]],
) -> dict[tuple[str, int | None, str, str], list[dict[str, Any]]]:
    """Return current complete row-kind versions for page members using the natural scope heads."""
    unique_scopes = list(dict.fromkeys(scopes))
    if not unique_scopes:
        return {}
    predicates = [
        and_(
            IngestionHistoryHead.tipo_fonte == source,
            IngestionHistoryHead.ano.is_(None) if year is None else IngestionHistoryHead.ano == year,
            IngestionHistoryHead.arquivo_logico == logical_file,
            IngestionHistoryHead.membro == member_name,
        )
        for source, year, logical_file, member_name in unique_scopes
    ]
    rows = db.execute(
        select(IngestionHistoryHead, IngestionHistoryVersion)
        .join(IngestionHistoryVersion, IngestionHistoryVersion.id == IngestionHistoryHead.latest_version_id)
        .where(or_(*predicates))
        .order_by(IngestionHistoryVersion.row_kind.asc())
    ).all()
    result: dict[tuple[str, int | None, str, str], list[dict[str, Any]]] = {}
    for head, version in rows:
        key = (head.tipo_fonte, head.ano, head.arquivo_logico, head.membro)
        result.setdefault(key, []).append(_member_reference(version))
    return result


def list_history_member_references_for_run(
    db: Session, run_id: str, member_names: list[str] | None = None
) -> dict[str, list[dict[str, Any]]]:
    """Return member versions published by a run or referenced by its package inventory."""
    parsed_run_id = uuid.UUID(run_id)
    names = list(dict.fromkeys(member_names or []))
    package_query = (
        select(IngestionHistoryVersion, IngestionHistoryPackageMember.member_name)
        .join(
            IngestionHistoryPackageMemberVersion,
            IngestionHistoryPackageMemberVersion.history_version_id == IngestionHistoryVersion.id,
        )
        .join(
            IngestionHistoryPackageMember,
            IngestionHistoryPackageMember.id == IngestionHistoryPackageMemberVersion.package_member_id,
        )
        .join(
            IngestionHistoryPackageVersion,
            IngestionHistoryPackageVersion.id == IngestionHistoryPackageMember.package_version_id,
        )
        .where(IngestionHistoryPackageVersion.ingestion_run_id == parsed_run_id)
    )
    direct_query = select(IngestionHistoryVersion, IngestionHistoryVersion.membro).where(
        IngestionHistoryVersion.ingestion_run_id == parsed_run_id
    )
    if names:
        package_query = package_query.where(IngestionHistoryPackageMember.member_name.in_(names))
        direct_query = direct_query.where(IngestionHistoryVersion.membro.in_(names))
    rows = list(db.execute(package_query).all()) + list(db.execute(direct_query).all())
    result: dict[str, list[dict[str, Any]]] = {}
    seen: set[tuple[uuid.UUID, str]] = set()
    for version, member_name in rows:
        key = (version.id, member_name)
        if key in seen:
            continue
        seen.add(key)
        ref = _member_reference(version)
        ref["member_name"] = member_name
        result.setdefault(member_name, []).append(ref)
    for references in result.values():
        references.sort(key=lambda ref: (ref["row_kind"] or "", ref["id"]))
    return result


def list_current_history_member_references_for_scope(
    db: Session,
    *,
    tipo_fonte: str,
    ano: int | None,
    arquivo_logico: str | None,
    member_name: str,
) -> list[dict[str, Any]]:
    predicates = [
        IngestionHistoryHead.tipo_fonte == tipo_fonte,
        IngestionHistoryHead.ano.is_(None) if ano is None else IngestionHistoryHead.ano == ano,
        IngestionHistoryHead.membro == member_name,
    ]
    if arquivo_logico is not None:
        predicates.append(IngestionHistoryHead.arquivo_logico == arquivo_logico)
    rows = db.execute(
        select(IngestionHistoryHead, IngestionHistoryVersion)
        .join(IngestionHistoryVersion, IngestionHistoryVersion.id == IngestionHistoryHead.latest_version_id)
        .where(*predicates)
        .order_by(IngestionHistoryHead.arquivo_logico.asc(), IngestionHistoryVersion.row_kind.asc())
    ).all()
    return [_member_reference(version) for _, version in rows]


def _package_members_by_name(
    db: Session, package_id: uuid.UUID
) -> dict[str, dict[str, Any]]:
    return {
        member["member_name"]: member
        for member in list_history_package_members(db, package_id)
    }


def _package_diff(
    previous: dict[str, dict[str, Any]], current: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    for member_name in sorted(set(previous) | set(current)):
        before = previous.get(member_name)
        after = current.get(member_name)
        if before is None:
            changes.append({"change_type": "added", "member_name": member_name, "previous": None, "current": after})
        elif after is None:
            changes.append({"change_type": "removed", "member_name": member_name, "previous": before, "current": None})
        elif any(
            before.get(field) != after.get(field)
            for field in ("sha256", "size_bytes", "header", "status", "coverage_status")
        ):
            changes.append({"change_type": "updated", "member_name": member_name, "previous": before, "current": after})
    return changes


def _adjacent_package_summary(
    package: IngestionHistoryPackageVersion,
) -> dict[str, int] | None:
    if package.parent_version_id is None:
        return None
    if package.coverage_status != "complete":
        return None
    return {
        "added": int(package.added_member_count),
        "removed": int(package.removed_member_count),
        "updated": int(package.updated_member_count),
        "unchanged": int(package.unchanged_member_count),
    }


def list_history_packages(
    db: Session,
    *,
    file_id: str | None = None,
    run_id: str | None = None,
    sha256: str | None = None,
    cursor: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    query = select(IngestionHistoryPackageVersion).order_by(
        IngestionHistoryPackageVersion.created_at.desc(), IngestionHistoryPackageVersion.id.desc()
    )
    if file_id:
        source, year, logical_file = _parse_file_id(file_id)
        query = query.where(
            IngestionHistoryPackageVersion.tipo_fonte == source,
            IngestionHistoryPackageVersion.ano.is_(None) if year is None else IngestionHistoryPackageVersion.ano == year,
            IngestionHistoryPackageVersion.arquivo_logico == logical_file,
        )
    if run_id:
        try:
            parsed_run_id = uuid.UUID(run_id)
        except ValueError:
            raise ValueError("run_id_invalido") from None
        query = query.where(IngestionHistoryPackageVersion.ingestion_run_id == parsed_run_id)
    if sha256:
        query = query.where(IngestionHistoryPackageVersion.source_sha256 == sha256)

    context = {"kind": "history-packages", "file_id": file_id, "run_id": run_id, "sha256": sha256}
    count_query = select(func.count()).select_from(query.order_by(None).subquery())
    total = int(db.scalar(count_query) or 0)
    if cursor:
        position = _page_context_cursor_decode(cursor, context=context)
        if not isinstance(position, list) or len(position) != 2:
            raise ValueError("cursor_historico_invalido")
        try:
            created_at = datetime.fromisoformat(str(position[0]))
            package_id = uuid.UUID(str(position[1]))
        except ValueError:
            raise ValueError("cursor_historico_invalido") from None
        query = query.where(
            or_(
                IngestionHistoryPackageVersion.created_at < created_at,
                (IngestionHistoryPackageVersion.created_at == created_at)
                & (IngestionHistoryPackageVersion.id < package_id),
            )
        )

    page_limit = min(max(limit, 1), 200)
    packages = db.scalars(query.limit(page_limit + 1)).all()
    has_more = len(packages) > page_limit
    packages = packages[:page_limit]
    next_cursor = None
    if has_more and packages:
        last = packages[-1]
        next_cursor = _page_context_cursor_encode(
            [last.created_at.isoformat(), str(last.id)], context=context
        )
    return {
        "items": [_public_package(db, package) for package in packages],
        "next_cursor": next_cursor,
        "total": total,
    }


def list_history_resources(
    db: Session,
    *,
    file_id: str | None = None,
    run_id: str | None = None,
    sha256: str | None = None,
    cursor: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Page member and package manifests together using a stable keyset cursor."""
    member_query = select(IngestionHistoryVersion)
    package_query = select(IngestionHistoryPackageVersion)
    if file_id:
        source, year, logical_file = _parse_file_id(file_id)
        member_filter = [
            IngestionHistoryVersion.tipo_fonte == source,
            IngestionHistoryVersion.arquivo_logico == logical_file,
        ]
        package_filter = [
            IngestionHistoryPackageVersion.tipo_fonte == source,
            IngestionHistoryPackageVersion.arquivo_logico == logical_file,
        ]
        if year is None:
            member_filter.append(IngestionHistoryVersion.ano.is_(None))
            package_filter.append(IngestionHistoryPackageVersion.ano.is_(None))
        else:
            member_filter.append(IngestionHistoryVersion.ano == year)
            package_filter.append(IngestionHistoryPackageVersion.ano == year)
        member_query = member_query.where(*member_filter)
        package_query = package_query.where(*package_filter)
    if run_id:
        try:
            parsed_run_id = uuid.UUID(run_id)
        except ValueError:
            raise ValueError("run_id_invalido") from None
        member_query = member_query.where(IngestionHistoryVersion.ingestion_run_id == parsed_run_id)
        package_query = package_query.where(IngestionHistoryPackageVersion.ingestion_run_id == parsed_run_id)
    if sha256:
        member_query = member_query.where(IngestionHistoryVersion.source_sha256 == sha256)
        package_query = package_query.where(IngestionHistoryPackageVersion.source_sha256 == sha256)

    context = {"kind": "history-resources", "file_id": file_id, "run_id": run_id, "sha256": sha256}
    total = int(db.scalar(select(func.count()).select_from(member_query.subquery())) or 0)
    total += int(db.scalar(select(func.count()).select_from(package_query.subquery())) or 0)
    cursor_position = _page_context_cursor_decode(cursor, context=context)
    if cursor_position is not None and len(cursor_position) != 3:
        raise ValueError("cursor_historico_invalido")
    if cursor_position is not None:
        try:
            created_at = datetime.fromisoformat(str(cursor_position[0]))
            resource_id = uuid.UUID(str(cursor_position[1]))
            resource_type = str(cursor_position[2])
        except ValueError:
            raise ValueError("cursor_historico_invalido") from None
        if resource_type not in {"member", "package"}:
            raise ValueError("cursor_historico_invalido")
        member_query = member_query.where(
            or_(
                IngestionHistoryVersion.created_at < created_at,
                (IngestionHistoryVersion.created_at == created_at) & (IngestionHistoryVersion.id < resource_id),
                (IngestionHistoryVersion.created_at == created_at)
                & (IngestionHistoryVersion.id == resource_id)
                & (resource_type == "package"),
            )
        )
        package_query = package_query.where(
            or_(
                IngestionHistoryPackageVersion.created_at < created_at,
                (IngestionHistoryPackageVersion.created_at == created_at)
                & (IngestionHistoryPackageVersion.id < resource_id),
            )
        )

    page_limit = min(max(limit, 1), 200)
    members = db.scalars(
        member_query.order_by(IngestionHistoryVersion.created_at.desc(), IngestionHistoryVersion.id.desc()).limit(
            page_limit + 1
        )
    ).all()
    packages = db.scalars(
        package_query.order_by(
            IngestionHistoryPackageVersion.created_at.desc(), IngestionHistoryPackageVersion.id.desc()
        ).limit(page_limit + 1)
    ).all()
    resources: list[tuple[datetime, str, str, dict[str, Any]]] = []
    resources.extend(
        (item.created_at, str(item.id), "member", _public_version(item)) for item in members
    )
    resources.extend(
        (item.created_at, str(item.id), "package", _public_package(db, item)) for item in packages
    )
    resources.sort(key=lambda row: (row[0], row[1], row[2]), reverse=True)
    has_more = len(resources) > page_limit
    resources = resources[:page_limit]
    next_cursor = None
    if has_more and resources:
        last = resources[-1]
        next_cursor = _page_context_cursor_encode(
            [last[0].isoformat(), last[1], last[2]], context=context
        )
    return {"items": [resource[3] for resource in resources], "next_cursor": next_cursor, "total": total}


def get_history_resource(db: Session, resource_id: str) -> dict[str, Any] | None:
    member = get_history_version(db, resource_id)
    if member is not None:
        return {"resource_type": "member", **member}
    return get_history_package(db, resource_id)


def resolve_package_member_version(
    db: Session,
    *,
    package_id: str,
    member_name: str,
    row_kind: str | None = None,
) -> dict[str, Any]:
    """Resolve one package member's row-kind version, rejecting ambiguous projections."""
    try:
        package_uuid = uuid.UUID(package_id)
    except ValueError:
        raise ValueError("versao_pacote_invalida") from None
    package = db.get(IngestionHistoryPackageVersion, package_uuid)
    if package is None:
        raise ValueError("versao_pacote_nao_encontrada")
    member = db.scalar(
        select(IngestionHistoryPackageMember).where(
            IngestionHistoryPackageMember.package_version_id == package_uuid,
            IngestionHistoryPackageMember.member_name == member_name,
        )
    )
    if member is None:
        raise ValueError("member_name_nao_encontrado_no_pacote")
    version_ids = db.scalars(
        select(IngestionHistoryPackageMemberVersion.history_version_id).where(
            IngestionHistoryPackageMemberVersion.package_member_id == member.id
        )
    ).all()
    versions = [
        version
        for version_id in version_ids
        if (version := db.get(IngestionHistoryVersion, version_id)) is not None
    ]
    if row_kind is not None:
        versions = [version for version in versions if version.row_kind == row_kind]
    if not versions:
        raise ValueError("cobertura_historica_incompleta")
    if len(versions) > 1:
        raise ValueError("row_kind_obrigatorio")
    return _public_version(versions[0])


def validate_package_base_ancestor(db: Session, *, package_id: str, base_package_id: str) -> None:
    try:
        target_id = uuid.UUID(package_id)
        base_id = uuid.UUID(base_package_id)
    except ValueError:
        raise ValueError("versao_pacote_invalida") from None
    target = db.get(IngestionHistoryPackageVersion, target_id)
    base = db.get(IngestionHistoryPackageVersion, base_id)
    if target is None:
        raise ValueError("versao_pacote_nao_encontrada")
    if base is None:
        raise ValueError("versao_base_nao_encontrada")
    if target.scope_key != base.scope_key or target.contract_version != base.contract_version:
        raise ValueError("versoes_incompativeis")
    ancestor_id = target.parent_version_id
    seen: set[uuid.UUID] = set()
    while ancestor_id is not None and ancestor_id not in seen:
        if ancestor_id == base.id:
            return
        seen.add(ancestor_id)
        ancestor = db.get(IngestionHistoryPackageVersion, ancestor_id)
        ancestor_id = None if ancestor is None else ancestor.parent_version_id
    raise ValueError("versoes_incompativeis")


def get_history_package(db: Session, package_id: str) -> dict[str, Any] | None:
    try:
        parsed_id = uuid.UUID(package_id)
    except ValueError:
        return None
    package = db.get(IngestionHistoryPackageVersion, parsed_id)
    return None if package is None else _public_package(db, package, include_members=True)


def iter_history_package_changes(
    db: Session,
    package_id: str,
    *,
    base_package_id: str | None = None,
    member_name: str | None = None,
    change_type: str | None = None,
    cursor: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    try:
        target_id = uuid.UUID(package_id)
    except ValueError:
        raise ValueError("versao_pacote_invalida") from None
    target = db.get(IngestionHistoryPackageVersion, target_id)
    if target is None:
        raise ValueError("versao_pacote_nao_encontrada")
    if base_package_id is None:
        if target.parent_version_id is None:
            raise ValueError("base_historica_ausente")
        base = db.get(IngestionHistoryPackageVersion, target.parent_version_id)
    else:
        try:
            base = db.get(IngestionHistoryPackageVersion, uuid.UUID(base_package_id))
        except ValueError:
            raise ValueError("versao_base_nao_encontrada") from None
    if base is None:
        raise ValueError("versao_base_nao_encontrada")
    if base.scope_key != target.scope_key:
        raise ValueError("versoes_incompativeis")
    ancestor_id = target.parent_version_id
    ancestors: set[uuid.UUID] = set()
    while ancestor_id is not None and ancestor_id not in ancestors:
        if ancestor_id == base.id:
            break
        ancestors.add(ancestor_id)
        ancestor = db.get(IngestionHistoryPackageVersion, ancestor_id)
        ancestor_id = None if ancestor is None else ancestor.parent_version_id
    if ancestor_id != base.id:
        raise ValueError("versoes_incompativeis")
    if base.contract_version != target.contract_version:
        raise ValueError("contratos_de_comparacao_incompativeis")
    if target.coverage_status != "complete" or base.coverage_status != "complete":
        raise ValueError("cobertura_historica_incompleta")
    if change_type not in (None, "added", "removed", "updated"):
        raise ValueError("tipo_de_alteracao_invalido")

    context = {
        "kind": "history-package-changes",
        "package_id": str(target.id),
        "base_package_id": str(base.id),
        "member_name": member_name,
        "change_type": change_type,
    }
    position = _page_context_cursor_decode(cursor, context=context)
    after_name = None if position is None else str(position[0])
    if position is not None and len(position) != 1:
        raise ValueError("cursor_historico_invalido")
    before = _package_members_by_name(db, base.id)
    after = _package_members_by_name(db, target.id)
    changes = _package_diff(before, after)
    if member_name is not None:
        changes = [item for item in changes if item["member_name"] == member_name]
    if change_type is not None:
        changes = [item for item in changes if item["change_type"] == change_type]
    total = len(changes)
    if after_name is not None:
        changes = [item for item in changes if item["member_name"] > after_name]
    page_limit = min(max(limit, 1), 500)
    page = changes[:page_limit]
    next_cursor = None
    if len(changes) > page_limit and page:
        next_cursor = _page_context_cursor_encode([page[-1]["member_name"]], context=context)
    summary: dict[str, int] | None = None
    if member_name is None and change_type is None:
        all_changes = _package_diff(before, after)
        summary = {"added": 0, "removed": 0, "updated": 0}
        for item in all_changes:
            summary[item["change_type"]] += 1
        summary["unchanged"] = max(0, len(before) - summary["removed"] - summary["updated"])
    return {
        "version_id": str(target.id),
        "base_version_id": str(base.id),
        "coverage": {
            "status": target.coverage_status,
            "complete": target.coverage_status == "complete",
            "reason": target.coverage_message,
            "expected_members": [],
            "captured_members": [],
        },
        "summary": summary,
        "items": page,
        "next_cursor": next_cursor,
        "total": total,
    }
