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

# Series cuyas horarias Yahoo completa fuera de rueda repitiendo el último valor
# (O = H = L = C): el MSCI Merval, de 0 a 24 h en la grilla de Nueva York
SERIES_CON_RELLENO = {"MERVAL"}

# Si Yahoo corta por exceso de pedidos, se espera y se reintenta. Todos los
# hilos chocan con el límite a la vez, así que esperan juntos y el ritmo baja
ESPERAS_POR_LIMITE = (2, 5, 15)  # segundos

T = TypeVar("T")


def simbolo_yahoo(ticker: str) -> str:
    """Convierte el ticker propio al símbolo de Yahoo Finance.

    Los BYMA llevan sufijo .BA; GGALD es el ADR de GGAL en NYSE (sin sufijo);
    los índices locales tienen su propio símbolo (el MERVAL es el MSCI Merval);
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
    velas = convertir_historia(historia, ticker, temporalidad)
    if ticker in SERIES_CON_RELLENO and temporalidad == "H":
        velas = sin_relleno(velas)
    return velas


def sin_relleno(velas: list[dict]) -> list[dict]:
    """Saca las velas planas (O = H = L = C): son relleno, no precios.

    Un índice que se calcula en el momento no pasa una hora entera sin moverse;
    las que no se mueven son las que Yahoo agrega fuera de rueda y en feriados.
    """
    return [
        v
        for v in velas
        if not v["apertura"] == v["maximo"] == v["minimo"] == v["cierre"]
    ]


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
    """Convierte el DataFrame de yfinance a dicts de velas, filtrando inválidas.

    Yahoo marca el día de un split (`Stock Splits`: 10 = 10:1; 0,33 = inverso
    1:3) y la vela de ese día lo lleva en `split`. A veces la fila del split
    viene sin precios (SNDK, 20/11/2026): la marca pasa a la vela siguiente, o a
    la anterior si no hay, con su fecha en `ts_split`. El sync, al verla, vuelve
    a bajar la historia del papel (servicios/splits).
    """
    velas = []
    split_suelto = None  # (ts, ratio) de una fila sin precios
    for indice, fila in historia.iterrows():
        split = _split_de(fila)
        precios = [fila["Open"], fila["High"], fila["Low"], fila["Close"]]
        if any(math.isnan(precio) or precio <= 0 for precio in precios):
            if split:
                split_suelto = (int(indice.timestamp()), split)
            continue
        volumen = fila.get("Volume", 0.0)
        vela = {
            "ticker": ticker,
            "temporalidad": temporalidad,
            "ts": int(indice.timestamp()),
            "apertura": float(fila["Open"]),
            "maximo": float(fila["High"]),
            "minimo": float(fila["Low"]),
            "cierre": float(fila["Close"]),
            "volumen": 0.0 if math.isnan(volumen) else float(volumen),
        }
        if split:
            vela["split"] = split
        elif split_suelto:
            vela["ts_split"], vela["split"] = split_suelto
            split_suelto = None
        velas.append(vela)
    if split_suelto and velas and "split" not in velas[-1]:
        velas[-1]["ts_split"], velas[-1]["split"] = split_suelto
    return velas


def _split_de(fila) -> float:
    """El ratio del split que marca la fila, o 0 si no hay."""
    split = fila.get("Stock Splits", 0.0)
    if not split or math.isnan(split) or split == 1:
        return 0.0
    return float(split)
