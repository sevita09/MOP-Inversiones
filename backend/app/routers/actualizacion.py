from fastapi import APIRouter, HTTPException

from app.canal import CANAL
from app.rutas import empaquetada
from app.servicios.actualizacion import estado_actualizacion
from app.servicios.instalador import instalar_actualizacion
from app.version import VERSION

router = APIRouter(prefix="/api")


@router.get("/version")
def version():
    return {"version": VERSION, "canal": CANAL}


@router.get("/actualizacion")
def actualizacion(forzar: bool = False):
    """`forzar` saltea el caché de 15 minutos (botón Actualizar)."""
    return estado_actualizacion(forzar=forzar)


@router.post("/actualizacion/instalar")
def instalar():
    """Instala la última release: la app se cierra sola y reabre actualizada."""
    if not empaquetada() or CANAL == "dev":
        raise HTTPException(409, "Solo disponible en la app instalada")
    try:
        return instalar_actualizacion()
    except ValueError as error:
        raise HTTPException(409, str(error))
