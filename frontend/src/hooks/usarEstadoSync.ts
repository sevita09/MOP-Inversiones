import { useEffect, useRef, useState } from 'react'
import { lanzarSync, obtenerEstadoSync, type ProgresoSync } from '../api/cliente'

// Se dispara cuando el backend terminó una sincronización nueva: los hooks de
// datos (velas, precios, indicadores) lo escuchan y se refrescan solos.
export const EVENTO_DATOS = 'mop:datos-actualizados'

// Se dispara al tocar el botón Actualizar, con el sync forzado ya lanzado: el
// estado del sync y el chequeo de versión consultan en el momento, sin
// esperar su próximo turno.
export const EVENTO_ACTUALIZAR = 'mop:actualizar-ahora'

// Con un sync en curso se mira cada segundo: el botón muestra el porcentaje
const UN_SEG = 1000
// Cuánto queda a la vista "Actualizando 100%" al terminar, antes de volver a "Actualizar"
const MOSTRAR_EL_100 = 1000
const QUINCE_MIN = 15 * 60 * 1000
const UNA_HORA = 60 * 60 * 1000

/** Misma regla que el backend: rueda = lunes a viernes de 9 a 18, hora argentina. */
export function enRueda(): boolean {
  const partes = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/Argentina/Buenos_Aires',
    weekday: 'short',
    hour: 'numeric',
    hour12: false,
  }).formatToParts(new Date())
  const dia = partes.find((p) => p.type === 'weekday')?.value ?? ''
  const hora = Number(partes.find((p) => p.type === 'hour')?.value ?? '0')
  return !['Sat', 'Sun'].includes(dia) && hora >= 9 && hora < 18
}

/** Cadencia de consultas al backend: 15 min en rueda, 1 hora fuera. */
export function proximoIntervaloMs(): number {
  return enRueda() ? QUINCE_MIN : UNA_HORA
}

/** Botón Actualizar: sync forzado (H y D aunque estén vigentes) y versión nueva
 *  sin caché. Si el backend no responde, no avisa a nadie: no se lanzó nada. */
export async function actualizarAhora(): Promise<void> {
  await lanzarSync(true)
  window.dispatchEvent(new Event(EVENTO_ACTUALIZAR))
}

/** Porcentaje entero hacia abajo: el 100% aparece recién con todo hecho. */
export function porcentajeDe(progreso: ProgresoSync | null): number {
  if (!progreso || progreso.total <= 0) return 0
  return Math.floor((progreso.hechos * 100) / progreso.total)
}

export interface EstadoSync {
  enCurso: boolean
  ultimaSync: string | null
  porcentaje: number // del sync en curso; 0 sin sync
  etapa: string | null // qué grupo de papeles o qué paso está corriendo
}

const EN_REPOSO: EstadoSync = { enCurso: false, ultimaSync: null, porcentaje: 0, etapa: null }

/** Consulta el estado del sync (15 min en rueda, 1 h fuera; cada segundo mientras
 *  corre) y avisa cuando hay datos nuevos. */
export function usarEstadoSync(): EstadoSync {
  const [estado, setEstado] = useState<EstadoSync>(EN_REPOSO)
  const previa = useRef<string | null>(null)
  const enCursoRef = useRef(false)
  const etapaPrevia = useRef<string | null>(null)

  useEffect(() => {
    let activo = true
    let timer: ReturnType<typeof setTimeout>
    // Cada consulta lleva su número: si el botón Actualizar arranca una nueva
    // con otra en vuelo, la vieja se descarta y no deja un segundo ciclo andando
    let ronda = 0

    const consultar = () => {
      const esta = ++ronda
      obtenerEstadoSync()
        .then(({ en_curso, progreso, ultima_sync }) => {
          if (!activo || esta !== ronda) return
          const etapa = en_curso ? (progreso?.etapa ?? null) : null
          // Datos nuevos: cuando el sync pasa de etapa (lo seguido va primero y
          // se ve enseguida), cuando termina, o si corrió uno entre dos consultas.
          // Mirando cada segundo, avisar con cada cambio de la última sync
          // refrescaría la app entera sin parar
          const pasoDeEtapa =
            etapa !== null && etapaPrevia.current !== null && etapa !== etapaPrevia.current
          const termino = !en_curso && enCursoRef.current
          const corrioEntreConsultas =
            !en_curso &&
            previa.current !== null &&
            ultima_sync !== null &&
            ultima_sync !== previa.current
          if (pasoDeEtapa || termino || corrioEntreConsultas) {
            window.dispatchEvent(new Event(EVENTO_DATOS))
          }
          enCursoRef.current = en_curso
          etapaPrevia.current = etapa
          if (!en_curso) previa.current = ultima_sync
          if (termino) {
            // Los últimos pasos tardan menos que una consulta: sin esto, el botón
            // pasaba de un porcentaje intermedio a "Actualizar" y el final no se veía
            setEstado({ enCurso: true, ultimaSync: ultima_sync, porcentaje: 100, etapa: null })
            timer = setTimeout(() => {
              if (!activo || esta !== ronda) return
              setEstado({ enCurso: false, ultimaSync: ultima_sync, porcentaje: 0, etapa: null })
              timer = setTimeout(consultar, proximoIntervaloMs())
            }, MOSTRAR_EL_100)
            return
          }
          setEstado({
            enCurso: en_curso,
            ultimaSync: ultima_sync,
            porcentaje: en_curso ? porcentajeDe(progreso) : 0,
            etapa,
          })
          // Con un sync en curso, mirar cada segundo hasta verlo terminar;
          // en reposo rige la cadencia de la rueda
          timer = setTimeout(consultar, en_curso ? UN_SEG : proximoIntervaloMs())
        })
        .catch(() => {
          if (!activo || esta !== ronda) return
          // La consulta puede fallar justo durante un sync (SQLite escribiendo):
          // si estábamos esperando que termine, reintentar enseguida — si no,
          // el porcentaje del botón queda congelado
          timer = setTimeout(consultar, enCursoRef.current ? UN_SEG : proximoIntervaloMs())
        })
    }

    const alActualizar = () => {
      // El sync ya está lanzado: mostrarlo enseguida (en 0%) y mirar cada segundo
      enCursoRef.current = true
      setEstado((previo) => ({ ...previo, enCurso: true, porcentaje: 0, etapa: null }))
      clearTimeout(timer)
      consultar()
    }

    consultar()
    window.addEventListener(EVENTO_ACTUALIZAR, alActualizar)
    return () => {
      activo = false
      clearTimeout(timer)
      window.removeEventListener(EVENTO_ACTUALIZAR, alActualizar)
    }
  }, [])

  return estado
}

/** Contador que se incrementa con cada sincronización nueva del backend.
 *  Sumarlo a las dependencias de un efecto lo re-ejecuta con datos frescos. */
export function usarRefrescoDatos(): number {
  const [refresco, setRefresco] = useState(0)

  useEffect(() => {
    const alActualizarse = () => setRefresco((previo) => previo + 1)
    window.addEventListener(EVENTO_DATOS, alActualizarse)
    return () => window.removeEventListener(EVENTO_DATOS, alActualizarse)
  }, [])

  return refresco
}
