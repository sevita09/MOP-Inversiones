"""Configuración central: universo de tickers, temporalidades y EMAs."""

from typing import Optional

PANEL_LIDER = [
    "ALUA", "BMA", "BYMA", "CEPU", "COME", "CRES", "EDN", "GGAL", "LOMA",
    "MIRG", "PAMP", "SUPV", "TECO2", "TGNO4", "TGSU2", "TRAN", "TXAR",
    "VALO", "YPFD",
]

PANEL_GENERAL = [
    "AGRO", "AUSO", "BHIP", "BPAT", "CARC", "CELU", "CECO2", "CTIO",
    "DGCU2", "FERR", "HAVA", "INVJ", "IRSA", "LEDE", "LONG", "METR",
    "MOLA", "MOLI", "MORI", "OEST", "SAMI",
]

# CEDEARs: subyacentes del exterior (cotizan en su moneda de origen, sin conversión).
# Validados contra Yahoo Finance. Algunos usan un símbolo distinto allá: ver
# YAHOO_OVERRIDE en servicios/descarga.py (DISN→DIS, BRKB→BRK-B, PETR3→.SA, etc.).
CEDEARS = [
    "AAPL", "MU", "SPY", "VIST", "MSFT", "MSTR", "KO", "NVDA", "QQQ", "MELI",
    "ORCL", "NU", "META", "AMD", "SNDK", "SPCX", "V", "RKLB", "IBIT", "GOOGL",
    "AMZN", "TSLA", "GLD", "IREN", "INTC", "NOW", "BRKB", "IBM", "NBIS", "KEEL",
    "HUT", "EWZ", "ASTS", "PLTR", "MCD", "GLOB", "NFLX", "PBR", "AVGO", "MA",
    "COIN", "TSM", "BABA", "CRM", "WFC", "SATL", "XLV", "LAR", "SMH", "RGTI",
    "JPM", "WMT", "EEM", "QCOM", "STNE", "XLF", "XP", "SLV", "ADBE", "PAGS",
    "XLE", "CRWV", "ASML", "COPX", "GPRK", "VST", "AMAT", "GLW", "ARCO", "RSP",
    "ETHA", "JNJ", "DIA", "IVV", "UBER", "UNH", "RACE", "ACWI", "PFE", "LLY",
    "NKE", "PANW", "RIOT", "XLP", "SPCE", "AXP", "ALAB", "MRVL", "PEP", "ANF",
    "RBLX", "B", "VEA", "CEG", "CVX", "CAT", "EBAY", "BBD", "HMY",
    "TQQQ", "PG", "HIMS", "MRNA", "SH", "XLU", "BAK", "GDX", "C", "OKLO", "VZ",
    "UPST", "NIO", "MO", "IVE", "ABT", "ACN", "ANET", "UL", "AMX", "URA", "BA",
    "PAAS", "BB", "LMT", "FXI", "O", "UGP", "CIBR", "TRIP", "ROKU", "CSCO",
    "FSLR", "TEN", "LRCX", "TEAM", "IWM", "TM", "TWLO", "BIDU", "XLK",
    "EWY", "T", "SPOT", "VIG", "AAL", "ONDS", "JD", "VALE", "HOOD",
    "GT", "RTX", "ARM", "KMB", "DISN",
]

# Índices de la rueda local: cotizan en ARS, igual que los papeles BYMA, y por
# eso también se pueden ver en USD vía CCL (el "Merval en dólares").
# ticker propio -> símbolo de Yahoo Finance. El MERVAL es el MSCI Merval desde el
# 19/10/2026 (el ^MERV se dio de baja): el empalme está en servicios/merval.py
INDICES_LOCALES = {"MERVAL": "^768692-ARS-STRD"}

# ADR de GGAL en NYSE: solo se usa para calcular la tasa CCL, no se muestra en la UI
TICKER_CCL_BASE = "GGALD"

# GGAL con liquidación en dólares en BYMA (GGALD.BA): contra GGAL en pesos da el
# MEP, el dólar que se consigue sin sacar la plata del país. Tampoco se muestra.
TICKER_MEP_BASE = "GGALDBA"
SIMBOLO_MEP_BASE = "GGALD.BA"

# Tickers sintéticos de dólar (se generan en v0.5)
TICKERS_DOLAR = ["DOLARCCL", "DOLARMEP", "DOLAROF"]

# Acciones locales que además cotizan en el exterior como ADR.
# byma -> (símbolo del ADR en Yahoo, acciones locales por cada ADR).
# En USD estas se muestran con el precio real del ADR (no la acción ÷ CCL).
# Ratios de hoy. Si Yahoo informa un split de la acción o del ADR, el ratio se
# corrige solo (`servicios/adr.py`); estos quedan como punto de partida.
# YPFD pasó de 1 a 10 con su split local 10:1 del 3/8/2026.
ADR = {
    "GGAL": ("GGAL", 10), "YPFD": ("YPF", 10), "BMA": ("BMA", 10),
    "SUPV": ("SUPV", 5), "PAMP": ("PAM", 25), "TGSU2": ("TGS", 5),
    "CEPU": ("CEPU", 10), "EDN": ("EDN", 20), "LOMA": ("LOMA", 5),
    "TECO2": ("TEO", 5), "CRES": ("CRESY", 10), "IRSA": ("IRS", 10),
}
# La serie del ADR se guarda bajo "{byma}.ADR" (el símbolo del ADR suele
# coincidir con el de la acción local, p.ej. SUPV, y chocaría en la base).
SUFIJO_ADR = ".ADR"


def adr_de(ticker: str) -> Optional[dict]:
    """Info del ADR de una acción local: {simbolo, ratio}, o None si no tiene."""
    if ticker in ADR:
        simbolo, ratio = ADR[ticker]
        return {"simbolo": simbolo, "ratio": ratio}
    return None

# Temporalidades: H = hora, D = día, S = semana, M = mes
# Código yfinance equivalente, solo para la descarga
INTERVALO_YFINANCE = {
    "H": "1h",
    "D": "1d",
    "S": "1wk",
    "M": "1mo",
}

# Cuánta historia se descarga la primera vez (después la base solo apendea)
HISTORIA_POR_TEMPORALIDAD = {
    "H": "2y",
    "D": "10y",
    "S": "10y",
    "M": "10y",
}

TEMPORALIDADES = list(HISTORIA_POR_TEMPORALIDAD)

# La EMA central de la metodología depende de la temporalidad
EMA_POR_TEMPORALIDAD = {
    "D": 200,
    "S": 50,
    "M": 12,
    "H": 200,
}

# La temporalidad horaria queda fuera del motor de bots por diseño
TEMPORALIDADES_BOTS = ["D", "S", "M"]


def periodo_ema_central(temporalidad: str) -> int:
    """Período de la EMA central de la metodología para una temporalidad."""
    return EMA_POR_TEMPORALIDAD[temporalidad]


def tickers_byma() -> list:
    return PANEL_LIDER + PANEL_GENERAL


def tickers_en_pesos() -> list:
    """Lo que cotiza en ARS en la rueda local: papeles BYMA e índices locales.

    Comparten calendario de ruedas y son los que se convierten a USD con el CCL.
    """
    return tickers_byma() + list(INDICES_LOCALES)


def tickers_de_la_rueda_local() -> list:
    """Todo lo que opera en BYMA, sin importar en qué moneda cotiza.

    Comparte calendario de ruedas: GGALD.BA liquida en dólares pero opera acá,
    así que sus feriados son los locales y no los del exterior.
    """
    return tickers_en_pesos() + [TICKER_MEP_BASE]


def todos_los_tickers() -> list:
    return (
        tickers_byma()
        + list(INDICES_LOCALES)
        + CEDEARS
        + [TICKER_CCL_BASE, TICKER_MEP_BASE]
    )
