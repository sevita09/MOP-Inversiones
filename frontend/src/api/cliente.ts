import type {
  BacktestRapidoPeticion,
  Bot,
  BotNuevo,
  Categoria,
  EstadoOptimizacion,
  MetricaOptimizacion,
  ParametroOptimizacion,
  ResultadoBacktest,
  Plantilla,
  PlantillaNueva,
  PresetRiesgo,
  ReglasBot,
  RiesgoBot,
  RespuestaSenales,
  Comisiones,
  Captura,
  EscenariosDeVenta,
  Estacionalidad,
  CorrelacionPar,
  MatrizCorrelacion,
  VentaCerrada,
  VistaEstacional,
  Realizado,
  Rendimiento,
  WhatIf,
  TasaVigente,
  TipoOperacion,
  LotesDeTicker,
  OperacionesDeTicker,
  Split,
  SplitPropuesto,
  SplitNuevo,
  Tenencias,
  Transaccion,
  TransaccionNueva,
  RespuestaPreview,
  TemporalidadBot,
  EstadoActualizacion,
  InfoAdr,
  Moneda,
  Paneles,
  Precios,
  RespuestaDolar,
  RespuestaIndicadores,
  RespuestaVelas,
  Temporalidad,
} from './tipos'

// En desarrollo (Vite, puerto 5173) la API vive en el 8001 — puerto propio del
// modo web, para no chocar con la app instalada (8000) ni con MOP Dev (8100).
// Compilado, el backend sirve el frontend desde el mismo origen.
const URL_BASE = import.meta.env.DEV ? 'http://localhost:8001' : ''

export async function obtenerJson<T>(ruta: string): Promise<T> {
  const respuesta = await fetch(`${URL_BASE}${ruta}`)
  if (!respuesta.ok) {
    throw new Error(`Error ${respuesta.status} en ${ruta}`)
  }
  return respuesta.json() as Promise<T>
}

export function obtenerVelas(
  ticker: string,
  temporalidad: Temporalidad,
  moneda: Moneda,
): Promise<RespuestaVelas> {
  const parametros = new URLSearchParams({ ticker, temporalidad, moneda })
  return obtenerJson<RespuestaVelas>(`/api/velas?${parametros}`)
}

export function obtenerDolar(): Promise<RespuestaDolar> {
  return obtenerJson<RespuestaDolar>('/api/dolar')
}

export function obtenerAdr(ticker: string): Promise<{ adr: InfoAdr | null }> {
  return obtenerJson<{ adr: InfoAdr | null }>(`/api/adr?ticker=${ticker}`)
}

/** `forzar` saltea el caché de 15 minutos del backend (botón Actualizar). */
export function obtenerActualizacion(forzar = false): Promise<EstadoActualizacion> {
  return obtenerJson<EstadoActualizacion>(`/api/actualizacion${forzar ? '?forzar=true' : ''}`)
}

export function obtenerVersion(): Promise<{ version: string; canal: string }> {
  return obtenerJson<{ version: string; canal: string }>('/api/version')
}

/** Avance del sync en curso: papeles bajados y pasos corridos sobre el total. */
export interface ProgresoSync {
  hechos: number
  total: number
  etapa: string | null
}

export interface EstadoSyncApi {
  en_curso: boolean
  progreso: ProgresoSync | null // null sin sync o mientras arranca
  ultima_sync: string | null
}

export function obtenerEstadoSync(): Promise<EstadoSyncApi> {
  return obtenerJson<EstadoSyncApi>('/api/sync')
}

/** `forzar` baja H y D aunque estén vigentes (botón Actualizar). */
export function lanzarSync(forzar = false): Promise<{ estado: 'iniciado' | 'ya_en_curso' }> {
  return fetchJson<{ estado: 'iniciado' | 'ya_en_curso' }>(
    `/api/sync${forzar ? '?forzar=true' : ''}`,
    { method: 'POST' },
  )
}

export function instalarActualizacion(): Promise<{ instalando: string }> {
  return fetchJson<{ instalando: string }>('/api/actualizacion/instalar', { method: 'POST' })
}

export function obtenerIndicadores(
  ticker: string,
  temporalidad: Temporalidad,
  moneda: Moneda,
  incluir: string,
  params = '',
): Promise<RespuestaIndicadores> {
  const parametros = new URLSearchParams({ ticker, temporalidad, moneda, incluir })
  if (params) parametros.set('params', params)
  return obtenerJson<RespuestaIndicadores>(`/api/indicadores?${parametros}`)
}

/** `reintento`: otra URL para el mismo logo, así un 404 anterior no queda en caché */
export function urlLogo(ticker: string, reintento = false): string {
  return `${URL_BASE}/api/logo/${ticker}${reintento ? '?reintento=1' : ''}`
}

export interface EstadoLogos {
  buscando: boolean
  conseguidos: string[]
}

export function obtenerEstadoLogos(): Promise<EstadoLogos> {
  return obtenerJson<EstadoLogos>('/api/logos/estado')
}

export function obtenerTickers(): Promise<Paneles> {
  return obtenerJson<Paneles>('/api/tickers')
}

export function obtenerPrecios(moneda: Moneda): Promise<Precios> {
  return obtenerJson<Precios>(`/api/precios?moneda=${moneda}`)
}

// --- Dibujos ---

export interface Dibujo {
  id: number
  ticker: string
  tipo: string
  datos: Record<string, unknown>
}

export function obtenerDibujos(ticker: string): Promise<Dibujo[]> {
  return obtenerJson<Dibujo[]>(`/api/dibujos?ticker=${ticker}`)
}

/** Error de la API con el motivo que dio el backend, si lo dio en palabras. */
export class ErrorApi extends Error {
  readonly estado: number
  readonly detalle: string | null

  constructor(estado: number, ruta: string, detalle: string | null) {
    super(`Error ${estado} en ${ruta}`)
    this.estado = estado
    this.detalle = detalle
  }
}

/** El motivo del rechazo para mostrarlo tal cual ("La venta del…"), o el genérico. */
export function motivoDelError(error: unknown, generico: string): string {
  return error instanceof ErrorApi && error.detalle ? error.detalle : generico
}

async function fetchJson<T>(ruta: string, opciones: RequestInit): Promise<T> {
  const resp = await fetch(`${URL_BASE}${ruta}`, {
    ...opciones,
    headers: { 'Content-Type': 'application/json', ...opciones.headers },
  })
  if (!resp.ok) {
    // Las validaciones de pydantic mandan una lista: solo sirve el texto del router
    const cuerpo = (await resp.json().catch(() => null)) as { detail?: unknown } | null
    const detalle = typeof cuerpo?.detail === 'string' ? cuerpo.detail : null
    throw new ErrorApi(resp.status, ruta, detalle)
  }
  return resp.json() as Promise<T>
}

export function crearDibujo(ticker: string, tipo: string, datos: Record<string, unknown>): Promise<Dibujo> {
  return fetchJson<Dibujo>('/api/dibujos', {
    method: 'POST',
    body: JSON.stringify({ ticker, tipo, datos }),
  })
}

export function actualizarDibujo(id: number, datos: Record<string, unknown>): Promise<void> {
  return fetchJson('/api/dibujos/' + id, {
    method: 'PUT',
    body: JSON.stringify({ datos }),
  })
}

export function eliminarDibujo(id: number): Promise<void> {
  return fetchJson('/api/dibujos/' + id, { method: 'DELETE' })
}

// --- Categorías propias y favoritos ---

export function obtenerCategorias(): Promise<Categoria[]> {
  return obtenerJson<Categoria[]>('/api/categorias')
}

export function crearCategoria(nombre: string): Promise<Categoria> {
  return fetchJson<Categoria>('/api/categorias', {
    method: 'POST',
    body: JSON.stringify({ nombre }),
  })
}

export function eliminarCategoria(id: number): Promise<void> {
  return fetchJson('/api/categorias/' + id, { method: 'DELETE' })
}

export function agregarTickerACategoria(id: number, ticker: string): Promise<void> {
  return fetchJson('/api/categorias/' + id + '/tickers', {
    method: 'POST',
    body: JSON.stringify({ ticker }),
  })
}

export function quitarTickerDeCategoria(id: number, ticker: string): Promise<void> {
  return fetchJson('/api/categorias/' + id + '/tickers/' + ticker, { method: 'DELETE' })
}

export function agregarTickerNuevo(ticker: string, grupo: string): Promise<{ ticker: string }> {
  return fetchJson<{ ticker: string }>('/api/tickers_extra', {
    method: 'POST',
    body: JSON.stringify({ ticker, grupo }),
  })
}

export function obtenerFavoritos(): Promise<{ tickers: string[] }> {
  return obtenerJson<{ tickers: string[] }>('/api/favoritos')
}

export function guardarFavoritos(tickers: string[]): Promise<{ tickers: string[] }> {
  return fetchJson<{ tickers: string[] }>('/api/favoritos', {
    method: 'PUT',
    body: JSON.stringify({ tickers }),
  })
}

export function marcarFavorito(ticker: string): Promise<{ tickers: string[] }> {
  return fetchJson<{ tickers: string[] }>('/api/favoritos/' + ticker, { method: 'POST' })
}

export function desmarcarFavorito(ticker: string): Promise<{ tickers: string[] }> {
  return fetchJson<{ tickers: string[] }>('/api/favoritos/' + ticker, { method: 'DELETE' })
}

// --- Bots ---

export function obtenerBots(): Promise<Bot[]> {
  return obtenerJson<Bot[]>('/api/bots')
}

export function obtenerBot(id: number): Promise<Bot> {
  return obtenerJson<Bot>('/api/bots/' + id)
}

export function crearBot(datos: BotNuevo): Promise<Bot> {
  return fetchJson<Bot>('/api/bots', { method: 'POST', body: JSON.stringify(datos) })
}

export function editarBot(
  id: number,
  cambios: Partial<BotNuevo> & { activo?: boolean },
): Promise<Bot> {
  return fetchJson<Bot>('/api/bots/' + id, {
    method: 'PUT',
    body: JSON.stringify(cambios),
  })
}

export function eliminarBot(id: number): Promise<void> {
  return fetchJson('/api/bots/' + id, { method: 'DELETE' })
}

export function duplicarBot(id: number): Promise<Bot> {
  return fetchJson<Bot>('/api/bots/' + id + '/duplicar', { method: 'POST' })
}

export function obtenerPlantillas(): Promise<Plantilla[]> {
  return obtenerJson<Plantilla[]>('/api/plantillas')
}

export function crearPlantilla(datos: PlantillaNueva): Promise<Plantilla> {
  return fetchJson<Plantilla>('/api/plantillas', {
    method: 'POST',
    body: JSON.stringify(datos),
  })
}

export function eliminarPlantilla(id: number): Promise<void> {
  return fetchJson('/api/plantillas/' + id, { method: 'DELETE' })
}

// --- Backtest ---

export function obtenerBacktest(
  id: number,
  desde?: number,
  hasta?: number,
): Promise<ResultadoBacktest> {
  const parametros = new URLSearchParams()
  if (desde) parametros.set('desde', String(desde))
  if (hasta) parametros.set('hasta', String(hasta))
  const cola = parametros.toString() ? `?${parametros}` : ''
  return obtenerJson<ResultadoBacktest>(`/api/bots/${id}/backtest${cola}`)
}

export function backtestRapido(datos: BacktestRapidoPeticion): Promise<ResultadoBacktest> {
  return fetchJson<ResultadoBacktest>('/api/bots/backtest_rapido', {
    method: 'POST',
    body: JSON.stringify(datos),
  })
}

// --- Cartera ---

export function obtenerTransacciones(ticker?: string): Promise<Transaccion[]> {
  const cola = ticker ? `?ticker=${ticker}` : ''
  return obtenerJson<Transaccion[]>(`/api/cartera/transacciones${cola}`)
}

export function crearTransaccion(datos: TransaccionNueva): Promise<Transaccion> {
  return fetchJson<Transaccion>('/api/cartera/transacciones', {
    method: 'POST',
    body: JSON.stringify(datos),
  })
}

export function editarTransaccion(
  id: number,
  cambios: Partial<TransaccionNueva>,
): Promise<Transaccion> {
  return fetchJson<Transaccion>('/api/cartera/transacciones/' + id, {
    method: 'PUT',
    body: JSON.stringify(cambios),
  })
}

export function eliminarTransaccion(id: number): Promise<void> {
  return fetchJson('/api/cartera/transacciones/' + id, { method: 'DELETE' })
}

export function obtenerPrecioSugerido(
  ticker: string,
  fecha: string,
): Promise<{ ticker: string; fecha: string; precio: number | null }> {
  const parametros = new URLSearchParams({ ticker, fecha })
  return obtenerJson<{ ticker: string; fecha: string; precio: number | null }>(
    `/api/cartera/precio_sugerido?${parametros}`,
  )
}

export function obtenerLotes(ticker: string, moneda: Moneda): Promise<LotesDeTicker> {
  const parametros = new URLSearchParams({ ticker, moneda })
  return obtenerJson<LotesDeTicker>(`/api/cartera/lotes?${parametros}`)
}

export function obtenerOperacionesGrafico(
  ticker: string,
  moneda: Moneda,
): Promise<OperacionesDeTicker> {
  const parametros = new URLSearchParams({ ticker, moneda })
  return obtenerJson<OperacionesDeTicker>(`/api/cartera/operaciones_grafico?${parametros}`)
}

export function obtenerSplits(ticker?: string): Promise<Split[]> {
  const cola = ticker ? `?ticker=${ticker}` : ''
  return obtenerJson<Split[]>(`/api/cartera/splits${cola}`)
}

export function crearSplit(datos: SplitNuevo): Promise<Split> {
  return fetchJson<Split>('/api/cartera/splits', {
    method: 'POST',
    body: JSON.stringify(datos),
  })
}

export function eliminarSplit(id: number): Promise<void> {
  return fetchJson('/api/cartera/splits/' + id, { method: 'DELETE' })
}

export function obtenerSplitsPropuestos(): Promise<SplitPropuesto[]> {
  return obtenerJson<SplitPropuesto[]>('/api/cartera/splits/propuestos')
}

export function registrarSplitPropuesto(id: number): Promise<Split> {
  return fetchJson<Split>(`/api/cartera/splits/propuestos/${id}/registrar`, { method: 'POST' })
}

export function descartarSplitPropuesto(id: number): Promise<void> {
  return fetchJson(`/api/cartera/splits/propuestos/${id}/descartar`, { method: 'POST' })
}

export function obtenerTenencias(): Promise<Tenencias> {
  return obtenerJson<Tenencias>('/api/cartera/tenencias')
}

export function obtenerRealizado(): Promise<Realizado> {
  return obtenerJson<Realizado>('/api/cartera/realizado')
}

export function obtenerRendimiento(moneda: Moneda, desde?: string): Promise<Rendimiento> {
  const parametros = new URLSearchParams({ moneda })
  if (desde) parametros.set('desde', desde)
  return obtenerJson<Rendimiento>(`/api/cartera/rendimiento?${parametros}`)
}

export function obtenerVentasCerradas(): Promise<{ ventas: VentaCerrada[] }> {
  return obtenerJson<{ ventas: VentaCerrada[] }>('/api/cartera/ventas_cerradas')
}

export function obtenerEscenariosDeVenta(idVenta: number): Promise<EscenariosDeVenta> {
  return obtenerJson<EscenariosDeVenta>(`/api/cartera/escenarios/${idVenta}`)
}

export function obtenerCaptura(): Promise<Captura> {
  return obtenerJson<Captura>('/api/cartera/captura')
}

export function obtenerWhatIf(idVenta: number, fecha: string): Promise<WhatIf> {
  const parametros = new URLSearchParams({ id_venta: String(idVenta), fecha })
  return obtenerJson<WhatIf>(`/api/cartera/whatif?${parametros}`)
}

export function obtenerPapelesEnCartera(): Promise<Record<string, number>> {
  return obtenerJson<Record<string, number>>('/api/cartera/en_cartera')
}

export function obtenerComisiones(): Promise<Comisiones> {
  return obtenerJson<Comisiones>('/api/cartera/comisiones')
}

export function guardarComisiones(datos: Comisiones): Promise<Comisiones> {
  return fetchJson<Comisiones>('/api/cartera/comisiones', {
    method: 'PUT',
    body: JSON.stringify(datos),
  })
}

export function obtenerTasaVigente(
  ticker: string,
  fecha: string,
  tipo: TipoOperacion,
): Promise<TasaVigente> {
  const parametros = new URLSearchParams({ ticker, fecha, tipo })
  return obtenerJson<TasaVigente>(`/api/cartera/tasa_vigente?${parametros}`)
}

// --- Optimizador ---

export function lanzarOptimizacion(
  idBot: number,
  parametros: ParametroOptimizacion[],
  metrica: MetricaOptimizacion,
): Promise<{ lanzada: boolean }> {
  return fetchJson<{ lanzada: boolean }>(`/api/optimizacion/${idBot}`, {
    method: 'POST',
    body: JSON.stringify({ parametros, metrica }),
  })
}

export function obtenerEstadoOptimizacion(): Promise<EstadoOptimizacion> {
  return obtenerJson<EstadoOptimizacion>('/api/optimizacion')
}

// --- Presets de riesgo ---

export function obtenerPresetsRiesgo(): Promise<PresetRiesgo[]> {
  return obtenerJson<PresetRiesgo[]>('/api/riesgo/presets')
}

export function crearPresetRiesgo(nombre: string, riesgo: RiesgoBot): Promise<PresetRiesgo> {
  return fetchJson<PresetRiesgo>('/api/riesgo/presets', {
    method: 'POST',
    body: JSON.stringify({ nombre, riesgo }),
  })
}

export function eliminarPresetRiesgo(id: number): Promise<void> {
  return fetchJson('/api/riesgo/presets/' + id, { method: 'DELETE' })
}

// --- Señales del día ---

export function obtenerSenales(): Promise<RespuestaSenales> {
  return obtenerJson<RespuestaSenales>('/api/senales')
}

export function marcarSenalesVistas(): Promise<{ marcadas: number }> {
  return fetchJson<{ marcadas: number }>('/api/senales/vistas', { method: 'POST' })
}

export function eliminarSenal(id: number): Promise<void> {
  return fetchJson('/api/senales/' + id, { method: 'DELETE' })
}

export function eliminarSenalesVencidas(): Promise<{ eliminadas: number }> {
  return fetchJson<{ eliminadas: number }>('/api/senales/eliminar_vencidas', { method: 'POST' })
}

export function previewBot(
  ticker: string,
  temporalidad: TemporalidadBot,
  moneda: Moneda,
  reglas: ReglasBot,
): Promise<RespuestaPreview> {
  return fetchJson<RespuestaPreview>('/api/bots/preview', {
    method: 'POST',
    body: JSON.stringify({ ticker, temporalidad, moneda, reglas }),
  })
}

// --- Niveles de swing (soporte/resistencia) ---

export interface NivelSwing {
  precio: number
  tipo: 'soporte' | 'resistencia' | 'mixto'
  contactos: number
  origen: Temporalidad
  ultimo_ts: number
}

export function obtenerNivelesSwing(
  ticker: string,
  temporalidad: Temporalidad,
  moneda: Moneda,
): Promise<{ niveles: NivelSwing[] }> {
  const parametros = new URLSearchParams({ ticker, temporalidad, moneda })
  return obtenerJson<{ niveles: NivelSwing[] }>(`/api/niveles_swing?${parametros}`)
}

// --- Análisis transversal ---

export function obtenerEstacionalidad(
  ticker: string,
  moneda: Moneda,
  vista: VistaEstacional,
): Promise<Estacionalidad> {
  const parametros = new URLSearchParams({ ticker, moneda, vista })
  return obtenerJson<Estacionalidad>(`/api/analisis/estacionalidad?${parametros}`)
}

export function obtenerCorrelaciones(
  tickers: string[],
  temporalidad: TemporalidadBot,
  moneda: Moneda,
  desde?: number,
): Promise<MatrizCorrelacion> {
  const parametros = new URLSearchParams({
    tickers: tickers.join(','),
    temporalidad,
    moneda,
  })
  if (desde) parametros.set('desde', String(desde))
  return obtenerJson<MatrizCorrelacion>(`/api/analisis/correlaciones?${parametros}`)
}

export function obtenerCorrelacionPar(
  a: string,
  b: string,
  temporalidad: TemporalidadBot,
  moneda: Moneda,
  ventana: number,
  desde?: number,
): Promise<CorrelacionPar> {
  const parametros = new URLSearchParams({
    a,
    b,
    temporalidad,
    moneda,
    ventana: String(ventana),
  })
  if (desde) parametros.set('desde', String(desde))
  return obtenerJson<CorrelacionPar>(`/api/analisis/correlacion_par?${parametros}`)
}
