import { obtenerEstadoLogos } from '../api/cliente'
import { EVENTO_DATOS } from '../hooks/usarEstadoSync'

/** Avisa cuando llega el logo de un papel que no lo tenía.
 *
 * La lista pide los logos apenas abre la app, mientras el backend todavía los
 * está bajando: los que no estaban dan 404 y el papel quedaba con sus
 * iniciales toda la sesión. Cada logo que falla se anota acá; mientras el
 * backend busca, se le pregunta cada 3 segundos qué consiguió, y además después
 * de cada sync (que puede mandar a buscar otros). Sin logos esperando no se
 * consulta nada.
 */

const CADA = 3000

const esperando = new Map<string, Set<() => void>>()
let consultando = false
let proxima: ReturnType<typeof setTimeout> | null = null

function revisar(): void {
  if (consultando || proxima !== null || esperando.size === 0) return
  consultando = true
  obtenerEstadoLogos()
    .then(({ buscando, conseguidos }) => {
      for (const ticker of conseguidos) {
        const avisos = esperando.get(ticker)
        if (!avisos) continue
        esperando.delete(ticker)
        avisos.forEach((avisar) => avisar())
      }
      if (buscando && esperando.size > 0) {
        proxima = setTimeout(() => {
          proxima = null
          revisar()
        }, CADA)
      }
    })
    .catch(() => {
      /* backend caído: se vuelve a mirar con el próximo sync */
    })
    .finally(() => {
      consultando = false
    })
}

window.addEventListener(EVENTO_DATOS, revisar)

/** Espera el logo de `ticker`; `avisar` corre cuando el backend lo consigue.
 *  Devuelve con qué dejar de esperarlo (al desmontar o cambiar de papel). */
export function esperarLogo(ticker: string, avisar: () => void): () => void {
  const avisos = esperando.get(ticker) ?? new Set()
  avisos.add(avisar)
  esperando.set(ticker, avisos)
  revisar()
  return () => {
    avisos.delete(avisar)
    if (avisos.size === 0 && esperando.get(ticker) === avisos) esperando.delete(ticker)
  }
}
