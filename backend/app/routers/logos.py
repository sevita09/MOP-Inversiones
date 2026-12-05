from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.servicios.logos import estado, ruta_logo, tiene_logo

router = APIRouter(prefix="/api")


@router.get("/logos/estado")
def estado_logos():
    """Si hay una búsqueda de logos en curso y cuáles se consiguieron desde el arranque.

    La lista pide los logos apenas abre la app; los que todavía no estaban dan
    404, y con esto sabe cuándo volver a pedirlos.
    """
    return estado()


@router.get("/logo/{ticker}")
def logo(ticker: str):
    ticker = ticker.upper()
    if not tiene_logo(ticker):
        raise HTTPException(404, f"Sin logo para {ticker}")
    return FileResponse(ruta_logo(ticker), media_type="image/svg+xml")
