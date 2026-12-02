/** La fecha de hoy acá (AAAA-MM-DD). `toISOString` da la de UTC: a partir de
 *  las 21 ya es mañana, y el backend rechaza las fechas futuras. */
export function hoy(): string {
  const ahora = new Date()
  return new Date(ahora.getTime() - ahora.getTimezoneOffset() * 60_000).toISOString().slice(0, 10)
}
