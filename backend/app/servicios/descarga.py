from __future__ import annotations

import math
import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable, Iterable, Iterator, Optional, TypeVar, Union

import yfinance as yf
from yfinance.exceptions import YFRateLimitError

from app.config import (
    ADR,
    HISTORIA_POR_TEMPORALIDAD,
    INDICES_LOCALES,
    INTERVALO_YFINANCE,
    SIMBOLO_MEP_BASE,
    SUFIJO_ADR,
    TICKER_CCL_BASE,
    TICKER_MEP_BASE,
    tickers_byma,
)

# Dólar oficial mayorista en Yahoo Finance
SIMBOLO_DOLAR_OFICIAL = "USDARS=X"

# CEDEARs cuyo símbolo propio (el de BYMA) difiere del de Yahoo Finance
YAHOO_OVERRIDE = {
    "DISN": "DIS",     # Disney en la Bolsa argentina es DISN
    "BRKB": "BRK-B",   # Berkshire clase B
}

# Pedidos a Yahoo al mismo tiempo. Cada uno tarda 0,3-0,5 s esperando la
# respuesta: de a uno, un Actualizar hacía más de mil seguidos
DESCARGAS_EN_PARALELO = 10

# Si Yahoo corta por exceso de pedidos, se espera y se reintenta. Todos los
# hilos chocan con el límite a la vez, así que esperan juntos y el ritmo baja
ESPERAS_POR_LIMITE = (2, 5, 15)  # segundos

T = TypeVar("T")


def simbolo_yahoo(ticker: str) -> str:
    """Convierte el ticker propio al símbolo de Yahoo Finance.

    Los BYMA llevan sufijo .BA; GGALD es el ADR de GGAL en NYSE (sin sufijo);
    los índices locales tienen su propio símbolo (MERVAL es ^MERV, no MERVAL.BA);
    algunos CEDEARs usan otro símbolo allá (ver YAHOO_OVERRIDE).
    """
    if ticker == TICKER_CCL_BASE:
        return "GGAL"
    if ticker == TICKER_MEP_BASE:
        return SIMBOLO_MEP_BASE
    if ticker == "DOLAROF":
        return SIMBOLO_DOLAR_OFICIAL
    if ticker in INDICES_LOCALES:
        return INDICES_LOCALES[ticker]
    if ticker.endswith(SUFIJO_ADR):
        return ADR[ticker[: -len(SUFIJO_ADR)]][0]  # serie del ADR
    if ticker in tickers_byma():
        return f"{ticker}.BA"
    return YAHOO_OVERRIDE.get(ticker, ticker)


def descargar_velas(
    ticker: str,
    temporalidad: str,
    desde: Optional[int] = None,
    hasta: Optional[int] = None,
    simbolo: Optional[str] = None,
) -> list[dict]:
    """Baja velas de yfinance y las devuelve listas para guardar_velas.

    Con `desde` (ts unix) baja solo desde ahí (y hasta `hasta` si viene);
    sin `desde`, toda la historia configurada. `simbolo` fuerza el símbolo de
    Yahoo (tickers agregados por el usuario, que no están en config).
    """
    parametros = {
        "interval": INTERVALO_YFINANCE[temporalidad],
        "auto_adjust": False,
    }
    if desde is None:
        parametros["period"] = HISTORIA_POR_TEMPORALIDAD[temporalidad]
    else:
        parametros["start"] = datetime.fromtimestamp(desde, tz=timezone.utc)
        if hasta is not None:
            parametros["end"] = datetime.fromtimestamp(hasta, tz=timezone.utc)
    historia = _pedir_a_yahoo(simbolo or simbolo_yahoo(ticker), parametros)
    return convertir_historia(historia, ticker, temporalidad)


def _pedir_a_yahoo(simbolo: str, parametros: dict):
    """Un pedido de velas a Yahoo, reintentado si corta por exceso de pedidos."""
    for espera in ESPERAS_POR_LIMITE:
        try:
            return yf.Ticker(simbolo).history(**parametros)
        except YFRateLimitError:
            time.sleep(espera)
    return yf.Ticker(simbolo).history(**parametros)  # último intento: si falla, sube


def en_paralelo(
    tareas: Iterable[Callable[[], T]], hilos: int = DESCARGAS_EN_PARALELO
) -> Iterator[Union[T, Exception]]:
    """Corre las tareas de a `hilos` a la vez y entrega los resultados en el orden
    de las tareas (lo primero que se pidió, primero se guarda y se cuenta).

    Las tareas se toman de a una a medida que hay lugar, así que el iterable
    puede ir preparándolas con la base. Las tareas solo deben hablar con Yahoo:
    la conexión SQLite se usa nada más que en el hilo que llama. Una tarea que
    falla entrega su excepción en lugar del resultado y las demás siguen.
    """
    with ThreadPoolExecutor(max_workers=hilos) as pool:
        en_vuelo: deque = deque()
        for tarea in tareas:
            en_vuelo.append(pool.submit(tarea))
            # Las que corren más otras tantas en espera: nunca se adelanta de más
            if len(en_vuelo) >= 2 * hilos:
                yield _resultado(en_vuelo.popleft())
        while en_vuelo:
            yield _resultado(en_vuelo.popleft())


def _resultado(futuro: Future):
    try:
        return futuro.result()
    except Exception as error:
        return error


def convertir_historia(historia, ticker: str, temporalidad: str) -> list[dict]:
    """Convierte el DataFrame de yfinance a dicts de velas, filtrando inválidas."""
    velas = []
    for indice, fila in historia.iterrows():
        precios = [fila["Open"], fila["High"], fila["Low"], fila["Close"]]
        if any(math.isnan(precio) or precio <= 0 for precio in precios):
            continue
        volumen = fila.get("Volume", 0.0)
        velas.append(
            {
                "ticker": ticker,
                "temporalidad": temporalidad,
                "ts": int(indice.timestamp()),
                "apertura": float(fila["Open"]),
                "maximo": float(fila["High"]),
                "minimo": float(fila["Low"]),
                "cierre": float(fila["Close"]),
                "volumen": 0.0 if math.isnan(volumen) else float(volumen),
            }
        )
    return velas
