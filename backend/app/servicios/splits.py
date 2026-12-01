"""Splits que informa Yahoo (D1).

Cuando un papel hace un split, Yahoo ajusta **toda** su historia hacia atrás,
pero el sync baja solo lo nuevo: lo guardado quedaba en la escala vieja (YPFD
pasó de $81.325 a $8.290 de un día para otro). Por eso, apenas una descarga
diaria trae la marca del split:

1. se anota (`splits_detectados`, una sola vez por papel y fecha);
2. si es la acción de un ADR o la serie del ADR, se corrige el ratio;
3. se vuelve a bajar la historia entera del papel, ya ajustada, y se borran sus
   retornos para que se rehagan. Si Yahoo no la ajustó (le pasa con algunos
   papeles de BYMA, como MIRG), se ajusta acá;
4. a la cartera se le propone el split si hay operaciones de antes (lo
   confirmás vos: `servicios/cartera/splits_propuestos`).
"""
from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Callable, Optional

from app.config import SUFIJO_ADR, TEMPORALIDADES
from app.repositorios import configuracion as repo_config
from app.repositorios import retornos as repo_retornos
from app.repositorios import splits as repo_splits
from app.repositorios.registro_sync import registrar_sync
from app.repositorios.velas import borrar_serie, guardar_velas, obtener_velas
from app.servicios.adr import ajustar_por_split
from app.servicios.descarga import descargar_velas, en_paralelo
from app.servicios.periodos import fin_de_periodo

# Los splits que pasaron antes de esta versión se buscan una sola vez, en el
# último año (alcanza para los de 2026: YPFD, MIRG, SNDK y ETHA)
CLAVE_REVISADOS = "version_splits"
VERSION_REVISADOS = 1
DIAS_A_REVISAR = 365


def splits_de(velas: list) -> list[tuple[str, float]]:
    """(fecha, ratio) de los splits que marca Yahoo en velas diarias."""
    return [
        (_fecha(vela.get("ts_split", vela["ts"])), vela["split"])
        for vela in velas
        if vela.get("split")
    ]


def _fecha(ts: int) -> str:
    # Las diarias van a la medianoche de su bolsa (03:00 a 05:00 UTC): la fecha UTC es la local
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _corte(fecha: str) -> int:
    """Primer instante del día del split: lo anterior está en la escala vieja."""
    return int(datetime.strptime(fecha, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())


def registrar_split(
    conexion: sqlite3.Connection,
    ticker: str,
    fecha: str,
    ratio: float,
    ajustar_ratio: bool = True,
) -> bool:
    """Anota un split que informó Yahoo y corrige el ratio del ADR si corresponde.

    Devuelve False si ya estaba anotado: cada split se atiende una sola vez.
    La historia se rehace aparte (`rehacer_pendientes`), así un corte de red no
    hace perder el split: queda pendiente para el sync siguiente.
    """
    if not repo_splits.registrar_detectado(conexion, ticker, fecha, ratio):
        return False
    if ajustar_ratio:
        ajustar_por_split(conexion, ticker, ratio)
    return True


def bajar_historia(ticker: str, simbolo: Optional[str]) -> dict:
    """Toda la historia del papel en las 4 temporalidades. No toca la base (corre en un hilo)."""
    return {
        temporalidad: descargar_velas(ticker, temporalidad, simbolo=simbolo)
        for temporalidad in TEMPORALIDADES
    }


def reemplazar_historia(
    conexion: sqlite3.Connection,
    ticker: str,
    historia: dict,
    ahora: datetime,
    corte: Optional[int] = None,
) -> bool:
    """Pone la historia nueva en lugar de la guardada. False si Yahoo no dio las diarias.

    Solo reemplaza las temporalidades que llegaron con datos (si una vino
    vacía, mejor la vieja que nada). Las velas guardadas desde `corte` (el día
    del split) ya están en la escala nueva: si Yahoo no las devuelve, se
    conservan (SNDK: después del 8:1, Yahoo saltó del 20/11 al 1/12). Borra los
    retornos del papel, y los de la acción si es la serie de su ADR, para que el
    sync los rehaga enteros.
    """
    if not historia.get("D"):
        return False
    for temporalidad, velas in historia.items():
        if not velas:
            continue
        nuevas = {vela["ts"] for vela in velas}
        conservadas = [] if corte is None else [
            vela for vela in obtener_velas(conexion, ticker, temporalidad, desde=corte)
            if not vela["es_faltante"] and vela["ts"] not in nuevas
        ]
        borrar_serie(conexion, ticker, temporalidad)
        guardar_velas(conexion, velas + conservadas)
        registrar_sync(conexion, ticker, temporalidad, ahora.isoformat())
    repo_retornos.borrar_ticker(conexion, ticker)
    if ticker.endswith(SUFIJO_ADR):
        repo_retornos.borrar_ticker(conexion, ticker[: -len(SUFIJO_ADR)])
    return True


def rehacer_pendientes(
    conexion: sqlite3.Connection, simbolos: dict, ahora: Optional[datetime] = None
) -> tuple[list, list]:
    """Vuelve a bajar la historia de los papeles con un split pendiente.

    `simbolos` es {ticker: símbolo de Yahoo o None}, el de los tickers
    agregados. Devuelve (papeles rehechos, errores).
    """
    ahora = ahora or datetime.now(timezone.utc)
    pendientes: dict = {}
    for detectado in repo_splits.detectados_sin_historia(conexion):  # en orden de fecha
        pendientes.setdefault(detectado["ticker"], []).append(detectado)
    tickers = sorted(pendientes)
    rehechos, errores = [], []
    tareas = (partial(bajar_historia, ticker, simbolos.get(ticker)) for ticker in tickers)
    for ticker, historia in zip(tickers, en_paralelo(tareas)):
        if isinstance(historia, Exception):
            errores.append(f"{ticker}: {historia}")  # queda pendiente para el sync siguiente
            continue
        corte = _corte(pendientes[ticker][-1]["fecha"])  # el split más reciente
        if not reemplazar_historia(conexion, ticker, historia, ahora, corte):
            errores.append(f"{ticker}: Yahoo no devolvió la historia diaria")
            continue
        for detectado in pendientes[ticker]:
            if falta_ajustar(conexion, ticker, detectado["fecha"], detectado["ratio"]):
                ajustar_historia(conexion, ticker, detectado["fecha"], detectado["ratio"])
        repo_splits.marcar_historia_rehecha(conexion, ticker)
        rehechos.append(ticker)
    return rehechos, errores


def falta_ajustar(conexion: sqlite3.Connection, ticker: str, fecha: str, ratio: float) -> bool:
    """Si lo guardado sigue en la escala vieja: el salto entre la última diaria
    antes del split y la primera después se parece más al ratio que a 1."""
    corte = _corte(fecha)
    antes = conexion.execute(
        """SELECT cierre FROM velas WHERE ticker = ? AND temporalidad = 'D'
           AND es_faltante = 0 AND ts < ? ORDER BY ts DESC LIMIT 1""",
        (ticker, corte),
    ).fetchone()
    despues = conexion.execute(
        """SELECT cierre FROM velas WHERE ticker = ? AND temporalidad = 'D'
           AND es_faltante = 0 AND ts >= ? ORDER BY ts LIMIT 1""",
        (ticker, corte),
    ).fetchone()
    if not antes or not despues or antes["cierre"] <= 0 or despues["cierre"] <= 0:
        return False
    salto = math.log(antes["cierre"] / despues["cierre"])
    return abs(salto - math.log(ratio)) < abs(salto)


def ajustar_historia(conexion: sqlite3.Connection, ticker: str, fecha: str, ratio: float) -> None:
    """Lleva a la escala nueva lo anterior al split, como hace Yahoo con los demás.

    Precios ÷ ratio y volumen × ratio. Las velas S y M que arrancan antes del
    split y terminan después mezclan las dos escalas: se rearman con las diarias
    ya ajustadas, con su mismo ts.
    """
    corte = _corte(fecha)
    for temporalidad in ("H", "D"):
        conexion.execute(
            """UPDATE velas SET apertura = apertura / ?, maximo = maximo / ?,
               minimo = minimo / ?, cierre = cierre / ?, volumen = volumen * ?
               WHERE ticker = ? AND temporalidad = ? AND ts < ?""",
            (ratio, ratio, ratio, ratio, ratio, ticker, temporalidad, corte),
        )
    conexion.commit()
    for temporalidad in ("S", "M"):
        corregidas = []
        for vela in obtener_velas(conexion, ticker, temporalidad, hasta=corte - 1):
            fin = fin_de_periodo(vela["ts"], temporalidad)
            if fin <= corte:
                corregidas.append(dict(
                    vela,
                    apertura=vela["apertura"] / ratio, maximo=vela["maximo"] / ratio,
                    minimo=vela["minimo"] / ratio, cierre=vela["cierre"] / ratio,
                    volumen=vela["volumen"] * ratio,
                ))
                continue
            diarias = [
                d for d in obtener_velas(conexion, ticker, "D", desde=vela["ts"], hasta=fin - 1)
                if not d["es_faltante"]
            ]
            if diarias:
                corregidas.append(dict(
                    vela,
                    apertura=diarias[0]["apertura"], cierre=diarias[-1]["cierre"],
                    maximo=max(d["maximo"] for d in diarias),
                    minimo=min(d["minimo"] for d in diarias),
                    volumen=sum(d["volumen"] for d in diarias),
                ))
        if corregidas:
            guardar_velas(conexion, corregidas)


# --- los splits que pasaron antes de esta versión ---


def splits_revisados(conexion: sqlite3.Connection) -> bool:
    return repo_config.leer_numero(conexion, CLAVE_REVISADOS, 0) >= VERSION_REVISADOS


def revisar_splits_que_pasaron(
    conexion: sqlite3.Connection,
    pares: list,
    al_terminar: Optional[Callable[[], None]] = None,
    ahora: Optional[datetime] = None,
) -> dict:
    """Una sola vez: busca en Yahoo los splits del último año y rehace esas historias.

    El ratio de los ADR no se toca: `config.ADR` ya trae el de hoy (YPFD = 10).
    `pares` son los (ticker, símbolo, etapa) del sync; `al_terminar` avisa con
    cada papel revisado (el avance del botón Actualizar).
    """
    ahora = ahora or datetime.now(timezone.utc)
    desde = int((ahora - timedelta(days=DIAS_A_REVISAR)).timestamp())
    tareas = (
        partial(descargar_velas, ticker, "D", desde=desde, simbolo=simbolo)
        for ticker, simbolo, _ in pares
    )
    encontrados, errores = [], []
    for (ticker, _, _), velas in zip(pares, en_paralelo(tareas)):
        if isinstance(velas, Exception):
            errores.append(f"{ticker}: {velas}")
        else:
            for fecha, ratio in splits_de(velas):
                if registrar_split(conexion, ticker, fecha, ratio, ajustar_ratio=False):
                    encontrados.append(f"{ticker} {fecha} {ratio:g}")
        if al_terminar:
            al_terminar()
    rehechos, errores_historia = rehacer_pendientes(
        conexion, {ticker: simbolo for ticker, simbolo, _ in pares}, ahora
    )
    if not errores:
        repo_config.guardar(conexion, CLAVE_REVISADOS, VERSION_REVISADOS)
    return {"encontrados": encontrados, "rehechos": rehechos, "errores": errores + errores_historia}
