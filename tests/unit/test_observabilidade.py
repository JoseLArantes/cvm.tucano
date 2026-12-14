import logging

from fastapi import FastAPI, Response
from fastapi.testclient import TestClient

from app.core.observabilidade import ObservabilidadeMiddleware


class RecordCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def test_log_http_inclui_origem_fundamentalista_e_request_id() -> None:
    app = FastAPI()
    app.add_middleware(ObservabilidadeMiddleware, habilitar_metricas=False)

    @app.get("/analise/companhias/9512/fundamentalista")
    def fundamentalista(response: Response) -> dict[str, str]:
        response.headers["X-Analise-Source"] = "redis_cache"
        return {"status": "ok"}

    logger = logging.getLogger("app.api")
    handler = RecordCapture()
    logger.addHandler(handler)
    try:
        with TestClient(app) as client:
            response = client.get(
                "/analise/companhias/9512/fundamentalista",
                headers={"X-Request-ID": "request-source-test"},
            )
    finally:
        logger.removeHandler(handler)

    assert response.status_code == 200
    request_log = next(record for record in handler.records if getattr(record, "evento", None) == "http_request")
    assert getattr(request_log, "request_id", None) == "request-source-test"
    assert getattr(request_log, "x_analise_source", None) == "redis_cache"
