import threading
import time
from unittest.mock import patch

import pandas as pd
import pytest
from yfinance.exceptions import YFRateLimitError

import app.servicios.descarga as descarga
from app.servicios.descarga import descargar_velas, en_paralelo


# --- en_paralelo ---


def test_entrega_en_el_orden_de_las_tareas_aunque_terminen_desordenadas():
    # La primera es la más lenta: igual sale primera
    def tarea(numero):
        return lambda: (time.sleep(0.05 * (4 - numero)), numero)[1]

    assert list(en_paralelo([tarea(n) for n in range(4)], hilos=4)) == [0, 1, 2, 3]


def test_corre_de_a_tantas_como_hilos_y_no_mas():
    corriendo, maximo = [0], [0]
    candado = threading.Lock()

    def tarea():
        with candado:
            corriendo[0] += 1
            maximo[0] = max(maximo[0], corriendo[0])
        time.sleep(0.02)
        with candado:
            corriendo[0] -= 1

    list(en_paralelo([tarea] * 20, hilos=3))
    assert maximo[0] == 3


def test_una_tarea_que_falla_entrega_su_error_y_las_demas_siguen():
    def falla():
        raise RuntimeError("Yahoo caído")

    resultados = list(en_paralelo([lambda: 1, falla, lambda: 3], hilos=2))
    assert resultados[0] == 1
    assert isinstance(resultados[1], RuntimeError)
    assert resultados[2] == 3


def test_toma_las_tareas_a_medida_que_hay_lugar():
    """El que arma las tareas (con la base) no se adelanta más de dos tandas."""
    armadas = []

    def tareas():
        for numero in range(10):
            armadas.append(numero)
            yield lambda numero=numero: numero

    resultados = en_paralelo(tareas(), hilos=2)
    assert next(resultados) == 0
    assert len(armadas) == 4  # dos corriendo y dos esperando
    assert list(resultados) == list(range(1, 10))


# --- límite de pedidos de Yahoo ---


def historia_vacia():
    return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])


def test_si_yahoo_corta_por_exceso_de_pedidos_espera_y_reintenta():
    respuestas = [YFRateLimitError(), YFRateLimitError(), historia_vacia()]

    def history(**_):
        respuesta = respuestas.pop(0)
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta

    esperas = []
    with patch.object(descarga.yf, "Ticker") as ticker, \
         patch.object(descarga.time, "sleep", esperas.append):
        ticker.return_value.history.side_effect = history
        assert descargar_velas("GGAL", "D", desde=0) == []
    assert esperas == [2, 5]


def test_si_yahoo_sigue_cortando_el_error_sube():
    with patch.object(descarga.yf, "Ticker") as ticker, \
         patch.object(descarga.time, "sleep"):
        ticker.return_value.history.side_effect = YFRateLimitError()
        with pytest.raises(YFRateLimitError):
            descargar_velas("GGAL", "D", desde=0)
    assert ticker.return_value.history.call_count == len(descarga.ESPERAS_POR_LIMITE) + 1
