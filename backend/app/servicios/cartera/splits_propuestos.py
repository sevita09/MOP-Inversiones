"""Splits que informó Yahoo y conviene registrar en la cartera (C4).

Se proponen, no se aplican solos: solo vos sabés si tus operaciones de antes
ya las cargaste en la escala nueva. Se propone cuando hay operaciones del papel
anteriores al split y todavía no hay un split cargado en esa fecha. Registrarlo
es lo mismo que cargarlo a mano: ajusta cantidad y precio sin mover plata.
"""
from __future__ import annotations

import sqlite3
from typing import Optional

from app.repositorios import splits as repo_splits

NOTA_REGISTRADO = "Informado por Yahoo"


def _primera_operacion(conexion: sqlite3.Connection, ticker: str) -> Optional[str]:
    fila = conexion.execute(
        "SELECT MIN(fecha) AS primera FROM transacciones WHERE ticker = ?", (ticker,)
    ).fetchone()
    return fila["primera"]


def _ya_cargado(conexion: sqlite3.Connection, ticker: str, fecha: str) -> bool:
    return any(split["fecha"] == fecha for split in repo_splits.listar(conexion, ticker))


def propuestos(conexion: sqlite3.Connection) -> list[dict]:
    """Los splits pendientes que afectan operaciones tuyas: {id, ticker, fecha, ratio}."""
    resultado = []
    for detectado in repo_splits.listar_detectados(conexion, estado="pendiente"):
        primera = _primera_operacion(conexion, detectado["ticker"])
        if primera is None or primera >= detectado["fecha"]:
            continue  # sin operaciones de antes, el split no cambia nada
        if _ya_cargado(conexion, detectado["ticker"], detectado["fecha"]):
            continue
        resultado.append(
            {campo: detectado[campo] for campo in ("id", "ticker", "fecha", "ratio")}
        )
    return resultado


def registrar(conexion: sqlite3.Connection, id_detectado: int) -> Optional[dict]:
    """Carga el split propuesto en la cartera. None si no existe o ya se resolvió."""
    detectado = repo_splits.obtener_detectado(conexion, id_detectado)
    if detectado is None or detectado["estado"] != "pendiente":
        return None
    creado = repo_splits.crear(
        conexion, detectado["ticker"], detectado["fecha"], detectado["ratio"], NOTA_REGISTRADO
    )
    repo_splits.cambiar_estado_detectado(conexion, id_detectado, "registrado")
    if creado is None:  # ya estaba cargado a mano en esa fecha
        creado = next(
            s for s in repo_splits.listar(conexion, detectado["ticker"]) if s["fecha"] == detectado["fecha"]
        )
    return creado


def descartar(conexion: sqlite3.Connection, id_detectado: int) -> bool:
    """No volver a proponerlo (p. ej. si las operaciones ya estaban en la escala nueva)."""
    detectado = repo_splits.obtener_detectado(conexion, id_detectado)
    if detectado is None or detectado["estado"] != "pendiente":
        return False
    return repo_splits.cambiar_estado_detectado(conexion, id_detectado, "descartado")
