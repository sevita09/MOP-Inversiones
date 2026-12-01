"""Ratio de cada ADR: cuántas acciones locales vale un certificado.

Arranca en `config.ADR` y se corrige solo con los splits que informa Yahoo: un
split de la acción local multiplica las acciones por ADR, y uno del ADR las
divide. Como la historia de la serie que hizo el split se vuelve a bajar ya
ajustada, el ratio nuevo vale para todas las fechas: no hace falta uno por fecha.
"""
from __future__ import annotations

import sqlite3
from typing import Optional

from app.config import ADR, SUFIJO_ADR
from app.repositorios import configuracion as repo_config

CLAVE_RATIO = "ratio_adr:{}"


def ratio_adr(conexion: sqlite3.Connection, ticker: str) -> Optional[float]:
    """Acciones locales por ADR, con los splits ya aplicados. None si no tiene ADR."""
    if ticker not in ADR:
        return None
    return repo_config.leer_numero(conexion, CLAVE_RATIO.format(ticker), ADR[ticker][1])


def info_adr(conexion: sqlite3.Connection, ticker: str) -> Optional[dict]:
    """{simbolo, ratio} del ADR de una acción local, o None si no tiene."""
    if ticker not in ADR:
        return None
    return {"simbolo": ADR[ticker][0], "ratio": ratio_adr(conexion, ticker)}


def ajustar_por_split(conexion: sqlite3.Connection, ticker: str, ratio_split: float) -> Optional[float]:
    """Corrige el ratio tras un split de la acción local o de su serie ADR.

    `ratio_split` son los papeles nuevos por cada viejo (10 = split 10:1).
    Devuelve el ratio nuevo, o None si el papel no tiene que ver con un ADR.
    """
    if ticker in ADR:
        local, nuevo = ticker, ratio_adr(conexion, ticker) * ratio_split
    elif ticker.endswith(SUFIJO_ADR) and ticker[: -len(SUFIJO_ADR)] in ADR:
        local = ticker[: -len(SUFIJO_ADR)]
        nuevo = ratio_adr(conexion, local) / ratio_split
    else:
        return None
    repo_config.guardar(conexion, CLAVE_RATIO.format(local), round(nuevo, 6))
    return round(nuevo, 6)
