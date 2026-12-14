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

    assert projections[0] == {
        "cnpj_companhia": "12345678000199",
        "cnpj_companhia_origem": "12345678000199",
        "valor": "100",
    }
    assert all(projection == {"cnpj_companhia": "12345678000199", "valor": "100"} for projection in projections[1:])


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
    assert cadastro._cadastro_history_key({"fonte_cadastro": "cad_cia_estrang", "cnpj_companhia": "33000167000101"}) == {
        "fonte_cadastro": "cad_cia_estrang",
        "cnpj_companhia_origem": "33000167000101",
    }
    assert cadastro._cadastro_history_key(
        {
            "fonte_cadastro": "cad_cia_estrang",
            "codigo_cvm": None,
            "cnpj_companhia": "33000167000101",
            "cnpj_companhia_origem": "33000167000101",
        }
    ) == {"fonte_cadastro": "cad_cia_estrang", "cnpj_companhia_origem": "33000167000101"}
    assert fre._fre_document_history_natural_key(row) == {"id_documento": 42, "versao": 3}
    assert fca._fca_document_history_key(row) == {"id_documento": 42, "versao": 3}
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


def test_cadastro_history_groups_markets_and_keeps_divergent_variants_deterministic() -> None:
    first = {
        "fonte_cadastro": "cad_cia_aberta",
        "codigo_cvm": 1234,
        "cnpj_companhia": "33000167000101",
        "cnpj_companhia_origem": "33000167000101",
        "denominacao_social": "EMPRESA SA",
        "tipo_mercado": "BOLSA",
        "linha_origem": 2,
    }
    second = {**first, "tipo_mercado": "BALCAO ORGANIZADO", "linha_origem": 3}

    grouped = cadastro._cadastro_history_rows([first, second])
    grouped_in_reverse = cadastro._cadastro_history_rows([second, first])
    assert grouped == grouped_in_reverse
    assert len(grouped) == 1
    assert grouped[0]["tipos_mercado"] == ["BALCAO ORGANIZADO", "BOLSA"]
    assert "tipo_mercado" not in grouped[0]

    divergent = {**second, "denominacao_social": "OUTRA DENOMINACAO"}
    variants = cadastro._cadastro_history_rows([first, divergent])
    assert len(variants) == 2
    assert variants == cadastro._cadastro_history_rows([divergent, first])


def test_ipe_and_vlmo_protocol_keys_exclude_subject_and_fall_back_when_missing() -> None:
    ipe_row = {
        "protocolo_entrega": "IPE-123",
        "tipo": "AGE",
        "versao": 2,
        "assunto": "Alteracao do assunto nao muda identidade",
        "linha_origem": 100,
        "row_fingerprint": "derived",
    }
    vlmo_row = {
        "protocolo_entrega": "VLMO-456",
        "versao": 3,
        "linha_origem": 200,
        "row_fingerprint": "derived",
    }

    assert ipe._ipe_history_key(ipe_row) == {
        "protocolo_entrega": "IPE-123",
        "tipo": "AGE",
        "versao": 2,
    }
    assert vlmo._vlmo_document_history_key(vlmo_row) == {"protocolo_entrega": "VLMO-456", "versao": 3}
    assert ipe._ipe_history_key({**ipe_row, "protocolo_entrega": None}) is None
    assert vlmo._vlmo_document_history_key({**vlmo_row, "protocolo_entrega": None}) is None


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
