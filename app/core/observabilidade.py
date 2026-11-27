import json
import logging
import sys
from collections.abc import Callable
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from time import perf_counter
from typing import Any, cast
from uuid import uuid4

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

request_id_context: ContextVar[str | None] = ContextVar("request_id", default=None)
request_pool_context: ContextVar[dict[str, Any] | None] = ContextVar("request_pool", default=None)
DB_POOL_SLOW_ACQUISITION_THRESHOLD_MS = 100.0
HTTP_SLOW_REQUEST_THRESHOLD_SECONDS = 1.0

counter_factory: Any = None
histogram_factory: Any = None
make_asgi_app: Any = None

try:
    from prometheus_client import Counter as _counter_factory
    from prometheus_client import Histogram as _histogram_factory
    from prometheus_client import make_asgi_app as _make_asgi_app
except Exception:  # pragma: no cover - ambiente sem dependencia opcional
    pass
else:
    counter_factory = _counter_factory
    histogram_factory = _histogram_factory
    make_asgi_app = _make_asgi_app


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "nivel": record.levelname,
            "logger": record.name,
            "mensagem": record.getMessage(),
        }
        for campo in (
            "evento",
            "request_id",
            "metodo",
            "path",
            "status_code",
            "duracao_ms",
            "x_analise_source",
            "db_pool_acquisition_count",
            "db_pool_acquisition_total_ms",
            "db_pool_acquisition_max_ms",
            "db_pool_slow_acquisition_max_ms",
            "error_type",
            "timeout_seconds",
        ):
            valor = getattr(record, campo, None)
            if valor is not None:
                payload[campo] = valor
        return json.dumps(payload, ensure_ascii=True, default=str)


def configurar_logging(log_level: str) -> None:
    logger = logging.getLogger("app.api")
    if logger.handlers:
        logger.setLevel(log_level.upper())
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.setLevel(log_level.upper())
    logger.addHandler(handler)
    logger.propagate = False


_CONTADOR_REQUISICOES = (
    counter_factory(
        "cvm_api_requisicoes_total",
        "Total de requisicoes HTTP por metodo, rota e status.",
        ["metodo", "rota", "status_code"],
    )
    if counter_factory is not None
    else None
)
_LATENCIA_REQUISICOES = (
    histogram_factory(
        "cvm_api_requisicao_duracao_segundos",
        "Duracao das requisicoes HTTP em segundos.",
        ["metodo", "rota"],
    )
    if histogram_factory is not None
    else None
)
_CONTADOR_ENTREGA_FUNDAMENTALISTA = (
    counter_factory(
        "cvm_api_fundamentalista_entregas_total",
        "Total de respostas fundamentalistas por origem efetiva da entrega.",
        ["origem"],
    )
    if counter_factory is not None
    else None
)
_LATENCIA_ENTREGA_FUNDAMENTALISTA = (
    histogram_factory(
        "cvm_api_fundamentalista_entrega_duracao_segundos",
        "Duracao da entrega fundamentalista por origem efetiva.",
        ["origem"],
    )
    if histogram_factory is not None
    else None
)


def registrar_entrega_fundamentalista(origem: str, duracao_segundos: float) -> None:
    if _CONTADOR_ENTREGA_FUNDAMENTALISTA is not None:
        _CONTADOR_ENTREGA_FUNDAMENTALISTA.labels(origem).inc()
    if _LATENCIA_ENTREGA_FUNDAMENTALISTA is not None:
        _LATENCIA_ENTREGA_FUNDAMENTALISTA.labels(origem).observe(duracao_segundos)


def registrar_timeout_pool_banco(request: Request) -> None:
    logging.getLogger("app.api").error(
        "db.pool.timeout",
        extra={
            "evento": "db_pool_timeout",
            "request_id": request_id_context.get()
            or getattr(request.state, "request_id", None)
            or request.headers.get("x-request-id"),
            "metodo": request.method,
            "path": request.url.path,
            "error_type": "sqlalchemy.exc.TimeoutError",
            "timeout_seconds": _database_pool_timeout_seconds(),
        },
    )


def _database_pool_timeout_seconds() -> float:
    from app.core.config import get_settings

    return get_settings().database_pool_timeout_seconds


class ObservabilidadeMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Callable[..., Any], *, habilitar_metricas: bool) -> None:
        super().__init__(app)
        self.logger = logging.getLogger("app.api")
        self.habilitar_metricas = habilitar_metricas

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get("x-request-id", str(uuid4()))
        request.state.request_id = request_id
        request_token: Token[str | None] = request_id_context.set(request_id)
        pool_context: dict[str, Any] = {"acquisitions_ms": []}
        pool_token: Token[dict[str, Any] | None] = request_pool_context.set(pool_context)
        inicio = perf_counter()
        status_code = 500
        response = None
        if request.url.path in {"/auth/login", "/ingestion/files", "/ingestion/operations"}:
            self.logger.info(
                "request.iniciada",
                extra={
                    "evento": "http_request_start",
                    "request_id": request_id,
                    "metodo": request.method,
                    "path": request.url.path,
                },
            )
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duracao = perf_counter() - inicio
            rota = request.scope.get("route")
            rota_normalizada = request.url.path if rota is None else getattr(rota, "path", request.url.path)
            acquisitions_ms = cast(list[float], pool_context["acquisitions_ms"])
            slow_waits = [
                elapsed for elapsed in acquisitions_ms if elapsed >= DB_POOL_SLOW_ACQUISITION_THRESHOLD_MS
            ]
            source = response.headers.get("X-Analise-Source") if response is not None else None
            slow_request = duracao >= HTTP_SLOW_REQUEST_THRESHOLD_SECONDS
            self.logger.log(
                logging.WARNING if slow_request else logging.INFO,
                "request.lenta" if slow_request else "request.finalizada",
                extra={
                    "evento": "http_request_slow" if slow_request else "http_request",
                    "request_id": request_id,
                    "metodo": request.method,
                    "path": rota_normalizada,
                    "status_code": status_code,
                    "duracao_ms": round(duracao * 1000, 3),
                    "x_analise_source": source,
                    "db_pool_acquisition_count": len(acquisitions_ms),
                    "db_pool_acquisition_total_ms": round(sum(acquisitions_ms), 3),
                    "db_pool_acquisition_max_ms": round(max(acquisitions_ms), 3) if acquisitions_ms else None,
                    "db_pool_slow_acquisition_max_ms": round(max(slow_waits), 3) if slow_waits else None,
                },
            )
            if self.habilitar_metricas and _CONTADOR_REQUISICOES is not None and _LATENCIA_REQUISICOES is not None:
                _CONTADOR_REQUISICOES.labels(request.method, rota_normalizada, str(status_code)).inc()
                _LATENCIA_REQUISICOES.labels(request.method, rota_normalizada).observe(duracao)
            if response is not None:
                response.headers["x-request-id"] = request_id
            request_pool_context.reset(pool_token)
            request_id_context.reset(request_token)


def criar_app_metricas() -> object | None:
    if make_asgi_app is None:
        return None
    return cast(object, make_asgi_app())
