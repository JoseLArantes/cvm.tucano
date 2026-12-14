from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.ingestion_queue import IngestionQueueItem
from app.models.sincronizacao import ExecucaoSincronizacao
from app.worker.bootstrap import agendar_sincronizacoes_iniciais
from app.worker.celery_app import celery_app, construir_beat_schedule


def test_agendar_sincronizacoes_iniciais_agenda_fontes_pendentes(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "anos_iniciais_dfp", "2024")
    monkeypatch.setattr(settings, "anos_iniciais_itr", "2025")
    monkeypatch.setattr(settings, "anos_iniciais_fre", "2026")
    monkeypatch.setattr(settings, "anos_iniciais_fca", "2027")
    monkeypatch.setattr(settings, "anos_iniciais_ipe", "2028")
    monkeypatch.setattr(settings, "anos_iniciais_vlmo", "2029")
    monkeypatch.setattr(settings, "anos_iniciais_cgvn", "2030")
    monkeypatch.setattr("app.worker.bootstrap.SessionLocal", lambda: db_session)

    monkeypatch.setattr("app.worker.tasks.despachar_fila_ingestao_task.delay", lambda: None)
    agendadas = agendar_sincronizacoes_iniciais()

    assert agendadas == [
        ("cadastro", None),
        ("dfp", 2024),
        ("itr", 2025),
        ("fre", 2026),
        ("fca", 2027),
        ("ipe", 2028),
        ("vlmo", 2029),
        ("cgvn", 2030),
    ]
    queued = db_session.query(IngestionQueueItem).order_by(IngestionQueueItem.sequence).all()
    assert len(queued) == 8
    assert {item.status for item in queued} == {"queued"}
    assert [item.kind for item in queued] == ["cadastro", *(["zip_prepare"] * 7)]


def test_agendar_sincronizacoes_iniciais_pula_execucoes_validas_existentes(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "anos_iniciais_dfp", "2024")
    monkeypatch.setattr(settings, "anos_iniciais_itr", "2025")
    monkeypatch.setattr(settings, "anos_iniciais_fre", "2026")
    monkeypatch.setattr(settings, "anos_iniciais_fca", "2027")
    monkeypatch.setattr(settings, "anos_iniciais_ipe", "2028")
    monkeypatch.setattr(settings, "anos_iniciais_vlmo", "2029")
    monkeypatch.setattr(settings, "anos_iniciais_cgvn", "2030")
    monkeypatch.setattr("app.worker.bootstrap.SessionLocal", lambda: db_session)

    db_session.add_all(
        [
            ExecucaoSincronizacao(
                tipo_fonte="cadastro",
                ano=None,
                arquivo="cad_cia_aberta.csv",
                url="http://exemplo/cad",
                status="sucesso",
            ),
            ExecucaoSincronizacao(
                tipo_fonte="dfp",
                ano=2024,
                arquivo="dfp_cia_aberta_2024.zip",
                url="http://exemplo/dfp",
                status="sem_alteracao",
            ),
            ExecucaoSincronizacao(
                tipo_fonte="itr",
                ano=2025,
                arquivo="itr_cia_aberta_2025.zip",
                url="http://exemplo/itr",
                status="em_execucao",
            ),
            ExecucaoSincronizacao(
                tipo_fonte="fre",
                ano=2026,
                arquivo="fre_cia_aberta_2026.zip",
                url="http://exemplo/fre",
                status="sucesso",
            ),
            ExecucaoSincronizacao(
                tipo_fonte="fca",
                ano=2027,
                arquivo="fca_cia_aberta_2027.zip",
                url="http://exemplo/fca",
                status="sucesso",
            ),
            ExecucaoSincronizacao(
                tipo_fonte="ipe",
                ano=2028,
                arquivo="ipe_cia_aberta_2028.zip",
                url="http://exemplo/ipe",
                status="sucesso",
            ),
            ExecucaoSincronizacao(
                tipo_fonte="vlmo",
                ano=2029,
                arquivo="vlmo_cia_aberta_2029.zip",
                url="http://exemplo/vlmo",
                status="sucesso",
            ),
            ExecucaoSincronizacao(
                tipo_fonte="cgvn",
                ano=2030,
                arquivo="cgvn_cia_aberta_2030.zip",
                url="http://exemplo/cgvn",
                status="sucesso",
            ),
        ]
    )
    db_session.commit()

    chamadas: list[tuple[str, int | None]] = []

    def registrar_chamada(tipo_fonte: str, ano: int | None) -> SimpleNamespace:
        chamadas.append((tipo_fonte, ano))
        suffix = "cadastro" if ano is None else f"{tipo_fonte}-{ano}"
        return SimpleNamespace(id=suffix)

    monkeypatch.setattr(
        "app.worker.bootstrap.sincronizar_cadastro_companhias_task.delay",
        lambda: registrar_chamada("cadastro", None),
    )
    monkeypatch.setattr(
        "app.worker.bootstrap.sincronizar_dfp_task.delay",
        lambda ano: registrar_chamada("dfp", ano),
    )
    monkeypatch.setattr(
        "app.worker.bootstrap.sincronizar_itr_task.delay",
        lambda ano: registrar_chamada("itr", ano),
    )
    monkeypatch.setattr(
        "app.worker.bootstrap.sincronizar_fre_task.delay",
        lambda ano: registrar_chamada("fre", ano),
    )
    monkeypatch.setattr(
        "app.worker.bootstrap.sincronizar_fca_task.delay",
        lambda ano: registrar_chamada("fca", ano),
    )
    monkeypatch.setattr(
        "app.worker.bootstrap.sincronizar_ipe_task.delay",
        lambda ano: registrar_chamada("ipe", ano),
    )
    monkeypatch.setattr(
        "app.worker.bootstrap.sincronizar_vlmo_task.delay",
        lambda ano: registrar_chamada("vlmo", ano),
    )
    monkeypatch.setattr(
        "app.worker.bootstrap.sincronizar_cgvn_task.delay",
        lambda ano: registrar_chamada("cgvn", ano),
    )
    agendadas = agendar_sincronizacoes_iniciais()

    assert agendadas == []
    assert chamadas == []


def test_construir_beat_schedule_inclui_fontes_configuradas(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "auto_trigger_updates", True)
    monkeypatch.setattr(settings, "anos_iniciais_dfp", "2024,2025")
    monkeypatch.setattr(settings, "anos_iniciais_itr", "2026")
    monkeypatch.setattr(settings, "anos_iniciais_fre", "2027")
    monkeypatch.setattr(settings, "anos_iniciais_fca", "2028")
    monkeypatch.setattr(settings, "anos_iniciais_ipe", "2029")
    monkeypatch.setattr(settings, "anos_iniciais_vlmo", "2030")
    monkeypatch.setattr(settings, "anos_iniciais_cgvn", "2031")

    schedule = construir_beat_schedule()

    assert "sincronizar-cadastro-diario" in schedule
    assert schedule["sincronizar-cadastro-diario"]["task"] == "app.worker.tasks.agendar_ingestao_automatica_task"
    assert schedule["sincronizar-cadastro-diario"]["args"] == (
        "app.worker.tasks.sincronizar_cadastro_companhias_task",
        (),
        {},
    )
    for source, year in (
        ("dfp", 2024),
        ("dfp", 2025),
        ("itr", 2026),
        ("fre", 2027),
        ("fca", 2028),
        ("ipe", 2029),
        ("vlmo", 2030),
        ("cgvn", 2031),
    ):
        entry = schedule[f"sincronizar-{source}-{year}-diario"]
        assert entry["task"] == "app.worker.tasks.agendar_ingestao_automatica_task"
        assert entry["args"] == (
            f"app.worker.tasks.sincronizar_{source}_task",
            (year,),
            {},
        )


def test_celery_routes_isolam_ingestao_e_materializacao() -> None:
    routes = celery_app.conf.task_routes
    settings = get_settings()
    assert routes["app.worker.tasks.sincronizar_dfp_task"]["queue"] == "ingestion"
    assert routes["app.worker.tasks.disparar_dependentes_task"]["queue"] == "ingestion_control"
    assert routes["app.worker.tasks.finalizar_sincronizacao_zip_task"]["queue"] == "ingestion_control"
    assert routes["app.worker.tasks.sincronizar_member_task"]["queue"] == "ingestion"
    assert routes["app.updates.tasks.run_daily_scanner_task"]["queue"] == settings.updates_queue_name
    assert routes["app.updates.tasks.run_deep_analysis_task"]["queue"] == settings.updates_queue_name
    assert routes["app.updates.tasks.cleanup_temp_files_task"]["queue"] == "ingestion_control"
    assert routes["app.worker_schedules.tasks.execute_schedule_run_task"]["queue"] == settings.updates_queue_name
    assert routes["app.worker.tasks.materializar_analise_campanha_task"]["queue"] == settings.analise_materializacao_control_queue_name
    assert routes["app.worker.tasks.despachar_materializacao_pendente_task"]["queue"] == settings.analise_materializacao_control_queue_name
    assert routes["app.worker.tasks.reconciliar_materializacao_stale_task"]["queue"] == settings.analise_materializacao_control_queue_name
    assert routes["app.worker.tasks.recuperar_materializacao_pendente_task"]["queue"] == settings.analise_materializacao_control_queue_name
    assert routes["app.worker.tasks.reconciliar_materializacoes_terminais_task"]["queue"] == settings.analise_materializacao_control_queue_name
    assert routes["app.worker.tasks.materializar_analise_chunk_task"]["queue"] == settings.analise_materializacao_queue_name


def test_beat_expira_varreduras_de_controle_apos_o_intervalo() -> None:
    settings = get_settings()
    schedule = construir_beat_schedule()
    assert schedule["analise-materializacao-stale-recovery"]["options"] == {
        "expires": settings.analise_materializacao_recovery_sweep_seconds,
    }
    assert schedule["analise-materializacao-terminal-reconciliation"]["options"] == {
        "expires": settings.analise_materializacao_recovery_sweep_seconds,
    }
    assert schedule["analise-materializacao-pending-recovery"]["options"] == {
        "expires": settings.analise_materializacao_pending_recovery_sweep_seconds,
    }


def test_construir_beat_schedule_updates_modo(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "auto_trigger_updates", False)
    monkeypatch.setattr(settings, "updates_service_enabled", True)

    schedule = construir_beat_schedule()

    assert "sincronizar-cadastro-diario" not in schedule
    assert "cvm-updates-scanner" not in schedule
    assert "worker-schedules-dispatcher" in schedule
    assert schedule["worker-schedules-dispatcher"]["schedule"].total_seconds() == 60
    assert "cvm-updates-temp-cleanup" in schedule


def test_construir_beat_schedule_respeita_updates_desabilitado(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "auto_trigger_updates", False)
    monkeypatch.setattr(settings, "updates_service_enabled", False)

    schedule = construir_beat_schedule()

    assert "worker-schedules-dispatcher" not in schedule
    assert "cvm-updates-scanner" not in schedule
    assert "cvm-updates-temp-cleanup" not in schedule
