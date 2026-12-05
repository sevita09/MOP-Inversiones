import threading
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import app.servicios.sincronizador as sincronizador
from app.repositorios.registro_sync import obtener_ultima_sync, registrar_sync
from app.repositorios.velas import guardar_velas, obtener_ultima_vela, obtener_velas
from app.repositorios import categorias, transacciones
from app.repositorios.tickers_extra import agregar as agregar_extra
from app.servicios.sincronizador import (
    ETAPA_CEDEARS,
    ETAPA_PANEL_GENERAL,
    ETAPA_PANEL_LIDER,
    ETAPA_RESTO,
    ETAPA_SEGUIDOS,
    Paso,
    ejecutar_sync,
    esta_vencido,
    pares_a_sincronizar,
    refrescar_velas_en_curso,
    sincronizar_ticker,
    sincronizar_todo,
)

# Sábado: fuera de rueda, rigen las vigencias base (la rueda se cubre en test_programador)
AHORA = datetime(2026, 6, 13, 15, 0, tzinfo=timezone.utc)
UN_DIA = 86400
LUNES = int(datetime(2026, 6, 8, tzinfo=timezone.utc).timestamp())


def vela_diaria(ts, cierre=100.0, maximo=None, minimo=None, volumen=1000.0):
    return {
        "ticker": "GGAL",
        "temporalidad": "D",
        "ts": ts,
        "apertura": cierre,
        "maximo": maximo or cierre,
        "minimo": minimo or cierre,
        "cierre": cierre,
        "volumen": volumen,
    }


def hace(**kwargs):
    return (AHORA - timedelta(**kwargs)).isoformat()


def test_nunca_sincronizado_esta_vencido():
    assert esta_vencido(None, "D", AHORA)


def test_vigencia_por_temporalidad():
    assert not esta_vencido(hace(hours=2), "D", AHORA)
    assert esta_vencido(hace(days=2), "D", AHORA)
    assert esta_vencido(hace(hours=2), "H", AHORA)
    assert not esta_vencido(hace(days=2), "S", AHORA)
    assert esta_vencido(hace(days=8), "S", AHORA)
    assert not esta_vencido(hace(days=15), "M", AHORA)
    assert esta_vencido(hace(days=31), "M", AHORA)


def test_primera_sync_baja_historia_completa(conexion):
    with patch.object(
        sincronizador, "descargar_velas", return_value=[vela_diaria(LUNES)]
    ) as descarga:
        guardadas = sincronizar_ticker(conexion, "GGAL", "D", AHORA)
    assert guardadas == 1
    assert descarga.call_args.kwargs["desde"] is None
    assert obtener_ultima_sync(conexion, "GGAL", "D") == AHORA.isoformat()


def test_sync_delta_arranca_en_la_ultima_vela(conexion):
    guardar_velas(conexion, [vela_diaria(LUNES)])
    registrar_sync(conexion, "GGAL", "D", hace(days=2))
    with patch.object(sincronizador, "descargar_velas", return_value=[]) as descarga:
        sincronizar_ticker(conexion, "GGAL", "D", AHORA)
    assert descarga.call_args.kwargs["desde"] == LUNES


def test_sync_vigente_no_descarga(conexion):
    registrar_sync(conexion, "GGAL", "D", hace(hours=1))
    with patch.object(sincronizador, "descargar_velas") as descarga:
        assert sincronizar_ticker(conexion, "GGAL", "D", AHORA) == 0
    descarga.assert_not_called()


def test_refresco_completa_la_vela_semanal_en_curso(conexion):
    guardar_velas(
        conexion,
        [
            {
                "ticker": "GGAL",
                "temporalidad": "S",
                "ts": LUNES,
                "apertura": 100,
                "maximo": 105,
                "minimo": 99,
                "cierre": 104,
                "volumen": 1000,
            },
            vela_diaria(LUNES, cierre=104, maximo=105, minimo=99),
            vela_diaria(LUNES + UN_DIA, cierre=108, maximo=110, minimo=103, volumen=800),
            vela_diaria(LUNES + 2 * UN_DIA, cierre=112, maximo=114, minimo=107, volumen=900),
            # Lunes de la semana siguiente: NO debe entrar en la vela en curso
            vela_diaria(LUNES + 7 * UN_DIA, cierre=60, maximo=200, minimo=50, volumen=99),
        ],
    )
    registrar_sync(conexion, "GGAL", "S", hace(days=2))
    registrar_sync(conexion, "GGAL", "D", hace(hours=1))

    assert refrescar_velas_en_curso(conexion, "GGAL") == 1

    vela = obtener_ultima_vela(conexion, "GGAL", "S")
    assert vela["cierre"] == 112
    assert vela["maximo"] == 114
    assert vela["minimo"] == 99
    assert vela["volumen"] == 1000 + 800 + 900


def test_refresco_no_aplica_si_la_semanal_esta_mas_actualizada(conexion):
    guardar_velas(conexion, [vela_diaria(LUNES)])
    registrar_sync(conexion, "GGAL", "S", hace(hours=1))
    registrar_sync(conexion, "GGAL", "D", hace(days=1))
    assert refrescar_velas_en_curso(conexion, "GGAL") == 0


def test_sincronizar_todo_acumula_errores_sin_frenar(conexion):
    def descarga_con_fallo(ticker, temporalidad, desde=None, simbolo=None):
        if ticker == "GGAL":
            raise RuntimeError("yfinance caído")
        return [dict(vela_diaria(LUNES), ticker=ticker)]

    with patch.object(sincronizador, "todos_los_tickers", return_value=["GGAL", "YPFD"]), \
         patch.object(sincronizador, "TEMPORALIDADES", ["D"]), \
         patch("app.config.ADR", {}), \
         patch.object(sincronizador, "descargar_velas", descarga_con_fallo):
        resumen = sincronizar_todo(conexion, AHORA)

    assert resumen["velas_guardadas"] == 1
    assert len(resumen["errores"]) == 1
    assert "GGAL/D" in resumen["errores"][0]
    assert len(obtener_velas(conexion, "YPFD", "D")) == 1


def test_las_descargas_van_en_paralelo_y_se_guardan_en_orden(conexion):
    """Varios pedidos a Yahoo a la vez; la base se toca en el orden de prioridad."""
    corriendo, maximo = [0], [0]
    candado = threading.Lock()
    guardados = []
    papeles = ["GGAL", "YPFD", "ALUA", "PAMP", "TXAR", "BMA"]

    def descarga(ticker, temporalidad, desde=None, simbolo=None):
        with candado:
            corriendo[0] += 1
            maximo[0] = max(maximo[0], corriendo[0])
        time.sleep(0.03)
        with candado:
            corriendo[0] -= 1
        return [dict(vela_diaria(LUNES), ticker=ticker)]

    def guardar(conexion, ticker, temporalidad, velas, ahora):
        guardados.append(ticker)
        return len(velas)

    with patch.object(sincronizador, "todos_los_tickers", return_value=papeles), \
         patch.object(sincronizador, "TEMPORALIDADES", ["D"]), \
         patch("app.config.ADR", {}), \
         patch.object(sincronizador, "descargar_velas", descarga), \
         patch.object(sincronizador, "guardar_descarga", guardar):
        pares = pares_a_sincronizar(conexion)
        resumen = sincronizar_todo(conexion, AHORA, pares=pares)

    assert maximo[0] > 1
    assert guardados == [ticker for ticker, _, _ in pares]
    assert resumen["velas_guardadas"] == len(papeles)



# --- Vela de la semana o el mes nuevo ---

HORA = 3600
# Como las guarda Yahoo: a la medianoche de su bolsa (BYMA, UTC-3)
LUNES_BYMA = LUNES + 3 * HORA


def guardar_vela(conexion, temporalidad, ts):
    guardar_velas(conexion, [dict(vela_diaria(ts), temporalidad=temporalidad)])


def test_la_semana_nueva_se_pide_apenas_hay_diarias(conexion):
    guardar_vela(conexion, "S", LUNES_BYMA)
    guardar_vela(conexion, "D", LUNES_BYMA + 8 * UN_DIA)  # martes de la semana siguiente
    registrar_sync(conexion, "GGAL", "S", hace(hours=1))  # vigente: vence a los 7 días
    with patch.object(sincronizador, "descargar_velas", return_value=[]) as descarga:
        sincronizar_ticker(conexion, "GGAL", "S", AHORA)
    descarga.assert_called_once()
    assert descarga.call_args.kwargs["desde"] == LUNES_BYMA


def test_el_mes_nuevo_se_pide_apenas_hay_diarias(conexion):
    junio = int(datetime(2026, 6, 1, 3, tzinfo=timezone.utc).timestamp())
    guardar_vela(conexion, "M", junio)
    guardar_vela(conexion, "D", int(datetime(2026, 7, 1, 3, tzinfo=timezone.utc).timestamp()))
    registrar_sync(conexion, "GGAL", "M", hace(days=2))
    with patch.object(sincronizador, "descargar_velas", return_value=[]) as descarga:
        sincronizar_ticker(conexion, "GGAL", "M", AHORA)
    descarga.assert_called_once()


def test_con_diarias_del_mismo_periodo_se_respeta_la_vigencia(conexion):
    guardar_vela(conexion, "S", LUNES_BYMA)
    guardar_vela(conexion, "D", LUNES_BYMA + 4 * UN_DIA)  # viernes de la misma semana
    registrar_sync(conexion, "GGAL", "S", hace(hours=1))
    with patch.object(sincronizador, "descargar_velas") as descarga:
        assert sincronizar_ticker(conexion, "GGAL", "S", AHORA) == 0
    descarga.assert_not_called()


def test_el_cambio_de_horario_de_nueva_york_no_confunde_el_mes(conexion):
    """Noviembre de 2026 arranca en horario de verano (04:00 UTC) y sus diarias
    ya son de invierno (05:00 UTC): siguen siendo del mismo mes."""
    noviembre = int(datetime(2026, 11, 1, 4, tzinfo=timezone.utc).timestamp())
    guardar_vela(conexion, "M", noviembre)
    guardar_vela(conexion, "D", int(datetime(2026, 11, 30, 5, tzinfo=timezone.utc).timestamp()))
    assert not sincronizador.falta_el_periodo_nuevo(conexion, "GGAL", "M")
    guardar_vela(conexion, "D", int(datetime(2026, 12, 1, 5, tzinfo=timezone.utc).timestamp()))
    assert sincronizador.falta_el_periodo_nuevo(conexion, "GGAL", "M")


def test_sin_diarias_no_se_adelanta_nada(conexion):
    guardar_vela(conexion, "S", LUNES_BYMA)
    assert not sincronizador.falta_el_periodo_nuevo(conexion, "GGAL", "S")


# --- Botón Actualizar: sync forzado ---


def test_forzar_descarga_h_y_d_aunque_esten_vigentes(conexion):
    for temporalidad in ("H", "D"):
        registrar_sync(conexion, "GGAL", temporalidad, hace(minutes=5))
        with patch.object(sincronizador, "descargar_velas", return_value=[]) as descarga:
            sincronizar_ticker(conexion, "GGAL", temporalidad, AHORA, forzar=True)
        descarga.assert_called_once()
        # Queda registrado: el header muestra la hora del sync forzado
        assert obtener_ultima_sync(conexion, "GGAL", temporalidad) == AHORA.isoformat()


def test_forzar_respeta_la_vigencia_de_s_y_m(conexion):
    """S y M en curso salen de las diarias: forzarlas duplicaría las descargas."""
    for temporalidad in ("S", "M"):
        registrar_sync(conexion, "GGAL", temporalidad, hace(days=1))
        with patch.object(sincronizador, "descargar_velas") as descarga:
            assert sincronizar_ticker(conexion, "GGAL", temporalidad, AHORA, forzar=True) == 0
        descarga.assert_not_called()


def test_sincronizar_todo_forzado_baja_lo_vigente(conexion):
    registrar_sync(conexion, "GGAL", "D", hace(hours=1))
    with patch.object(sincronizador, "todos_los_tickers", return_value=["GGAL"]), \
         patch.object(sincronizador, "TEMPORALIDADES", ["D"]), \
         patch("app.config.ADR", {}), \
         patch.object(
             sincronizador, "descargar_velas", return_value=[vela_diaria(LUNES)]
         ) as descarga:
        assert sincronizar_todo(conexion, AHORA)["velas_guardadas"] == 0  # vigente
        assert sincronizar_todo(conexion, AHORA, forzar=True)["velas_guardadas"] == 1
    descarga.assert_called_once()


# --- Orden y avance del sync ---


def test_primero_lo_seguido_y_por_ultimo_los_cedears(conexion):
    """Favoritos, cartera y categorías van primero; después líder, general, el
    resto y los CEDEARs. Cada papel con ADR trae su serie en dólares detrás."""
    categorias.agregar_favorito(conexion, "KO")
    categorias.agregar_favorito(conexion, "DOLARCCL")  # sintético: no se baja
    transacciones.crear(conexion, "YPFD", "compra", "2026-01-05", 10, 100)
    energia = categorias.crear(conexion, "Energía")["id"]
    categorias.agregar_ticker(conexion, energia, "ALUA")
    categorias.agregar_ticker(conexion, energia, "KO")  # repetido: una sola vez
    agregar_extra(conexion, "NUEVO", "NUEVO.BA", "panel_general")
    agregar_extra(conexion, "BTC", "BTC-USD", "cripto")

    universo = ["GGAL", "YPFD", "ALUA", "AGRO", "MERVAL", "AAPL", "KO", "GGALD"]
    with patch.object(sincronizador, "todos_los_tickers", return_value=universo), \
         patch("app.config.PANEL_LIDER", ["GGAL", "YPFD", "ALUA"]), \
         patch("app.config.PANEL_GENERAL", ["AGRO"]), \
         patch("app.config.CEDEARS", ["AAPL", "KO"]), \
         patch("app.config.ADR", {"GGAL": ("GGAL", 10), "YPFD": ("YPF", 1)}):
        pares = pares_a_sincronizar(conexion)

    assert pares == [
        ("KO", None, ETAPA_SEGUIDOS),
        ("YPFD", None, ETAPA_SEGUIDOS),
        ("YPFD.ADR", None, ETAPA_SEGUIDOS),
        ("ALUA", None, ETAPA_SEGUIDOS),
        ("GGAL", None, ETAPA_PANEL_LIDER),
        ("GGAL.ADR", None, ETAPA_PANEL_LIDER),
        ("AGRO", None, ETAPA_PANEL_GENERAL),
        ("NUEVO", "NUEVO.BA", ETAPA_PANEL_GENERAL),
        ("MERVAL", None, ETAPA_RESTO),
        ("GGALD", None, ETAPA_RESTO),
        ("BTC", "BTC-USD", ETAPA_RESTO),
        ("AAPL", None, ETAPA_CEDEARS),
    ]


def test_un_ticker_agregado_suma_a_la_cuenta(conexion):
    with patch.object(sincronizador, "todos_los_tickers", return_value=["GGAL"]), \
         patch("app.config.ADR", {}):
        antes = len(pares_a_sincronizar(conexion))
        agregar_extra(conexion, "SOL", "SOL-USD", "cripto")
        assert len(pares_a_sincronizar(conexion)) == antes + 1


def test_el_avance_cuenta_cada_papel_y_cada_paso(conexion):
    vistos = []
    guardar_de_verdad = sincronizador.guardar_descarga

    def guardar(conexion, ticker, temporalidad, velas, ahora):
        # Las descargas corren en paralelo y adelantadas: el avance se mira al
        # guardar, que va en orden y en el hilo del sync
        vistos.append((ticker, sincronizador._progreso))
        return guardar_de_verdad(conexion, ticker, temporalidad, velas, ahora)

    def paso(nombre):
        def correr(conexion):
            vistos.append((nombre, sincronizador._progreso))
            return 7
        return correr

    def por_papel(conexion, al_terminar):
        """Como la reparación: avisa con cada papel que termina."""
        for papel in ("p1", "p2", "p3"):
            vistos.append((papel, sincronizador._progreso))
            al_terminar()
        return 3

    pasos = [
        Paso("Uno", "uno", paso("uno")),
        Paso("Por papel", "por_papel", por_papel, papeles=3),
        Paso("Dos", None, paso("dos")),
    ]
    with patch.object(sincronizador, "todos_los_tickers", return_value=["GGAL", "AAPL"]), \
         patch.object(sincronizador, "TEMPORALIDADES", ["D"]), \
         patch("app.config.ADR", {"GGAL": ("GGAL", 10)}), \
         patch.object(sincronizador, "descargar_velas", return_value=[]), \
         patch.object(sincronizador, "guardar_descarga", guardar), \
         patch.object(sincronizador, "pasos_posteriores", return_value=pasos):
        resumen = ejecutar_sync(conexion)

    # Dos papeles más la serie del ADR, dos pasos sueltos y uno de tres papeles:
    # cada uno suma 1 de 8
    assert [(nombre, p["hechos"], p["etapa"]) for nombre, p in vistos] == [
        ("GGAL", 0, ETAPA_PANEL_LIDER),
        ("GGAL.ADR", 1, ETAPA_PANEL_LIDER),
        ("AAPL", 2, ETAPA_CEDEARS),
        ("uno", 3, "Uno"),
        ("p1", 4, "Por papel"),
        ("p2", 5, "Por papel"),
        ("p3", 6, "Por papel"),
        ("dos", 7, "Dos"),
    ]
    assert {p["total"] for _, p in vistos} == {8}
    assert sincronizador._progreso["hechos"] == 8
    assert resumen["uno"] == 7 and resumen["por_papel"] == 3 and "dos" not in resumen


def test_un_paso_que_avisa_de_menos_queda_contado_entero(conexion):
    """Si cambia la cantidad de papeles en el medio, el total igual cierra en 100%."""
    def avisa_uno(conexion, al_terminar):
        al_terminar()

    with patch.object(sincronizador, "pares_a_sincronizar", return_value=[]), \
         patch.object(
             sincronizador, "pasos_posteriores",
             return_value=[Paso("Corto", None, avisa_uno, papeles=4)],
         ):
        ejecutar_sync(conexion)
    assert sincronizador._progreso == {"hechos": 4, "total": 4, "etapa": "Corto"}


def test_los_pasos_reales_cuentan_sus_papeles(conexion):
    """Suman por papel solo los que tardan por papel (bajar y reparar): el resto,
    retornos incluidos, es un paso. Así el porcentaje sigue al tiempo real."""
    from app.servicios.reparador import tickers_a_reparar

    unidades = {p.etapa: p.unidades for p in sincronizador.pasos_posteriores(conexion)}
    assert unidades["Reparación de huecos"] == len(tickers_a_reparar())
    assert unidades["Retornos"] == 1
    assert unidades["Dólar CCL"] == 1


def test_los_papeles_sin_logo_que_se_actualizan_se_mandan_a_buscar(conexion, tmp_path):
    """El sync no espera la búsqueda: solo dice quiénes se actualizaron."""
    from app.repositorios import logos_pendientes

    logos_pendientes.anotar(conexion, ["YPFD", "PAMP"], "2000-01-01")
    lanzados = []
    with patch.object(sincronizador, "todos_los_tickers", return_value=["GGAL", "YPFD"]), \
         patch.object(sincronizador, "TEMPORALIDADES", ["D"]), \
         patch("app.config.ADR", {}), \
         patch.object(sincronizador, "descargar_velas",
                      lambda ticker, *a, **k: [dict(vela_diaria(LUNES), ticker=ticker)]), \
         patch("app.servicios.logos.CARPETA_LOGOS", tmp_path), \
         patch("app.servicios.logos.buscar_en_background",
               lambda tickers, grupos=None: lanzados.append(tickers)):
        resumen = sincronizar_todo(conexion, AHORA)

    assert lanzados == [["YPFD"]]  # PAMP no se actualizó; GGAL ya tiene logo (no está en la lista)
    assert resumen["logos_buscados"] == 1
