from __future__ import annotations

from datetime import date

from app.services.ingestion import cadastro, cgvn, fca, fii, fre, ipe, isin, vlmo


def test_source_history_projections_omit_row_position_and_derived_hashes() -> None:
    raw = {
        "cnpj_companhia": "12345678000199",
        "linha_origem": 17,
        "arquivo_origem": "member.csv",
        "hash_origem": "sha256-a",
        "row_fingerprint": "fingerprint-a",
        "companhia_id": "internal-id",
        "valor": "100",
    }

    projections = (
        cadastro._cadastro_history_values(raw),
        fca._fca_history_values(raw),
        ipe._ipe_history_values(raw),
        vlmo._vlmo_history_values(raw),
        cgvn._cgvn_history_values(raw),
        fre._fre_history_values(raw),
    )

    assert all(projection == {"cnpj_companhia": "12345678000199", "valor": "100"} for projection in projections)


def test_source_adapters_use_only_explicit_stable_keys() -> None:
    row = {
        "fonte_cadastro": "cad_cia_aberta",
        "cnpj_companhia": "12345678000199",
        "codigo_cvm": "1234",
        "id_documento": 42,
        "versao": 3,
        "id_item": 8,
        "codigo_isin": "BRTEST000001",
        "codigo_emissor": "ABCD",
        "tipo": "fundo",
        "data_referencia": date(2025, 12, 31),
    }

    assert cadastro._cadastro_history_key(row) == {
        "fonte_cadastro": "cad_cia_aberta",
        "codigo_cvm": "1234",
    }
    assert cadastro._cadastro_history_key({"fonte_cadastro": "cad_cia_estrang", "cnpj_companhia": "12345678000199"}) == {
        "fonte_cadastro": "cad_cia_estrang",
        "cnpj_companhia": "12345678000199",
    }
    assert fre._fre_document_history_natural_key(row) == {"id_documento": 42, "versao": 3}
    assert cgvn._cgvn_document_history_key(row) == {"id_documento": 42, "versao": 3}
    assert cgvn._cgvn_practice_history_key(row) == {
        "cnpj_companhia": "12345678000199",
        "data_referencia": date(2025, 12, 31),
        "id_documento": 42,
        "versao": 3,
        "id_item": 8,
    }
    assert isin._isin_emissor_history_key(row) == {"codigo_emissor": "ABCD"}
    assert isin._isin_reference_history_key(row) == {"codigo_isin": "BRTEST000001"}
    assert fii._fii_history_key(row) == {
        "cnpj": None,
        "tipo": "fundo",
        "data_referencia": date(2025, 12, 31),
        "versao": 3,
    }


def test_fii_history_projection_keeps_normalized_values_without_source_line() -> None:
    row = {
        "cnpj": "12345678000199",
        "tipo": "fundo",
        "data_referencia": date(2025, 12, 31),
        "versao": 3,
        "data": '{"Patrimonio_Liquido":"1000.00"}',
        "hash": "derived-hash",
        "arquivo": "inf_mensal_fii_complemento_2025.csv",
        "linha": 25,
    }

    assert fii._fii_history_values(row) == {
        "cnpj": "12345678000199",
        "tipo": "fundo",
        "data_referencia": date(2025, 12, 31),
        "versao": 3,
        "values": {"Patrimonio_Liquido": "1000.00"},
    }
