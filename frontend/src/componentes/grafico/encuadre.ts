import type { Logical, LogicalRange } from 'lightweight-charts'
import type { Temporalidad, Vela } from '../../api/tipos'

export const SEGUNDOS_POR_MES = 30 * 86400

/** Lo que se ve al abrir el gráfico en cada temporalidad: cuántos meses de
 * historia y cuántos meses de espacio vacío a la derecha de la última vela. */
export const ENCUADRE_INICIAL: Record<Temporalidad, { meses: number; margenMeses: number }> = {
  H: { meses: 3, margenMeses: 0.66 },
  D: { meses: 12, margenMeses: 2 },
  S: { meses: 12, margenMeses: 1.5 },
  M: { meses: 60, margenMeses: 12 },
}

/** Rango lógico (índices de vela) del encuadre inicial.
 *
 * A la derecha de la última vela no hay fechas, así que el espacio vacío se
 * mide en velas: los meses de margen se pasan a velas con la densidad del
 * tramo visible. Así sale bien en cualquier mercado (6 horarias por rueda en
 * BYMA, 7 en NYSE, 24 en cripto; 5 diarias por semana o 7 en cripto). */
export function rangoInicial(velas: Vela[], temporalidad: Temporalidad): LogicalRange | null {
  if (velas.length < 2) return null
  const { meses, margenMeses } = ENCUADRE_INICIAL[temporalidad]
  const ultima = velas.length - 1
  const hasta = velas[ultima].ts
  const desdeTs = hasta - meses * SEGUNDOS_POR_MES
  const desde = Math.max(0, velas.findIndex((vela) => vela.ts >= desdeTs))
  const segundos = hasta - velas[desde].ts
  const velasPorSegundo = segundos > 0 ? (ultima - desde) / segundos : 0
  const margen = velasPorSegundo * margenMeses * SEGUNDOS_POR_MES
  return { from: desde as Logical, to: (ultima + margen) as Logical }
}
