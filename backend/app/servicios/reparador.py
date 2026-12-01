"""Reparación de velas faltantes o corruptas.

Pipeline (se completa a lo largo de la feature):
1. Marcar velas con precios en cero como faltantes.
2. Detectar huecos de fechas y crear placeholders.
3. Redescarga dirigida del período faltante, hasta 3 intentos por vela.
4. Interpolar lo que siga faltando, manteniendo el flag.
"""
from __future__ import annotations

import sqlite3
import time
from bisect import bisect_left, bisect_right
from functools import partial
from typing import Callable, Optional

from app.config import TEMPORALIDADES, tickers_de_la_rueda_local, todos_los_tickers
from app.repositorios.velas import (
    anotar_intentos,
    guardar_velas,
    marcar_velas_en_cero,
    obtener_calendario,
    obtener_ts_a_reintentar,
    obtener_velas,
)
from app.servicios.descarga import descargar_velas, en_paralelo

# Duración de una vela por temporalidad, para cerrar el rango de redescarga
PASO_POR_TEMPORALIDAD = {"H": 3600, "D": 86400, "S": 7 * 86400, "M": 31 * 86400}

# Yahoo da la horaria solo de los últimos 730 días: un faltante más viejo no
# vuelve nunca (un día de margen para no pedir justo en el borde)
ANTIGUEDAD_MAXIMA = {"H": 729 * 86400}

# Veces que se le pide a Yahoo una vela faltante antes de darla por definitiva
MAXIMO_INTENTOS = 3

# Pesos de los vecinos para interpolar (se renormalizan si alguno falta)
PESOS_VECINOS = ((-1, 0.4), (-2, 0.1), (1, 0.4), (2, 0.1))


def marcar_corruptas(conexion: sqlite3.Connection) -> int:
    """Marca con es_faltante=1 las velas con precios inválidos. Devuelve cuántas."""
    return marcar_velas_en_cero(conexion)


def mercado_de(ticker: str) -> list:
    """Los tickers que comparten calendario de ruedas con `ticker`, él incluido."""
    locales = tickers_de_la_rueda_local()
    if ticker in locales:
        return locales
    return [t for t in todos_los_tickers() if t not in locales]


def companeros_de_mercado(ticker: str) -> list:
    """Los demás tickers del mismo mercado, cuyo calendario de ruedas es compartido."""
    return [t for t in mercado_de(ticker) if t != ticker]


class Calendarios:
    """El calendario de ruedas de cada mercado, armado una sola vez por reparación.

    Consultarlo papel por papel contra sus compañeros llevaba un tercio de la
    reparación con 150 CEDEARs. Con el mercado entero (el papel incluido) los
    huecos dan igual, porque sus propias velas ya están entre las existentes.
    Reparar casi no lo cambia: un placeholder no suma al calendario y una vela
    recuperada ya estaba en él (por eso era un hueco). La excepción es una vela
    corrupta que no tenía nadie más: entra en la reparación siguiente.
    """

    def __init__(self, conexion: sqlite3.Connection):
        self._conexion = conexion
        self._armados: dict = {}

    def de(self, ticker: str, temporalidad: str) -> list:
        mercado = mercado_de(ticker)
        clave = (tuple(mercado), temporalidad)
        if clave not in self._armados:
            self._armados[clave] = obtener_calendario(self._conexion, mercado, temporalidad)
        return self._armados[clave]


def detectar_huecos(
    conexion: sqlite3.Connection,
    ticker: str,
    temporalidad: str,
    calendario: Optional[list] = None,
) -> list:
    """Timestamps donde el mercado operó pero el ticker no tiene vela.

    Solo entre la primera y la última vela del ticker: no inventa historia
    anterior a su listado ni posterior a su último dato. `calendario` es el
    del mercado ya armado (`Calendarios`); sin él, se consulta acá.
    """
    velas = obtener_velas(conexion, ticker, temporalidad)
    if not velas:
        return []
    existentes = {vela["ts"] for vela in velas}
    primero, ultimo = velas[0]["ts"], velas[-1]["ts"]
    if calendario is None:
        calendario = obtener_calendario(
            conexion, companeros_de_mercado(ticker), temporalidad, primero, ultimo
        )
    tramo = calendario[bisect_left(calendario, primero) : bisect_right(calendario, ultimo)]
    return [ts for ts in tramo if ts not in existentes]


def faltantes_a_pedir(
    conexion: sqlite3.Connection,
    ticker: str,
    temporalidad: str,
    ahora: Optional[float] = None,
) -> list:
    """Los faltantes que todavía puede devolver Yahoo, ordenados.

    Quedan afuera los que ya se pidieron MAXIMO_INTENTOS veces sin suerte y las
    horarias de hace más de 730 días: pedirlos en cada sync era la mayor parte
    de su duración, sin recuperar nada.
    """
    antiguedad = ANTIGUEDAD_MAXIMA.get(temporalidad)
    desde = int((ahora or time.time()) - antiguedad) if antiguedad else None
    return obtener_ts_a_reintentar(conexion, ticker, temporalidad, desde, MAXIMO_INTENTOS)


def bajar_faltantes(ticker: str, temporalidad: str, pedidos: list) -> list:
    """Pide a Yahoo el período de esos faltantes. No toca la base (corre en un hilo)."""
    return descargar_velas(
        ticker,
        temporalidad,
        desde=pedidos[0],
        hasta=pedidos[-1] + PASO_POR_TEMPORALIDAD[temporalidad],
    )


def guardar_recuperadas(
    conexion: sqlite3.Connection,
    ticker: str,
    temporalidad: str,
    pedidos: list,
    velas: list,
) -> int:
    """Guarda las velas que Yahoo devolvió de las pedidas y anota un intento a las demás.

    Las recuperadas pisan el placeholder y limpian el flag (guardar_velas las
    inserta con es_faltante=0). Devuelve cuántas recuperó.
    """
    pendientes = set(pedidos)
    recuperadas = [vela for vela in velas if vela["ts"] in pendientes]
    if recuperadas:
        guardar_velas(conexion, recuperadas)
    recuperados = {vela["ts"] for vela in recuperadas}
    anotar_intentos(
        conexion,
        ticker,
        temporalidad,
        fallidos=[ts for ts in pedidos if ts not in recuperados],
        recuperados=recuperados,
    )
    return len(recuperadas)


def redescargar_faltantes(
    conexion: sqlite3.Connection,
    ticker: str,
    temporalidad: str,
    ahora: Optional[float] = None,
) -> int:
    """Reintenta bajar de Yahoo el período de las velas faltantes. Devuelve cuántas recuperó."""
    pedidos = faltantes_a_pedir(conexion, ticker, temporalidad, ahora)
    if not pedidos:
        return 0
    velas = bajar_faltantes(ticker, temporalidad, pedidos)
    return guardar_recuperadas(conexion, ticker, temporalidad, pedidos, velas)


def interpolar_faltantes(
    conexion: sqlite3.Connection, ticker: str, temporalidad: str
) -> int:
    """Estima las velas faltantes con el promedio ponderado de sus vecinas reales.

    La vela interpolada CONSERVA es_faltante=1: es un valor estimado, y el flag
    hace que la redescarga la reintente (hasta MAXIMO_INTENTOS veces). Re-interpola
    las ya estimadas por si una vecina se reparó, pero guarda solo las que
    cambiaron. Devuelve cuántas guardó.
    """
    velas = obtener_velas(conexion, ticker, temporalidad)
    interpoladas = []
    for indice, vela in enumerate(velas):
        if not vela["es_faltante"]:
            continue
        acumulado = {"apertura": 0.0, "maximo": 0.0, "minimo": 0.0, "cierre": 0.0}
        suma_pesos = 0.0
        for desplazamiento, peso in PESOS_VECINOS:
            vecino_indice = indice + desplazamiento
            if not 0 <= vecino_indice < len(velas):
                continue
            vecina = velas[vecino_indice]
            if vecina["es_faltante"]:
                continue
            for campo in acumulado:
                acumulado[campo] += peso * vecina[campo]
            suma_pesos += peso
        if suma_pesos == 0:
            continue  # sin vecinas reales: queda el placeholder en cero
        interpolada = dict(
            vela,
            **{campo: round(valor / suma_pesos, 4) for campo, valor in acumulado.items()},
            volumen=0.0,
            es_faltante=1,
        )
        if interpolada != vela:
            interpoladas.append(interpolada)
    if interpoladas:
        guardar_velas(conexion, interpoladas)
    return len(interpoladas)


def crear_placeholders(
    conexion: sqlite3.Connection,
    ticker: str,
    temporalidad: str,
    calendario: Optional[list] = None,
) -> int:
    """Crea velas vacías (es_faltante=1) en los huecos detectados. Devuelve cuántas."""
    placeholders = [
        {
            "ticker": ticker,
            "temporalidad": temporalidad,
            "ts": ts,
            "apertura": 0.0,
            "maximo": 0.0,
            "minimo": 0.0,
            "cierre": 0.0,
            "volumen": 0.0,
            "es_faltante": 1,
        }
        for ts in detectar_huecos(conexion, ticker, temporalidad, calendario)
    ]
    if placeholders:
        guardar_velas(conexion, placeholders)
    return len(placeholders)


def tickers_a_reparar() -> list:
    """Los papeles que recorre la reparación (el sync los cuenta de acá)."""
    return todos_los_tickers()


def bajar_faltantes_del_papel(ticker: str, pedidos: dict, fallas: dict) -> dict:
    """Baja los faltantes de cada temporalidad de un papel ({temporalidad: ts pedidos}).

    Corre en un hilo de `en_paralelo`: habla solo con Yahoo, nunca con la base.
    Devuelve {temporalidad: (ts pedidos, velas)}, o la excepción en la que falló
    esa (`fallas` son las que ya fallaron al prepararlas y pasan tal cual).
    """
    descargas = dict(fallas)
    for temporalidad, ts_pedidos in pedidos.items():
        try:
            descargas[temporalidad] = (ts_pedidos, bajar_faltantes(ticker, temporalidad, ts_pedidos))
        except Exception as error:
            descargas[temporalidad] = error
    return descargas


def reparar_todo(
    conexion: sqlite3.Connection,
    al_terminar_ticker: Optional[Callable[[], None]] = None,
    ahora: Optional[float] = None,
) -> dict:
    """Corre el pipeline completo de reparación sobre todos los tickers.

    Los pedidos a Yahoo van en paralelo (`en_paralelo`); lo que toca la base
    (placeholders, guardar, interpolar) sigue en este hilo, papel por papel.
    `al_terminar_ticker` se llama con cada papel terminado (el avance del sync).
    """
    resumen = {
        "corruptas_marcadas": marcar_corruptas(conexion),
        "placeholders_creados": 0,
        "recuperadas": 0,
        "interpoladas": 0,
        "errores": [],
    }
    calendarios = Calendarios(conexion)
    tickers = tickers_a_reparar()

    def tareas():
        for ticker in tickers:
            pedidos, fallas = {}, {}
            for temporalidad in TEMPORALIDADES:
                try:
                    resumen["placeholders_creados"] += crear_placeholders(
                        conexion, ticker, temporalidad, calendarios.de(ticker, temporalidad)
                    )
                    ts_pedidos = faltantes_a_pedir(conexion, ticker, temporalidad, ahora)
                except Exception as error:
                    fallas[temporalidad] = error
                    continue
                if ts_pedidos:
                    pedidos[temporalidad] = ts_pedidos
            yield partial(bajar_faltantes_del_papel, ticker, pedidos, fallas)

    for ticker, descargas in zip(tickers, en_paralelo(tareas())):
        if isinstance(descargas, Exception):  # no debería: cada descarga se ataja
            resumen["errores"].append(f"{ticker}: {descargas}")
            descargas = {}
        for temporalidad in TEMPORALIDADES:
            descarga = descargas.get(temporalidad)  # None: no había nada que pedir
            if isinstance(descarga, Exception):
                resumen["errores"].append(f"{ticker}/{temporalidad}: {descarga}")
                continue
            try:
                if descarga is not None:
                    ts_pedidos, velas = descarga
                    resumen["recuperadas"] += guardar_recuperadas(
                        conexion, ticker, temporalidad, ts_pedidos, velas
                    )
                resumen["interpoladas"] += interpolar_faltantes(conexion, ticker, temporalidad)
            except Exception as error:
                resumen["errores"].append(f"{ticker}/{temporalidad}: {error}")
        if al_terminar_ticker:
            al_terminar_ticker()
    return resumen
