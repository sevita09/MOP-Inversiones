from __future__ import annotations

import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from app.db import conexion_api
from app.esquemas.cartera import (
    ComisionesPeticion,
    SplitPeticion,
    TransaccionEdicion,
    TransaccionPeticion,
)
from app.repositorios import configuracion as repo_config
from app.repositorios import splits as repo_splits
from app.repositorios import transacciones as repo
from app.servicios.cartera.comisiones import (
    CLAVE_ARANCEL,
    CLAVE_ARANCEL_INTRADIA,
    CLAVE_DERECHOS,
    CLAVE_IVA,
    contexto,
    desde_monto_final,
    desde_precio,
    tasas,
)
from app.servicios.cartera.benchmarks import comparacion
from app.servicios.cartera import splits_propuestos
from app.servicios.cartera.captura import captura_del_recorrido
from app.servicios.cartera.escenarios import (
    escenarios_de,
    pnl_con_fecha,
    tabla_escenarios,
    ventas_cerradas,
)
from app.servicios.cartera.marcas import lotes_abiertos, operaciones_de
from app.servicios.cartera.posiciones import cantidades_en_cartera, tenencias
from app.servicios.cartera.rendimiento import realizado
from app.servicios.cartera.transacciones import (
    enriquecer,
    es_futura,
    fecha_valida,
    precio_sugerido,
    tenencia_insuficiente,
)
from app.servicios.tickers_extra import universo_completo

router = APIRouter(prefix="/api/cartera")

# Lo nuevo va último en su día: todavía no tiene id
ULTIMO = float("inf")


def _validar(conexion: sqlite3.Connection, ticker: str, fecha: str) -> str:
    """Ticker del universo y fecha con formato AAAA-MM-DD."""
    ticker = ticker.upper()
    if ticker not in universo_completo(conexion):
        raise HTTPException(422, f"Ticker desconocido: {ticker}")
    if not fecha_valida(fecha):
        raise HTTPException(422, f"Fecha inválida: {fecha} (usar AAAA-MM-DD)")
    return ticker


def _no_futura(fecha: str) -> None:
    if es_futura(fecha):
        raise HTTPException(422, f"La fecha {fecha} todavía no llegó")


def _exigir_tenencia(
    conexion: sqlite3.Connection,
    ticker: str,
    estado: int = 422,
    prefijo: str = "",
    **cambio,
) -> None:
    """Rechaza el cambio si deja una venta del papel sin papeles (C1).

    Si el papel ya venía descuadrado (cargado antes de este control) no se traba
    nada: hay que poder editarlo para arreglarlo.
    """
    problema = tenencia_insuficiente(conexion, ticker, **cambio)
    if problema and tenencia_insuficiente(conexion, ticker) is None:
        if prefijo:  # "Sin esa operación, la venta del…"
            problema = prefijo + problema[0].lower() + problema[1:]
        raise HTTPException(estado, problema)


def _operaciones_con(
    conexion: sqlite3.Connection,
    ticker: str,
    quitar: Optional[int] = None,
    agregar: Optional[dict] = None,
) -> list:
    """Las operaciones del papel como quedarían con el cambio, sin guardarlo."""
    operaciones = [o for o in repo.listar_cronologicas(conexion, ticker) if o["id"] != quitar]
    if agregar is not None and agregar["ticker"] == ticker:
        operaciones.append(agregar)
    return operaciones


def _splits_con(
    conexion: sqlite3.Connection,
    ticker: str,
    quitar: Optional[int] = None,
    agregar: Optional[dict] = None,
) -> list:
    splits = [s for s in repo_splits.listar_cronologicos(conexion, ticker) if s["id"] != quitar]
    return splits + ([agregar] if agregar else [])


def _precio_y_comision(
    conexion: sqlite3.Connection,
    ticker: str,
    fecha: str,
    tipo: str,
    cantidad: float,
    precio: Optional[float],
    monto_final: Optional[float],
    excluir_id: Optional[int] = None,
) -> tuple[float, float]:
    """Despeja el par (precio unitario, comisión) desde lo que haya cargado."""
    ctx = contexto(conexion, ticker, fecha, tipo, excluir_id)
    try:
        if monto_final is not None:
            calculo = desde_monto_final(monto_final, cantidad, tipo, ctx, ctx["es_intradia"])
            return calculo["precio"], calculo["gastos"]
        calculo = desde_precio(precio, cantidad, tipo, ctx, ctx["es_intradia"])
        return precio, calculo["gastos"]
    except ValueError as error:
        raise HTTPException(422, str(error))


# --- comisiones ---


@router.get("/comisiones")
def obtener_comisiones(conexion: sqlite3.Connection = Depends(conexion_api)):
    """Tasas configuradas del broker (normal e intradía), en porcentaje."""
    return tasas(conexion)


@router.put("/comisiones")
def guardar_comisiones(
    body: ComisionesPeticion, conexion: sqlite3.Connection = Depends(conexion_api)
):
    repo_config.guardar(conexion, CLAVE_ARANCEL, body.arancel_pct)
    repo_config.guardar(conexion, CLAVE_ARANCEL_INTRADIA, body.arancel_intradia_pct)
    repo_config.guardar(conexion, CLAVE_DERECHOS, body.derechos_mercado_pct)
    repo_config.guardar(conexion, CLAVE_IVA, body.iva_pct)
    return tasas(conexion)


@router.get("/tasa_vigente")
def consultar_tasa(
    ticker: str,
    fecha: str,
    tipo: str,
    conexion: sqlite3.Connection = Depends(conexion_api),
):
    """Tasas que corresponden a esa operación y si se detectó intradía."""
    ticker = _validar(conexion, ticker, fecha)
    return contexto(conexion, ticker, fecha, tipo)


# --- splits ---


@router.get("/splits")
def listar_splits(
    ticker: Optional[str] = None, conexion: sqlite3.Connection = Depends(conexion_api)
):
    return repo_splits.listar(conexion, ticker.upper() if ticker else None)


@router.post("/splits", status_code=201)
def crear_split(body: SplitPeticion, conexion: sqlite3.Connection = Depends(conexion_api)):
    """Registra un split; recalcula sola la posición (no mueve plata)."""
    ticker = _validar(conexion, body.ticker, body.fecha)
    _no_futura(body.fecha)
    nuevo = {"id": ULTIMO, "fecha": body.fecha, "ratio": body.ratio}
    _exigir_tenencia(
        conexion, ticker, prefijo="Con ese split, ", splits=_splits_con(conexion, ticker, agregar=nuevo)
    )
    creado = repo_splits.crear(conexion, ticker, body.fecha, body.ratio, body.nota.strip())
    if creado is None:
        raise HTTPException(409, f"Ya hay un split de {ticker} en esa fecha")
    return creado


@router.delete("/splits/{id_split}")
def eliminar_split(id_split: int, conexion: sqlite3.Connection = Depends(conexion_api)):
    split = repo_splits.obtener(conexion, id_split)
    if split is not None:
        _exigir_tenencia(
            conexion,
            split["ticker"],
            estado=409,
            prefijo="Sin ese split, ",
            splits=_splits_con(conexion, split["ticker"], quitar=id_split),
        )
    if not repo_splits.eliminar(conexion, id_split):
        raise HTTPException(404, "Split no encontrado")
    return {"ok": True}


@router.get("/splits/propuestos")
def listar_splits_propuestos(conexion: sqlite3.Connection = Depends(conexion_api)):
    """Splits que informó Yahoo y afectan operaciones tuyas: se registran si confirmás."""
    return splits_propuestos.propuestos(conexion)


@router.post("/splits/propuestos/{id_detectado}/registrar", status_code=201)
def registrar_split_propuesto(id_detectado: int, conexion: sqlite3.Connection = Depends(conexion_api)):
    detectado = repo_splits.obtener_detectado(conexion, id_detectado)
    if detectado is not None:
        nuevo = {"id": ULTIMO, "fecha": detectado["fecha"], "ratio": detectado["ratio"]}
        _exigir_tenencia(
            conexion,
            detectado["ticker"],
            estado=409,
            prefijo="Con ese split, ",
            splits=_splits_con(conexion, detectado["ticker"], agregar=nuevo),
        )
    creado = splits_propuestos.registrar(conexion, id_detectado)
    if creado is None:
        raise HTTPException(404, "No hay un split propuesto con ese id")
    return creado


@router.post("/splits/propuestos/{id_detectado}/descartar")
def descartar_split_propuesto(id_detectado: int, conexion: sqlite3.Connection = Depends(conexion_api)):
    if not splits_propuestos.descartar(conexion, id_detectado):
        raise HTTPException(404, "No hay un split propuesto con ese id")
    return {"ok": True}


# --- operaciones ---


@router.get("/tenencias")
def listar_tenencias(conexion: sqlite3.Connection = Depends(conexion_api)):
    """Posiciones abiertas por FIFO, con su P&L no realizado y los totales."""
    return tenencias(conexion)


@router.get("/realizado")
def listar_realizado(conexion: sqlite3.Connection = Depends(conexion_api)):
    """P&L ya realizado por papel: cada venta contra el costo de sus compras."""
    return realizado(conexion)


@router.get("/rendimiento")
def rendimiento(
    moneda: str = "ARS",
    desde: Optional[str] = None,
    conexion: sqlite3.Connection = Depends(conexion_api),
):
    """Curva de la cartera en base 100 contra el dólar y el MERVAL, más el TWR."""
    if moneda not in ("ARS", "USD"):
        raise HTTPException(422, f"Moneda inválida: {moneda}")
    if desde is not None and not fecha_valida(desde):
        raise HTTPException(422, f"Fecha inválida: {desde} (usar AAAA-MM-DD)")
    return comparacion(conexion, moneda, desde)


@router.get("/ventas_cerradas")
def listar_ventas_cerradas(conexion: sqlite3.Connection = Depends(conexion_api)):
    """Ventas de la cartera, livianas: la pantalla elige cuál analizar."""
    return ventas_cerradas(conexion)


@router.get("/escenarios")
def listar_escenarios(conexion: sqlite3.Connection = Depends(conexion_api)):
    """Cada venta con sus escenarios: la vista completa, para revisar de una."""
    return tabla_escenarios(conexion)


@router.get("/escenarios/{id_venta}")
def escenarios_de_una_venta(
    id_venta: int, conexion: sqlite3.Connection = Depends(conexion_api)
):
    datos = escenarios_de(conexion, id_venta)
    if datos is None:
        raise HTTPException(404, "No hay una venta con ese id")
    return datos


@router.get("/whatif")
def whatif(
    id_venta: int, fecha: str, conexion: sqlite3.Connection = Depends(conexion_api)
):
    """P&L de esa venta movida a otra fecha (lo que consulta el slider)."""
    if not fecha_valida(fecha):
        raise HTTPException(422, f"Fecha inválida: {fecha} (usar AAAA-MM-DD)")
    datos = pnl_con_fecha(conexion, id_venta, fecha)
    if datos is None:
        raise HTTPException(404, "Venta inexistente o fecha fuera de la historia del papel")
    return datos


@router.get("/captura")
def captura(conexion: sqlite3.Connection = Depends(conexion_api)):
    """Cuánto del recorrido disponible capturó cada operación cerrada."""
    return captura_del_recorrido(conexion)


@router.get("/lotes")
def lotes_de_un_papel(
    ticker: str, moneda: str = "ARS", conexion: sqlite3.Connection = Depends(conexion_api)
):
    """Compras abiertas de un papel con su PPC, para marcarlas en el gráfico.

    En USD cada compra se convierte con el CCL de su fecha.
    """
    if moneda not in ("ARS", "USD"):
        raise HTTPException(422, f"Moneda inválida: {moneda}")
    return lotes_abiertos(conexion, ticker.upper(), moneda)


@router.get("/operaciones_grafico")
def operaciones_para_el_grafico(
    ticker: str, moneda: str = "ARS", conexion: sqlite3.Connection = Depends(conexion_api)
):
    """Compras y ventas del papel para dibujarlas sobre el gráfico.

    Incluye las operaciones de posiciones ya cerradas, que el PPC no muestra.
    """
    if moneda not in ("ARS", "USD"):
        raise HTTPException(422, f"Moneda inválida: {moneda}")
    return operaciones_de(conexion, ticker.upper(), moneda)


@router.get("/en_cartera")
def papeles_en_cartera(conexion: sqlite3.Connection = Depends(conexion_api)):
    """Cantidad disponible por ticker: lo que se puede vender hoy."""
    return cantidades_en_cartera(conexion)


@router.get("/precio_sugerido")
def sugerir_precio(
    ticker: str, fecha: str, conexion: sqlite3.Connection = Depends(conexion_api)
):
    """Cierre de esa rueda en ARS, para precargar el precio de la operación."""
    ticker = _validar(conexion, ticker, fecha)
    return {"ticker": ticker, "fecha": fecha, "precio": precio_sugerido(conexion, ticker, fecha)}


@router.get("/transacciones")
def listar_transacciones(
    ticker: Optional[str] = None, conexion: sqlite3.Connection = Depends(conexion_api)
):
    """Historial de operaciones, más nuevas primero."""
    operaciones = repo.listar(conexion, ticker.upper() if ticker else None)
    return [enriquecer(conexion, operacion) for operacion in operaciones]


@router.post("/transacciones", status_code=201)
def crear_transaccion(
    body: TransaccionPeticion, conexion: sqlite3.Connection = Depends(conexion_api)
):
    ticker = _validar(conexion, body.ticker, body.fecha)
    _no_futura(body.fecha)
    nueva = {
        "id": ULTIMO, "ticker": ticker, "tipo": body.tipo,
        "fecha": body.fecha, "cantidad": body.cantidad,
    }
    _exigir_tenencia(conexion, ticker, operaciones=_operaciones_con(conexion, ticker, agregar=nueva))
    precio, comision = _precio_y_comision(
        conexion, ticker, body.fecha, body.tipo, body.cantidad, body.precio, body.monto_final
    )
    creada = repo.crear(
        conexion, ticker, body.tipo, body.fecha, body.cantidad, precio, comision, body.nota.strip()
    )
    return enriquecer(conexion, creada)


@router.put("/transacciones/{id_transaccion}")
def editar_transaccion(
    id_transaccion: int,
    body: TransaccionEdicion,
    conexion: sqlite3.Connection = Depends(conexion_api),
):
    actual = repo.obtener(conexion, id_transaccion)
    if actual is None:
        raise HTTPException(404, "Operación no encontrada")

    cambios = body.model_dump(exclude_none=True)
    if "fecha" in cambios and not fecha_valida(cambios["fecha"]):
        raise HTTPException(422, f"Fecha inválida: {cambios['fecha']} (usar AAAA-MM-DD)")
    if "fecha" in cambios:
        _no_futura(cambios["fecha"])
    if "ticker" in cambios:
        ticker = cambios["ticker"].upper()
        if ticker not in universo_completo(conexion):
            raise HTTPException(422, f"Ticker desconocido: {ticker}")
        cambios["ticker"] = ticker

    # Cómo quedan el papel de antes y el de ahora (si cambió el ticker, son dos)
    futura = {**actual, **cambios}
    for papel in {actual["ticker"], futura["ticker"]}:
        _exigir_tenencia(
            conexion,
            papel,
            operaciones=_operaciones_con(conexion, papel, quitar=id_transaccion, agregar=futura),
        )

    # Si cambió algo que afecta el cálculo, recalcular precio y comisión juntos
    afecta = {"cantidad", "precio", "monto_final", "tipo", "fecha", "ticker"} & set(cambios)
    if afecta:
        if "monto_final" in cambios:
            precio_entrada, monto_entrada = None, cambios["monto_final"]
        elif "precio" in cambios:
            precio_entrada, monto_entrada = cambios["precio"], None
        else:
            # Cambió cantidad/fecha/tipo: se conserva el precio y se recalcula la comisión
            precio_entrada, monto_entrada = actual["precio"], None
        precio, comision = _precio_y_comision(
            conexion,
            futura["ticker"],
            futura["fecha"],
            futura["tipo"],
            futura["cantidad"],
            precio_entrada,
            monto_entrada,
            excluir_id=id_transaccion,
        )
        cambios["precio"] = precio
        cambios["comision"] = comision
    cambios.pop("monto_final", None)  # no es columna: se deriva

    editada = repo.actualizar(conexion, id_transaccion, cambios)
    return enriquecer(conexion, editada)


@router.delete("/transacciones/{id_transaccion}")
def eliminar_transaccion(
    id_transaccion: int, conexion: sqlite3.Connection = Depends(conexion_api)
):
    actual = repo.obtener(conexion, id_transaccion)
    if actual is not None:
        _exigir_tenencia(
            conexion,
            actual["ticker"],
            estado=409,
            prefijo="Sin esa operación, ",
            operaciones=_operaciones_con(conexion, actual["ticker"], quitar=id_transaccion),
        )
    if not repo.eliminar(conexion, id_transaccion):
        raise HTTPException(404, "Operación no encontrada")
    return {"ok": True}
