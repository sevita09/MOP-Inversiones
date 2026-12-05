import type { IChartApi, LogicalRange } from 'lightweight-charts'

/** Mantiene varios gráficos con el mismo rango visible (mismo zoom y desplazamiento).
 *
 * lightweight-charts no aplica `setVisibleLogicalRange` en el momento: lo deja
 * para el próximo cuadro y recién ahí avisa del cambio. Por eso, a un gráfico al
 * que se le fija un rango se lo deja callado hasta el cuadro siguiente: ese aviso
 * es el eco de lo que se le pidió y no se reenvía a los demás. Antes, un
 * oscilador que recibía sus datos tarde le devolvía al precio el rango del papel
 * anterior y pisaba el encuadre inicial.
 */
export interface SincronizadorTiempo {
  registrar(chart: IChartApi): () => void
  /** Vuelca datos nuevos en un gráfico y lo deja en el rango que comparten todos. */
  volcar(chart: IChartApi, fn: () => void): void
  /** Lleva todos los gráficos a un rango: el encuadre inicial de un papel. */
  encuadrar(rango: LogicalRange): void
}

export function crearSincronizadorTiempo(): SincronizadorTiempo {
  const charts = new Set<IChartApi>()
  // Cuántos cambios propios tiene pendientes cada gráfico
  const pendientes = new Map<IChartApi, number>()
  // El rango compartido: el último que movió el usuario o el del encuadre
  let compartido: LogicalRange | null = null

  /** Corre `accion` sobre el gráfico sin que sus avisos lleguen a los demás
   * hasta el cuadro siguiente, cuando la librería ya aplicó el cambio. */
  function callado(chart: IChartApi, accion: () => void) {
    pendientes.set(chart, (pendientes.get(chart) ?? 0) + 1)
    accion()
    // Se pide después que la librería: corre cuando ese cuadro ya se dibujó
    requestAnimationFrame(() => {
      const quedan = (pendientes.get(chart) ?? 1) - 1
      if (quedan > 0) pendientes.set(chart, quedan)
      else pendientes.delete(chart)
    })
  }

  function registrar(chart: IChartApi): () => void {
    const alCambiar = (rango: LogicalRange | null) => {
      if (rango == null || pendientes.has(chart)) return
      // Lo movió el usuario (o un botón de período): lo siguen los demás
      compartido = rango
      for (const otro of charts) {
        if (otro !== chart) callado(otro, () => otro.timeScale().setVisibleLogicalRange(rango))
      }
    }
    chart.timeScale().subscribeVisibleLogicalRangeChange(alCambiar)
    charts.add(chart)

    return () => {
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(alCambiar)
      charts.delete(chart)
      pendientes.delete(chart)
    }
  }

  function volcar(chart: IChartApi, fn: () => void) {
    const rango = compartido
    // Sin rango todavía, el primero que tiene datos marca el de los demás
    if (!rango) {
      fn()
      return
    }
    callado(chart, () => {
      fn()
      chart.timeScale().setVisibleLogicalRange(rango)
    })
  }

  function encuadrar(rango: LogicalRange) {
    compartido = rango
    for (const chart of charts) {
      callado(chart, () => chart.timeScale().setVisibleLogicalRange(rango))
    }
  }

  return { registrar, volcar, encuadrar }
}
