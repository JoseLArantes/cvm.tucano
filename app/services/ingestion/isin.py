import csv
import hashlib
import io
import re
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

import boto3
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.companhia import Companhia
from app.models.ingestion import IngestionRun
from app.models.isin import ReferenciaIsin
from app.models.sincronizacao import ExecucaoSincronizacao
from app.services.ingestion.cnpj_registry import cnpj_tem_digitos_validos
from app.services.ingestion.staging import create_run, update_run_state

_HISTORY_BATCH_SIZE = 1000
_ISIN_LOGICAL_FILE = "EMISSOR.txt+NUMERACA.TXT"


def _lock(db: Session) -> None:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(20261121001)"))


def _isin_valido(value: str) -> bool:
    if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", value) is None:
        return False
    digits = "".join(char if char.isdigit() else str(ord(char) - 55) for char in value)
    return sum(sum(int(d) for d in str(int(char) * (1 + index % 2))) for index, char in enumerate(reversed(digits))) % 10 == 0


def _isin_emissor_history_key(row: dict[str, Any]) -> dict[str, Any]:
    return {"codigo_emissor": row.get("codigo_emissor")}


def _isin_reference_history_key(row: dict[str, Any]) -> dict[str, Any]:
    return {"codigo_isin": row.get("codigo_isin")}


def materializar_isin(db: Session) -> int:
    _lock(db)
    referencias = db.execute(select(ReferenciaIsin.cnpj_companhia, ReferenciaIsin.codigo_isin)).all()
    if not referencias:
        return 0
    por_cnpj: dict[str, list[str]] = defaultdict(list)
    for cnpj, codigo in referencias:
        por_cnpj[cnpj].append(codigo)
    alteradas = 0
    agora = datetime.now(UTC)
    for companhia in db.scalars(select(Companhia)).all():
        codigos = sorted(por_cnpj.get(companhia.cnpj_companhia, []))
        if companhia.codigos_isin != codigos:
            companhia.codigos_isin = codigos
            companhia.alterado_em = agora
            alteradas += 1
    return alteradas


def registrar_materializacao_isin(db: Session, run: IngestionRun | None) -> int:
    total = materializar_isin(db)
    if run is not None:
        referencia = db.scalar(
            select(IngestionRun)
            .where(IngestionRun.tipo_fonte == "isin", IngestionRun.status.in_(("sucesso", "sem_alteracao")))
            .order_by(IngestionRun.finished_at.desc(), IngestionRun.created_at.desc())
            .limit(1)
        )
        run.quality_summary = {
            **(run.quality_summary or {}),
            "companhias_isin_alteradas": total,
            "isin_ingestion_run_id": str(referencia.id) if referencia is not None else None,
        }
    return total


def importar_isin(db: Session, execucao: ExecucaoSincronizacao) -> dict[str, Any]:
    settings = get_settings()
    run = db.scalar(
        select(IngestionRun)
        .where(IngestionRun.execucao_sincronizacao_id == execucao.id)
        .order_by(IngestionRun.created_at.desc())
        .limit(1)
    )
    if run is None:
        run = create_run(db, tipo_fonte="isin", ano=None, execucao_sincronizacao_id=execucao.id, requested_by_task_id=execucao.id_tarefa)
    else:
        update_run_state(run, status="em_execucao", phase="acquire")
        run.finished_at = None
        run.message = None
    execucao.status = "em_execucao"
    execucao.mensagem_erro = None
    execucao.finalizada_em = None
    db.commit()
    history_writers: dict[str, Any] = {}
    history_versions_by_member: dict[str, list[Any]] = {
        "EMISSOR.txt": [],
        "NUMERACA.TXT": [],
    }
    member_sizes: dict[str, int] = {}
    try:
        client = boto3.client("s3", endpoint_url=settings.radar_cvm_r2_endpoint_url, region_name=settings.radar_cvm_r2_region,
                              aws_access_key_id=settings.radar_cvm_r2_access_key_id, aws_secret_access_key=settings.radar_cvm_r2_secret_access_key)
        member_digests: list[str] = []
        emissores: dict[str, str] = {}
        referencias: dict[str, str] = {}
        lidas = rejeitadas = 0
        filtradas_elegibilidade = 0
        emissor_incompleto = False
        numeracao_incompleta = False
        for key in ("emissores/EMISSOR.txt", "emissores/NUMERACA.TXT"):
            response = client.get_object(Bucket=settings.radar_cvm_r2_bucket, Key=key)
            body = response["Body"]
            member_name = key.rsplit("/", 1)[-1]
            member_sizes[member_name] = 0
            digest = hashlib.sha256()
            # Keep the download bounded in memory while parsing the source file.
            import tempfile
            with tempfile.TemporaryFile(mode="w+b") as tmp:
                for chunk in body.iter_chunks(chunk_size=1024 * 1024):
                    digest.update(chunk)
                    member_sizes[member_name] += len(chunk)
                    tmp.write(chunk)
                tmp.seek(0)
                reader = csv.reader(io.TextIOWrapper(tmp, encoding="utf-8-sig", newline=""), strict=True)
                from app.services.ingestion.history import HistoryWriter

                raw_writer = HistoryWriter(
                    db,
                    run=run,
                    member_name=member_name,
                    source_sha256=digest.hexdigest(),
                    contract_version="raw-delimited-text-v1",
                    row_kind="raw_text",
                    logical_file=member_name,
                    dataset=f"isin_{member_name.lower().replace('.', '_')}_raw",
                )
                history_writers[f"raw:{member_name}"] = raw_writer
                raw_batch: list[dict[str, Any]] = []
                for row in reader:
                    lidas += 1
                    raw_batch.append({"fields": row})
                    if len(raw_batch) >= _HISTORY_BATCH_SIZE:
                        raw_writer.write_rows(raw_batch)
                        raw_batch.clear()
                    if key.endswith("EMISSOR.txt"):
                        if len(row) < 3 or re.fullmatch(r"[A-Z0-9]{4}", row[0]) is None:
                            raise ValueError("Leiaute de emissor invalido")
                        if cnpj_tem_digitos_validos(row[2]):
                            if row[0] in emissores and emissores[row[0]] != row[2]:
                                raise ValueError("Emissor com CNPJs conflitantes")
                            emissores[row[0]] = row[2]
                        else:
                            emissor_incompleto = True
                    else:
                        if len(row) < 44:
                            raise ValueError("Leiaute de numeracao invalido")
                        if row[20] not in {"ACN", "A", "ARN", "Z"} or row[4][:2] not in {"ES", "EP", "EC", "EF"} or row[1] not in {"N", "A"} or row[42] != "A":
                            filtradas_elegibilidade += 1
                            continue
                        cnpj = emissores.get(row[3])
                        if not cnpj or not _isin_valido(row[2]):
                            rejeitadas += 1
                            numeracao_incompleta = True
                            continue
                        if row[2] in referencias and referencias[row[2]] != cnpj:
                            raise ValueError("ISIN associado a CNPJs conflitantes")
                        referencias[row[2]] = cnpj
                if raw_batch:
                    raw_writer.write_rows(raw_batch)
                raw_writer.finalize(complete=True)
            body.close()
            member_digests.append(digest.hexdigest())
        if not referencias:
            raise ValueError("Nenhum vinculo ISIN valido encontrado")

        emitter_writer = HistoryWriter(
            db,
            run=run,
            member_name="EMISSOR.txt",
            source_sha256=member_digests[0],
            contract_version="isin-normalized-v1",
            row_kind="isin_emissor",
            logical_file="EMISSOR.txt",
            dataset="isin_emissores",
            natural_key_fn=_isin_emissor_history_key,
        )
        emitter_writer.write_rows(
            {"codigo_emissor": codigo, "cnpj_companhia": cnpj}
            for codigo, cnpj in emissores.items()
        )
        history_writers["EMISSOR.txt"] = emitter_writer
        projection_source_sha256 = hashlib.sha256(":".join(member_digests).encode()).hexdigest()
        reference_writer = HistoryWriter(
            db,
            run=run,
            member_name="NUMERACA.TXT",
            source_sha256=projection_source_sha256,
            contract_version="isin-effective-projection-v1",
            row_kind="isin_referencia",
            logical_file="NUMERACA.TXT",
            dataset="isin_referencias",
            natural_key_fn=_isin_reference_history_key,
        )
        reference_writer.write_rows(
            {"codigo_isin": codigo_isin, "cnpj_companhia": cnpj}
            for codigo_isin, cnpj in referencias.items()
        )
        history_writers["NUMERACA.TXT"] = reference_writer
        _lock(db)
        atuais = dict(db.execute(select(ReferenciaIsin.codigo_isin, ReferenciaIsin.cnpj_companhia)).all())
        if atuais != referencias:
            db.execute(delete(ReferenciaIsin))
            db.add_all(ReferenciaIsin(codigo_isin=k, cnpj_companhia=v) for k, v in referencias.items())
        execucao.hash_arquivo = hashlib.sha256(":".join(member_digests).encode()).hexdigest()
        execucao.total_linhas_lidas = lidas
        execucao.total_inseridos = len(referencias.keys() - atuais.keys())
        execucao.total_atualizados = sum(k in atuais and atuais[k] != v for k, v in referencias.items())
        execucao.total_inalterados = sum(atuais.get(k) == v for k, v in referencias.items())
        execucao.total_rejeitados = rejeitadas
        execucao.status = "sem_alteracao" if atuais == referencias else "sucesso"
        execucao.finalizada_em = datetime.now(UTC)
        update_run_state(run, status=execucao.status, phase="complete", finished_at=execucao.finalizada_em,
                         quality_summary={
                             "sha256_emissor": member_digests[0],
                             "sha256_numeracao": member_digests[1],
                             "linhas_filtradas_elegibilidade": filtradas_elegibilidade,
                             "linhas_rejeitadas_projecao": rejeitadas,
                         })
        normalized_complete_by_member = {
            "EMISSOR.txt": not emissor_incompleto,
            "NUMERACA.TXT": not numeracao_incompleta,
        }
        effective_projection_id = None
        for member_name, complete in (
            ("EMISSOR.txt", not emissor_incompleto),
            ("NUMERACA.TXT", not numeracao_incompleta),
        ):
            writer = history_writers[member_name]
            version = writer.finalize(
                complete=complete,
                coverage_message=None if complete else "linhas_rejeitadas",
            )
            if version is not None:
                history_versions_by_member[member_name].append(version.id)
                if member_name == "NUMERACA.TXT":
                    effective_projection_id = version.id
            writer.close()
        for member_name in ("EMISSOR.txt", "NUMERACA.TXT"):
            raw_writer = history_writers[f"raw:{member_name}"]
            raw_version = raw_writer.finalize(complete=True)
            if raw_version is not None:
                history_versions_by_member[member_name].append(raw_version.id)
            raw_writer.close()
        if effective_projection_id is not None:
            history_versions_by_member["EMISSOR.txt"].append(effective_projection_id)

        from app.services.ingestion.history import HistoryPackageMemberInput, record_history_package

        package_members = []
        for member_name, member_digest in zip(
            ("EMISSOR.txt", "NUMERACA.TXT"), member_digests, strict=True
        ):
            projection_complete = all(normalized_complete_by_member.values())
            member_complete = normalized_complete_by_member[member_name] and projection_complete
            package_members.append(
                HistoryPackageMemberInput(
                    member_name=member_name,
                    sha256=member_digest,
                    size_bytes=member_sizes[member_name],
                    header=None,
                    status="captured" if member_complete else "partial",
                    coverage_status="complete" if member_complete else "partial",
                    history_version_ids=tuple(history_versions_by_member[member_name]),
                )
            )
        package_complete = all(normalized_complete_by_member.values())
        record_history_package(
            db,
            run=run,
            logical_file=_ISIN_LOGICAL_FILE,
            source_sha256=projection_source_sha256,
            members=package_members,
            complete=package_complete,
            coverage_message=None if package_complete else "linhas_rejeitadas_na_projecao",
        )
        history_writers.clear()
        db.commit()
        return {"status": execucao.status, "execucao_id": str(execucao.id)}
    except Exception as exc:
        for writer in history_writers.values():
            writer.close()
        db.rollback()
        execucao.status = "falha"
        execucao.mensagem_erro = str(exc)
        execucao.finalizada_em = datetime.now(UTC)
        update_run_state(run, status="falha", phase="complete", message=str(exc), finished_at=execucao.finalizada_em)
        db.commit()
        raise
