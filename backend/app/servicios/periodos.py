"""Límites de los períodos semanales y mensuales.

Una vela S o M se guarda con el `ts` de su inicio (el lunes, el día 1). Quien
la arma desde las diarias o la completa con ellas necesita saber qué diarias
caen adentro: desde el inicio hasta el primer instante del período siguiente.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone


def inicio_periodo(ts: int, temporalidad: str) -> int:
    """Inicio del período (lunes para S, día 1 para M) al que pertenece el ts."""
    fecha = datetime.fromtimestamp(ts, tz=timezone.utc)
    if temporalidad == "S":
        inicio = (fecha - timedelta(days=fecha.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    else:  # M
        inicio = fecha.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return int(inicio.timestamp())


def fin_de_periodo(ts: int, temporalidad: str) -> int:
    """Primer instante del período siguiente al de la vela que arranca en ts."""
    if temporalidad == "S":
        return ts + 7 * 86400
    inicio = datetime.fromtimestamp(ts, tz=timezone.utc)
    if inicio.month == 12:
        fin = inicio.replace(year=inicio.year + 1, month=1, day=1)
    else:
        fin = inicio.replace(month=inicio.month + 1, day=1)
    return int(fin.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
