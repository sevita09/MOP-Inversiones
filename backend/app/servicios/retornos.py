"""Cálculo de los retornos logarítmicos que alimentan el análisis transversal.

**Por qué logarítmicos y no porcentuales:** se suman en el tiempo (el retorno de
un mes es la suma de sus días), son simétricos —subir y bajar lo mismo vuelve a
cero— y la correlación sobre ellos es la que corresponde. Además, pasar una
serie a dólares es restarle el retorno del dólar, no dividir.

    r_t = ln(cierre_t / cierre_(t−1))

**Las velas faltantes no generan retorno**: un placeholder o una vela
interpolada no es un precio que existió, y un retorno calculado contra ella
sería inventado. Si falta una rueda del medio, esa fecha no tiene retorno y la
siguiente vela real encadena contra la última real: su retorno cubre el hueco
entero, así la suma del período no pierde la variación de esos días.

**La última vela cambia hasta que cierra** (la rueda en curso, la semana, el
mes): por eso cada recálculo incremental rehace también el último retorno
guardado, no solo los nuevos.

Se guardan en ARS y en USD porque son preguntas distintas: en pesos la
estacionalidad la distorsiona la inflación, y en las correlaciones el factor
dólar común las infla a todas. La conversión usa `velas_para_vista`, la misma
del gráfico (con ADR cuando el papel tiene certificado).
"""
from __future__ import annotations

import math
import sqlite3
from typing import Callable, Optional

from app.config import TEMPORALIDADES_BOTS
from app.repositorios import configuracion as repo_config
from app.repositorios import retornos as repo
from app.servicios.dolar import serie_de_vista, velas_para_vista
from app.servicios.tickers_extra import universo_completo

MONEDAS = ("ARS", "USD")

# Versión del cálculo de los retornos guardados. Subirla rehace toda la tabla en
# el próximo sync. 2: v8.3.4, el último retorno de cada serie quedaba congelado
# en el primer sync de su vela. 3: v8.3.6, las velas S y M en USD de los papeles
# sin ADR se dividían por el CCL del inicio del período.
VERSION_RETORNOS = 3
CLAVE_VERSION = "version_retornos"

# D, S y M: la horaria no aporta a estacionalidad ni correlaciones
TEMPORALIDADES = TEMPORALIDADES_BOTS


def calcular(velas: list[dict], ticker: str, temporalidad: str, moneda: str) -> list[dict]:
    """Retornos log de una serie de velas, salteando las faltantes.

    Cada retorno se ata a la vela de llegada: el de una rueda es lo que se ganó
    o perdió *ese* día.
    """
    salida = []
    anterior: Optional[dict] = None
    for vela in velas:
        if vela.get("es_faltante") or vela["cierre"] <= 0:
            continue
        if anterior is not None:
            salida.append(
                {
                    "ticker": ticker,
                    "temporalidad": temporalidad,
                    "moneda": moneda,
                    "ts": vela["ts"],
                    "retorno": round(math.log(vela["cierre"] / anterior["cierre"]), 8),
                }
            )
        anterior = vela
    return salida


def recalcular_serie(
    conexion: sqlite3.Connection,
    ticker: str,
    temporalidad: str,
    moneda: str,
    completo: bool = False,
    confirmar: bool = True,
) -> int:
    """Recalcula los retornos de una serie. Devuelve cuántos guardó.

    Por defecto rehace desde el último retorno guardado inclusive (su vela pudo
    cambiar desde el sync anterior), arrastrando la vela previa para encadenar;
    con `completo` rehace toda la historia.
    """
    desde = None
    ultimo = None if completo else repo.ultimo_ts(conexion, ticker, temporalidad, moneda)
    if ultimo is not None:
        # Un paso atrás: el último retorno guardado necesita su vela anterior, y
        # hay que buscarla en la serie de la vista (en USD con ADR es la del ADR,
        # que tiene la hora de NYSE: en la local caería en la misma rueda)
        desde = _vela_previa(conexion, serie_de_vista(ticker, moneda), temporalidad, ultimo)

    velas = velas_para_vista(conexion, ticker, temporalidad, moneda, desde=desde)
    nuevos = calcular(velas, ticker, temporalidad, moneda)
    if ultimo is not None:
        # La vela arrastrada solo encadena: el tramo arranca en el último guardado
        nuevos = [r for r in nuevos if r["ts"] >= ultimo]
    return repo.reemplazar(
        conexion, ticker, temporalidad, moneda, nuevos, desde=ultimo, confirmar=confirmar
    )


def _vela_previa(
    conexion: sqlite3.Connection, ticker: str, temporalidad: str, ts: int
) -> Optional[int]:
    """El ts de la vela real anterior a `ts` (la que encadena el primer retorno)."""
    fila = conexion.execute(
        """SELECT ts FROM velas
           WHERE ticker = ? AND temporalidad = ? AND ts < ? AND es_faltante = 0
           ORDER BY ts DESC LIMIT 1""",
        (ticker, temporalidad, ts),
    ).fetchone()
    return fila["ts"] if fila else None


def tickers_a_recalcular(conexion: sqlite3.Connection) -> list:
    """Los papeles que recorre el recálculo (el sync los cuenta de acá)."""
    return sorted(universo_completo(conexion))


def recalcular_todo(
    conexion: sqlite3.Connection,
    completo: bool = False,
    al_terminar_ticker: Optional[Callable[[], None]] = None,
) -> dict:
    """Actualiza los retornos de todo el universo tras un sync.

    Es incremental por diseño: el sync corre cada 15 minutos y rehacer diez años
    de historia cada vez sería tirar trabajo a la basura. La excepción es la
    primera corrida después de una versión que cambió el cálculo (o arregló sus
    datos): si la base tiene una `VERSION_RETORNOS` vieja, se rehace todo una vez.
    `al_terminar_ticker` se llama con cada papel terminado (el avance del sync).
    """
    version = repo_config.leer_numero(conexion, CLAVE_VERSION, 1)
    completo = completo or version < VERSION_RETORNOS
    guardados = 0
    errores = []
    for ticker in tickers_a_recalcular(conexion):
        for temporalidad in TEMPORALIDADES:
            for moneda in MONEDAS:
                try:
                    guardados += recalcular_serie(
                        conexion, ticker, temporalidad, moneda, completo, confirmar=False
                    )
                except Exception as error:  # una serie rota no frena al resto
                    # Falla al leer o convertir las velas, antes de escribir: las
                    # otras series del papel siguen en la transacción
                    errores.append(f"{ticker}/{temporalidad}/{moneda}: {error}")
        conexion.commit()  # un commit por papel, no uno por serie
        if al_terminar_ticker:
            al_terminar_ticker()
    if version < VERSION_RETORNOS:
        repo_config.guardar(conexion, CLAVE_VERSION, VERSION_RETORNOS)
    return {"guardados": guardados, "errores": errores, "completo": completo}
