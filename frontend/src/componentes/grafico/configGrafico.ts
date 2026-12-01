import { ColorType } from 'lightweight-charts'
import type {
  AreaSeriesPartialOptions,
  CandlestickData,
  CandlestickSeriesPartialOptions,
  DeepPartial,
  ChartOptions,
  LineSeriesPartialOptions,
  UTCTimestamp,
} from 'lightweight-charts'
import type { Vela } from '../../api/tipos'

// Paleta del tema oscuro (consistente con index.css)
export const COLORES = {
  fondo: '#0d1117',
  texto: '#8b949e',
  grilla: '#1c2128',
  borde: '#30363d',
  verde: '#3fb950',
  rojo: '#f85149',
  azul: '#388bfd',
} as const

export const OPCIONES_GRAFICO: DeepPartial<ChartOptions> = {
  layout: {
    background: { type: ColorType.Solid, color: COLORES.fondo },
    textColor: COLORES.texto,
    fontFamily: 'system-ui, -apple-system, sans-serif',
    attributionLogo: false,
  },
  grid: {
    vertLines: { color: COLORES.grilla },
    horzLines: { color: COLORES.grilla },
  },
  // minimumWidth fija el ancho del eje de precios para que el panel de precio y
  // los osciladores queden alineados verticalmente (mismo margen derecho)
  rightPriceScale: { borderColor: COLORES.borde, minimumWidth: 70 },
  timeScale: { borderColor: COLORES.borde, timeVisible: true },
  crosshair: { mode: 0 },
}

// Velas interpoladas: el reparador estimó una rueda que no llegó. Se dibujan con
// el mismo color pero tenues, para que no se confundan con precios reales
const VERDE_TENUE = 'rgba(63, 185, 80, 0.3)'
const ROJO_TENUE = 'rgba(248, 81, 73, 0.3)'

export function datoVela(vela: Vela): CandlestickData {
  const dato: CandlestickData = {
    time: vela.ts as UTCTimestamp,
    open: vela.apertura,
    high: vela.maximo,
    low: vela.minimo,
    close: vela.cierre,
  }
  if (!vela.es_faltante) return dato
  const color = vela.cierre >= vela.apertura ? VERDE_TENUE : ROJO_TENUE
  return { ...dato, color, borderColor: color, wickColor: color }
}

export const OPCIONES_VELAS: CandlestickSeriesPartialOptions = {
  upColor: COLORES.verde,
  downColor: COLORES.rojo,
  borderUpColor: COLORES.verde,
  borderDownColor: COLORES.rojo,
  wickUpColor: COLORES.verde,
  wickDownColor: COLORES.rojo,
}

export const OPCIONES_LINEA: LineSeriesPartialOptions = {
  color: COLORES.azul,
  lineWidth: 2,
}

export const OPCIONES_AREA: AreaSeriesPartialOptions = {
  lineColor: COLORES.azul,
  topColor: 'rgba(56, 139, 253, 0.4)',
  bottomColor: 'rgba(56, 139, 253, 0.02)',
  lineWidth: 2,
}

// EMA central de la metodología (dorada) y bandas σ (azules, más tenues cuanto
// más lejos de la media: ±1σ la más marcada, ±3σ la más sutil)
export const COLOR_EMA_CENTRAL = '#e3b341'
export const COLORES_BANDAS: Record<1 | 2 | 3, string> = {
  1: 'rgba(56, 139, 253, 0.55)',
  2: 'rgba(56, 139, 253, 0.38)',
  3: 'rgba(56, 139, 253, 0.22)',
}

// Colores semitransparentes del histograma de volumen
export const VOLUMEN_VERDE = 'rgba(63, 185, 80, 0.45)'
export const VOLUMEN_ROJO = 'rgba(248, 81, 73, 0.45)'

// El volumen ocupa el 18% inferior del panel, sin escala visible propia
export const MARGENES_VOLUMEN = { top: 0.82, bottom: 0 }
