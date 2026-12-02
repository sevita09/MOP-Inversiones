"""Reglas de las operaciones de cartera: validación y precio sugerido.

El precio se carga en ARS (así se opera en BYMA). Al elegir ticker y fecha, la
app propone el cierre de esa rueda para no tener que buscarlo a mano — pero es
solo una sugerencia: el precio real de la orden (con su spread) lo pone el
usuario.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from app.repositorios import splits as repo_splits
from app.repositorios import transacciones as repo
from app.repositorios.tasas_dolar import obtener_tasa_en_fecha
from app.servicios.cartera import TIPO_DOLAR
from app.servicios.cartera.posiciones import venta_descubierta

TIPOS = ("compra", "venta")


def fecha_valida(fecha: str) -> bool:
    try:
        datetime.strptime(fecha, "%Y-%m-%d")
        return True
    except (ValueError, TypeError):
        return False


def es_futura(fecha: str) -> bool:
    """Si la fecha todavía no llegó (C2). Se compara con el día de la compu, no
    con el de UTC: a las 22 de acá en UTC ya es mañana."""
    return fecha > date.today().isoformat()


def _cantidad(valor: float) -> str:
    texto = f"{valor:,.6f}".rstrip("0").rstrip(".")
    return texto.replace(",", "_").replace(".", ",").replace("_", ".")


def _dia(fecha: str) -> str:
    return datetime.strptime(fecha, "%Y-%m-%d").strftime("%d/%m/%Y")


def tenencia_insuficiente(
    conexion: sqlite3.Connection,
    ticker: str,
    operaciones: Optional[list] = None,
    splits: Optional[list] = None,
) -> Optional[str]:
    """Por qué no cierra la tenencia del papel, o None si cierra (C1).

    Sin `operaciones` o `splits` se usan los guardados: así se prueba cómo
    quedaría el papel con el cambio antes de guardarlo. Mira todas las ventas y
    no solo la nueva: borrar una compra o adelantar una venta también puede
    dejar sin papeles a una venta posterior.
    """
    if operaciones is None:
        operaciones = repo.listar_cronologicas(conexion, ticker)
    if splits is None:
        splits = repo_splits.listar_cronologicos(conexion, ticker)
    venta = venta_descubierta(operaciones, splits)
    if venta is None:
        return None
    return (
        f"La venta del {_dia(venta['fecha'])} de {_cantidad(venta['cantidad'])} {ticker} "
        f"supera los {_cantidad(venta['disponible'])} papeles que había a esa fecha"
    )


def _fin_del_dia(fecha: str) -> int:
    """ts del último instante del día, para buscar la vela de esa rueda."""
    dia = datetime.strptime(fecha, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int((dia + timedelta(days=1)).timestamp()) - 1


def precio_sugerido(
    conexion: sqlite3.Connection, ticker: str, fecha: str
) -> Optional[float]:
    """Cierre de la rueda de esa fecha en ARS.

    Si ese día no hubo rueda (fin de semana o feriado), devuelve el de la última
    anterior. None si no hay ninguna vela previa.
    """
    if not fecha_valida(fecha):
        return None
    fila = conexion.execute(
        """SELECT cierre FROM velas
           WHERE ticker = ? AND temporalidad = 'D' AND ts <= ? AND es_faltante = 0
           ORDER BY ts DESC LIMIT 1""",
        (ticker, _fin_del_dia(fecha)),
    ).fetchone()
    return fila["cierre"] if fila else None


def a_usd(conexion: sqlite3.Connection, monto_ars: float, fecha: str) -> Optional[float]:
    """Convierte un monto en ARS a USD con el MEP vigente en esa fecha."""
    tasa = obtener_tasa_en_fecha(conexion, fecha, TIPO_DOLAR)
    return None if not tasa else round(monto_ars / tasa, 4)


def enriquecer(conexion: sqlite3.Connection, transaccion: dict) -> dict:
    """Suma a la operación sus totales y el equivalente en USD del día.

    - `bruto`: cantidad × precio, sin comisión (lo que valen los papeles).
    - `monto_final`: lo que efectivamente pagó o cobró (bruto ± comisión).
    """
    bruto = transaccion["cantidad"] * transaccion["precio"]
    # La comisión encarece la compra y achica lo cobrado en la venta
    monto_final = (
        bruto + transaccion["comision"]
        if transaccion["tipo"] == "compra"
        else bruto - transaccion["comision"]
    )
    return {
        **transaccion,
        "bruto": round(bruto, 2),
        "monto_final": round(monto_final, 2),
        "monto_final_usd": a_usd(conexion, monto_final, transaccion["fecha"]),
    }
