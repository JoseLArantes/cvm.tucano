from datetime import date
from decimal import Decimal

from app.schemas.analise import AnaliseComparables, AnalisePeriodoDisponivel, AnaliseSeriesObservation
from app.services.analise_matriz import MatrixResponse, _populate_matrix


def test_matrix_averages_zero_and_respects_quarter_gaps_and_yoy_base() -> None:
    def period(year: int, quarter: int) -> AnalisePeriodoDisponivel:
        return AnalisePeriodoDisponivel(
            period_id=f"{year}-Q{quarter}", fiscal_year=year, quarter=quarter,
            periodicidade="quarterly", base_periodo="quarter", period_nature="duration",
            end_date=date(year, quarter * 3, 28), form="ITR", scope="consolidated", restated=False,
        )

    def observation(period: AnalisePeriodoDisponivel, value: int) -> AnaliseSeriesObservation:
        return AnaliseSeriesObservation(
            **period.model_dump(exclude={"periodicidade", "base_periodo"}),
            metric_id="receita_liquida", value=Decimal(value), unit="BRL", period_basis="quarter",
            value_source="reported", comparables=AnaliseComparables(), provenance=[],
        )

    latest, q3, q2, q1, previous = [period(2025, q) for q in (4, 3, 2, 1)] + [period(2024, 4)]
    inputs = [observation(latest, 10), observation(q3, 0), observation(q1, 2), observation(previous, -3)]
    values = {(item.period_id, item.metric_id): item for item in inputs}
    result = MatrixResponse(status="empty", codigo_cvm=9512, periodicidade="quarterly",
                            base_periodo="quarter", escopo="consolidated", as_of=date(2026, 4, 1))
    _populate_matrix(result, [latest, q3, q1, previous], values, {})
    assert result.rows[0].cells["receita_liquida"].yoy is None
    assert result.averages["audited"]["receita_liquida"].count == 4
    assert result.averages["audited"]["receita_liquida"].value == Decimal("2.25")
    assert result.ltm == {}
    values[(q2.period_id, "receita_liquida")] = observation(q2, 4)
    result.rows = []
    _populate_matrix(result, [latest, q3, q2, q1], values, {})
    assert result.ltm["receita_liquida"].value == 16
