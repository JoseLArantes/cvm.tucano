import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.ingestion import (
    IngestionCancellationRequest,
    IngestionFile,
    IngestionFileMember,
    IngestionPhaseExecution,
    IngestionRow,
    IngestionRun,
    QuarantineItem,
    SourceArtifactSnapshot,
    SourceDeliverySnapshot,
    SourceMemberSnapshot,
)
from app.models.ingestion_queue import IngestionQueueItem
from app.models.sincronizacao import ExecucaoSincronizacao, HistoricoAlteracaoCampo
from app.services.ingestion.scheduling import (
    adotar_ou_criar_execucao_sincronizacao,
    criar_execucao_sincronizacao_agendada,
)


def test_execucao_agendada_e_adotada_pelo_worker(db_session: Session) -> None:
    task_id = str(uuid.uuid4())
    execucao_agendada = criar_execucao_sincronizacao_agendada(
        db_session,
        tipo_fonte="itr",
        ano=2025,
        task_id=task_id,
    )
    db_session.commit()

    execucao_em_execucao = adotar_ou_criar_execucao_sincronizacao(
        db_session,
        tipo_fonte="itr",
        ano=2025,
        task_id=task_id,
        arquivo="itr_cia_aberta_2025.zip",
        url="http://exemplo/itr_cia_aberta_2025.zip",
        tipo_execucao="arquivo_zip",
    )
    db_session.commit()

    assert execucao_em_execucao.id == execucao_agendada.id
    assert execucao_em_execucao.status == "em_execucao"
    assert (
        db_session.query(ExecucaoSincronizacao)
        .filter(ExecucaoSincronizacao.id_tarefa == task_id)
        .count()
        == 1
    )


def test_admin_sincronizacao_tudo_agenda_tarefas(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.worker.tasks.despachar_fila_ingestao_task.delay", lambda: None)

    resposta = client.post("/ingestion/sincronizacoes/tudo/2025?force_reimport=true")
    assert resposta.status_code == 200
    payload = resposta.json()
    assert payload["status"] == "agendada"
    assert len(payload["tarefas"]) == 8
    assert payload["tarefas"][0]["tipo_fonte"] == "cadastro"
    assert payload["tarefas"][0]["ano"] is None
    assert payload["lote_id"]
    assert all(item["lote_id"] == payload["lote_id"] for item in payload["tarefas"])
    assert [item["ano"] for item in payload["tarefas"][1:]] == [2025] * 7
    task_ids = [item["id_tarefa"] for item in payload["tarefas"]]
    execucoes = (
        db_session.query(ExecucaoSincronizacao)
        .filter(ExecucaoSincronizacao.id_tarefa.in_(task_ids))
        .all()
    )
    assert len(execucoes) == 8
    assert {execucao.status for execucao in execucoes} == {"agendada"}
    assert {execucao.tipo_execucao for execucao in execucoes} == {"arquivo_simples", "arquivo_zip"}
    queue_items = (
        db_session.query(IngestionQueueItem)
        .filter(IngestionQueueItem.batch_id == uuid.UUID(payload["lote_id"]))
        .order_by(IngestionQueueItem.sequence)
        .all()
    )
    assert len(queue_items) == 8
    assert {item.status for item in queue_items} == {"queued"}
    assert [item.kind for item in queue_items] == ["cadastro", *(["zip_prepare"] * 7)]

    resposta_fila = client.get("/ingestion/queue")
    assert resposta_fila.status_code == 200
    lote = resposta_fila.json()["dados"][0]
    assert lote["lote_id"] == payload["lote_id"]
    assert lote["solicitado_em"]
    assert len(lote["itens"]) == 8
    assert all("solicitado_em" not in item for item in lote["itens"])


def test_admin_fontes_endpoints_expoem_registry(client: TestClient) -> None:
    resposta_lista = client.get("/ingestion/fontes")
    resposta_detalhe = client.get("/ingestion/fontes/fre")
    resposta_inexistente = client.get("/ingestion/fontes/inexistente")

    assert resposta_lista.status_code == 200
    dados = resposta_lista.json()["dados"]
    assert [item["fonte"] for item in dados[:8]] == ["cadastro", "dfp", "itr", "fre", "fca", "ipe", "vlmo", "cgvn"]
    assert resposta_detalhe.status_code == 200
    detalhe = resposta_detalhe.json()
    assert detalhe["fonte"] == "fre"
    assert detalhe["datasets_opcionais"] == 56
    assert len(detalhe["datasets"]) == 61
    assert detalhe["datasets"][0]["dataset"] == "documentos"
    assert resposta_inexistente.status_code == 404


def test_admin_sincronizacao_vlmo_agenda_tarefa(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.worker.tasks.despachar_fila_ingestao_task.delay", lambda: None)

    resposta = client.post("/ingestion/sincronizacoes/vlmo/2025?force_reimport=true")

    assert resposta.status_code == 200
    payload = resposta.json()
    assert payload["status"] == "agendada"
    assert payload["lote_id"]
    execucao = (
        db_session.query(ExecucaoSincronizacao)
        .filter(ExecucaoSincronizacao.id_tarefa == payload["id_tarefa"])
        .one()
    )
    assert execucao.tipo_fonte == "vlmo"
    assert execucao.ano == 2025
    assert execucao.status == "agendada"
    item = db_session.query(IngestionQueueItem).filter_by(task_id=payload["id_tarefa"]).one()
    assert item.status == "queued"
    assert item.task_args == [2025]
    assert item.task_kwargs == {"force_reimport": True}
    assert str(item.batch_id) == payload["lote_id"]


def test_admin_fontes_auditar_expoe_resposta_estruturada(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.api.routers.admin.build_dataset_discovery_audit",
        lambda **kwargs: {
            "ano": kwargs.get("year"),
            "fontes": [
                {
                    "fonte": "fre",
                    "familia": "formulario_referencia",
                    "descricao": "FRE MVP",
                    "status_suporte": "suportado",
                    "artifact_type": "annual_zip_replacement",
                    "update_cadence": "weekday_or_weekly",
                    "remote_probe_strategy": "ckan_head_sha",
                    "version_semantics": "all_versions_retained",
                    "reconcile_policy": "artifact_member_replace",
                    "ano": 2025,
                    "url": "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_2025.zip",
                    "arquivo_principal": "fre_cia_aberta_2025.zip",
                    "acessivel": True,
                    "sha256": "abc",
                    "tamanho_bytes": 10,
                    "datasets_esperados": 6,
                    "datasets_encontrados": 6,
                    "datasets_faltantes": 0,
                    "drift_summary": {"required_member_missing": [], "optional_member_missing": []},
                    "datasets": [],
                    "observacoes": None,
                }
            ],
            "total_fontes": 1,
            "total_fontes_acessiveis": 1,
            "total_datasets_faltantes": 0,
            "novidades": {"source_url": "https://dados.cvm.gov.br/pages/novidades", "highlights": [], "total_highlights": 0},
        },
    )

    resposta = client.post("/ingestion/fontes/auditar", json={"ano": 2025, "fontes": ["fre"]})

    assert resposta.status_code == 200
    payload = resposta.json()
    assert payload["ano"] == 2025
    assert payload["total_fontes"] == 1
    assert payload["fontes"][0]["fonte"] == "fre"
    assert payload["fontes"][0]["datasets_faltantes"] == 0
    assert payload["fontes"][0]["artifact_type"] == "annual_zip_replacement"
    assert payload["novidades"]["source_url"] == "https://dados.cvm.gov.br/pages/novidades"


def test_admin_reprocessar_arquivo_valida_registry_para_csv_e_zip(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    from app.models.ingestion import IngestionFile, IngestionRun

    # Seed parent executions for CSV member reprocessing
    for fonte, ano in (("fre", 2025), ("itr", 2026), ("ipe", 2025), ("vlmo", 2025)):
        exec_pai = ExecucaoSincronizacao(
            id=uuid.uuid4(),
            tipo_fonte=fonte,
            ano=ano,
            arquivo=f"{fonte}_cia_aberta_{ano}.zip",
            url=f"http://example.com/{fonte}",
            status="sucesso",
            tipo_execucao="arquivo_zip",
        )
        db_session.add(exec_pai)
        db_session.flush()
        
        run = IngestionRun(
            id=uuid.uuid4(),
            execucao_sincronizacao_id=exec_pai.id,
            tipo_fonte=fonte,
            ano=ano,
            status="sucesso",
            phase="complete",
        )
        db_session.add(run)
        db_session.flush()
        
        file = IngestionFile(
            id=uuid.uuid4(),
            ingestion_run_id=run.id,
            source_url=exec_pai.url,
            source_filename=exec_pai.arquivo,
            content_sha256="abc",
            content_length_bytes=1000,
        )
        db_session.add(file)
        db_session.flush()
        
    db_session.commit()

    published: list[dict[str, object]] = []

    def fake_apply_async(*, args: tuple[object, ...] = (), kwargs: dict[str, object] | None = None, task_id: str) -> SimpleNamespace:
        published.append({"args": args, "kwargs": kwargs or {}, "task_id": task_id})
        return SimpleNamespace(id=task_id)

    for task_name in (
        "sincronizar_dfp_task",
        "sincronizar_fre_task",
        "sincronizar_fca_task",
        "sincronizar_ipe_task",
        "sincronizar_vlmo_task",
    ):
        monkeypatch.setattr(f"app.api.routers.admin.{task_name}.apply_async", fake_apply_async)
    monkeypatch.setattr("app.worker.tasks.sincronizar_member_task.apply_async", fake_apply_async)

    resposta_zip = client.post("/ingestion/sincronizacoes/reprocessar-arquivo", json={"arquivo": "dfp_cia_aberta_2025.zip"})
    resposta_csv = client.post(
        "/ingestion/sincronizacoes/reprocessar-arquivo",
        json={"arquivo": "fre_cia_aberta_2025.csv", "ano": 2025},
    )
    resposta_itr_csv_maiusculo = client.post(
        "/ingestion/sincronizacoes/reprocessar-arquivo",
        json={"arquivo": "itr_cia_aberta_BPA_con_2026.csv", "ano": 2026},
    )
    resposta_fca = client.post("/ingestion/sincronizacoes/reprocessar-arquivo", json={"arquivo": "fca_cia_aberta_2025.zip"})
    resposta_ipe_zip = client.post(
        "/ingestion/sincronizacoes/reprocessar-arquivo", json={"arquivo": "ipe_cia_aberta_2025.zip"}
    )
    resposta_ipe_csv = client.post(
        "/ingestion/sincronizacoes/reprocessar-arquivo",
        json={"arquivo": "ipe_cia_aberta_2025.csv", "ano": 2025},
    )
    resposta_vlmo_zip = client.post(
        "/ingestion/sincronizacoes/reprocessar-arquivo", json={"arquivo": "vlmo_cia_aberta_2025.zip"}
    )
    resposta_vlmo_csv = client.post(
        "/ingestion/sincronizacoes/reprocessar-arquivo",
        json={"arquivo": "vlmo_cia_aberta_con_2025.csv", "ano": 2025},
    )
    resposta_invalida = client.post(
        "/ingestion/sincronizacoes/reprocessar-arquivo",
        json={"arquivo": "arquivo_inexistente_2025.csv", "ano": 2025},
    )

    assert resposta_zip.status_code == 200
    assert resposta_zip.json()["tarefas"][0]["tipo_fonte"] == "dfp"
    resposta_zip_task_id = resposta_zip.json()["tarefas"][0]["id_tarefa"]
    uuid.UUID(resposta_zip_task_id)
    assert resposta_csv.status_code == 200
    assert resposta_csv.json()["tarefas"][0]["tipo_fonte"] == "fre_membro"
    assert resposta_itr_csv_maiusculo.status_code == 200
    assert resposta_itr_csv_maiusculo.json()["tarefas"][0]["tipo_fonte"] == "itr_membro"
    resposta_itr_csv_task_id = resposta_itr_csv_maiusculo.json()["tarefas"][0]["id_tarefa"]
    exec_itr_member = (
        db_session.query(ExecucaoSincronizacao)
        .filter(ExecucaoSincronizacao.id_tarefa == resposta_itr_csv_task_id)
        .one()
    )
    assert exec_itr_member.arquivo == "itr_cia_aberta_BPA_con_2026.csv"
    assert exec_itr_member.status == "agendada"
    assert resposta_fca.status_code == 200
    assert resposta_fca.json()["tarefas"][0]["tipo_fonte"] == "fca"
    assert resposta_ipe_zip.status_code == 200
    assert resposta_ipe_zip.json()["tarefas"][0]["tipo_fonte"] == "ipe"
    assert resposta_ipe_csv.status_code == 200
    assert resposta_ipe_csv.json()["tarefas"][0]["tipo_fonte"] == "ipe_membro"
    assert resposta_vlmo_zip.status_code == 200
    assert resposta_vlmo_zip.json()["tarefas"][0]["tipo_fonte"] == "vlmo"
    assert resposta_vlmo_csv.status_code == 200
    assert resposta_vlmo_csv.json()["tarefas"][0]["tipo_fonte"] == "vlmo_membro"
    assert resposta_invalida.status_code == 422

    resposta_forcada = client.post(
        "/ingestion/sincronizacoes/reprocessar-arquivo",
        json={"arquivo": "dfp_cia_aberta_2025.zip", "force_reimport": True},
    )
    assert resposta_forcada.status_code == 200
    resposta_forcada_task_id = resposta_forcada.json()["tarefas"][0]["id_tarefa"]
    uuid.UUID(resposta_forcada_task_id)
    fila_reprocessamento = (
        db_session.query(IngestionQueueItem)
        .filter(IngestionQueueItem.task_id == resposta_forcada_task_id)
        .one()
    )
    assert fila_reprocessamento.status == "queued"
    assert fila_reprocessamento.kind == "zip_prepare"
    assert published == []


def test_admin_dashboard_quarentena_alteracoes(client: TestClient, db_session: Session) -> None:
    agora = datetime.now(UTC)
    execucao_id = uuid.uuid4()
    entidade_id = uuid.uuid4()
    db_session.add(
        ExecucaoSincronizacao(
            id=execucao_id,
            tipo_fonte="dfp",
            ano=2025,
            arquivo="dfp_cia_aberta_2025.zip",
            url="http://exemplo",
            hash_arquivo="abc",
            iniciada_em=agora,
            finalizada_em=agora,
            status="sucesso",
            total_linhas_lidas=10,
            total_inseridos=8,
            total_atualizados=1,
            total_inalterados=1,
            total_rejeitados=2,
            mensagem_erro=None,
        )
    )
    db_session.flush()
    run = IngestionRun(
        id=uuid.uuid4(),
        execucao_sincronizacao_id=execucao_id,
        tipo_fonte="dfp",
        ano=2025,
        status="sucesso",
        phase="complete",
    )
    db_session.add(run)
    db_session.flush()
    row = IngestionRow(
        ingestion_run_id=run.id,
        ingestion_file_member_id=uuid.uuid4(),
        arquivo_origem="dfp_cia_aberta_2025.csv",
        ano_origem=2025,
        linha_origem=5,
        raw_data={"CNPJ_CIA": "000"},
        raw_hash="1",
        row_kind="dfp_documento",
        validation_status="invalid",
    )
    db_session.add(row)
    db_session.flush()
    db_session.add(
        QuarantineItem(
            ingestion_run_id=run.id,
            ingestion_row_id=row.id,
            execucao_sincronizacao_id=execucao_id,
            arquivo_origem="dfp_cia_aberta_2025.csv",
            ano_origem=2025,
            linha_origem=5,
            row_kind="dfp_documento",
            status="pendente",
            motivo_codigo="companhia_nao_encontrada",
            severidade="error",
            reparavel=True,
            tentativas_reprocessamento=0,
            created_at=agora,
        )
    )
    db_session.add(
        HistoricoAlteracaoCampo(
            entidade="documentos_financeiros",
            entidade_id=entidade_id,
            companhia_id=None,
            campo="denominacao_companhia",
            valor_anterior="A",
            valor_novo="B",
            alterado_em=agora,
            execucao_sincronizacao_id=execucao_id,
            arquivo_origem="dfp_cia_aberta_2025.csv",
            ano_origem=2025,
        )
    )
    db_session.commit()

    resposta_dashboard = client.get("/ingestion/dashboard")
    assert resposta_dashboard.status_code == 200
    assert resposta_dashboard.json()["total_execucoes"] == 1
    assert "total_quarentena_pendente" in resposta_dashboard.json()
    assert "total_rejeitados" in resposta_dashboard.json()

    resposta_quarentena = client.get("/ingestion/quarentena")
    assert resposta_quarentena.status_code == 200
    assert resposta_quarentena.json()["paginacao"]["total"] == 1

    resposta_alteracoes = client.get("/ingestion/alteracoes")
    assert resposta_alteracoes.status_code == 200
    assert resposta_alteracoes.json()["paginacao"]["total"] == 1


def test_ingestion_history_versions_and_records_contract(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.ingestion import history, history_package_api

    version_id = uuid.uuid4()
    calls: dict[str, Any] = {}
    version = {
        "id": str(version_id),
        "file_id": "cadastro:cad_cia_aberta.csv",
        "tipo_fonte": "cadastro",
        "ano": None,
        "member_name": "cad_cia_aberta.csv",
        "run_id": str(uuid.uuid4()),
        "sha256": "a" * 64,
        "contract_version": "normalized-record-v1",
        "captured_at": datetime.now(UTC),
        "parent_version_id": None,
        "dataset": "cadastro",
        "row_kind": "companhia",
        "status": "published",
        "is_base_snapshot": True,
        "coverage": {"status": "complete", "complete": True, "reason": None},
        "counts": {"records": 1, "inserted": 1, "removed": 0, "updated": 0, "unchanged": 0},
    }

    def list_versions(db: Session, **kwargs: Any) -> dict[str, Any]:
        calls["versions"] = kwargs
        return {"items": [version], "next_cursor": "next", "total": 1}

    def get_version(db: Session, candidate_id: str) -> dict[str, Any] | None:
        calls["version_id"] = candidate_id
        return version if candidate_id == str(version_id) else None

    def list_records(db: Session, candidate_id: str, member_name: str, **kwargs: Any) -> dict[str, Any]:
        calls["records"] = {"member_name": member_name, **kwargs}
        return {
            "items": [
                {
                    "identity_hash": "private-hash",
                    "content_hash": "private-content-hash",
                    "occurrence": 0,
                    "natural_key": {"codigo_cvm": "12345"},
                    "values": {"denominacao_social": "Teste S.A."},
                }
            ],
            "next_cursor": None,
            "total": 1,
        }

    monkeypatch.setattr(history_package_api, "list_history_resources", list_versions)
    monkeypatch.setattr(history, "get_history_version", get_version)
    monkeypatch.setattr(
        history_package_api,
        "get_history_resource",
        lambda db, candidate_id: {"resource_type": "member", **version}
        if candidate_id == str(version_id)
        else None,
    )
    monkeypatch.setattr(history, "iter_history_records", list_records)

    response = client.get(
        "/ingestion/historico/versoes",
        params={"file_id": version["file_id"], "limit": 25},
    )
    assert response.status_code == 200
    assert response.json()["items"][0]["sha256"] == "a" * 64
    assert response.json()["items"][0]["dataset"] == "cadastro"
    assert response.json()["items"][0]["is_base_snapshot"] is True
    assert response.json()["items"][0]["base_version_id"] is None
    assert response.json()["total"] == 1
    assert calls["versions"]["file_id"] == version["file_id"]
    assert calls["versions"]["limit"] == 25

    response = client.get(
        f"/ingestion/historico/versoes/{version_id}/registros",
        params={"key": '{"codigo_cvm":"12345"}'},
    )
    assert response.status_code == 200
    assert response.json()["items"][0]["values"]["denominacao_social"] == "Teste S.A."
    assert "identity_hash" not in response.json()["items"][0]
    assert "content_hash" not in response.json()["items"][0]
    assert response.json()["items"][0]["occurrences"] == 1
    assert calls["records"]["member_name"] == "cad_cia_aberta.csv"
    assert calls["records"]["key_filter"] == {"codigo_cvm": "12345"}

    response = client.get(
        f"/ingestion/historico/versoes/{uuid.uuid4()}/registros",
    )
    assert response.status_code == 404

    response = client.get(
        f"/ingestion/historico/versoes/{version_id}/registros",
        params={"key": "[]"},
    )
    assert response.status_code == 422


def test_ingestion_history_records_resolve_package_member_and_projection(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.ingestion import history, history_package_api

    package_id = uuid.uuid4()
    history_version_id = uuid.uuid4()
    package = {"resource_type": "package", "id": str(package_id)}
    version = {
        "id": str(history_version_id),
        "member_name": "dataset.csv",
        "row_kind": "normalized",
        "coverage": {"status": "complete", "complete": True, "reason": None},
    }
    monkeypatch.setattr(history_package_api, "get_history_resource", lambda db, candidate_id: package)
    monkeypatch.setattr(
        history_package_api,
        "resolve_package_member_version",
        lambda db, **kwargs: version,
    )
    monkeypatch.setattr(
        history,
        "iter_history_records",
        lambda db, candidate_id, member_name, **kwargs: {"items": [], "next_cursor": None, "total": 0},
    )

    missing_member = client.get(f"/ingestion/historico/versoes/{package_id}/registros")
    assert missing_member.status_code == 422
    assert missing_member.json()["detail"] == "member_name_obrigatorio"

    response = client.get(
        f"/ingestion/historico/versoes/{package_id}/registros",
        params={"member_name": "dataset.csv", "row_kind": "normalized"},
    )
    assert response.status_code == 200
    assert response.json()["version_id"] == str(package_id)
    assert response.json()["history_version_id"] == str(history_version_id)


def test_ingestion_history_changes_without_member_returns_package_structure(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.ingestion import history_package_api

    package_id = uuid.uuid4()
    package = {"resource_type": "package", "id": str(package_id)}
    monkeypatch.setattr(history_package_api, "get_history_resource", lambda db, candidate_id: package)
    monkeypatch.setattr(
        history_package_api,
        "iter_history_package_changes",
        lambda db, candidate_id, **kwargs: {
            "version_id": candidate_id,
            "base_version_id": str(uuid.uuid4()),
            "coverage": {"status": "complete", "complete": True, "reason": None},
            "summary": {"added": 1, "removed": 0, "updated": 0, "unchanged": 0},
            "items": [
                {
                    "change_type": "added",
                    "member_name": "new.csv",
                    "previous": None,
                    "current": {
                        "member_name": "new.csv",
                        "sha256": "a" * 64,
                        "size_bytes": 10,
                        "header": ["id"],
                        "status": "captured",
                        "coverage_status": "complete",
                        "history_version_ids": [],
                    },
                }
            ],
            "next_cursor": None,
            "total": 1,
        },
    )

    response = client.get(f"/ingestion/historico/versoes/{package_id}/alteracoes")
    assert response.status_code == 200
    assert response.json()["resource_type"] == "package"
    assert response.json()["items"][0]["member_name"] == "new.csv"


def test_ingestion_history_changes_maps_before_after_fields(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.ingestion import history, history_package_api

    version_id = uuid.uuid4()
    version = {
        "id": str(version_id),
        "file_id": "dfp:2024:dfp_cia_aberta_2024.zip",
        "tipo_fonte": "dfp",
        "ano": 2024,
        "member_name": "dfp_cia_aberta_DRE_ind_2024.csv",
        "run_id": str(uuid.uuid4()),
        "sha256": "b" * 64,
        "contract_version": "normalized-record-v1",
        "captured_at": datetime.now(UTC),
        "parent_version_id": str(uuid.uuid4()),
        "coverage": {"status": "complete", "complete": True, "reason": None},
        "counts": {"records": 1, "inserted": 0, "removed": 0, "updated": 1, "unchanged": 0},
    }
    monkeypatch.setattr(history_package_api, "get_history_resource", lambda db, candidate_id: {"resource_type": "member", **version})
    calls: dict[str, Any] = {}

    def list_changes(db: Session, candidate_id: str, member_name: str, **kwargs: Any) -> dict[str, Any]:
        calls.update(kwargs)
        if kwargs.get("change_type") == "inserted":
            item = SimpleNamespace(
                change_type="inserted",
                natural_key={"codigo_conta": "3.01"},
                before=None,
                after={"valor": "12.00"},
                fields={},
            )
        elif kwargs.get("change_type") == "variants_changed":
            item = SimpleNamespace(
                change_type="variants_changed",
                natural_key={"codigo_conta": "3.01"},
                before=[{"valor": "10.00"}],
                after=[{"valor": "12.00"}],
                fields={},
            )
        else:
            item = SimpleNamespace(
                change_type="updated",
                natural_key={"codigo_conta": "3.01"},
                before={"valor": "10.00"},
                after={"valor": "12.00"},
                fields={"valor": {"before": "10.00", "after": "12.00"}},
            )
        return {
            "items": [
                item
            ],
            "next_cursor": None,
            "total": 1,
        }

    monkeypatch.setattr(history, "iter_history_changes", list_changes)

    response = client.get(f"/ingestion/historico/versoes/{version_id}/alteracoes")
    assert response.status_code == 200
    payload = response.json()
    assert payload["items"][0]["previous"] == {"valor": "10.00"}
    assert payload["items"][0]["current"] == {"valor": "12.00"}
    assert payload["items"][0]["changed_fields"] == [
        {"path": "valor", "previous": "10.00", "current": "12.00"}
    ]
    assert payload["summary"]["updated"] == 1

    response = client.get(
        f"/ingestion/historico/versoes/{version_id}/alteracoes",
        params={"change_type": "added"},
    )
    assert response.status_code == 200
    assert response.json()["items"][0]["change_type"] == "added"
    assert calls["change_type"] == "inserted"

    response = client.get(
        f"/ingestion/historico/versoes/{version_id}/alteracoes",
        params={"change_type": "variants_changed"},
    )
    assert response.status_code == 200
    assert response.json()["items"][0]["previous"] == [{"valor": "10.00"}]
    assert response.json()["items"][0]["current"] == [{"valor": "12.00"}]


def test_ingestion_history_openapi_and_error_mapping(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.ingestion import history, history_package_api

    openapi = client.get("/openapi.json").json()
    paths = openapi["paths"]
    versions_route = paths["/ingestion/historico/versoes"]["get"]
    records_route = paths["/ingestion/historico/versoes/{version_id}/registros"]["get"]
    changes_route = paths["/ingestion/historico/versoes/{version_id}/alteracoes"]["get"]
    assert versions_route["operationId"] == "listarVersoesHistoricasIngestionAdmin"
    assert "linha_origem" in records_route["description"]
    assert "nao participam da comparacao" in records_route["description"]
    assert "/ingestion/historico/pacotes" in paths
    assert "/ingestion/historico/pacotes/{package_version_id}" in paths
    assert "items" in openapi["components"]["schemas"]["IngestionHistoryResourcePage"]["properties"]
    assert "/ingestion/historico/pacotes/{package_version_id}/alteracoes" in paths
    history_reference = openapi["components"]["schemas"]["IngestionHistoryReference"]["properties"]
    assert {"resource_type", "id", "href", "coverage_status", "coverage_complete"}.issubset(history_reference)
    assert "history_references" in openapi["components"]["schemas"]["IngestionRunResumo"]["properties"]
    assert "history_references" in openapi["components"]["schemas"]["IngestionRunMemberResumo"]["properties"]
    assert "history_references" in openapi["components"]["schemas"]["IngestionLogicalFileDetalhe"]["properties"]
    change_types = openapi["components"]["schemas"]["IngestionHistoryChange"]["properties"]["change_type"]["enum"]
    assert change_types == ["added", "removed", "updated", "variants_changed"]
    field_change = openapi["components"]["schemas"]["IngestionHistoryFieldChange"]["properties"]
    assert "$missing" in field_change["previous"]["description"]
    assert "$missing" in field_change["current"]["description"]
    assert {"404", "409", "422", "503"}.issubset(changes_route["responses"])

    def invalid_filter(db: Session, **kwargs: Any) -> dict[str, Any]:
        raise ValueError("file_id_invalido")

    monkeypatch.setattr(history_package_api, "list_history_resources", invalid_filter)
    response = client.get("/ingestion/historico/versoes", params={"file_id": "invalid"})
    assert response.status_code == 422
    assert response.json()["detail"] == "file_id_invalido"

    version_id = uuid.uuid4()
    monkeypatch.setattr(
        history_package_api,
        "get_history_resource",
        lambda db, candidate_id: {
            "resource_type": "member",
            "id": str(version_id),
            "member_name": "dataset.csv",
            "parent_version_id": str(uuid.uuid4()),
            "coverage": {"status": "complete", "complete": True, "reason": None},
            "counts": {},
        },
    )

    def missing_base(db: Session, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise ValueError("base_historica_ausente")

    monkeypatch.setattr(history, "iter_history_changes", missing_base)
    response = client.get(f"/ingestion/historico/versoes/{version_id}/alteracoes")
    assert response.status_code == 409
    assert response.json()["detail"] == "base_historica_ausente"

    def artifact_unavailable(db: Session, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise OSError("artifact unavailable")

    monkeypatch.setattr(history, "iter_history_changes", artifact_unavailable)
    response = client.get(f"/ingestion/historico/versoes/{version_id}/alteracoes")
    assert response.status_code == 503
    assert response.json()["detail"] == "artifact_store_indisponivel"

    def invalid_artifact_checksum(db: Session, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise OSError("history_artifact_checksum_invalid_or_missing")

    monkeypatch.setattr(history, "iter_history_changes", invalid_artifact_checksum)
    response = client.get(f"/ingestion/historico/versoes/{version_id}/alteracoes")
    assert response.status_code == 503
    assert response.json()["detail"] == "artifact_historico_invalido"

    def invalid_cursor(db: Session, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise ValueError("cursor_historico_invalido")

    monkeypatch.setattr(history, "iter_history_changes", invalid_cursor)
    response = client.get(
        f"/ingestion/historico/versoes/{version_id}/alteracoes",
        params={"cursor": "malformed"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "cursor_historico_invalido"

    def incompatible_base(db: Session, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise ValueError("versoes_incompativeis")

    monkeypatch.setattr(history, "iter_history_changes", incompatible_base)
    response = client.get(
        f"/ingestion/historico/versoes/{version_id}/alteracoes",
        params={"base_version_id": str(uuid.uuid4())},
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "versoes_incompativeis"

    def unavailable_member_records(db: Session, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise OSError("history storage offline")

    monkeypatch.setattr(history, "iter_history_records", unavailable_member_records)
    response = client.get(f"/ingestion/historico/versoes/{version_id}/registros")
    assert response.status_code == 503
    assert response.json()["detail"] == "artifact_store_indisponivel"


@pytest.mark.parametrize(
    "path",
    [
        "/ingestion/historico/versoes",
        f"/ingestion/historico/versoes/{uuid.UUID(int=1)}",
        f"/ingestion/historico/versoes/{uuid.UUID(int=1)}/registros",
        f"/ingestion/historico/versoes/{uuid.UUID(int=1)}/alteracoes",
        "/ingestion/historico/pacotes",
        f"/ingestion/historico/pacotes/{uuid.UUID(int=1)}",
        f"/ingestion/historico/pacotes/{uuid.UUID(int=1)}/alteracoes",
    ],
)
def test_ingestion_history_routes_reject_invalid_bearer_token(client: TestClient, path: str) -> None:
    response = client.get(path, headers={"Authorization": "Bearer invalid-token"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Token de acesso invalido."


def test_history_package_routes_map_cursor_and_incompatible_base_errors(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.ingestion import history_package_api

    package_id = uuid.uuid4()

    def invalid_cursor(db: Session, candidate_id: str, **kwargs: Any) -> dict[str, Any]:
        raise ValueError("cursor_historico_invalido")

    monkeypatch.setattr(history_package_api, "iter_history_package_changes", invalid_cursor)
    response = client.get(
        f"/ingestion/historico/pacotes/{package_id}/alteracoes",
        params={"cursor": "malformed"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "cursor_historico_invalido"

    def incompatible_base(db: Session, candidate_id: str, **kwargs: Any) -> dict[str, Any]:
        raise ValueError("versoes_incompativeis")

    monkeypatch.setattr(history_package_api, "iter_history_package_changes", incompatible_base)
    response = client.get(
        f"/ingestion/historico/pacotes/{package_id}/alteracoes",
        params={"base_version_id": str(uuid.uuid4())},
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "versoes_incompativeis"


def test_ingestion_history_field_mapping_preserves_missing_vs_null() -> None:
    from app.api.routers.admin import _history_change_response

    response = _history_change_response(
        {
            "change_type": "updated",
            "natural_key": {"codigo": "1"},
            "before": {"valor": "x"},
            "after": {"valor": "x", "observacao": None},
            "fields": {"observacao": {"before": {"$missing": True}, "after": None}},
        }
    )

    assert response["changed_fields"] == [
        {"path": "observacao", "previous": {"$missing": True}, "current": None}
    ]


def test_admin_cancelar_sincronizacao_por_execucao(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    agora = datetime.now(UTC)
    execucao = ExecucaoSincronizacao(
        tipo_fonte="dfp",
        ano=2025,
        id_tarefa="task-dfp-2025",
        arquivo="dfp_cia_aberta_2025.zip",
        url="http://exemplo/dfp",
        status="em_execucao",
        iniciada_em=agora,
        total_linhas_lidas=123,
    )
    db_session.add(execucao)
    db_session.commit()

    chamadas: list[tuple[str, bool, str]] = []

    def fake_revoke(task_id: str, terminate: bool, signal: str) -> None:
        chamadas.append((task_id, terminate, signal))

    monkeypatch.setattr("app.api.routers.admin.celery_app.control.revoke", fake_revoke)

    resposta = client.post(
        "/ingestion/sincronizacoes/cancelar",
        json={"id_execucao": str(execucao.id), "terminar_imediatamente": True, "motivo": "Teste"},
    )

    assert resposta.status_code == 200
    payload = resposta.json()
    assert payload["id_execucao"] == str(execucao.id)
    assert payload["id_tarefa"] == "task-dfp-2025"
    assert payload["execucao_encontrada"] is True
    assert payload["status_execucao"] == "cancelada"
    assert chamadas == [("task-dfp-2025", True, "SIGTERM")]

    db_session.refresh(execucao)
    assert execucao.status == "cancelada"
    assert execucao.finalizada_em is not None
    assert "Teste" in (execucao.mensagem_erro or "")
    requests = db_session.query(IngestionCancellationRequest).all()
    assert len(requests) == 1
    assert requests[0].scope_type == "execucao_sincronizacao"
    assert requests[0].status == "completed"
    assert requests[0].affected_task_ids == ["task-dfp-2025"]


def test_admin_cancelar_sincronizacao_por_tarefa_sem_execucao(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    chamadas: list[tuple[str, bool, str]] = []

    def fake_revoke(task_id: str, terminate: bool, signal: str) -> None:
        chamadas.append((task_id, terminate, signal))

    monkeypatch.setattr("app.api.routers.admin.celery_app.control.revoke", fake_revoke)

    resposta = client.post(
        "/ingestion/sincronizacoes/cancelar",
        json={"id_tarefa": "task-sem-execucao", "terminar_imediatamente": True},
    )

    assert resposta.status_code == 200
    payload = resposta.json()
    assert payload["id_execucao"] is None
    assert payload["id_tarefa"] == "task-sem-execucao"
    assert payload["execucao_encontrada"] is False
    assert payload["status_execucao"] is None
    assert chamadas == [("task-sem-execucao", True, "SIGTERM")]


def test_admin_cancelar_sincronizacao_rejeita_execucao_finalizada(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    execucao = ExecucaoSincronizacao(
        tipo_fonte="dfp",
        ano=2025,
        id_tarefa="task-finalizada",
        arquivo="dfp_cia_aberta_2025.zip",
        url="http://exemplo/dfp",
        status="sucesso",
    )
    db_session.add(execucao)
    db_session.commit()

    monkeypatch.setattr("app.api.routers.admin.celery_app.control.revoke", lambda *args, **kwargs: None)

    resposta = client.post(
        "/ingestion/sincronizacoes/cancelar",
        json={"id_execucao": str(execucao.id), "terminar_imediatamente": True},
    )

    assert resposta.status_code == 409


def test_admin_cancelar_sincronizacao_sem_id_tarefa_marca_cancelada_no_banco(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    execucao = ExecucaoSincronizacao(
        tipo_fonte="dfp",
        ano=2024,
        id_tarefa=None,
        arquivo="dfp_cia_aberta_2024.zip",
        url="http://exemplo/dfp-2024",
        status="em_execucao",
        total_linhas_lidas=321,
    )
    db_session.add(execucao)
    db_session.commit()

    chamadas: list[tuple[str, bool, str]] = []

    def fake_revoke(task_id: str, terminate: bool, signal: str) -> None:
        chamadas.append((task_id, terminate, signal))

    monkeypatch.setattr("app.api.routers.admin.celery_app.control.revoke", fake_revoke)

    resposta = client.post(
        "/ingestion/sincronizacoes/cancelar",
        json={"id_execucao": str(execucao.id), "terminar_imediatamente": True, "motivo": "Encerrar legado"},
    )

    assert resposta.status_code == 200
    payload = resposta.json()
    assert payload["id_execucao"] == str(execucao.id)
    assert payload["id_tarefa"] is None
    assert payload["execucao_encontrada"] is True
    assert payload["status_execucao"] == "cancelada"
    assert payload["revogacao_solicitada"] is False
    assert chamadas == []

    db_session.refresh(execucao)
    assert execucao.status == "cancelada"
    assert execucao.finalizada_em is not None
    assert "sem revogacao remota" in (execucao.mensagem_erro or "")


def test_admin_cancelar_sincronizacao_pai_propaga_para_filhos_e_runs(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.models.ingestion import IngestionRun

    agora = datetime.now(UTC)
    execucao_pai = ExecucaoSincronizacao(
        tipo_fonte="itr",
        ano=2025,
        id_tarefa="task-pai",
        arquivo="itr_cia_aberta_2025.zip",
        url="http://exemplo/itr",
        status="em_execucao",
        iniciada_em=agora,
    )
    db_session.add(execucao_pai)
    db_session.flush()
    execucao_filha_ativa = ExecucaoSincronizacao(
        parent_execucao_id=execucao_pai.id,
        tipo_fonte="itr",
        ano=2025,
        id_tarefa="task-filha-ativa",
        arquivo="itr_cia_aberta_DRE_ind_2025.csv",
        url="http://exemplo/itr/dre",
        status="agendada",
        iniciada_em=agora,
    )
    execucao_filha_final = ExecucaoSincronizacao(
        parent_execucao_id=execucao_pai.id,
        tipo_fonte="itr",
        ano=2025,
        id_tarefa="task-filha-final",
        arquivo="itr_cia_aberta_2025.csv",
        url="http://exemplo/itr/header",
        status="sucesso",
        iniciada_em=agora,
    )
    db_session.add_all([execucao_filha_ativa, execucao_filha_final])
    db_session.flush()
    db_session.add_all(
        [
            IngestionRun(
                execucao_sincronizacao_id=execucao_pai.id,
                tipo_fonte="itr",
                ano=2025,
                status="em_execucao",
                phase="promote",
            ),
            IngestionRun(
                execucao_sincronizacao_id=execucao_filha_ativa.id,
                tipo_fonte="itr",
                ano=2025,
                status="em_execucao",
                phase="stage",
            ),
            IngestionRun(
                execucao_sincronizacao_id=execucao_filha_final.id,
                tipo_fonte="itr",
                ano=2025,
                status="sucesso",
                phase="complete",
            ),
        ]
    )
    db_session.commit()

    chamadas: list[tuple[str, bool, str]] = []

    def fake_revoke(task_id: str, terminate: bool, signal: str) -> None:
        chamadas.append((task_id, terminate, signal))

    monkeypatch.setattr("app.api.routers.admin.celery_app.control.revoke", fake_revoke)

    resposta = client.post(
        "/ingestion/sincronizacoes/cancelar",
        json={"id_execucao": str(execucao_pai.id), "terminar_imediatamente": True, "motivo": "Parar lote"},
    )

    assert resposta.status_code == 200
    assert chamadas == [("task-pai", True, "SIGTERM"), ("task-filha-ativa", True, "SIGTERM"), ("task-filha-final", True, "SIGTERM")]

    db_session.refresh(execucao_pai)
    db_session.refresh(execucao_filha_ativa)
    db_session.refresh(execucao_filha_final)
    assert execucao_pai.status == "cancelada"
    assert execucao_filha_ativa.status == "cancelada"
    assert execucao_filha_final.status == "sucesso"

    runs = {
        run.execucao_sincronizacao_id: run
        for run in db_session.query(IngestionRun).all()
    }
    assert runs[execucao_pai.id].status == "cancelada"
    assert runs[execucao_filha_ativa.id].status == "cancelada"
    assert runs[execucao_filha_final.id].status == "sucesso"


def test_openapi_documenta_cancelamento_sincronizacao(client: TestClient) -> None:
    resposta = client.get("/openapi.json")

    assert resposta.status_code == 200
    payload = resposta.json()
    operacao = payload["paths"]["/ingestion/sincronizacoes/cancelar"]["post"]
    esquema = payload["components"]["schemas"]["SolicitacaoCancelamentoSincronizacao"]

    assert operacao["summary"] == "Cancelar Sincronizacao em Andamento ou na Fila"
    assert "id_execucao" in operacao["description"]
    assert "id_tarefa" in operacao["description"]
    assert "sem `id_tarefa`" in operacao["description"]
    assert "SIGTERM" in operacao["description"]
    assert operacao["operationId"] == "cancelarSincronizacaoAdmin"
    assert esquema["properties"]["id_execucao"]["anyOf"][0]["format"] == "uuid"
    assert esquema["properties"]["id_tarefa"]["anyOf"][1]["type"] == "null"
    assert len(esquema["examples"]) == 2


def test_openapi_documenta_admin_ingestion(client: TestClient) -> None:
    resposta = client.get("/openapi.json")

    assert resposta.status_code == 200
    payload = resposta.json()

    assert "/ingestion/ingestion-v2/runs" not in payload["paths"]
    assert "/ingestion/ingestion-v2/quarantine" not in payload["paths"]
    assert "/ingestion/quarantine" not in payload["paths"]

    rota_runs = payload["paths"]["/ingestion/runs"]["get"]
    rota_run_phases = payload["paths"]["/ingestion/runs/{run_id}/phases"]["get"]
    rota_quarantine = payload["paths"]["/ingestion/quarentena"]["get"]
    rota_replay_quarantine = payload["paths"]["/ingestion/replay/quarentena"]["post"]
    rota_quarentena_resumo = payload["paths"]["/ingestion/quarentena/resumo"]["get"]
    rota_replay_run = payload["paths"]["/ingestion/runs/{run_id}/replay"]["post"]
    rota_recover_run = payload["paths"]["/ingestion/runs/{run_id}/recover"]["post"]
    rota_queue = payload["paths"]["/ingestion/queue"]["get"]
    rota_identity = payload["paths"]["/ingestion/identity/rebuild"]["post"]
    rota_tudo = payload["paths"]["/ingestion/sincronizacoes/tudo/{ano}"]["post"]
    rota_stream = payload["paths"]["/ingestion/events/stream"]["get"]
    rota_acknowledge_failure = payload["paths"]["/ingestion/runs/{run_id}/acknowledge-failure"]["post"]
    rota_replay_sincronizacao = payload["paths"]["/ingestion/sincronizacoes/{id_execucao}/replay"]["post"]

    assert rota_replay_sincronizacao["operationId"] == "replaySincronizacaoAdmin"
    assert rota_replay_sincronizacao["summary"] == "Executar replay de execucao de sincronizacao"
    resposta_sem_fonte = rota_replay_sincronizacao["responses"]["409"]
    assert "IngestionFile" in resposta_sem_fonte["description"]
    assert (
        resposta_sem_fonte["content"]["application/json"]["example"]["detail"]["next_action"]
        == "replay_parent_execution"
    )

    assert rota_runs["summary"] == "Listar Runs de Ingestion"
    assert rota_run_phases["summary"] == "Listar fases de uma run de ingestion"
    assert "quality_summary" in rota_runs["description"]
    assert "members reaproveitados" in rota_runs["description"]
    assert rota_tudo["summary"] == "Disparar Sincronizacao Completa por Ano"
    assert "cadastro" in rota_tudo["description"]
    assert "ANOS_INICIAIS" in rota_tudo["description"]
    assert "execucao anual anterior tiver terminado em `falha`" in rota_tudo["description"]
    assert rota_tudo["parameters"][0]["name"] == "ano"
    assert rota_quarantine["summary"] == "Listar Quarentena de Ingestion"
    assert "motivo_codigo" in rota_quarantine["description"]
    params_quarentena = {p["name"] for p in rota_quarantine.get("parameters", [])}
    assert "motivo_codigo" in params_quarentena
    assert "arquivo_origem" in params_quarentena
    assert "status" in params_quarentena
    assert "ano_origem" in params_quarentena
    assert rota_replay_quarantine["summary"] == "Reprocessar Quarentena de Ingestion"
    assert "reason_code" in rota_replay_quarantine["description"]
    assert rota_quarentena_resumo["summary"] == "Resumo Analítico da Quarentena"
    assert "status" in rota_quarentena_resumo["description"]
    assert rota_replay_run["summary"] == "Reprocessar Run de Ingestion"
    assert "lote_id" in rota_recover_run["description"]
    assert "reconciliacao periodica" in rota_recover_run["description"]
    assert rota_recover_run["responses"]["503"]["content"]["application/json"]["example"]["detail"]["reason_code"] == "DATABASE_POOL_EXHAUSTED"
    assert rota_queue["operationId"] == "listarFilaIngestionAdmin"
    assert "reservados" in rota_queue["description"]
    assert rota_identity["summary"] == "Reconstruir Identidade de Ingestion"
    assert rota_runs["operationId"] == "listarIngestionRunsAdmin"
    assert rota_runs["responses"]["503"]["content"]["application/json"]["example"]["detail"] == {
        "reason_code": "DATABASE_POOL_EXHAUSTED",
        "retryable": True,
    }
    assert rota_identity["operationId"] == "rebuildIngestionIdentityAdmin"
    assert rota_quarantine["operationId"] == "listarIngestionQuarentenaAdmin"
    assert rota_replay_quarantine["operationId"] == "replayIngestionQuarentenaAdmin"
    assert rota_stream["summary"] == "Stream SSE de eventos operacionais de ingestao"
    assert rota_acknowledge_failure["operationId"] == "acknowledgeIngestionRunFailureAdmin"
    assert "sem apagar" in rota_acknowledge_failure["description"]
    assert "Last-Event-ID" in {item["name"] for item in rota_stream["parameters"]}
    assert rota_quarentena_resumo["operationId"] == "resumoIngestionQuarentenaAdmin"

    esquema_run = payload["components"]["schemas"]["IngestionRunResumo"]
    esquema_quarentena = payload["components"]["schemas"]["QuarantineItemResposta"]
    esquema_replay_req = payload["components"]["schemas"]["ReplayQuarantineRequisicao"]
    esquema_resumo_quarentena = payload["components"]["schemas"]["QuarentenaResumoResposta"]

    assert "quality_summary" in esquema_run["properties"]
    assert "admissao global" in esquema_run["properties"]["status"]["description"]
    assert "artifact_snapshot" in esquema_run["properties"]
    assert "member_snapshot_summary" in esquema_run["properties"]
    assert "delivery_snapshot_summary" in esquema_run["properties"]
    assert "reconcile_summary" in esquema_run["properties"]
    assert "lifecycle_decision" in esquema_run["properties"]
    assert "state" in esquema_run["properties"]
    assert "liveness" in esquema_run["properties"]
    assert "blocking" in esquema_run["properties"]
    assert "cancellation" in esquema_run["properties"]
    assert "next_action" in esquema_run["properties"]
    assert "failure_acknowledgement" in esquema_run["properties"]
    assert "members_reused_from_failed_parent" in esquema_run["properties"]["quality_summary"]["description"]
    assert "reaproveitados a partir de resultados anteriores" in esquema_run["properties"]["lifecycle_decision"]["description"]
    esquema_phase = payload["components"]["schemas"]["IngestionRunPhaseExecutionResumo"]
    assert "input_artifact_uri" in esquema_phase["properties"]
    assert "output_artifact_uri" in esquema_phase["properties"]
    assert "tentativas_reprocessamento" in esquema_quarentena["properties"]
    assert "total_pendentes" in esquema_resumo_quarentena["properties"]
    assert "total_resolvidos" in esquema_resumo_quarentena["properties"]
    assert "total_historico" in esquema_resumo_quarentena["properties"]
    assert esquema_replay_req["properties"]["reason_code"]["anyOf"][1]["type"] == "null"
    assert len(esquema_replay_req["examples"]) == 3


def test_admin_sincronizacao_detalhe_analise_arquivos(client: TestClient, db_session: Session) -> None:
    import uuid
    from datetime import UTC, datetime

    from app.models.ingestion import IngestionFile, IngestionFileMember, IngestionRun

    agora = datetime.now(UTC)
    execucao_id = uuid.uuid4()
    run_id = uuid.uuid4()
    file_id = uuid.uuid4()

    db_session.add(
        ExecucaoSincronizacao(
            id=execucao_id,
            tipo_fonte="dfp",
            ano=2020,
            arquivo="dfp_cia_aberta_2020.zip",
            url="http://exemplo",
            iniciada_em=agora,
            status="sucesso",
            total_linhas_lidas=10,
            total_inseridos=8,
            total_atualizados=1,
            total_inalterados=1,
            total_rejeitados=0,
        )
    )
    db_session.add(
        IngestionRun(
            id=run_id,
            execucao_sincronizacao_id=execucao_id,
            tipo_fonte="dfp",
            ano=2020,
            status="sucesso",
            phase="complete",
        )
    )
    db_session.add(
        IngestionFile(
            id=file_id,
            ingestion_run_id=run_id,
            source_url="http://exemplo",
            source_filename="dfp_cia_aberta_2020.zip",
            content_sha256="abc",
            content_length_bytes=1000,
        )
    )
    db_session.add(
        IngestionFileMember(
            ingestion_file_id=file_id,
            member_name="dfp_cia_aberta_2020.csv",
            member_sha256="def",
            member_size_bytes=5000,
            encoding="utf-8",
            delimiter=";",
            header=["CNPJ_CIA", "DT_REFER", "VERSAO", "ID_DOC"],
            row_count=10,
            schema_status="valid",
        )
    )
    db_session.commit()

    resposta = client.get(f"/ingestion/sincronizacoes/{execucao_id}")
    assert resposta.status_code == 200
    payload = resposta.json()
    assert payload["analise_arquivos"] is not None
    assert len(payload["analise_arquivos"]) == 1
    analise = payload["analise_arquivos"][0]
    assert analise["file_name"] == "dfp_cia_aberta_2020.csv"
    assert analise["file_size"] == "4.88 KB"
    assert analise["rows_count"] == 10
    assert analise["columns_count"] == 4
    assert analise["header_columns"] == ["CNPJ_CIA", "DT_REFER", "VERSAO", "ID_DOC"]
    assert analise["encoding"] == "utf-8"
    assert analise["delimiter"] == ";"


def test_admin_runs_expoem_estado_operacional_e_fases(client: TestClient, db_session: Session) -> None:
    agora = datetime.now(UTC)
    execucao_id = uuid.uuid4()
    run_id = uuid.uuid4()
    db_session.add(
        ExecucaoSincronizacao(
            id=execucao_id,
            tipo_fonte="dfp",
            ano=2026,
            arquivo="dfp_cia_aberta_2026.zip",
            url="http://exemplo/dfp-2026",
            status="em_execucao",
            tipo_execucao="arquivo_zip",
            total_rejeitados=2,
        )
    )
    db_session.add(
        IngestionRun(
            id=run_id,
            execucao_sincronizacao_id=execucao_id,
            tipo_fonte="dfp",
            ano=2026,
            status="em_execucao",
            phase="promote",
            requested_by_task_id="task-dfp-2026",
            quality_summary={"quarantine_total": 2, "members_processados": 3},
        )
    )
    db_session.flush()
    db_session.add(
        IngestionPhaseExecution(
            ingestion_run_id=run_id,
            execucao_sincronizacao_id=execucao_id,
            phase="promote",
            status="running",
            attempt=1,
            lease_owner="task-dfp-2026",
            task_id="task-dfp-2026",
            started_at=agora,
            heartbeat_at=agora - timedelta(hours=1),
            input_artifact_uri="/tmp/input.csv",
            output_artifact_uri="/tmp/output.csv",
            metrics={
                "members_processados": 3,
                "artifacts": [{"uri": "/tmp/output.csv", "role": "raw_member_payload"}],
            },
        )
    )
    db_session.add(
        IngestionCancellationRequest(
            scope_type="execucao_sincronizacao",
            scope_id=str(execucao_id),
            execucao_sincronizacao_id=execucao_id,
            ingestion_run_id=run_id,
            requested_by="api_admin",
            reason="janela operacional",
            terminate_immediately=True,
            status="propagated",
            affected_task_ids=["task-dfp-2026"],
            created_at=agora,
            propagated_at=agora,
        )
    )
    db_session.commit()

    resposta_runs = client.get("/ingestion/runs")
    assert resposta_runs.status_code == 200
    run_payload = resposta_runs.json()["dados"][0]
    assert run_payload["state"] == "stale"
    assert run_payload["liveness"]["is_stale"] is True
    assert run_payload["blocking"]["reason_code"] == "stale"
    assert run_payload["cancellation"]["status"] == "propagated"
    assert run_payload["next_action"] == "recover"
    assert run_payload["links"]["run_phases"] == f"/ingestion/runs/{run_id}/phases"

    resposta_run = client.get(f"/ingestion/runs/{run_id}")
    assert resposta_run.status_code == 200
    assert resposta_run.json()["state"] == "stale"

    resposta_execucao = client.get(f"/ingestion/sincronizacoes/{execucao_id}")
    assert resposta_execucao.status_code == 200
    execucao_payload = resposta_execucao.json()
    assert execucao_payload["state"] == "stale"
    assert execucao_payload["cancellation"]["status"] == "propagated"
    assert execucao_payload["next_action"] == "recover"

    resposta_fases = client.get(f"/ingestion/runs/{run_id}/phases")
    assert resposta_fases.status_code == 200
    fases_payload = resposta_fases.json()["dados"]
    assert len(fases_payload) == 1
    assert fases_payload[0]["phase"] == "promote"
    assert fases_payload[0]["status"] == "running"
    assert fases_payload[0]["task_id"] == "task-dfp-2026"
    assert fases_payload[0]["input_artifact_uri"] == "/tmp/input.csv"
    assert fases_payload[0]["output_artifact_uri"] == "/tmp/output.csv"
    assert fases_payload[0]["metrics"]["artifacts"][0]["uri"] == "/tmp/output.csv"


def test_admin_run_members_e_operations_expoem_snapshot_operacional(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agora = datetime.now(UTC)
    execucao_id = uuid.uuid4()
    run_id = uuid.uuid4()
    ingestion_file_id = uuid.uuid4()
    member_id = uuid.uuid4()
    artifact_snapshot_id = uuid.uuid4()
    db_session.add(
        ExecucaoSincronizacao(
            id=execucao_id,
            tipo_fonte="itr",
            ano=2026,
            arquivo="itr_cia_aberta_2026.zip",
            url="http://exemplo/itr-2026",
            status="em_execucao",
            tipo_execucao="arquivo_zip",
        )
    )
    db_session.add(
        IngestionRun(
            id=run_id,
            execucao_sincronizacao_id=execucao_id,
            tipo_fonte="itr",
            ano=2026,
            status="em_execucao",
            phase="promote",
            requested_by_task_id="task-itr-2026",
            quality_summary={"members_processados": 1},
        )
    )
    db_session.add(
        IngestionFile(
            id=ingestion_file_id,
            ingestion_run_id=run_id,
            source_url="http://exemplo/itr-2026.zip",
            source_filename="itr_cia_aberta_2026.zip",
            content_sha256="sha-zip",
            content_length_bytes=100,
            is_zip=True,
            already_seen_success=False,
        )
    )
    db_session.add(
        IngestionFileMember(
            id=member_id,
            ingestion_file_id=ingestion_file_id,
            member_name="itr_cia_aberta_BPA_con_2026.csv",
            member_sha256="sha-member",
            member_size_bytes=50,
            encoding="latin1",
            delimiter=";",
            header=["CNPJ_CIA", "DT_REFER"],
            row_count=10,
            schema_status="ok",
            schema_message=None,
        )
    )
    db_session.add(
        SourceArtifactSnapshot(
            id=artifact_snapshot_id,
            ingestion_run_id=run_id,
            tipo_fonte="itr",
            ano=2026,
            resource_url="http://exemplo/itr-2026.zip",
            source_filename="itr_cia_aberta_2026.zip",
            storage_uri="/tmp/artifacts/itr_cia_aberta_2026.zip",
            storage_role="raw_zip",
            storage_content_type="application/zip",
            storage_size_bytes=100,
            status="downloaded",
            download_required=True,
        )
    )
    db_session.add(
        SourceMemberSnapshot(
            artifact_snapshot_id=artifact_snapshot_id,
            ingestion_file_member_id=member_id,
            member_name="itr_cia_aberta_BPA_con_2026.csv",
            member_sha256="sha-member",
            raw_artifact_uri="/tmp/artifacts/itr_cia_aberta_BPA_con_2026.csv",
            raw_artifact_content_type="text/csv",
            raw_artifact_size_bytes=50,
            normalized_artifact_uri="/tmp/normalized/itr_cia_aberta_BPA_con_2026.csv",
            normalized_artifact_format="typed_csv",
            normalized_artifact_content_sha256="sha-normalized",
            normalized_artifact_size_bytes=40,
            row_count=10,
            header=["CNPJ_CIA", "DT_REFER"],
            row_kind="itr_demonstracao",
            destino_promovido="demonstracoes_financeiras",
            required_member=True,
            schema_status="ok",
            schema_message=None,
            delivery_index_role="none",
            lifecycle_status="processed",
        )
    )
    db_session.add(
        SourceDeliverySnapshot(
            artifact_snapshot_id=artifact_snapshot_id,
            ingestion_file_member_id=member_id,
            member_name="itr_cia_aberta_BPA_con_2026.csv",
            identity_hash="delivery-1",
            status="captured",
        )
    )
    db_session.add(
        IngestionPhaseExecution(
            ingestion_run_id=run_id,
            execucao_sincronizacao_id=execucao_id,
            phase="promote",
            status="running",
            attempt=1,
            lease_owner="task-itr-2026",
            task_id="task-itr-2026",
            started_at=agora,
            heartbeat_at=agora,
        )
    )
    db_session.commit()

    class _FakeInspect:
        def active(self) -> dict[str, list[dict[str, str]]]:
            return {"worker-a": [{"name": "app.worker.tasks.sincronizar_itr_task"}]}

        def reserved(self) -> dict[str, list[dict[str, str]]]:
            return {"worker-a": []}

        def scheduled(self) -> dict[str, list[dict[str, str]]]:
            return {"worker-a": [{"name": "app.worker.tasks.pre_processar_sincronizacao_task"}]}

    monkeypatch.setattr("app.api.routers.admin.celery_app.control.inspect", lambda timeout=1.0: _FakeInspect())

    resposta_run = client.get(f"/ingestion/runs/{run_id}")
    assert resposta_run.status_code == 200
    run_payload = resposta_run.json()
    assert run_payload["artifact_snapshot"]["storage_uri"] == "/tmp/artifacts/itr_cia_aberta_2026.zip"
    assert run_payload["artifact_snapshot"]["storage_role"] == "raw_zip"
    assert run_payload["member_snapshot_summary"]["members"][0]["raw_artifact_uri"] == "/tmp/artifacts/itr_cia_aberta_BPA_con_2026.csv"
    assert run_payload["member_snapshot_summary"]["members"][0]["normalized_artifact_uri"] == "/tmp/normalized/itr_cia_aberta_BPA_con_2026.csv"
    assert run_payload["member_snapshot_summary"]["members"][0]["normalized_artifact_format"] == "typed_csv"

    resposta_members = client.get(f"/ingestion/runs/{run_id}/members")
    assert resposta_members.status_code == 200
    members_payload = resposta_members.json()["dados"]
    assert len(members_payload) == 1
    assert members_payload[0]["member_name"] == "itr_cia_aberta_BPA_con_2026.csv"
    assert members_payload[0]["state"] == "processed"
    assert members_payload[0]["delivery_total"] == 1
    assert members_payload[0]["links"]["cancel"] == f"/ingestion/runs/{run_id}/members/{member_id}/cancel"

    resposta_operations = client.get("/ingestion/operations")
    assert resposta_operations.status_code == 200
    payload = resposta_operations.json()
    assert payload["task_counts"]["ingestion_active"] == 1
    assert payload["task_counts"]["ingestion_scheduled"] == 1
    assert payload["materialization_gate"]["status"] in {"green", "red"}


def test_admin_operations_resiliente_quando_broker_indisponivel(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail_inspect(timeout: float = 1.0) -> Any:
        raise ConnectionError("Error -2 connecting to cvm_redis:6379. Name or service not known.")

    monkeypatch.setattr("app.api.routers.admin.celery_app.control.inspect", _fail_inspect)

    resposta = client.get("/ingestion/operations")
    assert resposta.status_code == 200
    payload = resposta.json()
    assert payload["task_counts"]["active_total"] == 0
    assert payload["task_counts"]["ingestion_active"] == 0
    assert all(q["state"] == "without_worker" for q in payload["queue_health"])


def test_admin_run_failed_retryable_expoe_next_action_recover(client: TestClient, db_session: Session) -> None:
    agora = datetime.now(UTC)
    parent_id = uuid.uuid4()
    parent_run_id = uuid.uuid4()
    execucao_id = uuid.uuid4()
    run_id = uuid.uuid4()
    db_session.add_all(
        [
            ExecucaoSincronizacao(
                id=parent_id,
                tipo_fonte="itr",
                ano=2026,
                arquivo="itr_cia_aberta_2026.zip",
                url="http://exemplo/itr-2026",
                status="sucesso",
                tipo_execucao="arquivo_zip",
            ),
            IngestionRun(
                id=parent_run_id,
                execucao_sincronizacao_id=parent_id,
                tipo_fonte="itr",
                ano=2026,
                status="sucesso",
                phase="complete",
            ),
            IngestionFile(
                ingestion_run_id=parent_run_id,
                source_url="http://exemplo/itr-2026",
                source_filename="itr_cia_aberta_2026.zip",
                content_sha256="a" * 64,
                content_length_bytes=1,
                is_zip=True,
            ),
            ExecucaoSincronizacao(
                id=execucao_id,
                parent_execucao_id=parent_id,
                tipo_fonte="itr",
                ano=2026,
                arquivo="itr_cia_aberta_DRE_ind_2026.csv",
                url="http://exemplo/itr-2026",
                status="falha",
                tipo_execucao="arquivo_membro",
                mensagem_erro="falha recuperavel",
                finalizada_em=agora,
            ),
        ]
    )
    db_session.add(
        IngestionRun(
            id=run_id,
            execucao_sincronizacao_id=execucao_id,
            tipo_fonte="itr",
            ano=2026,
            status="falha",
            phase="promote",
            requested_by_task_id="task-itr-2026",
            message="falha recuperavel",
        )
    )
    db_session.flush()
    db_session.add(
        IngestionPhaseExecution(
            ingestion_run_id=run_id,
            execucao_sincronizacao_id=execucao_id,
            phase="promote",
            status="failed_final",
            attempt=1,
            lease_owner="task-itr-2026",
            task_id="task-itr-2026",
            started_at=agora - timedelta(minutes=10),
            heartbeat_at=agora - timedelta(minutes=5),
            finished_at=agora,
            error_type="stale_phase",
            error_message="falha recuperavel",
            error_retryable=True,
        )
    )
    db_session.commit()

    resposta_run = client.get(f"/ingestion/runs/{run_id}")
    assert resposta_run.status_code == 200
    assert resposta_run.json()["state"] == "failed"
    assert resposta_run.json()["next_action"] == "recover"
    assert resposta_run.json()["recovery"] == {
        "eligible": True,
        "strategy": "rerun_member_execution",
        "reason_code": "MEMBER_EXECUTION_AVAILABLE",
    }


def test_admin_run_without_recovery_source_inspects_error_and_rejects_recover(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agora = datetime.now(UTC)
    run_id = uuid.uuid4()
    db_session.add(
        IngestionRun(
            id=run_id,
            tipo_fonte="itr",
            ano=2022,
            status="falha",
            phase="promote",
            message="Recovery sweep marcou a run como falha recuperavel apos heartbeat stale.",
        )
    )
    db_session.flush()
    db_session.add(
        IngestionPhaseExecution(
            ingestion_run_id=run_id,
            phase="promote",
            status="failed_final",
            attempt=1,
            started_at=agora - timedelta(hours=1),
            heartbeat_at=agora - timedelta(minutes=30),
            finished_at=agora,
            error_type="stale_phase",
            error_message="falha recuperavel",
            error_retryable=True,
        )
    )
    db_session.commit()

    monkeypatch.setattr(
        "app.api.routers.admin.replay_ingestion_run_service",
        lambda *args, **kwargs: pytest.fail("replay nao deve ser chamado sem fonte executavel"),
    )

    detalhe = client.get(f"/ingestion/runs/{run_id}")
    assert detalhe.status_code == 200
    assert detalhe.json()["next_action"] == "inspect_error"
    assert detalhe.json()["recovery"] == {
        "eligible": False,
        "strategy": None,
        "reason_code": "NO_RECOVERY_SOURCE",
    }

    operations = client.get("/ingestion/operations")
    assert operations.status_code == 200
    assert all(item["id"] != str(run_id) for item in operations.json()["recoverable_runs"])

    recover = client.post(f"/ingestion/runs/{run_id}/recover")
    assert recover.status_code == 409
    assert recover.json()["detail"]["reason_code"] == "NO_RECOVERY_SOURCE"
    assert recover.json()["detail"]["recovery"]["eligible"] is False


def test_admin_run_cancel_member_cancel_e_recover(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agora = datetime.now(UTC)
    parent_execucao_id = uuid.uuid4()
    child_execucao_id = uuid.uuid4()
    run_id = uuid.uuid4()
    ingestion_file_id = uuid.uuid4()
    member_id = uuid.uuid4()
    revoked: list[str] = []
    replay_calls: list[str] = []

    db_session.add(
        ExecucaoSincronizacao(
            id=parent_execucao_id,
            id_tarefa="task-parent",
            tipo_fonte="dfp",
            ano=2026,
            arquivo="dfp_cia_aberta_2026.zip",
            url="http://exemplo/dfp-2026",
            status="em_execucao",
            tipo_execucao="arquivo_zip",
        )
    )
    db_session.add(
        ExecucaoSincronizacao(
            id=child_execucao_id,
            parent_execucao_id=parent_execucao_id,
            id_tarefa="task-child",
            tipo_fonte="dfp",
            ano=2026,
            arquivo="dfp_cia_aberta_BPA_con_2026.csv",
            url="http://exemplo/dfp-2026",
            status="em_execucao",
            tipo_execucao="arquivo_membro",
        )
    )
    db_session.add(
        IngestionRun(
            id=run_id,
            execucao_sincronizacao_id=parent_execucao_id,
            tipo_fonte="dfp",
            ano=2026,
            status="em_execucao",
            phase="promote",
            requested_by_task_id="task-parent",
        )
    )
    db_session.add(
        IngestionFile(
            id=ingestion_file_id,
            ingestion_run_id=run_id,
            source_url="http://exemplo/dfp-2026.zip",
            source_filename="dfp_cia_aberta_2026.zip",
            content_sha256="sha-zip",
            content_length_bytes=100,
            is_zip=True,
            already_seen_success=False,
        )
    )
    db_session.add(
        IngestionFileMember(
            id=member_id,
            ingestion_file_id=ingestion_file_id,
            member_name="dfp_cia_aberta_BPA_con_2026.csv",
            member_sha256="sha-member",
            member_size_bytes=50,
            encoding="latin1",
            delimiter=";",
            header=["CNPJ_CIA"],
            row_count=10,
            schema_status="ok",
            schema_message=None,
        )
    )
    db_session.add(
        IngestionRow(
            ingestion_run_id=run_id,
            ingestion_file_member_id=member_id,
            arquivo_origem="dfp_cia_aberta_BPA_con_2026.csv",
            ano_origem=2026,
            linha_origem=1,
            raw_data={"CNPJ_CIA": "00000000000191"},
            raw_hash="row-sha",
            row_kind="dfp_bpa_con",
            validation_status="valid",
        )
    )
    db_session.add(
        IngestionPhaseExecution(
            ingestion_run_id=run_id,
            execucao_sincronizacao_id=parent_execucao_id,
            phase="promote",
            status="running",
            attempt=1,
            lease_owner="task-parent",
            task_id="task-parent",
            started_at=agora,
            heartbeat_at=agora - timedelta(hours=1),
        )
    )
    db_session.commit()

    monkeypatch.setattr(
        "app.api.routers.admin.celery_app.control.revoke",
        lambda task_id, terminate, signal: revoked.append(task_id),
    )

    def _fake_replay(db: Session, run_id: uuid.UUID) -> dict[str, str]:
        replay_calls.append(str(run_id))
        return {"status": "replayed", "run_id": str(run_id)}

    monkeypatch.setattr(
        "app.api.routers.admin.replay_ingestion_run_service",
        _fake_replay,
    )

    resposta_member_cancel = client.post(f"/ingestion/runs/{run_id}/members/{member_id}/cancel")
    assert resposta_member_cancel.status_code == 200
    assert resposta_member_cancel.json()["id_execucao"] == str(child_execucao_id)
    assert "task-child" in revoked

    resposta_run_cancel = client.post(f"/ingestion/runs/{run_id}/cancel")
    assert resposta_run_cancel.status_code == 200
    assert resposta_run_cancel.json()["id_execucao"] == str(parent_execucao_id)
    assert "task-parent" in revoked

    db_session.query(IngestionPhaseExecution).delete()
    db_session.add(
        IngestionPhaseExecution(
            ingestion_run_id=run_id,
            execucao_sincronizacao_id=parent_execucao_id,
            phase="promote",
            status="running",
            attempt=2,
            lease_owner="task-parent",
            task_id="task-parent",
            started_at=agora,
            heartbeat_at=agora - timedelta(hours=1),
        )
    )
    run = db_session.get(IngestionRun, run_id)
    assert run is not None
    run.status = "em_execucao"
    execucao = db_session.get(ExecucaoSincronizacao, parent_execucao_id)
    assert execucao is not None
    execucao.status = "em_execucao"
    db_session.commit()

    resposta_recover = client.post(f"/ingestion/runs/{run_id}/recover")
    assert resposta_recover.status_code == 200
    assert replay_calls == [str(run_id)]
    assert resposta_recover.json()["detalhe"]["status"] == "replayed"


def test_admin_pre_processar_cadastro_agenda_tarefa(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.worker.tasks.despachar_fila_ingestao_task.delay", lambda: None)
    resposta = client.post("/ingestion/sincronizacoes/pre-processar/cadastro?force_reimport=true")
    assert resposta.status_code == 200
    payload = resposta.json()
    assert payload["status"] == "agendada"
    assert payload["lote_id"]
    item = db_session.query(IngestionQueueItem).filter_by(task_id=payload["id_tarefa"]).one()
    assert item.kind == "cadastro"
    assert item.task_kwargs == {"tipo_fonte": "cadastro", "force_reimport": True}


def test_admin_pre_processar_fonte_anual_agenda_tarefa(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.worker.tasks.despachar_fila_ingestao_task.delay", lambda: None)
    resposta = client.post("/ingestion/sincronizacoes/pre-processar/dfp/2025?force_reimport=true")
    assert resposta.status_code == 200
    payload = resposta.json()
    assert payload["status"] == "agendada"
    item = db_session.query(IngestionQueueItem).filter_by(task_id=payload["id_tarefa"]).one()
    assert item.kind == "zip_prepare"
    assert item.task_kwargs == {"tipo_fonte": "dfp", "ano": 2025, "force_reimport": True}

    # Unsupported source path
    resposta_invalid = client.post("/ingestion/sincronizacoes/pre-processar/invalid_source/2025")
    assert resposta_invalid.status_code == 422


def test_admin_ingerir_fonte_pre_processada_route(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    monkeypatch.setattr("app.worker.tasks.despachar_fila_ingestao_task.delay", lambda: None)
    exec_uuid = uuid.uuid4()
    # 1. Non-existent execution
    resposta_404 = client.post(f"/ingestion/sincronizacoes/{exec_uuid}/ingerir")
    assert resposta_404.status_code == 404

    # 2. Execution with wrong status
    exec_wrong = ExecucaoSincronizacao(
        id=exec_uuid,
        tipo_fonte="dfp",
        ano=2024,
        arquivo="dfp_cia_aberta_2024.zip",
        url="http://example.com/dfp",
        status="em_execucao",
        tipo_execucao="arquivo_zip",
    )
    db_session.add(exec_wrong)
    db_session.commit()

    resposta_400 = client.post(f"/ingestion/sincronizacoes/{exec_uuid}/ingerir")
    assert resposta_400.status_code == 400
    assert "esta com status 'em_execucao'" in resposta_400.json()["detail"]

    # 3. Execution in "aguardando_ingestao"
    exec_wrong.status = "aguardando_ingestao"
    db_session.commit()

    monkeypatch.setattr(
        "app.api.routers.admin.ingerir_sincronizacao_task.delay",
        lambda execucao_id, force_reimport: SimpleNamespace(id=f"task-ingest-{execucao_id}-{force_reimport}"),
    )

    resposta_ok = client.post(f"/ingestion/sincronizacoes/{exec_uuid}/ingerir?force_reimport=true")
    assert resposta_ok.status_code == 200
    payload = resposta_ok.json()
    assert payload["status"] == "agendada"
    assert payload["lote_id"]
    queue_item = db_session.query(IngestionQueueItem).filter_by(task_id=payload["id_tarefa"]).one()
    assert queue_item.kind == "continuation"
    assert queue_item.task_kwargs == {"execucao_id": str(exec_uuid), "force_reimport": True}


def test_admin_run_waiting_expoe_start_ingestion_com_execucao_correlata(
    client: TestClient,
    db_session: Session,
) -> None:
    execucao_id = uuid.uuid4()
    run_id = uuid.uuid4()
    db_session.add(
        ExecucaoSincronizacao(
            id=execucao_id,
            tipo_fonte="itr",
            ano=2022,
            arquivo="itr_cia_aberta_2022.zip",
            url="http://exemplo/itr-2022",
            status="aguardando_ingestao",
            tipo_execucao="arquivo_zip",
        )
    )
    db_session.add(
        IngestionRun(
            id=run_id,
            execucao_sincronizacao_id=execucao_id,
            tipo_fonte="itr",
            ano=2022,
            status="aguardando_ingestao",
            phase="stage",
        )
    )
    db_session.commit()

    detalhe = client.get(f"/ingestion/runs/{run_id}")
    assert detalhe.status_code == 200
    assert detalhe.json()["state"] == "waiting"
    assert detalhe.json()["next_action"] == "start_ingestion"

    work_item = client.get("/ingestion/work-items/itr:2022")
    assert work_item.status_code == 200
    assert work_item.json()["next_action"] == "start_ingestion"
    assert work_item.json()["allowed_actions"] == [
        {
            "code": "start_ingestion",
            "operation": "POST",
            "resource": f"/ingestion/sincronizacoes/{execucao_id}/ingerir",
            "requires_confirmation": True,
            "reason_code": "AWAITING_INGESTION",
            "constraints": {"force_reimport": False},
        }
    ]


def test_admin_run_waiting_member_of_failed_parent_allows_recover(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent_id = uuid.uuid4()
    child_id = uuid.uuid4()
    parent_run_id = uuid.uuid4()
    run_id = uuid.uuid4()
    db_session.add_all(
        [
            ExecucaoSincronizacao(
                id=parent_id,
                tipo_fonte="itr",
                ano=2022,
                arquivo="itr_cia_aberta_2022.zip",
                url="http://exemplo/itr-2022",
                status="falha",
                tipo_execucao="arquivo_zip",
            ),
            IngestionRun(
                id=parent_run_id,
                execucao_sincronizacao_id=parent_id,
                tipo_fonte="itr",
                ano=2022,
                status="sucesso",
                phase="complete",
            ),
            IngestionFile(
                ingestion_run_id=parent_run_id,
                source_url="http://exemplo/itr-2022",
                source_filename="itr_cia_aberta_2022.zip",
                content_sha256="b" * 64,
                content_length_bytes=1,
                is_zip=True,
            ),
            ExecucaoSincronizacao(
                id=child_id,
                parent_execucao_id=parent_id,
                tipo_fonte="itr",
                ano=2022,
                arquivo="itr_cia_aberta_DVA_con_2022.csv",
                url="http://exemplo/itr-2022",
                status="aguardando_ingestao",
                tipo_execucao="arquivo_membro",
            ),
            IngestionRun(
                id=run_id,
                execucao_sincronizacao_id=child_id,
                tipo_fonte="itr",
                ano=2022,
                status="aguardando_ingestao",
                phase="stage",
            ),
        ]
    )
    db_session.commit()
    monkeypatch.setattr(
        "app.worker.tasks.sincronizar_member_task.apply_async",
        lambda **kwargs: SimpleNamespace(id=kwargs["task_id"]),
    )

    detalhe = client.get(f"/ingestion/runs/{run_id}")
    assert detalhe.status_code == 200
    assert detalhe.json()["next_action"] == "recover"

    recover = client.post(f"/ingestion/runs/{run_id}/recover")
    assert recover.status_code == 200
    assert recover.json()["status"] == "agendada"
    assert recover.json()["detalhe"]["strategy"] == "rerun_member_execution"


def test_admin_recovery_persists_queue_item_when_dispatch_signal_fails(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent_id = uuid.uuid4()
    child_id = uuid.uuid4()
    parent_run_id = uuid.uuid4()
    run_id = uuid.uuid4()
    db_session.add_all(
        [
            ExecucaoSincronizacao(
                id=parent_id,
                tipo_fonte="itr",
                ano=2021,
                arquivo="itr_cia_aberta_2021.zip",
                url="http://exemplo/itr-2021",
                status="falha",
                tipo_execucao="arquivo_zip",
            ),
            IngestionRun(
                id=parent_run_id,
                execucao_sincronizacao_id=parent_id,
                tipo_fonte="itr",
                ano=2021,
                status="sucesso",
                phase="complete",
            ),
            IngestionFile(
                ingestion_run_id=parent_run_id,
                source_url="http://exemplo/itr-2021",
                source_filename="itr_cia_aberta_2021.zip",
                content_sha256="c" * 64,
                content_length_bytes=1,
                is_zip=True,
            ),
            ExecucaoSincronizacao(
                id=child_id,
                parent_execucao_id=parent_id,
                tipo_fonte="itr",
                ano=2021,
                arquivo="itr_cia_aberta_DVA_con_2021.csv",
                url="http://exemplo/itr-2021",
                status="aguardando_ingestao",
                tipo_execucao="arquivo_membro",
            ),
            IngestionRun(
                id=run_id,
                execucao_sincronizacao_id=child_id,
                tipo_fonte="itr",
                ano=2021,
                status="aguardando_ingestao",
                phase="stage",
            ),
        ]
    )
    db_session.commit()

    def _dispatch_indisponivel(**kwargs: object) -> object:
        raise RuntimeError(
            "Retry limit exceeded while trying to reconnect to the Celery result store backend. "
            "The Celery application must be restarted."
        )

    monkeypatch.setattr("app.worker.tasks.despachar_fila_ingestao_task.delay", _dispatch_indisponivel)

    recover = client.post(f"/ingestion/runs/{run_id}/recover")
    assert recover.status_code == 200
    assert recover.json()["status"] == "agendada"
    task_id = recover.json()["detalhe"]["task_id"]
    assert recover.json()["lote_id"]
    queue_item = db_session.query(IngestionQueueItem).filter_by(task_id=task_id).one()
    assert queue_item.status == "queued"
    assert queue_item.kind == "csv"

    detalhe = client.get(f"/ingestion/runs/{run_id}")
    assert detalhe.status_code == 200
    assert detalhe.json()["state"] != "failed"
    assert detalhe.json()["next_action"] == "wait"


def test_admin_legacy_recovery_dispatch_failure_ignores_old_retryable_phase(
    client: TestClient,
    db_session: Session,
) -> None:
    agora = datetime.now(UTC)
    parent_id = uuid.uuid4()
    child_id = uuid.uuid4()
    run_id = uuid.uuid4()
    db_session.add_all(
        [
            ExecucaoSincronizacao(
                id=parent_id,
                tipo_fonte="itr",
                ano=2020,
                arquivo="itr_cia_aberta_2020.zip",
                url="http://exemplo/itr-2020",
                status="falha",
                tipo_execucao="arquivo_zip",
            ),
            ExecucaoSincronizacao(
                id=child_id,
                parent_execucao_id=parent_id,
                tipo_fonte="itr",
                ano=2020,
                arquivo="itr_cia_aberta_DVA_con_2020.csv",
                url="http://exemplo/itr-2020",
                status="falha",
                tipo_execucao="arquivo_membro",
            ),
            IngestionRun(
                id=run_id,
                execucao_sincronizacao_id=child_id,
                tipo_fonte="itr",
                ano=2020,
                status="falha",
                phase="complete",
                message=(
                    "Falha ao agendar recovery de member: Retry limit exceeded while trying to reconnect "
                    "to the Celery result store backend."
                ),
                finished_at=agora,
            ),
            IngestionPhaseExecution(
                ingestion_run_id=run_id,
                execucao_sincronizacao_id=child_id,
                phase="promote",
                status="failed_final",
                attempt=1,
                started_at=agora,
                heartbeat_at=agora,
                finished_at=agora,
                error_type="stale_phase",
                error_message="falha recuperavel anterior",
                error_retryable=True,
            ),
        ]
    )
    db_session.commit()

    detalhe = client.get(f"/ingestion/runs/{run_id}")
    assert detalhe.status_code == 200
    assert detalhe.json()["last_error"]["error_type"] == "recovery_dispatch_failed"
    assert detalhe.json()["last_error"]["retryable"] is False
    assert detalhe.json()["next_action"] == "inspect_error"
    assert detalhe.json()["recovery"]["eligible"] is False

    operations = client.get("/ingestion/operations")
    assert operations.status_code == 200
    assert all(item["id"] != str(run_id) for item in operations.json()["recoverable_runs"])


def test_admin_run_terminal_com_execucao_filha_nao_permanece_recuperavel(
    client: TestClient,
    db_session: Session,
) -> None:
    agora = datetime.now(UTC)
    parent_id = uuid.uuid4()
    child_id = uuid.uuid4()
    run_id = uuid.uuid4()
    db_session.add_all(
        [
            ExecucaoSincronizacao(
                id=parent_id,
                tipo_fonte="itr",
                ano=2023,
                arquivo="itr_cia_aberta_2023.zip",
                url="http://exemplo/itr-2023",
                status="falha",
                tipo_execucao="arquivo_zip",
            ),
            ExecucaoSincronizacao(
                id=child_id,
                parent_execucao_id=parent_id,
                tipo_fonte="itr",
                ano=2023,
                arquivo="itr_cia_aberta_DVA_con_2023.csv",
                url="http://exemplo/itr-2023",
                status="falha",
                tipo_execucao="arquivo_membro",
                mensagem_erro="NO_ROWS_PROCESSED",
                finalizada_em=agora,
            ),
            IngestionRun(
                id=run_id,
                execucao_sincronizacao_id=child_id,
                tipo_fonte="itr",
                ano=2023,
                status="falha",
                phase="complete",
                message="NO_ROWS_PROCESSED",
                finished_at=agora,
            ),
            IngestionPhaseExecution(
                ingestion_run_id=run_id,
                execucao_sincronizacao_id=child_id,
                phase="promote",
                status="failed_final",
                attempt=1,
                started_at=agora,
                heartbeat_at=agora,
                finished_at=agora,
                error_type="empty_member",
                error_message="NO_ROWS_PROCESSED",
                error_retryable=False,
            ),
        ]
    )
    db_session.commit()

    detalhe = client.get(f"/ingestion/runs/{run_id}")
    assert detalhe.status_code == 200
    assert detalhe.json()["state"] == "failed"
    assert detalhe.json()["next_action"] == "inspect_error"
    assert detalhe.json()["recovery"] == {
        "eligible": False,
        "strategy": None,
        "reason_code": "NON_RETRYABLE_FAILURE",
    }

    work_item = client.get("/ingestion/work-items/itr:2023")
    assert work_item.status_code == 200
    assert work_item.json()["allowed_actions"][0]["code"] == "inspect_error"
    assert work_item.json()["allowed_actions"][0]["reason_code"] == "NON_RETRYABLE_FAILURE"
    assert work_item.json()["allowed_actions"][1] == {
        "code": "acknowledge_failure",
        "operation": "POST",
        "resource": f"/ingestion/runs/{run_id}/acknowledge-failure",
        "requires_confirmation": True,
        "reason_code": "INVESTIGATION_REQUIRED",
        "constraints": {"reason_required": True},
    }
    assert work_item.json()["allowed_actions"][2] == {
        "code": "start_ingestion",
        "operation": "POST",
        "resource": "/ingestion/dispatch",
        "requires_confirmation": True,
        "reason_code": "TERMINAL_RUN_REDISPATCH_ALLOWED",
        "constraints": {"fonte": "itr", "ano": 2023},
    }

    operations = client.get("/ingestion/operations")
    assert operations.status_code == 200
    assert all(item["id"] != str(run_id) for item in operations.json()["recoverable_runs"])

    recover = client.post(f"/ingestion/runs/{run_id}/recover")
    assert recover.status_code == 409
    assert recover.json()["detail"]["reason_code"] == "NON_RETRYABLE_FAILURE"

    acknowledgement = client.post(
        f"/ingestion/runs/{run_id}/acknowledge-failure",
        json={"reason": "Falha investigada; nao existe trabalho reaplicavel."},
    )
    assert acknowledgement.status_code == 200
    assert acknowledgement.json()["acknowledged_by"] == "system"
    assert acknowledgement.json()["reason"] == "Falha investigada; nao existe trabalho reaplicavel."

    detalhe_reconhecido = client.get(f"/ingestion/runs/{run_id}")
    assert detalhe_reconhecido.status_code == 200
    assert detalhe_reconhecido.json()["state"] == "failed"
    assert detalhe_reconhecido.json()["next_action"] == "none"
    assert detalhe_reconhecido.json()["failure_acknowledgement"]["failure_key"].startswith("phase:")

    work_item_reconhecido = client.get("/ingestion/work-items/itr:2023")
    assert work_item_reconhecido.status_code == 200
    assert [action["code"] for action in work_item_reconhecido.json()["allowed_actions"]] == [
        "inspect",
        "start_ingestion",
    ]

    pendencias = client.get("/ingestion/work-items?next_action=inspect_error")
    assert pendencias.status_code == 200
    assert all(item["id"] != "itr:2023" for item in pendencias.json()["dados"])

    timeline = client.get("/ingestion/work-items/itr:2023/events")
    assert timeline.status_code == 200
    assert any(event["code"] == "operation.acknowledge_failure" for event in timeline.json()["dados"])

    acknowledgement_retry = client.post(
        f"/ingestion/runs/{run_id}/acknowledge-failure",
        json={"reason": "Tentativa repetida."},
    )
    assert acknowledgement_retry.status_code == 200
    assert acknowledgement_retry.json() == acknowledgement.json()

    plan = client.post(
        "/ingestion/dispatch/plan",
        json={"scopes": [{"fonte": "itr", "ano": 2023}], "strategy": "direct", "force_reimport": False},
    )
    assert plan.status_code == 200
    assert plan.json()["conflicts"] == []


def test_admin_run_concluida_com_execucao_filha_nao_expoe_recovery(
    client: TestClient,
    db_session: Session,
) -> None:
    parent_id = uuid.uuid4()
    child_id = uuid.uuid4()
    run_id = uuid.uuid4()
    db_session.add_all(
        [
            ExecucaoSincronizacao(
                id=parent_id,
                tipo_fonte="itr",
                ano=2024,
                arquivo="itr_cia_aberta_2024.zip",
                url="http://exemplo/itr-2024",
                status="falha",
                tipo_execucao="arquivo_zip",
            ),
            ExecucaoSincronizacao(
                id=child_id,
                parent_execucao_id=parent_id,
                tipo_fonte="itr",
                ano=2024,
                arquivo="itr_cia_aberta_DVA_con_2024.csv",
                url="http://exemplo/itr-2024",
                status="sucesso",
                tipo_execucao="arquivo_membro",
            ),
            IngestionRun(
                id=run_id,
                execucao_sincronizacao_id=child_id,
                tipo_fonte="itr",
                ano=2024,
                status="sucesso",
                phase="complete",
            ),
        ]
    )
    db_session.commit()

    detalhe = client.get(f"/ingestion/runs/{run_id}")
    assert detalhe.status_code == 200
    assert detalhe.json()["next_action"] == "none"
    assert detalhe.json()["recovery"] == {
        "eligible": False,
        "strategy": None,
        "reason_code": "RUN_ALREADY_COMPLETED",
    }

    recover = client.post(f"/ingestion/runs/{run_id}/recover")
    assert recover.status_code == 409
    assert recover.json()["detail"]["reason_code"] == "RUN_ALREADY_COMPLETED"


def test_ingestion_runs_superseded_detection_and_cleanup_endpoint(
    client: TestClient,
    db_session: Session,
) -> None:
    now = datetime.now(UTC)
    old_child_id = uuid.uuid4()
    old_run_id = uuid.uuid4()
    new_child_id = uuid.uuid4()
    new_run_id = uuid.uuid4()

    # Old failed execution
    db_session.add_all(
        [
            ExecucaoSincronizacao(
                id=old_child_id,
                tipo_fonte="itr",
                ano=2024,
                arquivo="itr_cia_aberta_DRE_ind_2024.csv",
                url="http://exemplo/itr-2024/dre",
                status="falha",
                tipo_execucao="arquivo_membro",
                iniciada_em=now - timedelta(hours=2),
                finalizada_em=now - timedelta(hours=2),
                mensagem_erro="Falha temporaria de download.",
            ),
            IngestionRun(
                id=old_run_id,
                execucao_sincronizacao_id=old_child_id,
                tipo_fonte="itr",
                ano=2024,
                status="falha",
                phase="stage",
                started_at=now - timedelta(hours=2),
                message="Falha temporaria de download.",
            ),
            # Newer successful execution for the same file
            ExecucaoSincronizacao(
                id=new_child_id,
                tipo_fonte="itr",
                ano=2024,
                arquivo="itr_cia_aberta_DRE_ind_2024.csv",
                url="http://exemplo/itr-2024/dre",
                status="sucesso",
                tipo_execucao="arquivo_membro",
                iniciada_em=now - timedelta(minutes=10),
                finalizada_em=now - timedelta(minutes=5),
            ),
            IngestionRun(
                id=new_run_id,
                execucao_sincronizacao_id=new_child_id,
                tipo_fonte="itr",
                ano=2024,
                status="sucesso",
                phase="complete",
                started_at=now - timedelta(minutes=10),
            ),
        ]
    )
    db_session.commit()

    # 1. Detail old run: must be marked superseded with next_action=none
    res_old = client.get(f"/ingestion/runs/{old_run_id}")
    assert res_old.status_code == 200
    old_payload = res_old.json()
    assert old_payload["superseded"] is True
    assert old_payload["superseded_by"] is not None
    assert old_payload["superseded_by"]["run_id"] == str(new_run_id)
    assert old_payload["superseded_by"]["status"] == "sucesso"
    assert old_payload["next_action"] == "none"

    # 2. Querying with next_action=inspect_error must NOT return the superseded run
    res_list = client.get("/ingestion/runs?next_action=inspect_error")
    assert res_list.status_code == 200
    ids_returned = [r["id"] for r in res_list.json()["dados"]]
    assert str(old_run_id) not in ids_returned

    # 3. Call cleanup-superseded endpoint
    res_cleanup = client.post("/ingestion/runs/cleanup-superseded")
    assert res_cleanup.status_code == 200
    cleanup_payload = res_cleanup.json()
    assert cleanup_payload["status"] == "sucesso"
    assert cleanup_payload["total_superseded_cleaned"] >= 1
    assert any(c["run_id"] == str(old_run_id) for c in cleanup_payload["cleaned_runs"])

    # 4. Detail old run again: failure_acknowledgement is now present
    res_old_after = client.get(f"/ingestion/runs/{old_run_id}")
    assert res_old_after.status_code == 200
    assert res_old_after.json()["failure_acknowledgement"] is not None


def test_admin_parent_execution_failed_allows_recover_with_rerun_parent_execution(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    execucao_id = uuid.uuid4()
    run_id = uuid.uuid4()

    db_session.add_all(
        [
            ExecucaoSincronizacao(
                id=execucao_id,
                tipo_fonte="dfp",
                ano=2021,
                arquivo="dfp_cia_aberta_2021.zip",
                url="http://exemplo/dfp-2021",
                status="falha",
                tipo_execucao="arquivo_zip",
                mensagem_erro="Timeout ao baixar arquivo CVM",
                finalizada_em=now,
            ),
            IngestionRun(
                id=run_id,
                execucao_sincronizacao_id=execucao_id,
                tipo_fonte="dfp",
                ano=2021,
                status="falha",
                phase="download",
                started_at=now,
                message="Timeout ao baixar arquivo CVM",
            ),
        ]
    )
    db_session.commit()

    # 1. Detail run: next_action should be 'recover' with strategy 'rerun_parent_execution'
    res_run = client.get(f"/ingestion/runs/{run_id}")
    assert res_run.status_code == 200
    payload = res_run.json()
    assert payload["state"] == "failed"
    assert payload["next_action"] == "recover"
    assert payload["recovery"]["eligible"] is True
    assert payload["recovery"]["strategy"] == "rerun_parent_execution"

    # 2. Mock Celery apply_async on sincronizar_dfp_task
    dispatched_args: dict[str, Any] = {}

    def dummy_apply_async(*args: Any, **kwargs: Any) -> Any:
        dispatched_args.update(kwargs)
        return type("DummyAsyncResult", (), {"id": kwargs.get("task_id", "dummy-task-id")})()

    monkeypatch.setattr("app.api.routers.admin.sincronizar_dfp_task.apply_async", dummy_apply_async)

    # 3. Recover the run
    res_recover = client.post(f"/ingestion/runs/{run_id}/recover")
    assert res_recover.status_code == 200
    recover_payload = res_recover.json()
    assert recover_payload["status"] == "agendada"
    assert recover_payload["detalhe"]["strategy"] == "rerun_parent_execution"


def test_admin_sincronizacao_replay_endpoint_parent_and_member(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    parent_id = uuid.uuid4()
    child_id = uuid.uuid4()
    parent_run_id = uuid.uuid4()
    child_run_id = uuid.uuid4()

    db_session.add_all(
        [
            ExecucaoSincronizacao(
                id=parent_id,
                tipo_fonte="itr",
                ano=2021,
                arquivo="itr_cia_aberta_2021.zip",
                url="http://exemplo/itr-2021",
                status="falha",
                tipo_execucao="arquivo_zip",
                finalizada_em=now,
            ),
            IngestionRun(
                id=parent_run_id,
                execucao_sincronizacao_id=parent_id,
                tipo_fonte="itr",
                ano=2021,
                status="falha",
                phase="download",
                started_at=now,
            ),
            ExecucaoSincronizacao(
                id=child_id,
                parent_execucao_id=parent_id,
                tipo_fonte="itr",
                ano=2021,
                arquivo="itr_cia_aberta_BPA_ind_2021.csv",
                url="http://exemplo/itr-2021/bpa",
                status="falha",
                tipo_execucao="arquivo_membro",
                finalizada_em=now,
            ),
            IngestionRun(
                id=child_run_id,
                execucao_sincronizacao_id=child_id,
                tipo_fonte="itr",
                ano=2021,
                status="falha",
                phase="stage",
                started_at=now,
            ),
        ]
    )
    db_session.add(
        IngestionFile(
            ingestion_run_id=parent_run_id,
            source_url="http://exemplo/itr-2021",
            source_filename="itr_cia_aberta_2021.zip",
            content_sha256="d" * 64,
            content_length_bytes=1,
            is_zip=True,
        )
    )
    db_session.commit()

    # Verify links in GET /ingestion/sincronizacoes/{id}
    res_parent_detail = client.get(f"/ingestion/sincronizacoes/{parent_id}")
    assert res_parent_detail.status_code == 200
    assert res_parent_detail.json()["links"]["replay"] == f"/ingestion/sincronizacoes/{parent_id}/replay"

    # Mock Celery tasks
    monkeypatch.setattr("app.api.routers.admin.sincronizar_itr_task.apply_async", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.worker.tasks.sincronizar_member_task.apply_async", lambda *args, **kwargs: None)

    # Replay parent execution
    res_replay_parent = client.post(f"/ingestion/sincronizacoes/{parent_id}/replay")
    assert res_replay_parent.status_code == 200
    assert res_replay_parent.json()["status"] == "agendada"
    assert res_replay_parent.json()["detalhe"]["strategy"] == "rerun_parent_execution"

    # Replay child execution
    res_replay_child = client.post(f"/ingestion/sincronizacoes/{child_id}/replay")
    assert res_replay_child.status_code == 200
    assert res_replay_child.json()["status"] == "agendada"
    assert res_replay_child.json()["detalhe"]["strategy"] == "rerun_member_execution"


def test_admin_sincronizacao_member_replay_requer_arquivo_pai_persistido(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent_id = uuid.uuid4()
    child_id = uuid.uuid4()
    child_run_id = uuid.uuid4()
    db_session.add_all(
        [
            ExecucaoSincronizacao(
                id=parent_id,
                tipo_fonte="itr",
                ano=2023,
                arquivo="itr_cia_aberta_2023.zip",
                url="http://exemplo/itr-2023",
                status="falha",
                tipo_execucao="arquivo_zip",
            ),
            ExecucaoSincronizacao(
                id=child_id,
                parent_execucao_id=parent_id,
                tipo_fonte="itr",
                ano=2023,
                arquivo="itr_cia_aberta_DMPL_ind_2023.csv",
                url="http://exemplo/itr-2023",
                status="falha",
                tipo_execucao="arquivo_membro",
            ),
            IngestionRun(
                id=child_run_id,
                execucao_sincronizacao_id=child_id,
                tipo_fonte="itr",
                ano=2023,
                status="falha",
                phase="complete",
            ),
        ]
    )
    db_session.commit()
    monkeypatch.setattr(
        "app.worker.tasks.sincronizar_member_task.apply_async",
        lambda **kwargs: pytest.fail("nao deve agendar replay sem arquivo pai"),
    )

    response = client.post(f"/ingestion/sincronizacoes/{child_id}/replay")

    assert response.status_code == 409
    assert response.json()["detail"] == {
        "reason_code": "NO_RECOVERY_SOURCE",
        "next_action": "replay_parent_execution",
        "parent_execucao_id": str(parent_id),
    }
    child = db_session.get(ExecucaoSincronizacao, child_id)
    assert child is not None
    db_session.refresh(child)
    assert child.status == "falha"


def test_admin_run_acknowledge_failure_when_next_action_recover(
    client: TestClient,
    db_session: Session,
) -> None:
    now = datetime.now(UTC)
    execucao_id = uuid.uuid4()
    run_id = uuid.uuid4()

    db_session.add_all(
        [
            ExecucaoSincronizacao(
                id=execucao_id,
                tipo_fonte="fre",
                ano=2021,
                arquivo="fre_cia_aberta_2021.zip",
                url="http://exemplo/fre-2021",
                status="falha",
                tipo_execucao="arquivo_zip",
                mensagem_erro="Falha transitoria",
                finalizada_em=now,
            ),
            IngestionRun(
                id=run_id,
                execucao_sincronizacao_id=execucao_id,
                tipo_fonte="fre",
                ano=2021,
                status="falha",
                phase="download",
                started_at=now,
                message="Falha transitoria",
            ),
        ]
    )
    db_session.commit()

    # Pre-check: next_action is recover
    res_run = client.get(f"/ingestion/runs/{run_id}")
    assert res_run.status_code == 200
    assert res_run.json()["next_action"] == "recover"

    # Operator acknowledges the failure
    res_ack = client.post(
        f"/ingestion/runs/{run_id}/acknowledge-failure",
        json={"reason": "Investigado e descartado manualmente pelo operador."},
    )
    assert res_ack.status_code == 200
    ack_data = res_ack.json()
    assert ack_data["reason"] == "Investigado e descartado manualmente pelo operador."

    # Post-check: failure acknowledged, next_action transitions to 'none'
    res_run_after = client.get(f"/ingestion/runs/{run_id}")
    assert res_run_after.status_code == 200
    assert res_run_after.json()["next_action"] == "none"
    assert res_run_after.json()["failure_acknowledgement"] is not None


def test_admin_child_waiting_for_active_parent_reports_wait_not_operator_action(
    client: TestClient,
    db_session: Session,
) -> None:
    now = datetime.now(UTC)
    parent_id = uuid.uuid4()
    parent_run_id = uuid.uuid4()
    child_id = uuid.uuid4()
    child_run_id = uuid.uuid4()

    db_session.add_all(
        [
            ExecucaoSincronizacao(
                id=parent_id,
                tipo_fonte="itr",
                ano=2022,
                arquivo="itr_cia_aberta_2022.zip",
                url="http://exemplo/itr-2022.zip",
                status="em_execucao",
                tipo_execucao="arquivo_zip",
                iniciada_em=now,
            ),
            IngestionRun(
                id=parent_run_id,
                execucao_sincronizacao_id=parent_id,
                tipo_fonte="itr",
                ano=2022,
                status="em_execucao",
                phase="process_members",
                started_at=now,
            ),
            ExecucaoSincronizacao(
                id=child_id,
                parent_execucao_id=parent_id,
                tipo_fonte="itr",
                ano=2022,
                arquivo="itr_cia_aberta_BPA_con_2022.csv",
                url="http://exemplo/itr-2022/bpa",
                status="aguardando_ingestao",
                tipo_execucao="arquivo_membro",
                iniciada_em=now,
            ),
            IngestionRun(
                id=child_run_id,
                execucao_sincronizacao_id=child_id,
                tipo_fonte="itr",
                ano=2022,
                status="aguardando_ingestao",
                phase="stage",
                started_at=now,
            ),
        ]
    )
    db_session.commit()

    res_child_run = client.get(f"/ingestion/runs/{child_run_id}")
    assert res_child_run.status_code == 200
    child_run_payload = res_child_run.json()
    assert child_run_payload["next_action"] == "wait"
    assert child_run_payload["blocking"]["reason_code"] == "awaiting_parent_window"
    assert "start_ingestion" not in child_run_payload["links"]

    res_child_exec = client.get(f"/ingestion/sincronizacoes/{child_id}")
    assert res_child_exec.status_code == 200
    child_exec_payload = res_child_exec.json()
    assert child_exec_payload["next_action"] == "wait"
    assert child_exec_payload["blocking"]["reason_code"] == "awaiting_parent_window"

    res_ops = client.get("/ingestion/operations?ano=2022")
    assert res_ops.status_code == 200
    ops_payload = res_ops.json()
    assert ops_payload["waiting_for_operator_count"] == 0
    assert ops_payload["recoverable_runs"] == []
    assert ops_payload["action_counts"].get("start_ingestion", 0) == 0


def test_obter_timeline_member_retorna_404_para_membro_desconhecido(client: TestClient) -> None:
    res = client.get("/ingestion/members/arquivo_desconhecido_totalmente_inexistente.csv/timeline")
    assert res.status_code == 404
    assert "nao encontrado" in res.json()["detail"]


def test_obter_timeline_member_sucesso(client: TestClient, db_session: Session) -> None:
    from app.updates.models import PendingUpdate, PendingUpdateMember

    now = datetime.now(UTC)
    member_name = "fre_cia_aberta_auditor_responsavel_2021.csv"
    parent_id = uuid.uuid4()
    parent_run_id = uuid.uuid4()
    child_id = uuid.uuid4()
    child_run_id = uuid.uuid4()

    parent_exec = ExecucaoSincronizacao(
        id=parent_id,
        tipo_fonte="fre",
        ano=2021,
        arquivo="fre_cia_aberta_2021.zip",
        url="http://exemplo/fre-2021.zip",
        status="sucesso",
        tipo_execucao="arquivo_zip",
        iniciada_em=now - timedelta(minutes=10),
        finalizada_em=now - timedelta(minutes=5),
    )
    parent_run = IngestionRun(
        id=parent_run_id,
        execucao_sincronizacao_id=parent_id,
        tipo_fonte="fre",
        ano=2021,
        status="sucesso",
        phase="complete",
        started_at=now - timedelta(minutes=10),
        finished_at=now - timedelta(minutes=5),
    )
    child_exec = ExecucaoSincronizacao(
        id=child_id,
        parent_execucao_id=parent_id,
        tipo_fonte="fre",
        ano=2021,
        arquivo=member_name,
        url="http://exemplo/fre-2021/auditor",
        status="sucesso",
        tipo_execucao="arquivo_membro",
        hash_arquivo="abc123sha256",
        iniciada_em=now - timedelta(minutes=8),
        finalizada_em=now - timedelta(minutes=6),
        total_linhas_lidas=150,
        total_inseridos=100,
        total_atualizados=40,
        total_inalterados=5,
        total_rejeitados=5,
    )
    child_run = IngestionRun(
        id=child_run_id,
        execucao_sincronizacao_id=child_id,
        tipo_fonte="fre",
        ano=2021,
        status="sucesso",
        phase="complete",
        started_at=now - timedelta(minutes=8),
        finished_at=now - timedelta(minutes=6),
        quality_summary={"rows_read": 150, "rows_promoted": 140},
    )
    phase1 = IngestionPhaseExecution(
        ingestion_run_id=child_run_id,
        execucao_sincronizacao_id=child_id,
        phase="stage",
        status="succeeded",
        attempt=1,
        task_id="celery-task-1",
        lease_owner="worker-1",
        started_at=now - timedelta(minutes=8),
        finished_at=now - timedelta(minutes=7),
    )
    phase2 = IngestionPhaseExecution(
        ingestion_run_id=child_run_id,
        execucao_sincronizacao_id=child_id,
        phase="promote",
        status="succeeded",
        attempt=1,
        task_id="celery-task-1",
        lease_owner="worker-1",
        started_at=now - timedelta(minutes=7),
        finished_at=now - timedelta(minutes=6),
    )

    art_snap = SourceArtifactSnapshot(
        id=uuid.uuid4(),
        ingestion_run_id=parent_run_id,
        tipo_fonte="fre",
        ano=2021,
        resource_url="http://exemplo/fre-2021.zip",
        source_filename="fre_cia_aberta_2021.zip",
        storage_uri="/storage/fre_2021.zip",
        content_sha256="zipsha256",
        status="sucesso",
    )
    mem_snap = SourceMemberSnapshot(
        id=uuid.uuid4(),
        artifact_snapshot_id=art_snap.id,
        member_name=member_name,
        member_sha256="abc123sha256",
        raw_artifact_size_bytes=10240,
        row_count=150,
        schema_status="ok",
        lifecycle_status="processed",
        raw_artifact_uri="/storage/raw/fre_auditor.csv",
        normalized_artifact_uri="/storage/norm/fre_auditor.csv",
    )

    pending_update = PendingUpdate(
        id=uuid.uuid4(),
        fonte="fre",
        ano=2021,
        status="applied",
        artifact_url="http://exemplo/fre-2021.zip",
        detection_timestamp=now - timedelta(days=1),
    )
    pending_member = PendingUpdateMember(
        id=uuid.uuid4(),
        pending_update_id=pending_update.id,
        member_name=member_name,
        change_category="modified",
        previous_member_sha256="oldsha123",
        current_member_sha256="abc123sha256",
        previous_row_count=145,
        current_row_count=150,
        status="applied",
    )

    ing_file = IngestionFile(
        id=uuid.uuid4(),
        ingestion_run_id=child_run_id,
        source_url="http://exemplo/fre-2021.zip",
        source_filename="fre_cia_aberta_2021.zip",
        content_sha256="zipsha256",
        content_length_bytes=10240,
    )
    file_member = IngestionFileMember(
        id=uuid.uuid4(),
        ingestion_file_id=ing_file.id,
        member_name=member_name,
        member_sha256="abc123sha256",
        member_size_bytes=10240,
        delimiter=";",
        row_count=150,
        schema_status="ok",
    )

    row = IngestionRow(
        id=uuid.uuid4(),
        ingestion_run_id=child_run_id,
        ingestion_file_member_id=file_member.id,
        arquivo_origem=member_name,
        ano_origem=2021,
        linha_origem=42,
        row_kind="fre_auditor_responsavel",
        raw_data={"NOME": "Auditor Teste"},
        raw_hash="rawhash123",
        validation_status="invalid",
    )
    quarantine_item = QuarantineItem(
        id=uuid.uuid4(),
        ingestion_run_id=child_run_id,
        ingestion_row_id=row.id,
        execucao_sincronizacao_id=child_id,
        arquivo_origem=member_name,
        ano_origem=2021,
        linha_origem=42,
        row_kind="fre_auditor_responsavel",
        status="pendente",
        motivo_codigo="companhia_nao_encontrada",
        severidade="error",
        reparavel=True,
    )
    hist_alteracao = HistoricoAlteracaoCampo(
        id=uuid.uuid4(),
        entidade="fre_auditor",
        entidade_id=uuid.uuid4(),
        campo="nome_auditor",
        valor_anterior="Nome Antigo",
        valor_novo="Nome Novo",
        execucao_sincronizacao_id=child_id,
        arquivo_origem=member_name,
        ano_origem=2021,
    )

    db_session.add_all([
        parent_exec, parent_run, child_exec, child_run, phase1, phase2,
        art_snap, mem_snap, pending_update, pending_member,
        ing_file, file_member, row, quarantine_item, hist_alteracao,
    ])
    db_session.commit()

    res = client.get(f"/ingestion/members/{member_name}/timeline")
    assert res.status_code == 200
    data = res.json()

    assert data["member_name"] == member_name
    assert data["tipo_fonte"] == "fre"
    assert data["ano"] == 2021
    assert data["dataset"] is not None
    assert data["total_execucoes"] == 1
    assert data["total_alteracoes_campo"] == 1

    exec_item = data["execucoes"][0]
    assert exec_item["id"] == str(child_id)
    assert exec_item["parent_arquivo"] == "fre_cia_aberta_2021.zip"
    assert exec_item["total_linhas_lidas"] == 150
    assert exec_item["total_inseridos"] == 100
    assert len(exec_item["phases"]) == 2
    assert exec_item["phases"][0]["phase"] == "stage"

    assert len(data["snapshots"]) >= 1
    snap = data["snapshots"][0]
    assert snap["member_sha256"] == "abc123sha256"
    assert snap["lifecycle_status"] == "processed"
    assert snap["raw_artifact_uri"] == "/storage/raw/fre_auditor.csv"

    assert len(data["updates"]) == 1
    up = data["updates"][0]
    assert up["change_category"] == "modified"
    assert up["previous_member_sha256"] == "oldsha123"

    quar = data["quarentena"]
    assert quar["total"] == 1
    assert quar["total_pendentes"] == 1
    assert len(quar["recent_items"]) == 1
    assert quar["recent_items"][0]["motivo_codigo"] == "companhia_nao_encontrada"


