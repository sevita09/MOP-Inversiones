from datetime import date, timedelta
from unittest.mock import MagicMock

import httpx
import pytest

import app.servicios.logos as logos
from app.repositorios import logos_pendientes
from app.repositorios.tickers_extra import agregar as agregar_extra

HOY = date.today().isoformat()
AYER = (date.today() - timedelta(days=1)).isoformat()


@pytest.fixture
def carpeta_logos(tmp_path, monkeypatch):
    """Aísla la carpeta de logos en un tmp_path por test."""
    monkeypatch.setattr(logos, "CARPETA_LOGOS", tmp_path)
    return tmp_path


def cliente_falso(logoid="apple", status_svg=200, contenido=b"<svg/>"):
    """Cliente httpx simulado: 1ra llamada devuelve el logoid, 2da el SVG."""
    cliente = MagicMock()
    respuesta_logoid = MagicMock()
    respuesta_logoid.json.return_value = {"logoid": logoid}
    respuesta_logoid.raise_for_status.return_value = None
    respuesta_svg = MagicMock()
    respuesta_svg.status_code = status_svg
    respuesta_svg.content = contenido
    cliente.get.side_effect = [respuesta_logoid, respuesta_svg]
    return cliente


# --- símbolo de TradingView ---


def test_simbolo_byma_usa_bcba():
    assert logos.simbolo_tradingview("GGAL") == "BCBA:GGAL"


def test_simbolo_cedear_usa_su_exchange():
    assert logos.simbolo_tradingview("AAPL") == "NASDAQ:AAPL"


def test_simbolo_de_dolar_es_none():
    assert logos.simbolo_tradingview("DOLARCCL") is None
    assert logos.simbolo_tradingview("DOLAROF") is None


# --- logoid ---


def test_obtener_logoid_lee_el_scanner():
    cliente = MagicMock()
    respuesta = MagicMock()
    respuesta.json.return_value = {"logoid": "gpo-fin-galicia"}
    respuesta.raise_for_status.return_value = None
    cliente.get.return_value = respuesta
    assert logos.obtener_logoid("GGAL", cliente) == "gpo-fin-galicia"


def test_obtener_logoid_de_ticker_sin_simbolo_es_none():
    cliente = MagicMock()
    assert logos.obtener_logoid("DOLARCCL", cliente) is None
    cliente.get.assert_not_called()


# --- descarga ---


def test_descargar_logo_guarda_el_svg(carpeta_logos):
    cliente = cliente_falso(logoid="apple", contenido=b"<svg>apple</svg>")
    assert logos.descargar_logo("AAPL", cliente) is True
    assert logos.ruta_logo("AAPL").read_bytes() == b"<svg>apple</svg>"


def test_descargar_logo_sin_logoid_no_escribe(carpeta_logos):
    cliente = MagicMock()
    respuesta = MagicMock()
    respuesta.json.return_value = {"logoid": None}
    respuesta.raise_for_status.return_value = None
    cliente.get.return_value = respuesta
    assert logos.descargar_logo("GGAL", cliente) is False
    assert not logos.tiene_logo("GGAL")


def test_descargar_logo_con_cdn_caido_no_escribe(carpeta_logos):
    cliente = cliente_falso(status_svg=404)
    assert logos.descargar_logo("AAPL", cliente) is False
    assert not logos.tiene_logo("AAPL")


# --- en qué bolsa se busca ---


def test_un_cedear_se_busca_en_nasdaq_nyse_y_amex():
    assert logos.candidatos_tradingview("KO") == ["NASDAQ:KO", "NYSE:KO", "AMEX:KO"]


def test_los_que_tienen_otro_simbolo_en_tradingview():
    assert logos.candidatos_tradingview("BRKB") == ["NYSE:BRK.B"]
    assert logos.candidatos_tradingview("DISN") == ["NYSE:DIS"]


def test_los_agregados_segun_su_grupo():
    assert logos.candidatos_tradingview("SPXL", "cedears") == ["NASDAQ:SPXL", "NYSE:SPXL", "AMEX:SPXL"]
    assert logos.candidatos_tradingview("BTC", "cripto") == ["CRYPTO:BTCUSD"]
    assert logos.candidatos_tradingview("XYZ", "indices") == []


def respuesta(json=None, status=200, contenido=b""):
    r = MagicMock()
    r.status_code = status
    r.content = contenido
    r.json.return_value = json or {}
    if status >= 400:
        r.raise_for_status.side_effect = httpx.HTTPStatusError("404", request=MagicMock(), response=r)
    else:
        r.raise_for_status.return_value = None
    return r


def test_si_no_esta_en_nasdaq_prueba_en_nyse(carpeta_logos):
    cliente = MagicMock()
    cliente.get.side_effect = [
        respuesta(status=404),                    # NASDAQ:KO no existe
        respuesta({"logoid": "coca-cola"}),       # NYSE:KO
        respuesta(contenido=b"<svg>ko</svg>"),    # el SVG
    ]
    assert logos.descargar_logo("KO", cliente) is True
    assert logos.ruta_logo("KO").read_bytes() == b"<svg>ko</svg>"
    simbolos = [llamada.kwargs["params"]["symbol"] for llamada in cliente.get.call_args_list[:2]]
    assert simbolos == ["NASDAQ:KO", "NYSE:KO"]


def test_la_cripto_usa_el_logo_de_su_moneda(carpeta_logos):
    cliente = MagicMock()
    cliente.get.side_effect = [
        respuesta({"logoid": "", "base_currency_logoid": "crypto/XTVCBTC"}),
        respuesta(contenido=b"<svg>btc</svg>"),
    ]
    assert logos.descargar_logo("BTC", cliente, "cripto") is True
    assert cliente.get.call_args_list[1].args[0].endswith("/crypto/XTVCBTC.svg")


# --- la lista de pendientes ---


@pytest.fixture
def sin_red(monkeypatch):
    """httpx.Client simulado: ningún test sale a TradingView."""
    monkeypatch.setattr(logos.httpx, "Client", MagicMock)


def test_al_arrancar_busca_solo_los_nuevos(conexion, carpeta_logos, sin_red, monkeypatch):
    monkeypatch.setattr(logos, "tickers_con_logo", lambda: ["GGAL", "YPFD", "AAPL", "KO"])
    logos.ruta_logo("GGAL").write_bytes(b"<svg/>")           # ya lo tiene
    logos_pendientes.anotar(conexion, ["KO"], AYER)          # ya falló: lo reintenta el sync
    buscados = []
    monkeypatch.setattr(logos, "descargar_logo", lambda ticker, *_: buscados.append(ticker) or ticker == "AAPL")

    assert logos.asegurar_logos(conexion, pausa=0) == 1
    assert buscados == ["YPFD", "AAPL"]
    # El que no se consiguió queda en la lista con el intento de hoy
    assert logos_pendientes.listar(conexion) == {"KO": AYER, "YPFD": HOY}


def test_sin_nuevos_al_arrancar_no_pide_nada(conexion, carpeta_logos, monkeypatch):
    monkeypatch.setattr(logos, "tickers_con_logo", lambda: ["GGAL", "KO"])
    logos.ruta_logo("GGAL").write_bytes(b"<svg/>")
    logos_pendientes.anotar(conexion, ["KO"], AYER)
    espia = MagicMock()
    monkeypatch.setattr(logos.httpx, "Client", espia)
    assert logos.asegurar_logos(conexion, pausa=0) == 0
    espia.assert_not_called()


def test_un_ticker_que_falla_no_frena_al_resto(conexion, carpeta_logos, sin_red, monkeypatch):
    monkeypatch.setattr(logos, "tickers_con_logo", lambda: ["GGAL", "YPFD"])

    def descarga(ticker, *_):
        if ticker == "GGAL":
            raise RuntimeError("TradingView caído")
        return True

    monkeypatch.setattr(logos, "descargar_logo", descarga)
    assert logos.asegurar_logos(conexion, pausa=0) == 1
    assert logos_pendientes.listar(conexion) == {"GGAL": HOY}


def test_los_agregados_tambien_entran_con_su_grupo(conexion, carpeta_logos, sin_red, monkeypatch):
    monkeypatch.setattr(logos, "tickers_con_logo", lambda: [])
    agregar_extra(conexion, "BTC", "BTC-USD", "cripto")
    agregar_extra(conexion, "INDICE", "^IND", "indices")  # sin logo posible: ni se busca
    llamadas = []
    monkeypatch.setattr(logos, "descargar_logo", lambda ticker, cliente, grupo: llamadas.append((ticker, grupo)))
    logos.asegurar_logos(conexion, pausa=0)
    assert llamadas == [("BTC", "cripto")]


# --- el reintento cuando el sync actualiza el papel ---


@pytest.fixture
def lanzados(monkeypatch):
    """Lo que se mandó a buscar en el hilo aparte (sin lanzar el hilo)."""
    registro = []
    monkeypatch.setattr(logos, "buscar_en_background", lambda tickers, grupos=None: registro.append(tickers))
    return registro


def test_con_la_lista_vacia_no_se_hace_nada(conexion, lanzados):
    assert logos.reintentar_actualizados(conexion, ["GGAL", "KO"]) == []
    assert lanzados == []


def test_se_busca_el_pendiente_que_se_actualizo(conexion, carpeta_logos, lanzados):
    logos_pendientes.anotar(conexion, ["KO", "V"], AYER)
    assert logos.reintentar_actualizados(conexion, ["GGAL", "KO"]) == ["KO"]
    assert lanzados == [["KO"]]
    # Queda anotado con hoy: el sync siguiente no lo vuelve a lanzar
    assert logos_pendientes.listar(conexion) == {"KO": HOY, "V": AYER}
    assert logos.reintentar_actualizados(conexion, ["KO"]) == []
    assert lanzados == [["KO"]]


def test_uno_que_ya_tiene_logo_sale_de_la_lista_sin_pedir_nada(conexion, carpeta_logos, lanzados):
    logos_pendientes.anotar(conexion, ["KO"], AYER)
    logos.ruta_logo("KO").write_bytes(b"<svg/>")
    assert logos.reintentar_actualizados(conexion, ["KO"]) == []
    assert lanzados == []
    assert logos_pendientes.listar(conexion) == {}


def test_la_busqueda_actualiza_la_lista(conexion, carpeta_logos, sin_red, monkeypatch):
    logos_pendientes.anotar(conexion, ["KO", "V"], AYER)
    monkeypatch.setattr(logos, "descargar_logo", lambda ticker, *_: ticker == "KO")
    assert logos.buscar(conexion, ["KO", "V"], pausa=0) == 1
    assert logos_pendientes.listar(conexion) == {"V": HOY}


# --- lo que ve la UI ---


@pytest.fixture
def estado_limpio(monkeypatch):
    monkeypatch.setattr(logos, "_conseguidos", set())
    monkeypatch.setattr(logos, "_busquedas", 0)


def test_el_estado_cuenta_los_logos_conseguidos(conexion, carpeta_logos, sin_red, monkeypatch, estado_limpio):
    monkeypatch.setattr(logos, "descargar_logo", lambda ticker, *_: ticker == "KO")
    logos.buscar(conexion, ["KO", "V"], pausa=0)
    assert logos.estado() == {"buscando": False, "conseguidos": ["KO"]}


def test_la_busqueda_en_otro_hilo_se_ve_en_curso_hasta_que_termina(carpeta_logos, estado_limpio, monkeypatch):
    import threading

    soltar, empezo = threading.Event(), threading.Event()

    def busqueda_lenta(conexion):
        empezo.set()
        soltar.wait(5)

    monkeypatch.setattr("app.db.obtener_conexion", lambda: MagicMock())
    logos._en_hilo(busqueda_lenta)
    assert logos.estado()["buscando"]  # ya antes de que arranque el hilo
    empezo.wait(5)
    soltar.set()
    for _ in range(100):
        if not logos.estado()["buscando"]:
            break
        threading.Event().wait(0.01)
    assert not logos.estado()["buscando"]


def test_el_endpoint_del_estado(cliente, estado_limpio):
    assert cliente.get("/api/logos/estado").json() == {"buscando": False, "conseguidos": []}
