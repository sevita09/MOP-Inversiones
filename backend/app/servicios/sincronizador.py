from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
from typing import Callable, Optional

from app.config import TEMPORALIDADES, todos_los_tickers
from app.repositorios.registro_sync import obtener_ultima_sync, registrar_sync
from app.repositorios.velas import (
    guardar_velas,
    obtener_ultima_vela,
    obtener_ultimo_ts,
    obtener_velas,
)
from app.db import obtener_conexion
from app.servicios.descarga import descargar_velas, en_paralelo
from app.servicios.logos import reintentar_actualizados
from app.servicios.merval import TICKER as TICKER_MERVAL
from app.servicios.periodos import fin_de_periodo, inicio_periodo
from app.servicios.programador import INTERVALO_RUEDA, en_rueda
from app.servicios.splits import registrar_split, rehacer_pendientes, splits_de

# Un solo sync a la vez: SQLite no banca escrituras concurrentes y
# el arranque y el endpoint manual pueden dispararlo al mismo tiempo
_lock_sync = threading.Lock()
_ultimo_resumen: Optional[dict] = None

# Cuánto puede envejecer el dato antes de volver a sincronizar (segundos)
VIGENCIA_POR_TEMPORALIDAD = {
    "H": 3600,
    "D": 86400,
    "S": 7 * 86400,
    "M": 30 * 86400,
}

# El botón Actualizar fuerza las que se mueven en el día. S y M en curso se
# completan igual con las diarias (`refrescar_velas_en_curso`): forzarlas
# duplicaría las descargas sin cambiar lo que se ve
TEMPORALIDADES_FORZABLES = ("H", "D")


def vigencia_actual(temporalidad: str, ahora: Optional[datetime] = None) -> float:
    """En rueda, la vela horaria y la diaria en curso envejecen a los 15 minutos
    (los precios se mueven); fuera de rueda rigen las vigencias normales."""
    if temporalidad in ("H", "D") and en_rueda(ahora):
        return INTERVALO_RUEDA
    return VIGENCIA_POR_TEMPORALIDAD[temporalidad]


def esta_vencido(
    ultima_sync: Optional[str],
    temporalidad: str,
    ahora: Optional[datetime] = None,
) -> bool:
    """Un dato está vencido si nunca se sincronizó o si pasó su vigencia."""
    if ultima_sync is None:
        return True
    ahora = ahora or datetime.now(timezone.utc)
    transcurrido = (ahora - datetime.fromisoformat(ultima_sync)).total_seconds()
    return transcurrido >= vigencia_actual(temporalidad, ahora)


def sincronizar_ticker(
    conexion: sqlite3.Connection,
    ticker: str,
    temporalidad: str,
    ahora: Optional[datetime] = None,
    simbolo: Optional[str] = None,
    forzar: bool = False,
) -> int:
    """Sincroniza un ticker/temporalidad si está vencido. Devuelve velas guardadas.

    La primera vez baja toda la historia configurada; después solo el delta
    desde la última vela guardada (inclusive, para refrescar la vela en curso).
    `simbolo` fuerza el símbolo de Yahoo (tickers agregados por el usuario).
    `forzar` descarga H y D aunque estén vigentes (botón Actualizar).
    """
    ahora = ahora or datetime.now(timezone.utc)
    if not hay_que_bajar(conexion, ticker, temporalidad, ahora, forzar):
        return 0
    desde = obtener_ultimo_ts(conexion, ticker, temporalidad)
    velas = descargar_velas(ticker, temporalidad, desde=desde, simbolo=simbolo)
    return guardar_descarga(conexion, ticker, temporalidad, velas, ahora)


def hay_que_bajar(
    conexion: sqlite3.Connection,
    ticker: str,
    temporalidad: str,
    ahora: datetime,
    forzar: bool = False,
) -> bool:
    """Si este papel en esta temporalidad está vencido (o forzado) y hay que pedírselo a Yahoo."""
    if ticker == TICKER_MERVAL and temporalidad != "H":
        return False  # sus D, S y M se arman con las horarias (servicios/merval)
    if forzar and temporalidad in TEMPORALIDADES_FORZABLES:
        return True
    if temporalidad in ("S", "M") and falta_el_periodo_nuevo(conexion, ticker, temporalidad):
        return True
    return esta_vencido(obtener_ultima_sync(conexion, ticker, temporalidad), temporalidad, ahora)


def falta_el_periodo_nuevo(conexion: sqlite3.Connection, ticker: str, temporalidad: str) -> bool:
    """Si ya hay diarias de una semana (o un mes) que todavía no tiene su vela S (o M).

    S y M vencen a los 7 y 30 días: sin esto, la vela del período nuevo tardaba
    hasta eso en aparecer, y `refrescar_velas_en_curso` solo completa la que ya
    existe. Se le pide a Yahoo en vez de armarla con las diarias porque Yahoo la
    da con la hora de apertura de su bolsa: armada acá, en el mes que cambia el
    horario de verano de Nueva York quedaría una hora corrida, y al llegar la de
    Yahoo habría dos velas para el mismo mes.
    """
    ultima = obtener_ultimo_ts(conexion, ticker, temporalidad)
    ultima_diaria = obtener_ultimo_ts(conexion, ticker, "D")
    if ultima is None or ultima_diaria is None:
        return False
    return inicio_periodo(ultima_diaria, temporalidad) > inicio_periodo(ultima, temporalidad)


def guardar_descarga(
    conexion: sqlite3.Connection,
    ticker: str,
    temporalidad: str,
    velas: list,
    ahora: datetime,
) -> int:
    """Guarda lo que bajó y deja registrado el sync. Devuelve las velas guardadas."""
    guardadas = guardar_velas(conexion, velas) if velas else 0
    registrar_sync(conexion, ticker, temporalidad, ahora.isoformat())
    return guardadas


def bajar_papel(
    ticker: str, simbolo: Optional[str], pedidos: dict, fallas: Optional[dict] = None
) -> dict:
    """Baja de Yahoo las temporalidades pedidas de un papel ({temporalidad: desde}).

    Corre en un hilo de `en_paralelo`: habla solo con Yahoo, nunca con la base.
    Devuelve {temporalidad: velas}, o la excepción en la que falló esa. `fallas`
    son las que ya fallaron al prepararlas: pasan tal cual.
    """
    descargas = dict(fallas or {})
    for temporalidad, desde in pedidos.items():
        try:
            descargas[temporalidad] = descargar_velas(
                ticker, temporalidad, desde=desde, simbolo=simbolo
            )
        except Exception as error:
            descargas[temporalidad] = error
    return descargas


def refrescar_velas_en_curso(conexion: sqlite3.Connection, ticker: str) -> int:
    """Completa las velas S y M en curso con las diarias cuando D está más al día.

    S y M tienen vigencias largas; entre sync y sync, su última vela queda con el
    cierre viejo. Si la diaria se sincronizó después, el cierre pasa a ser el último
    cierre diario del período (y los extremos y el volumen se recalculan con las
    diarias). El próximo sync real de S/M pisa la vela con el dato de yfinance.
    """
    sync_diaria = obtener_ultima_sync(conexion, ticker, "D")
    if sync_diaria is None:
        return 0

    refrescadas = 0
    for temporalidad in ("S", "M"):
        sync_propia = obtener_ultima_sync(conexion, ticker, temporalidad)
        if sync_propia is None or sync_propia >= sync_diaria:
            continue
        vela = obtener_ultima_vela(conexion, ticker, temporalidad)
        if vela is None:
            continue
        diarias = obtener_velas(
            conexion,
            ticker,
            "D",
            desde=vela["ts"],
            hasta=fin_de_periodo(vela["ts"], temporalidad) - 1,
        )
        if not diarias:
            continue
        actualizada = dict(
            vela,
            cierre=diarias[-1]["cierre"],
            maximo=max([vela["maximo"]] + [d["maximo"] for d in diarias]),
            minimo=min([vela["minimo"]] + [d["minimo"] for d in diarias]),
            volumen=sum(d["volumen"] for d in diarias),
        )
        if actualizada != vela:
            guardar_velas(conexion, [actualizada])
            refrescadas += 1
    return refrescadas


ETAPA_SEGUIDOS = "Favoritos y carteras"
ETAPA_PANEL_LIDER = "Panel líder"
ETAPA_PANEL_GENERAL = "Panel general"
ETAPA_RESTO = "Índices, cripto y dólar"
ETAPA_CEDEARS = "CEDEARs"


def tickers_seguidos(conexion: sqlite3.Connection) -> list[str]:
    """Lo que el usuario mira: favoritos (estrella), cartera y categorías propias."""
    from app.repositorios import categorias
    from app.repositorios.transacciones import tickers_operados

    seguidos = categorias.listar_favoritos(conexion) + tickers_operados(conexion)
    for categoria in categorias.listar(conexion):
        seguidos += categoria["tickers"]
    return seguidos


def pares_a_sincronizar(
    conexion: sqlite3.Connection,
) -> list[tuple[str, Optional[str], str]]:
    """Qué bajar y en qué orden, como (ticker, símbolo de Yahoo, etapa).

    Sale de la base en cada sync, así que incluye los tickers que agregó el
    usuario (cada uno en el panel que eligió). Primero va lo que el usuario
    sigue, después el panel líder, el panel general, índices/cripto/dólar y, por
    último, los CEDEARs. Un papel con ADR arrastra su serie en dólares
    (`GGAL.ADR`) justo detrás: es la que lo muestra en USD.
    """
    from app.config import ADR, CEDEARS, PANEL_GENERAL, PANEL_LIDER, SUFIJO_ADR
    from app.repositorios.tickers_extra import listar as listar_extras

    extras = listar_extras(conexion)
    simbolos = {e["ticker"]: e["simbolo_yf"] for e in extras}
    por_grupo: dict[str, list[str]] = {}
    for extra in extras:
        por_grupo.setdefault(extra["grupo"], []).append(extra["ticker"])
    universo = todos_los_tickers() + list(simbolos)

    explicitas = [
        (ETAPA_SEGUIDOS, tickers_seguidos(conexion)),
        (ETAPA_PANEL_LIDER, PANEL_LIDER + por_grupo.get("panel_lider", [])),
        (ETAPA_PANEL_GENERAL, PANEL_GENERAL + por_grupo.get("panel_general", [])),
    ]
    cedears = CEDEARS + por_grupo.get("cedears", [])
    ya_ubicados = {t for _, tickers in explicitas for t in tickers} | set(cedears)
    # Lo que no cae en ningún panel (MERVAL, bases del CCL y del MEP, cripto,
    # índices y dólares agregados) va antes de los CEDEARs: nada queda afuera
    resto = [t for t in universo if t not in ya_ubicados]
    etapas = explicitas + [(ETAPA_RESTO, resto), (ETAPA_CEDEARS, cedears)]

    dentro = set(universo)
    vistos: set[str] = set()
    pares = []
    for etapa, tickers in etapas:
        for ticker in tickers:
            # Un favorito que ya no existe (o un dólar sintético) no se baja
            if ticker in vistos or ticker not in dentro:
                continue
            vistos.add(ticker)
            pares.append((ticker, simbolos.get(ticker), etapa))
            if ticker in ADR:  # simbolo_yahoo resuelve el símbolo del ADR
                pares.append((f"{ticker}{SUFIJO_ADR}", None, etapa))
    return pares


_progreso: Optional[dict] = None


class Avance:
    """Cuenta el sync: suma uno cada papel bajado, cada papel que recorre un paso
    posterior (reparación, retornos) y cada uno de los demás pasos."""

    def __init__(self, total: int):
        self.total = total
        self.hechos = 0
        self.etapa: Optional[str] = None
        self._publicar()

    def empezar(self, etapa: str) -> None:
        self.etapa = etapa
        self._publicar()

    def terminar(self) -> None:
        self.hechos += 1
        self._publicar()

    def llegar_a(self, hechos: int) -> None:
        self.hechos = hechos
        self._publicar()

    def _publicar(self) -> None:
        global _progreso
        # Un dict nuevo por cambio: el endpoint, desde otro thread, lee uno entero.
        # Tope en el total: un papel agregado a mitad de un paso no pasa del 100%
        _progreso = {
            "hechos": min(self.hechos, self.total),
            "total": self.total,
            "etapa": self.etapa,
        }


def progreso_sync() -> Optional[dict]:
    """Avance del sync en curso ({hechos, total, etapa}); None si no hay ninguno."""
    return _progreso if hay_sync_en_curso() else None


def sincronizar_todo(
    conexion: sqlite3.Connection,
    ahora: Optional[datetime] = None,
    forzar: bool = False,
    pares: Optional[list] = None,
    avance: Optional[Avance] = None,
) -> dict:
    """Recorre todos los tickers y temporalidades. Devuelve el resumen del sync.

    Con `forzar` (botón Actualizar) baja H y D de todos aunque estén vigentes.
    `pares` es el orden ya armado (`pares_a_sincronizar`); `avance` cuenta cada
    papel terminado.

    Las descargas van en paralelo (`en_paralelo`); lo que toca la base (qué
    pedir, guardar, contar) sigue en este hilo, papel por papel y en orden.
    """
    ahora = ahora or datetime.now(timezone.utc)
    resumen = {
        "velas_guardadas": 0,
        "pares_sincronizados": 0,
        "velas_refrescadas": 0,
        "splits": [],
        "errores": [],
    }
    if pares is None:
        pares = pares_a_sincronizar(conexion)

    def tareas():
        for ticker, simbolo, _ in pares:
            pedidos, fallas = {}, {}
            for temporalidad in TEMPORALIDADES:
                try:
                    if hay_que_bajar(conexion, ticker, temporalidad, ahora, forzar):
                        pedidos[temporalidad] = obtener_ultimo_ts(conexion, ticker, temporalidad)
                except Exception as error:
                    fallas[temporalidad] = error
            yield partial(bajar_papel, ticker, simbolo, pedidos, fallas)

    actualizados: set[str] = set()
    for (ticker, _, etapa), descargas in zip(pares, en_paralelo(tareas())):
        if avance:
            avance.empezar(etapa)
        if isinstance(descargas, Exception):  # no debería: bajar_papel ataja cada una
            resumen["errores"].append(f"{ticker}: {descargas}")
            descargas = {}
        for temporalidad in TEMPORALIDADES:
            velas = descargas.get(temporalidad)
            if velas is None:
                continue  # vigente: no se pidió
            if isinstance(velas, Exception):
                resumen["errores"].append(f"{ticker}/{temporalidad}: {velas}")
                continue
            try:
                guardadas = guardar_descarga(conexion, ticker, temporalidad, velas, ahora)
            except Exception as error:
                resumen["errores"].append(f"{ticker}/{temporalidad}: {error}")
                continue
            if guardadas:
                resumen["velas_guardadas"] += guardadas
                resumen["pares_sincronizados"] += 1
                actualizados.add(ticker)
        # Las diarias traen la marca del split: la historia se rehace al final
        diarias = descargas.get("D")
        if isinstance(diarias, list):
            for fecha, ratio in splits_de(diarias):
                if registrar_split(conexion, ticker, fecha, ratio):
                    resumen["splits"].append(f"{ticker} {fecha} {ratio:g}")
        resumen["velas_refrescadas"] += refrescar_velas_en_curso(conexion, ticker)
        if avance:
            avance.terminar()

    # Los papeles sin logo que se acaban de actualizar: se buscan en otro hilo
    try:
        resumen["logos_buscados"] = len(reintentar_actualizados(conexion, actualizados))
    except Exception as error:  # el logo nunca frena el sync
        resumen["errores"].append(f"logos: {error}")

    rehechos, errores = rehacer_pendientes(
        conexion, {ticker: simbolo for ticker, simbolo, _ in pares}, ahora
    )
    resumen["historias_rehechas"] = rehechos
    resumen["errores"] += errores
    return resumen


@dataclass
class Paso:
    """Un paso posterior a la descarga de velas.

    Con `papeles`, el paso recorre esa cantidad de papeles: `correr` recibe
    además con qué avisar cada uno terminado y suma uno por papel. Sin
    `papeles`, `correr` recibe solo la conexión y el paso suma uno.
    """

    etapa: str
    clave: Optional[str]  # dónde deja su resultado en el resumen (None: en ningún lado)
    correr: Callable
    papeles: int = 0

    @property
    def unidades(self) -> int:
        return self.papeles or 1


def pasos_posteriores(conexion: sqlite3.Connection) -> list[Paso]:
    """Lo que corre después de bajar las velas, en orden.

    El orden importa: el dólar sale de las velas ya reparadas y los retornos de
    las velas ya convertidas (ahí se pasa cada papel a dólares).
    """
    # Imports acá para no acoplar el módulo al reparador ni al dólar en usos directos
    from app.servicios.bots.senales import evaluar_senales
    from app.servicios.dolar import (
        generar_velas_ccl,
        generar_velas_mep,
        sincronizar_ccl,
        sincronizar_dolar_oficial,
        sincronizar_mep,
    )
    from app.servicios.inflacion import generar_retornos, sincronizar_inflacion
    from app.servicios.merval import actualizar as actualizar_merval
    from app.servicios.reparador import reparar_todo, tickers_a_reparar
    from app.servicios.retornos import recalcular_todo
    from app.servicios.splits import revisar_splits_que_pasaron, splits_revisados

    def reparar(conexion, al_terminar):
        return reparar_todo(conexion, al_terminar_ticker=al_terminar)

    def recalcular(conexion):
        return recalcular_todo(conexion)["guardados"]

    pasos = []
    if not splits_revisados(conexion):
        # Una sola vez: los splits de antes de que el sync los detectara solo
        pares = pares_a_sincronizar(conexion)

        def revisar(conexion, al_terminar):
            return revisar_splits_que_pasaron(conexion, pares, al_terminar)

        pasos.append(Paso("Splits que ya pasaron", "splits_pasados", revisar, len(pares)))

    return pasos + [
        # Antes de reparar: sus huecos se estiman con los papeles del índice, no
        # interpolando entre vecinas
        Paso("MERVAL", "merval", actualizar_merval),
        Paso("Reparación de huecos", "reparacion", reparar, len(tickers_a_reparar())),
        Paso("Dólar CCL", "ccl", sincronizar_ccl),
        Paso("Velas del CCL", None, generar_velas_ccl),
        Paso("Dólar MEP", "mep", sincronizar_mep),
        Paso("Velas del MEP", None, generar_velas_mep),
        Paso("Inflación", "inflacion", sincronizar_inflacion),
        Paso("Dólar oficial", "dolar_oficial", sincronizar_dolar_oficial),
        # Un solo paso aunque recorra todos los papeles: tarda menos de un segundo y,
        # contado papel por papel, era un tercio del porcentaje del botón
        Paso("Retornos", "retornos", recalcular),
        # La inflación como serie correlacionable
        Paso("Retornos de la inflación", None, generar_retornos),
        # Con los datos al día, los bots activos miran su última barra
        Paso("Señales de los bots", "senales", evaluar_senales),
    ]


def ejecutar_sync(conexion: sqlite3.Connection, forzar: bool = False) -> dict:
    """El sync completo: baja las velas en orden de prioridad y corre los pasos
    que dependen de ellas, publicando el avance exacto (`progreso_sync`)."""
    pares = pares_a_sincronizar(conexion)
    pasos = pasos_posteriores(conexion)
    avance = Avance(len(pares) + sum(paso.unidades for paso in pasos))
    resumen = sincronizar_todo(conexion, forzar=forzar, pares=pares, avance=avance)
    for paso in pasos:
        avance.empezar(paso.etapa)
        meta = avance.hechos + paso.unidades
        if paso.papeles:
            resultado = paso.correr(conexion, avance.terminar)
        else:
            resultado = paso.correr(conexion)
        # El paso queda contado entero aunque cambie la cantidad de papeles en el medio
        avance.llegar_a(meta)
        if paso.clave:
            resumen[paso.clave] = resultado
    return resumen


def hay_sync_en_curso() -> bool:
    return _lock_sync.locked()


def ultimo_resumen() -> Optional[dict]:
    return _ultimo_resumen


def sincronizar_en_background(forzar: bool = False) -> bool:
    """Lanza el sync completo (`ejecutar_sync`) en un thread aparte.

    Devuelve False sin hacer nada si ya hay un sync corriendo.
    """
    global _progreso
    if not _lock_sync.acquire(blocking=False):
        return False
    _progreso = None  # que no se vea el 100% del sync anterior

    def _correr():
        global _ultimo_resumen
        try:
            conexion = obtener_conexion()  # cada thread necesita su conexión
            try:
                _ultimo_resumen = ejecutar_sync(conexion, forzar=forzar)
            finally:
                conexion.close()
        finally:
            _lock_sync.release()

    threading.Thread(target=_correr, name="sync-mop", daemon=True).start()
    return True
