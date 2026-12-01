"""Cálculo y sincronización de las tasas del dólar.

CCL (Contado con Liquidación): se calcula a partir de GGAL en BYMA (ARS) y su
ADR en NYSE (USD). Cada ADR equivale a 10 acciones locales.

    CCL = (GGAL_ars * 10) / GGAL_adr_usd

MEP: la misma acción, las dos puntas en BYMA — GGAL en pesos contra GGALD.BA,
que liquida en dólares acá. No hay ratio: es la misma acción.

    MEP = GGAL_ars / GGALD_ba_usd
"""
from __future__ import annotations

import sqlite3
from bisect import bisect_right
from datetime import datetime, timezone

from app.config import TICKER_CCL_BASE, TICKER_MEP_BASE, tickers_en_pesos
from app.repositorios.tasas_dolar import CCL, MEP, OFICIAL, guardar_tasas, obtener_tasas
from app.repositorios.velas import guardar_velas, obtener_velas
from app.servicios.adr import ratio_adr
from app.servicios.descarga import descargar_velas
from app.servicios.periodos import fin_de_periodo, inicio_periodo

# Cada ADR de GGAL en NYSE representa 10 acciones locales (el ratio de hoy sale
# de `servicios.adr`, que lo corrige si hay un split)
ACCIONES_POR_ADR = 10

TICKER_CCL = "DOLARCCL"
TICKER_MEP = "DOLARMEP"
TICKER_OFICIAL = "DOLAROF"


def _fecha_a_ts(fecha: str) -> int:
    return int(datetime.strptime(fecha, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())


def _por_fecha(velas: list[dict]) -> dict[str, dict]:
    """Indexa velas diarias por fecha AAAA-MM-DD (UTC), descartando las faltantes.

    Un mismo día puede tener la vela real y un placeholder del reparador con otra
    hora: si el placeholder pisara a la real, esa rueda se perdería y con ella su
    tasa (pasó con GGALD.BA, que quedó con 1.745 placeholders y solo 29 tasas).
    """
    indexado = {}
    for vela in velas:
        if vela.get("es_faltante"):
            continue
        fecha = datetime.fromtimestamp(vela["ts"], tz=timezone.utc).strftime("%Y-%m-%d")
        indexado[fecha] = vela
    return indexado


def calcular_tasas_diarias(
    velas_ars: list[dict], velas_usd: list[dict], tipo: str, acciones: int = 1
) -> list[dict]:
    """Divide la punta en pesos por la punta en dólares, rueda por rueda.

    `acciones` es cuántas acciones locales representa un papel de la punta en
    dólares: 10 para el ADR del CCL, 1 para GGALD.BA del MEP.

    Solo emite tasa en las fechas donde hay vela real (no faltante) de ambos
    lados, con cierres positivos.
    """
    usd_por_fecha = _por_fecha(velas_usd)
    tasas = []
    for fecha, vela_ars in _por_fecha(velas_ars).items():
        vela_usd = usd_por_fecha.get(fecha)
        if vela_usd is None:
            continue
        if vela_ars.get("es_faltante") or vela_usd.get("es_faltante"):
            continue
        cierre_ars, cierre_usd = vela_ars["cierre"], vela_usd["cierre"]
        if cierre_ars <= 0 or cierre_usd <= 0:
            continue
        tasas.append(
            {"fecha": fecha, "tipo": tipo, "valor": round(cierre_ars * acciones / cierre_usd, 4)}
        )
    return sorted(tasas, key=lambda t: t["fecha"])


def calcular_ccl_diario(
    velas_ars: list[dict], velas_adr: list[dict], acciones: float = ACCIONES_POR_ADR
) -> list[dict]:
    """Tasas CCL desde GGAL (ARS) y su ADR en NYSE (USD)."""
    return calcular_tasas_diarias(velas_ars, velas_adr, CCL, acciones)


def sincronizar_ccl(conexion: sqlite3.Connection) -> int:
    """Recalcula la serie CCL desde las velas diarias guardadas. Devuelve cuántas."""
    velas_ars = obtener_velas(conexion, "GGAL", "D")
    velas_adr = obtener_velas(conexion, TICKER_CCL_BASE, "D")
    tasas = calcular_ccl_diario(velas_ars, velas_adr, ratio_adr(conexion, "GGAL"))
    return guardar_tasas(conexion, tasas) if tasas else 0


def sincronizar_mep(conexion: sqlite3.Connection) -> int:
    """Recalcula la serie MEP: GGAL en pesos contra GGALD.BA en dólares."""
    velas_ars = obtener_velas(conexion, "GGAL", "D")
    velas_usd = obtener_velas(conexion, TICKER_MEP_BASE, "D")
    tasas = calcular_tasas_diarias(velas_ars, velas_usd, MEP)
    return guardar_tasas(conexion, tasas) if tasas else 0


def _tasa_a_vela(ticker: str, fecha: str, valor: float) -> dict:
    """Una tasa diaria como vela sintética (OHLC = el valor de la tasa)."""
    return {
        "ticker": ticker,
        "temporalidad": "D",
        "ts": _fecha_a_ts(fecha),
        "apertura": valor,
        "maximo": valor,
        "minimo": valor,
        "cierre": valor,
        "volumen": 0.0,
        "es_faltante": 0,
    }


def resamplear(velas_diarias: list[dict], ticker: str, temporalidad: str) -> list[dict]:
    """Agrupa velas diarias en velas S o M (OHLC del período). Espera orden ascendente."""
    grupos: dict[int, list[dict]] = {}
    for vela in velas_diarias:
        grupos.setdefault(inicio_periodo(vela["ts"], temporalidad), []).append(vela)
    return [
        {
            "ticker": ticker,
            "temporalidad": temporalidad,
            "ts": ts,
            "apertura": grupo[0]["apertura"],
            "maximo": max(v["maximo"] for v in grupo),
            "minimo": min(v["minimo"] for v in grupo),
            "cierre": grupo[-1]["cierre"],
            "volumen": sum(v["volumen"] for v in grupo),
            "es_faltante": 0,
        }
        for ts, grupo in sorted(grupos.items())
    ]


def _guardar_diaria_y_resampleos(
    conexion: sqlite3.Connection, ticker: str, velas_diarias: list[dict]
) -> int:
    """Guarda las velas diarias del dólar y sus resampleos S y M. La horaria no
    aplica: el dólar (CCL/oficial) es un valor de cierre diario, sin intradía real."""
    total = guardar_velas(conexion, velas_diarias)
    for temporalidad in ("S", "M"):
        resampleadas = resamplear(velas_diarias, ticker, temporalidad)
        if resampleadas:
            guardar_velas(conexion, resampleadas)
    return total


def generar_velas_de_tasa(conexion: sqlite3.Connection, tipo: str, ticker: str) -> int:
    """Crea velas sintéticas (D, S, M) desde una serie de tasas del dólar.

    Con velas propias, cada dólar se puede graficar y —lo que importa acá—
    correlacionar contra los papeles como uno más.
    """
    velas = [_tasa_a_vela(ticker, tasa["fecha"], tasa["valor"]) for tasa in obtener_tasas(conexion, tipo)]
    return _guardar_diaria_y_resampleos(conexion, ticker, velas) if velas else 0


def generar_velas_ccl(conexion: sqlite3.Connection) -> int:
    return generar_velas_de_tasa(conexion, CCL, TICKER_CCL)


def generar_velas_mep(conexion: sqlite3.Connection) -> int:
    return generar_velas_de_tasa(conexion, MEP, TICKER_MEP)


def sincronizar_dolar_oficial(conexion: sqlite3.Connection) -> int:
    """Baja el dólar oficial de yfinance, lo guarda como velas DOLAROF (D, S, M) y como tasas."""
    velas = descargar_velas(TICKER_OFICIAL, "D")
    if not velas:
        return 0
    _guardar_diaria_y_resampleos(conexion, TICKER_OFICIAL, velas)
    tasas = [
        {
            "fecha": datetime.fromtimestamp(vela["ts"], tz=timezone.utc).strftime("%Y-%m-%d"),
            "tipo": OFICIAL,
            "valor": vela["cierre"],
        }
        for vela in velas
    ]
    guardar_tasas(conexion, tasas)
    return len(velas)


def se_convierte_a_usd(ticker: str, conexion: Optional[sqlite3.Connection] = None) -> bool:
    """Solo lo que cotiza en ARS se convierte: papeles BYMA e índices locales de
    config, y tickers agregados por el usuario con símbolo .BA. CEDEARs
    (subyacente USD), índices del exterior, cripto y dólares ya están en su
    moneda."""
    if ticker in tickers_en_pesos():
        return True
    if conexion is not None:
        from app.repositorios.tickers_extra import simbolo_de

        simbolo = simbolo_de(conexion, ticker)
        return simbolo is not None and simbolo.endswith(".BA")
    return False


def serie_ccl(conexion: sqlite3.Connection) -> tuple[list[str], list[float]]:
    """Fechas y valores CCL ordenados, para resolver tasas con búsqueda binaria."""
    tasas = obtener_tasas(conexion, CCL)
    return [t["fecha"] for t in tasas], [t["valor"] for t in tasas]


def tasa_ccl_para_ts(
    fechas: list[str], valores: list[float], ts: int
) -> Optional[float]:
    """Tasa CCL vigente en la fecha del ts: la del día o la del hábil anterior."""
    fecha = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    posicion = bisect_right(fechas, fecha)
    return valores[posicion - 1] if posicion > 0 else None


def precio_para_vista(
    conexion: sqlite3.Connection, ticker: str, precio_ars: float, fecha: str, moneda: str
) -> Optional[float]:
    """Un precio en ARS llevado a la escala en que el gráfico dibuja ese ticker.

    Lo usan las marcas de la cartera (PPC, operaciones): tienen que caer sobre
    la serie que se ve, así que siguen la misma regla que `velas_para_vista`
    —**el CCL, no el MEP con que se valúa la cartera**— o quedarían corridas.

    Con ADR el gráfico en USD muestra el precio del certificado, que vale
    `ratio` acciones locales: por eso la marca se multiplica por el ratio.
    """
    from app.repositorios.tasas_dolar import obtener_tasa_en_fecha

    if moneda != "USD":
        return precio_ars
    tasa = obtener_tasa_en_fecha(conexion, fecha, CCL)
    if not tasa:
        return None
    return precio_ars * (ratio_adr(conexion, ticker) or 1) / tasa


def serie_de_vista(ticker: str, moneda: str) -> str:
    """De qué serie guardada salen las velas de la vista: la del ADR en USD
    cuando la acción tiene certificado (con sus propios ts, los de NYSE), si no
    la del ticker. Quien busque velas vecinas tiene que mirar esta serie."""
    from app.config import ADR, SUFIJO_ADR

    if moneda == "USD" and ticker in ADR:
        return f"{ticker}{SUFIJO_ADR}"
    return ticker


def velas_para_vista(
    conexion: sqlite3.Connection,
    ticker: str,
    temporalidad: str,
    moneda: str,
    desde=None,
    hasta=None,
) -> list[dict]:
    """Velas del ticker en la moneda pedida.

    En USD: si la acción tiene ADR, devuelve la serie del ADR (precio real en el
    exterior, sin pasar por el CCL); si no, convierte la serie local por CCL.
    Las S y M se arman desde las diarias convertidas (`convertir_periodos_a_usd`).

    Sin las velas en cero: son huecos que el reparador no pudo estimar (no
    tenían vecinas reales). Por acá pasan el gráfico, los indicadores, los bots,
    el backtest y los retornos, y una EMA que promedia ceros se va al piso. Las
    interpoladas sí quedan, con `es_faltante` para que se distingan.
    """
    serie = serie_de_vista(ticker, moneda)
    if serie != ticker:
        return sin_ceros(obtener_velas(conexion, serie, temporalidad, desde, hasta))
    velas = sin_ceros(obtener_velas(conexion, ticker, temporalidad, desde, hasta))
    if moneda == "USD":
        if temporalidad in ("S", "M"):
            velas = convertir_periodos_a_usd(conexion, ticker, temporalidad, velas)
        else:
            velas = convertir_velas_a_usd(conexion, ticker, velas)
    return velas


def sin_ceros(velas: list[dict]) -> list[dict]:
    """Las velas con los cuatro precios positivos."""
    return [
        vela for vela in velas
        if min(vela["apertura"], vela["maximo"], vela["minimo"], vela["cierre"]) > 0
    ]


def _dividir(vela: dict, tasa: float) -> dict:
    """La vela con su OHLC dividido por la tasa."""
    return dict(
        vela,
        apertura=round(vela["apertura"] / tasa, 4),
        maximo=round(vela["maximo"] / tasa, 4),
        minimo=round(vela["minimo"] / tasa, 4),
        cierre=round(vela["cierre"] / tasa, 4),
    )


def convertir_velas_a_usd(
    conexion: sqlite3.Connection, ticker: str, velas: list[dict]
) -> list[dict]:
    """Divide OHLC por la tasa CCL de cada fecha (la del día o la del hábil anterior).

    Carga las tasas una sola vez y resuelve cada vela con búsqueda binaria en
    memoria. Las velas anteriores a la primera tasa conocida se descartan.
    """
    if not se_convierte_a_usd(ticker, conexion) or not velas:
        return velas
    fechas, valores = serie_ccl(conexion)
    if not fechas:
        return []

    convertidas = []
    for vela in velas:
        tasa = tasa_ccl_para_ts(fechas, valores, vela["ts"])
        if tasa is None:
            continue  # sin tasa vigente para esa fecha
        convertidas.append(_dividir(vela, tasa))
    return convertidas


def convertir_periodos_a_usd(
    conexion: sqlite3.Connection, ticker: str, temporalidad: str, velas: list[dict]
) -> list[dict]:
    """Velas S o M en USD armadas desde las diarias ya convertidas.

    No alcanza con dividir la vela del período por una tasa: su `ts` es el
    inicio del período, así que el cierre de fin de mes quedaba dividido por el
    CCL del día 1 (hasta 40% de error en los meses en que saltó el dólar). Cada
    diaria se divide por el CCL de su día y el período toma la apertura de la
    primera, el cierre de la última y los extremos de todas: lo que habría
    marcado el papel si cotizara en dólares.

    De la vela guardada quedan el `ts`, el volumen y la marca de faltante, así
    las series en pesos y en dólares tienen las mismas velas. Un período sin
    diarias reales usa la tasa de su último día, que es la de su cierre.
    """
    if not se_convierte_a_usd(ticker, conexion) or not velas:
        return velas
    fechas, valores = serie_ccl(conexion)
    if not fechas:
        return []

    primer_inicio = inicio_periodo(velas[0]["ts"], temporalidad)
    ultimo_inicio = inicio_periodo(velas[-1]["ts"], temporalidad)
    diarias = obtener_velas(
        conexion,
        ticker,
        "D",
        desde=primer_inicio,
        hasta=fin_de_periodo(ultimo_inicio, temporalidad) - 1,
    )
    diarias_usd = []
    for diaria in diarias:
        if diaria.get("es_faltante") or diaria["cierre"] <= 0:
            continue  # un placeholder no es un precio que existió
        tasa = tasa_ccl_para_ts(fechas, valores, diaria["ts"])
        if tasa is not None:
            diarias_usd.append(_dividir(diaria, tasa))
    por_periodo = {r["ts"]: r for r in resamplear(diarias_usd, ticker, temporalidad)}

    convertidas = []
    for vela in velas:
        inicio = inicio_periodo(vela["ts"], temporalidad)
        periodo = por_periodo.get(inicio)
        if periodo is not None:
            convertidas.append(
                dict(
                    vela,
                    apertura=periodo["apertura"],
                    maximo=periodo["maximo"],
                    minimo=periodo["minimo"],
                    cierre=periodo["cierre"],
                )
            )
            continue
        tasa = tasa_ccl_para_ts(fechas, valores, fin_de_periodo(inicio, temporalidad) - 1)
        if tasa is not None:
            convertidas.append(_dividir(vela, tasa))
    return convertidas
