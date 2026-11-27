import pytest
from sqlalchemy.engine import make_url

from app.db import session as database_session


def test_runtime_url_aponta_para_alias_do_pgbouncer_e_desabilita_tls_de_cliente(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = database_session.settings
    monkeypatch.setattr(
        settings,
        "database_url",
        "postgresql+psycopg://cvm:secret@ds.beakcloud.com:5432/cvm?sslmode=verify-full&sslrootcert=%2Fca.crt",
    )
    monkeypatch.setattr(settings, "database_use_pgbouncer", True)
    monkeypatch.setattr(settings, "database_pgbouncer_host", "tucano-cvm-pgbouncer")
    monkeypatch.setattr(settings, "database_pgbouncer_port", 6432)
    monkeypatch.setattr(settings, "database_pgbouncer_name", "cvm_workers")
    monkeypatch.setattr(settings, "database_sslmode", "verify-full")
    monkeypatch.setattr(settings, "database_sslrootcert", "/ca.crt")

    url = make_url(str(database_session._runtime_database_url()))

    assert url.host == "tucano-cvm-pgbouncer"
    assert url.port == 6432
    assert url.database == "cvm_workers"
    assert "sslmode" not in url.query
    assert "sslrootcert" not in url.query
    assert database_session._direct_database_connect_args() == {}


def test_conexao_direta_aplica_validacao_tls_do_postgresql(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = database_session.settings
    monkeypatch.setattr(settings, "database_use_pgbouncer", False)
    monkeypatch.setattr(settings, "database_sslmode", "verify-full")
    monkeypatch.setattr(settings, "database_sslrootcert", "/etc/tucano/postgres-ca/ca.crt")

    assert database_session._direct_database_connect_args() == {
        "sslmode": "verify-full",
        "sslrootcert": "/etc/tucano/postgres-ca/ca.crt",
    }
