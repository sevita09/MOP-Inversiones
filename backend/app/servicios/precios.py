"""Precio actual y variación diaria por ticker, para la watchlist."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from statistics import median
from typing import Optional

from app.config import ADR, SUFIJO_ADR, tickers_de_la_rueda_local, tickers_en_pesos
from app.repositorios.tickers_extra import listar as listar_tickers_extra
from app.repositorios.velas import obtener_ultimas_velas
from app.servicios.dolar import serie_ccl, tasa_ccl_para_ts


def _variacion(cierre: float, previo: Optional[float]) -> Optional[float]:
    if previo:
        return round((cierre - previo) / previo * 100, 2)
    return None


def _tickers_convertibles(conexion: sqlite3.Connection) -> set:
    """Los que cotizan en ARS: BYMA e índices locales + agregados con .BA."""
    extras = {
        e["ticker"]
        for e in listar_tickers_extra(conexion)
        if e["simbolo_yf"].endswith(".BA")
    }
    return set(tickers_en_pesos()) | extras


def _cierre_en_moneda(
    vela: dict,
    ticker: str,
    moneda: str,
    fechas: list[str],
    valores: list[float],
    convertibles: set,
) -> Optional[float]:
    """Cierre de la vela en la moneda pedida (None si falta la tasa para USD)."""
    if moneda == "ARS" or ticker not in convertibles:
        return vela["cierre"]
    tasa = tasa_ccl_para_ts(fechas, valores, vela["ts"])
    return vela["cierre"] / tasa if tasa else None


def precio_de_ticker(
    conexion: sqlite3.Connection,
    ticker: str,
    moneda: str,
    fechas: list[str],
    valores: list[float],
    convertibles: Optional[set] = None,
) -> Optional[dict]:
    """Último cierre y variación % contra el cierre anterior, en la moneda pedida."""
    # En USD, las acciones con ADR muestran el precio del ADR (no la acción ÷ CCL)
    if moneda == "USD" and ticker in ADR:
        velas = obtener_ultimas_velas(conexion, f"{ticker}{SUFIJO_ADR}", "D", 2)
        if not velas:
            return None
        cierre = velas[-1]["cierre"]
        previo = velas[0]["cierre"] if len(velas) == 2 else None
        return {"cierre": round(cierre, 4), "variacion_pct": _variacion(cierre, previo)}

    if convertibles is None:
        convertibles = _tickers_convertibles(conexion)
    velas = obtener_ultimas_velas(conexion, ticker, "D", 2)
    if not velas:
        return None
    cierre = _cierre_en_moneda(velas[-1], ticker, moneda, fechas, valores, convertibles)
    if cierre is None:
        return None
    variacion = None
    if len(velas) == 2:
        previo = _cierre_en_moneda(velas[0], ticker, moneda, fechas, valores, convertibles)
        if previo:
            variacion = round((cierre - previo) / previo * 100, 2)
    return {"cierre": round(cierre, 4), "variacion_pct": variacion}


# Una serie que quedó más de esto atrás de su mercado dejó de actualizarse
DIAS_SIN_DATOS = 7


def series_sin_datos(conexion: sqlite3.Connection) -> dict[str, str]:
    """Las series que Yahoo dejó de dar: {ticker: día de su última vela real}.

    Se comparan con su mercado (BYMA o el exterior): una queda marcada si su
    última diaria real tiene más de DIAS_SIN_DATOS días menos que la mediana de
    las de su mercado. Así un fin de semana largo no marca a nadie (todo el
    mercado quedó igual) y la cripto, que opera el sábado, no adelanta la vara.
    Pasaba con el ^MERV desde el 16/10 y con ROKU desde el 9/11: la watchlist
    mostraba su última variación como si fuera de hoy.
    """
    # Las que se bajan de Yahoo (las sintéticas del dólar no pueden quedar sin
    # datos así). Una por una con el índice: el MAX agrupado tardaba 0,7 s
    filas = conexion.execute(
        """SELECT r.ticker,
                  (SELECT ts FROM velas v
                   WHERE v.ticker = r.ticker AND v.temporalidad = 'D'
                     AND v.es_faltante = 0 AND v.cierre > 0
                   ORDER BY ts DESC LIMIT 1) AS ultima
           FROM registro_sync r
           WHERE r.temporalidad = 'D'"""
    ).fetchall()
    filas = [fila for fila in filas if fila["ultima"] is not None]
    locales = set(tickers_de_la_rueda_local())
    por_mercado: dict[bool, list[int]] = {}
    for fila in filas:
        por_mercado.setdefault(fila["ticker"] in locales, []).append(fila["ultima"])
    referencia = {local: median(ultimas) for local, ultimas in por_mercado.items()}
    return {
        fila["ticker"]: datetime.fromtimestamp(fila["ultima"], tz=timezone.utc).date().isoformat()
        for fila in filas
        if fila["ultima"] < referencia[fila["ticker"] in locales] - DIAS_SIN_DATOS * 86400
    }


def calcular_precios(
    conexion: sqlite3.Connection, tickers: list[str], moneda: str
) -> dict:
    """Precio y variación de cada ticker. Carga la serie CCL una sola vez.

    Una serie que dejó de actualizarse lleva `sin_datos_desde` (el día de su
    última vela): su variación no es la de hoy.
    """
    fechas, valores = serie_ccl(conexion)
    convertibles = _tickers_convertibles(conexion)
    sin_datos = series_sin_datos(conexion)
    precios = {}
    for ticker in tickers:
        dato = precio_de_ticker(conexion, ticker, moneda, fechas, valores, convertibles)
        if dato is not None:
            precios[ticker] = {**dato, "sin_datos_desde": sin_datos.get(ticker)}
    return precios
