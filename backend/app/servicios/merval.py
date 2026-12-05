"""El MERVAL: el ^MERV hasta el 16/10/2026 y el MSCI Merval desde el 19/10.

Desde el 19/10/2026 el Merval lo calcula MSCI, con base 100.000 al cierre del
16/10. Yahoo dio de baja el ^MERV y publica el nuevo como `^768692-ARS-STRD`
(precio, en pesos: lo mismo que medía el ^MERV). El empalme:

- **Hasta el 16/10**, el ^MERV dividido por 28,4894525 (su cierre de ese día,
  2.848.945,25, sobre 100.000). Se convierte una sola vez la historia guardada.
- **Desde el 19/10**, el MSCI Merval. Yahoo lo da en horarias con la grilla de
  Nueva York y completa fuera de rueda repitiendo el último valor (eso se
  descarta al bajarlo). Las diarias, semanales y mensuales se arman acá: las
  suyas son un solo valor por día (O = H = L = C).
- **Lo que Yahoo no tiene** se estima con los papeles del índice. Su historia
  arranca el 19/11, así que faltan las ruedas del 17/10 al 18/11, y no publica
  en los feriados de EE.UU. aunque BYMA opere (el 26/11). Cada hueco se estima
  con la canasta de sus componentes, encadenada desde la última vela real, y la
  diferencia con la vela real siguiente se reparte en el tramo: es interpolar,
  pero siguiendo lo que hizo el mercado ese día.

Probado contra los valores reales del 19/11 al 04/12: con 18 de los 19 papeles
(BBVA no está en la app) los retornos diarios difieren en menos de 0,25 puntos.
"""
from __future__ import annotations

import sqlite3
from bisect import bisect_right
from datetime import datetime, timezone
from typing import Optional

from app.repositorios import configuracion as repo_config
from app.repositorios.registro_sync import registrar_sync
from app.repositorios.velas import guardar_velas, obtener_velas
from app.servicios.descarga import descargar_velas
from app.servicios.periodos import inicio_periodo

TICKER = "MERVAL"

# Las velas diarias de BYMA llevan la medianoche de Buenos Aires: 03:00 UTC
HORAS_ARGENTINA = 3 * 3600

# El último día del ^MERV, 16/10/2026, y el primer instante después de él
DIA_BASE = int(datetime(2026, 10, 16, tzinfo=timezone.utc).timestamp()) + HORAS_ARGENTINA
FIN_MERV = DIA_BASE + 86400

# 2.848.945,25 (cierre del ^MERV el 16/10) / 100.000 (base del MSCI Merval)
FACTOR_EMPALME = 28.4894525

# Marca en `configuracion`: la historia del ^MERV ya está en la base del MSCI
CLAVE_EMPALME = "merval_en_base_msci"

# Pesos (%) con los que arrancó el MSCI Merval el 19/10: El Cronista (20/10) y
# la lista con tickers de LB Finanzas. Suman 99,15 por redondeo: se
# normalizan entre los que tiene la app
COMPOSICION = {
    "YPFD": 15, "GGAL": 15, "BMA": 13, "PAMP": 12, "BBAR": 8,
    "CEPU": 5.4, "TGSU2": 5.4, "TXAR": 5, "ALUA": 4, "BYMA": 3.2,
    "LOMA": 3, "CRES": 2, "SUPV": 1.75, "TRAN": 1.4, "EDN": 1.3,
    "METR": 1.1, "VALO": 1.1, "ECOG": 1, "TGNO4": 0.5,
}

CAMPOS = ("apertura", "maximo", "minimo", "cierre")


def _dia(ts: int) -> str:
    """El día de Buenos Aires de un instante."""
    return datetime.fromtimestamp(ts - HORAS_ARGENTINA, tz=timezone.utc).date().isoformat()


def _ts_del_dia(dia: str) -> int:
    """La medianoche de Buenos Aires de ese día: el `ts` de las diarias locales."""
    medianoche = datetime.fromisoformat(dia).replace(tzinfo=timezone.utc)
    return int(medianoche.timestamp()) + HORAS_ARGENTINA


def _inicio_local(ts: int, temporalidad: str) -> int:
    """Inicio del período S o M a la medianoche de Buenos Aires, como las de Yahoo."""
    return inicio_periodo(ts - HORAS_ARGENTINA, temporalidad) + HORAS_ARGENTINA


def _reales(velas: list[dict]) -> list[dict]:
    return [v for v in velas if not v["es_faltante"] and v["cierre"] > 0]


def _vela(temporalidad: str, ts: int, apertura, maximo, minimo, cierre, volumen=0.0) -> dict:
    return {
        "ticker": TICKER,
        "temporalidad": temporalidad,
        "ts": ts,
        "apertura": apertura,
        "maximo": maximo,
        "minimo": minimo,
        "cierre": cierre,
        "volumen": volumen,
        "es_faltante": 0,
    }


def _guardar_si_cambiaron(
    conexion: sqlite3.Connection, temporalidad: str, velas: list[dict]
) -> int:
    """Guarda solo las velas nuevas o distintas de las guardadas. Devuelve cuántas."""
    if not velas:
        return 0
    guardadas = {
        v["ts"]: v
        for v in obtener_velas(
            conexion, TICKER, temporalidad, desde=velas[0]["ts"], hasta=velas[-1]["ts"]
        )
    }
    campos = CAMPOS + ("volumen", "es_faltante")
    cambiadas = [
        v
        for v in velas
        if v["ts"] not in guardadas
        or any(v[campo] != guardadas[v["ts"]][campo] for campo in campos)
    ]
    return guardar_velas(conexion, cambiadas) if cambiadas else 0


def pasar_a_base_msci(conexion: sqlite3.Connection) -> int:
    """Una sola vez: lleva la historia guardada del ^MERV a la base del MSCI Merval.

    Divide todas las velas anteriores al 17/10 (H, D, S y M) por el factor del
    empalme. Los retornos no cambian: son cocientes. Devuelve cuántas convirtió.
    """
    if repo_config.leer_numero(conexion, CLAVE_EMPALME, 0) >= 1:
        return 0
    cursor = conexion.execute(
        """UPDATE velas
           SET apertura = apertura / ?, maximo = maximo / ?,
               minimo = minimo / ?, cierre = cierre / ?
           WHERE ticker = ? AND ts < ?""",
        (FACTOR_EMPALME,) * 4 + (TICKER, FIN_MERV),
    )
    convertidas = cursor.rowcount
    repo_config.guardar(conexion, CLAVE_EMPALME, 1)  # confirma las dos cosas juntas
    return convertidas


def cierres_oficiales() -> dict[str, float]:
    """El cierre de cada día según la diaria de Yahoo, o {} si no se puede bajar.

    Hace falta porque en los medios días de EE.UU. las horarias cortan antes que
    BYMA: el 27/11 la última es de las 12:30 de Nueva York (83.190) y el cierre
    fue 83.902,79. La diaria lleva la fecha de Nueva York, que es la misma.
    """
    try:
        diarias = descargar_velas(TICKER, "D", desde=FIN_MERV)
    except Exception:
        return {}
    return {
        datetime.fromtimestamp(v["ts"], tz=timezone.utc).date().isoformat(): v["cierre"]
        for v in diarias
    }


def armar_diarias(conexion: sqlite3.Connection, cierres: dict[str, float]) -> int:
    """Las diarias del MSCI Merval desde sus horarias reales. Devuelve cuántas guardó.

    Solo los días con horarias reales: la diaria de Yahoo trae también feriados
    repetidos y, el sábado, la rueda del viernes con fecha del sábado. El cierre
    es el de la diaria de Yahoo si lo tiene (`cierres_oficiales`), si no el de
    la última horaria. Yahoo guarda pocas semanas de diarias: una ya armada solo
    se rehace con su cierre oficial, si no el del 27/11 volvería a ser el de las
    12:30 cuando ese día salga de su ventana.
    """
    horarias = _reales(obtener_velas(conexion, TICKER, "H", desde=FIN_MERV))
    armadas = {v["ts"] for v in _reales(obtener_velas(conexion, TICKER, "D", desde=FIN_MERV))}
    por_dia: dict[str, list[dict]] = {}
    for vela in horarias:
        por_dia.setdefault(_dia(vela["ts"]), []).append(vela)
    diarias = []
    for dia, velas in sorted(por_dia.items()):
        if dia not in cierres and _ts_del_dia(dia) in armadas:
            continue
        cierre = cierres.get(dia, velas[-1]["cierre"])
        diarias.append(
            _vela(
                "D",
                _ts_del_dia(dia),
                apertura=velas[0]["apertura"],
                maximo=max([cierre] + [v["maximo"] for v in velas]),
                minimo=min([cierre] + [v["minimo"] for v in velas]),
                cierre=cierre,
            )
        )
    return _guardar_si_cambiaron(conexion, "D", diarias)


class Canasta:
    """Los papeles del índice con los pesos con que arrancó, en base al 16/10.

    El valor de la canasta en un día es Σ peso × precio / precio del 16/10:
    cuántas veces vale lo que valía ese día. Entre dos días, su cociente es lo
    que hizo el índice (pesos que derivan con los precios, como en un índice por
    capitalización sin rebalanceos). Un papel sin vela ese día vale su último
    cierre.
    """

    def __init__(self, conexion: sqlite3.Connection):
        self.pesos: dict[str, float] = {}
        self._series: dict[str, tuple[list[dict], list[int], float]] = {}
        for ticker, peso in COMPOSICION.items():
            velas = _reales(obtener_velas(conexion, ticker, "D", desde=DIA_BASE - 40 * 86400))
            previas = [v for v in velas if v["ts"] <= DIA_BASE]
            if not previas:
                continue  # no está en la app (BBVA) o no tiene el precio del 16/10
            self._series[ticker] = (velas, [v["ts"] for v in velas], previas[-1]["cierre"])
            self.pesos[ticker] = peso
        total = sum(self.pesos.values())
        self.pesos = {ticker: peso / total for ticker, peso in self.pesos.items()}

    def ruedas(self, desde: int) -> list[int]:
        """Los días desde `desde` en que operó al menos un papel del índice.

        Yahoo completa los feriados con el cierre anterior y volumen 0 (el 10/11
        en todos los papeles): esos días no hubo rueda y el índice no tiene vela.
        """
        return sorted(
            {
                vela["ts"]
                for velas, _, _ in self._series.values()
                for vela in velas
                if vela["ts"] >= desde and vela["volumen"] > 0
            }
        )

    def valor(self, ts: int, campo: str = "cierre") -> float:
        total = 0.0
        for ticker, peso in self.pesos.items():
            velas, tiempos, base = self._series[ticker]
            indice = bisect_right(tiempos, ts) - 1
            if indice < 0:
                precio = base
            else:
                vela = velas[indice]
                precio = vela[campo] if vela["ts"] == ts else vela["cierre"]
            total += peso * precio / base
        return total


def estimar_tramo(
    canasta: Canasta, tramo: list[int], izquierda: dict, derecha: dict
) -> list[dict]:
    """Las diarias de un hueco, entre dos velas reales del índice.

    Cada una sale de la anterior real por lo que hizo la canasta. Lo que la
    canasta no explica (en el hueco del 17/10 al 18/11, 1,4%) se reparte en
    partes iguales de retorno a lo largo del tramo, así la última estimada empalma
    con la real que sigue.
    """
    base = canasta.valor(izquierda["ts"])
    llegada = izquierda["cierre"] * canasta.valor(derecha["ts"]) / base
    correccion = derecha["cierre"] / llegada
    estimadas = []
    for paso, ts in enumerate(tramo, start=1):
        cierre_canasta = canasta.valor(ts)
        cierre = izquierda["cierre"] * cierre_canasta / base * correccion ** (paso / (len(tramo) + 1))
        # Apertura y extremos: los de la canasta, en la misma escala que el cierre
        precios = {
            campo: round(cierre * canasta.valor(ts, campo) / cierre_canasta, 2) for campo in CAMPOS
        }
        estimadas.append(_vela("D", ts, **precios))
    return estimadas


def estimar_huecos(conexion: sqlite3.Connection) -> int:
    """Completa con la canasta las ruedas de BYMA sin diaria del índice. Devuelve cuántas.

    Solo los huecos entre dos velas reales: lo de los últimos días espera a que
    llegue el dato (un hueco abierto no tiene con qué empalmar). Las estimadas se
    guardan como velas del índice, para que el benchmark de la cartera y los
    retornos las usen; quedan identificadas acá, no en la base.
    """
    canasta = Canasta(conexion)
    if not canasta.pesos:
        return 0
    reales = {v["ts"]: v for v in _reales(obtener_velas(conexion, TICKER, "D"))}
    estimadas: list[dict] = []
    izquierda: Optional[dict] = None
    tramo: list[int] = []
    for ts in sorted(set(canasta.ruedas(FIN_MERV)) | set(reales)):
        if ts in reales:
            if tramo and izquierda is not None:
                estimadas += estimar_tramo(canasta, tramo, izquierda, reales[ts])
            tramo = []
            izquierda = reales[ts]
        else:
            tramo.append(ts)
    return _guardar_si_cambiaron(conexion, "D", estimadas) if estimadas else 0


def armar_periodos(conexion: sqlite3.Connection) -> int:
    """Las velas S y M desde el período del 16/10, con las diarias. Devuelve cuántas guardó.

    Van a la medianoche de Buenos Aires del lunes o del día 1, como las que daba
    Yahoo del ^MERV: así la de octubre reemplaza a la suya en lugar de duplicarse.
    """
    guardadas = 0
    for temporalidad in ("S", "M"):
        desde = _inicio_local(DIA_BASE, temporalidad)
        grupos: dict[int, list[dict]] = {}
        for vela in _reales(obtener_velas(conexion, TICKER, "D", desde=desde)):
            grupos.setdefault(_inicio_local(vela["ts"], temporalidad), []).append(vela)
        periodos = [
            _vela(
                temporalidad,
                inicio,
                apertura=grupo[0]["apertura"],
                maximo=max(v["maximo"] for v in grupo),
                minimo=min(v["minimo"] for v in grupo),
                cierre=grupo[-1]["cierre"],
                volumen=sum(v["volumen"] for v in grupo),
            )
            for inicio, grupo in sorted(grupos.items())
        ]
        guardadas += _guardar_si_cambiaron(conexion, temporalidad, periodos)
    return guardadas


def actualizar(conexion: sqlite3.Connection, cierres: Optional[dict] = None) -> dict:
    """El paso del sync: empalme, diarias del MSCI, huecos estimados y velas S y M.

    Corre después de bajar las velas (las horarias del MSCI y los papeles del
    índice) y antes de la reparación, que así no ve huecos en las diarias.
    """
    resumen = {"empalme": pasar_a_base_msci(conexion)}
    resumen["diarias"] = armar_diarias(conexion, cierres_oficiales() if cierres is None else cierres)
    resumen["estimadas"] = estimar_huecos(conexion)
    resumen["periodos"] = armar_periodos(conexion)
    ahora = datetime.now(timezone.utc).isoformat()
    for temporalidad in ("D", "S", "M"):
        registrar_sync(conexion, TICKER, temporalidad, ahora)
    return resumen
