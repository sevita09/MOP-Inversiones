"""Descarga de logos de tickers desde TradingView, cacheados en disco.

Flujo: scanner de TradingView devuelve el `logoid` del símbolo; el logo vive en
el CDN `s3-symbol-logo.tradingview.com/<logoid>.svg`. Se baja una sola vez por
ticker y se guarda en `logos/<TICKER>.svg`.

**Los que no se consiguen quedan en una lista** (`logos_pendientes`, con el día
del último intento). Al arrancar solo se buscan los papeles nuevos, que todavía
no están en la lista; los de la lista se vuelven a buscar cuando el sync los
actualiza, una vez por día y en un hilo aparte, así nunca demoran la descarga.
Si la lista está vacía, el sync no hace más que una consulta a esa tabla.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from datetime import date
from pathlib import Path
from typing import Callable, Iterable, Optional

import httpx

from app.config import CEDEARS, tickers_byma
from app.repositorios import logos_pendientes as repo
from app.repositorios.tickers_extra import listar as listar_extras
from app.rutas import dir_datos

CARPETA_LOGOS = dir_datos() / "logos"

URL_SCANNER = "https://scanner.tradingview.com/symbol"
URL_CDN = "https://s3-symbol-logo.tradingview.com"
ENCABEZADOS = {"User-Agent": "Mozilla/5.0"}

# Bolsas donde se busca un CEDEAR, en orden. AMEX es como TradingView llama a
# NYSE Arca, la de los ETFs (SPY, GLD). Antes se buscaba solo en NASDAQ y 90 de
# los 154 CEDEARs (KO, V, JPM, los ETFs...) nunca tuvieron logo
BOLSAS_DEL_EXTERIOR = ("NASDAQ", "NYSE", "AMEX")

# Los que en TradingView tienen otro símbolo
SIMBOLOS_TRADINGVIEW = {"DISN": "NYSE:DIS", "BRKB": "NYSE:BRK.B"}

# Entre pedido y pedido, para no martillar a TradingView
PAUSA = 0.2

# Para la UI (`estado`): los logos conseguidos desde que arrancó la app y cuántas
# búsquedas corren. Un logo que la lista pidió antes de que se bajara falló con
# 404: con esto sabe cuándo volver a pedirlo
_conseguidos: set[str] = set()
_busquedas = 0
_candado = threading.Lock()


def estado() -> dict:
    """{buscando: hay una búsqueda en curso, conseguidos: [tickers bajados desde el arranque]}."""
    with _candado:
        return {"buscando": _busquedas > 0, "conseguidos": sorted(_conseguidos)}


def tickers_con_logo() -> list[str]:
    """Tickers que pueden tener logo en TradingView (los de dólar quedan afuera)."""
    return tickers_byma() + CEDEARS


def candidatos_tradingview(ticker: str, grupo: Optional[str] = None) -> list[str]:
    """Símbolos EXCHANGE:TICKER a probar, en orden. `grupo` es el de un ticker agregado."""
    if ticker in SIMBOLOS_TRADINGVIEW:
        return [SIMBOLOS_TRADINGVIEW[ticker]]
    if ticker in tickers_byma() or grupo in ("panel_lider", "panel_general"):
        return [f"BCBA:{ticker}"]
    if ticker in CEDEARS or grupo == "cedears":
        return [f"{bolsa}:{ticker}" for bolsa in BOLSAS_DEL_EXTERIOR]
    if grupo == "cripto":
        base = ticker.split("-")[0]
        return [f"CRYPTO:{base}USD"]
    return []  # índices y dólar: sin logo (la UI cae a las iniciales)


def simbolo_tradingview(ticker: str) -> Optional[str]:
    """El primer símbolo a probar, o None si el ticker no tiene logo posible."""
    candidatos = candidatos_tradingview(ticker)
    return candidatos[0] if candidatos else None


def ruta_logo(ticker: str) -> Path:
    return CARPETA_LOGOS / f"{ticker}.svg"


def tiene_logo(ticker: str) -> bool:
    return ruta_logo(ticker).exists()


def obtener_logoid(ticker: str, cliente: httpx.Client) -> Optional[str]:
    """Consulta el scanner de TradingView por el logoid del símbolo."""
    simbolo = simbolo_tradingview(ticker)
    if simbolo is None:
        return None
    return obtener_logoid_de(simbolo, cliente)


def obtener_logoid_de(simbolo: str, cliente: httpx.Client) -> Optional[str]:
    """Logoid de un símbolo EXCHANGE:TICKER explícito.

    La cripto no tiene `logoid` (viene vacío): su logo es el de la moneda base.
    Un símbolo que no existe en esa bolsa da 404 (sube como excepción).
    """
    respuesta = cliente.get(
        URL_SCANNER,
        params={"symbol": simbolo, "fields": "logoid,base_currency_logoid"},
        headers=ENCABEZADOS,
    )
    respuesta.raise_for_status()
    datos = respuesta.json()
    return datos.get("logoid") or datos.get("base_currency_logoid") or None


def descargar_logo(ticker: str, cliente: httpx.Client, grupo: Optional[str] = None) -> bool:
    """Baja el logo probando cada bolsa posible y lo guarda en disco. Devuelve si lo consiguió."""
    for simbolo in candidatos_tradingview(ticker, grupo):
        try:
            logoid = obtener_logoid_de(simbolo, cliente)
        except httpx.HTTPStatusError:
            continue  # no cotiza en esa bolsa: la siguiente
        if not logoid:
            continue
        respuesta = cliente.get(f"{URL_CDN}/{logoid}.svg", headers=ENCABEZADOS)
        if respuesta.status_code != 200:
            return False  # el logo existe pero el CDN falló: otro día
        CARPETA_LOGOS.mkdir(parents=True, exist_ok=True)
        ruta_logo(ticker).write_bytes(respuesta.content)
        return True
    return False


def grupos_de_extras(conexion: sqlite3.Connection) -> dict[str, str]:
    """{ticker: grupo} de los tickers que agregó el usuario."""
    return {extra["ticker"]: extra["grupo"] for extra in listar_extras(conexion)}


def buscar(
    conexion: sqlite3.Connection,
    tickers: list[str],
    grupos: Optional[dict[str, str]] = None,
    pausa: float = PAUSA,
) -> int:
    """Busca el logo de cada ticker y actualiza la lista. Devuelve cuántos bajó.

    Los que se consiguen salen de la lista; los demás quedan con el intento de
    hoy. Un ticker que falla (TradingView caído) no frena al resto.
    """
    grupos = grupos or {}
    conseguidos, fallidos = [], []
    with httpx.Client(timeout=15) as cliente:
        for indice, ticker in enumerate(tickers):
            if indice and pausa:
                time.sleep(pausa)
            try:
                bajado = descargar_logo(ticker, cliente, grupos.get(ticker))
            except Exception:
                bajado = False
            (conseguidos if bajado else fallidos).append(ticker)
            if bajado:
                with _candado:  # la UI lo ve enseguida, sin esperar al resto
                    _conseguidos.add(ticker)
    repo.quitar(conexion, conseguidos)
    repo.anotar(conexion, fallidos, date.today().isoformat())
    return len(conseguidos)


def _en_hilo(funcion: Callable[[sqlite3.Connection], object]) -> None:
    """Corre `funcion(conexion)` en un hilo aparte, con su propia conexión a SQLite.

    La búsqueda cuenta como en curso desde antes de lanzar el hilo: la UI que
    pregunta enseguida (al arrancar) ya la ve.
    """
    global _busquedas
    with _candado:
        _busquedas += 1

    def correr():
        global _busquedas
        from app.db import obtener_conexion

        try:
            conexion = obtener_conexion()
            try:
                funcion(conexion)
            finally:
                conexion.close()
        finally:
            with _candado:
                _busquedas -= 1

    threading.Thread(target=correr, name="logos-mop", daemon=True).start()


def buscar_en_background(tickers: list[str], grupos: Optional[dict[str, str]] = None) -> None:
    _en_hilo(lambda conexion: buscar(conexion, tickers, grupos or {}))


def descargar_logo_extra_en_background(ticker: str, grupo: str) -> None:
    """Al agregar un ticker: busca su logo sin frenar la respuesta."""
    buscar_en_background([ticker], {ticker: grupo})


def asegurar_logos(conexion: sqlite3.Connection, pausa: float = PAUSA) -> int:
    """Al arrancar: busca el logo de los papeles nuevos. Devuelve cuántos bajó.

    Solo los que no tienen logo y todavía no están en la lista: los de la lista
    ya fallaron y se vuelven a buscar cuando el sync los actualiza
    (`reintentar_actualizados`). Antes se reintentaban todos en cada arranque.
    """
    grupos = grupos_de_extras(conexion)
    pendientes = repo.listar(conexion)
    repo.quitar(conexion, [t for t in pendientes if tiene_logo(t)])  # los consiguió otro camino
    nuevos = [
        ticker
        for ticker in tickers_con_logo() + list(grupos)
        if ticker not in pendientes
        and not tiene_logo(ticker)
        and candidatos_tradingview(ticker, grupos.get(ticker))
    ]
    if not nuevos:
        return 0
    return buscar(conexion, nuevos, grupos, pausa)


def asegurar_logos_en_background() -> None:
    """Lanza asegurar_logos en un thread aparte (no bloquea el arranque)."""
    _en_hilo(asegurar_logos)


def reintentar_actualizados(conexion: sqlite3.Connection, actualizados: Iterable[str]) -> list[str]:
    """Los papeles de la lista que el sync acaba de actualizar: los busca en un hilo aparte.

    Una vez por día cada uno (en rueda, el sync los actualiza cada 15 minutos).
    No demora la descarga: con la lista vacía es una consulta a una tabla chica,
    un papel que ya tiene logo sale de la lista sin pedir nada, y la búsqueda
    corre en otro hilo. Se anotan antes de lanzarla, así el sync siguiente no los
    vuelve a lanzar mientras se buscan. Devuelve los que mandó a buscar.
    """
    pendientes = repo.listar(conexion)
    if not pendientes:
        return []
    hoy = date.today().isoformat()
    candidatos = [t for t in set(actualizados) if t in pendientes and pendientes[t] < hoy]
    con_logo = [t for t in candidatos if tiene_logo(t)]
    repo.quitar(conexion, con_logo)
    a_buscar = sorted(t for t in candidatos if t not in con_logo)
    if a_buscar:
        repo.anotar(conexion, a_buscar, hoy)
        buscar_en_background(a_buscar, grupos_de_extras(conexion))
    return a_buscar
