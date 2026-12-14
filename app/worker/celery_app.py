from datetime import timedelta
from typing import Any

from celery import Celery, signals
from celery.schedules import crontab
from kombu import Exchange, Queue  # type: ignore[attr-defined]

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "cvm_worker",
    broker=settings.redis_url,
    backend=settings.redis_url,
)
celery_app.conf.timezone = "America/Sao_Paulo"
celery_app.conf.worker_prefetch_multiplier = 1
celery_app.conf.task_acks_late = True
celery_app.conf.task_reject_on_worker_lost = True
celery_app.conf.worker_cancel_long_running_tasks_on_connection_loss = True
celery_app.conf.worker_max_tasks_per_child = settings.celery_worker_max_tasks_per_child
celery_app.conf.worker_max_memory_per_child = settings.celery_worker_max_memory_per_child_kb
celery_app.conf.task_default_queue = settings.ingestion_queue_name
queue_names = (
    "celery",
    settings.ingestion_queue_name,
    settings.ingestion_control_queue_name,
    settings.updates_queue_name,
    settings.analise_materializacao_queue_name,
    settings.analise_materializacao_control_queue_name,
    settings.radar_cvm_queue_name,
)
celery_app.conf.task_queues = tuple(
    Queue(  # type: ignore[no-untyped-call]
        queue_name,
        Exchange(queue_name, type="direct"),  # type: ignore[no-untyped-call]
        routing_key=queue_name,
    )
    for queue_name in dict.fromkeys(queue_names)
)
celery_app.conf.task_routes = {
    "app.worker.tasks.sincronizar_isin_task": {"queue": settings.ingestion_queue_name},
    "app.worker.tasks.sincronizar_cadastro_companhias_task": {"queue": settings.ingestion_queue_name},
    "app.worker.tasks.sincronizar_member_task": {"queue": settings.ingestion_queue_name},
    "app.worker.tasks.disparar_dependentes_task": {"queue": settings.ingestion_control_queue_name},
    "app.worker.tasks.finalizar_sincronizacao_zip_task": {"queue": settings.ingestion_control_queue_name},
    "app.worker.tasks.sincronizar_dfp_task": {"queue": settings.ingestion_queue_name},
    "app.worker.tasks.sincronizar_itr_task": {"queue": settings.ingestion_queue_name},
    "app.worker.tasks.sincronizar_fre_task": {"queue": settings.ingestion_queue_name},
    "app.worker.tasks.sincronizar_fca_task": {"queue": settings.ingestion_queue_name},
    "app.worker.tasks.sincronizar_ipe_task": {"queue": settings.ingestion_queue_name},
    "app.worker.tasks.sincronizar_vlmo_task": {"queue": settings.ingestion_queue_name},
    "app.worker.tasks.sincronizar_cgvn_task": {"queue": settings.ingestion_queue_name},
    "app.worker.tasks.sincronizar_fii_task": {"queue": settings.ingestion_queue_name},
    "app.worker.tasks.agendar_ingestao_fii_semanal_task": {"queue": settings.ingestion_control_queue_name},
    "app.worker.tasks.pre_processar_sincronizacao_task": {"queue": settings.ingestion_queue_name},
    "app.worker.tasks.ingerir_sincronizacao_task": {"queue": settings.ingestion_queue_name},
    "app.worker.tasks.reconciliar_ingestion_stale_task": {"queue": settings.ingestion_control_queue_name},
    "app.worker.tasks.despachar_fila_ingestao_task": {"queue": settings.ingestion_control_queue_name},
    "app.worker.tasks.agendar_ingestao_automatica_task": {"queue": settings.ingestion_control_queue_name},
    "app.updates.tasks.run_daily_scanner_task": {"queue": settings.updates_queue_name},
    "app.updates.tasks.run_deep_analysis_task": {"queue": settings.updates_queue_name},
    "app.updates.tasks.cleanup_temp_files_task": {"queue": settings.ingestion_control_queue_name},
    "app.worker_schedules.tasks.dispatch_due_schedules_task": {"queue": settings.updates_queue_name},
    "app.worker_schedules.tasks.execute_schedule_run_task": {"queue": settings.updates_queue_name},
    "app.worker.tasks.materializar_analise_companhia_task": {"queue": settings.analise_materializacao_queue_name},
    "app.worker.tasks.materializar_analise_campanha_task": {"queue": settings.analise_materializacao_control_queue_name},
    "app.worker.tasks.materializar_analise_chunk_task": {"queue": settings.analise_materializacao_queue_name},
    "app.worker.tasks.dispatch_matrix_projections_task": {"queue": settings.analise_materializacao_control_queue_name},
    "app.worker.tasks.build_matrix_projection_batch_task": {"queue": settings.analise_materializacao_queue_name},
    "app.worker.tasks.despachar_materializacao_pendente_task": {"queue": settings.analise_materializacao_control_queue_name},
    "app.worker.tasks.reconciliar_materializacao_stale_task": {"queue": settings.analise_materializacao_control_queue_name},
    "app.worker.tasks.recuperar_materializacao_pendente_task": {"queue": settings.analise_materializacao_control_queue_name},
    "app.worker.tasks.reconciliar_materializacoes_terminais_task": {"queue": settings.analise_materializacao_control_queue_name},
    "app.radar.tasks.run_radar_collection_task": {"queue": settings.radar_cvm_queue_name},
}


def construir_beat_schedule() -> dict[str, dict[str, Any]]:
    beat_schedule: dict[str, dict[str, Any]] = {
        "ingestion-queue-dispatcher": {
            "task": "app.worker.tasks.despachar_fila_ingestao_task",
            "schedule": timedelta(seconds=settings.ingestion_queue_dispatch_poll_seconds),
        },
        "ingestion-stale-recovery": {
            "task": "app.worker.tasks.reconciliar_ingestion_stale_task",
            "schedule": timedelta(seconds=settings.ingestion_recovery_sweep_seconds),
        },
        "analise-materializacao-stale-recovery": {
            "task": "app.worker.tasks.reconciliar_materializacao_stale_task",
            "schedule": timedelta(seconds=settings.analise_materializacao_recovery_sweep_seconds),
            "options": {"expires": settings.analise_materializacao_recovery_sweep_seconds},
        },
        "analise-materializacao-terminal-reconciliation": {
            "task": "app.worker.tasks.reconciliar_materializacoes_terminais_task",
            "schedule": timedelta(seconds=settings.analise_materializacao_recovery_sweep_seconds),
            "options": {"expires": settings.analise_materializacao_recovery_sweep_seconds},
        },
    }
    if settings.updates_service_enabled:
        beat_schedule["worker-schedules-dispatcher"] = {
            "task": "app.worker_schedules.tasks.dispatch_due_schedules_task",
            "schedule": timedelta(minutes=1),
            "options": {"expires": 55},
        }
        beat_schedule["cvm-updates-temp-cleanup"] = {
            "task": "app.updates.tasks.cleanup_temp_files_task",
            "schedule": crontab(hour=4, minute=0),
        }
    if settings.analise_materializacao_pending_recovery_enabled:
        beat_schedule["analise-materializacao-pending-recovery"] = {
            "task": "app.worker.tasks.recuperar_materializacao_pendente_task",
            "schedule": timedelta(seconds=settings.analise_materializacao_pending_recovery_sweep_seconds),
            "options": {"expires": settings.analise_materializacao_pending_recovery_sweep_seconds},
        }

    if settings.radar_cvm_enabled:
        beat_schedule["radar-noticias-periodico"] = {
            "task": "app.radar.tasks.run_radar_collection_task",
            "schedule": crontab(minute=15, hour="*/4"),
            "args": (["noticias"], "incremental"),
        }
        beat_schedule["radar-completo-diario"] = {
            "task": "app.radar.tasks.run_radar_collection_task",
            "schedule": crontab(hour=6, minute=30),
            "args": (["noticias", "novidades_dados", "normas"], "full"),
        }
    
    if settings.auto_trigger_updates:
        beat_schedule["sincronizar-cadastro-diario"] = {
            "task": "app.worker.tasks.agendar_ingestao_automatica_task",
            "schedule": crontab(hour=1, minute=0),
            "args": ("app.worker.tasks.sincronizar_cadastro_companhias_task", (), {}),
        }
        tarefas_anuais = (
            ("dfp", settings.anos_iniciais_dfp, "app.worker.tasks.sincronizar_dfp_task"),
            ("itr", settings.anos_iniciais_itr, "app.worker.tasks.sincronizar_itr_task"),
            ("fre", settings.anos_iniciais_fre, "app.worker.tasks.sincronizar_fre_task"),
            ("fca", settings.anos_iniciais_fca, "app.worker.tasks.sincronizar_fca_task"),
            ("ipe", settings.anos_iniciais_ipe, "app.worker.tasks.sincronizar_ipe_task"),
            ("vlmo", settings.anos_iniciais_vlmo, "app.worker.tasks.sincronizar_vlmo_task"),
            ("cgvn", settings.anos_iniciais_cgvn, "app.worker.tasks.sincronizar_cgvn_task"),
        )
        deslocamento_minutos = 0
        for tipo_fonte, anos_configurados, tarefa in tarefas_anuais:
            for ano in settings.parse_anos(anos_configurados):
                beat_schedule[f"sincronizar-{tipo_fonte}-{ano}-diario"] = {
                    "task": "app.worker.tasks.agendar_ingestao_automatica_task",
                    "schedule": crontab(hour=2 + (deslocamento_minutos // 60), minute=deslocamento_minutos % 60),
                    "args": (tarefa, (ano,), {}),
                }
                deslocamento_minutos += 5
        beat_schedule["sincronizar-fii-semanal"] = {
            "task": "app.worker.tasks.agendar_ingestao_fii_semanal_task",
            "schedule": crontab(day_of_week="monday", hour=8, minute=30),
        }
    return beat_schedule


celery_app.conf.beat_schedule = construir_beat_schedule()
celery_app.autodiscover_tasks(["app.worker", "app.updates", "app.worker_schedules", "app.radar"])


@signals.worker_process_init.connect  # type: ignore[untyped-decorator]
def recriar_pool_banco_apos_fork(**_: Any) -> None:
    from app.db.session import engine

    engine.dispose(close=False)
