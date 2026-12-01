import { useEffect, useState } from 'react'
import { obtenerActualizacion } from '../api/cliente'
import { EVENTO_ACTUALIZAR, proximoIntervaloMs } from './usarEstadoSync'
import type { EstadoActualizacion } from '../api/tipos'

export function usarActualizacion(): EstadoActualizacion | null {
  const [estado, setEstado] = useState<EstadoActualizacion | null>(null)

  useEffect(() => {
    let activo = true

    const consultar = (forzar = false) => {
      obtenerActualizacion(forzar)
        .then((respuesta) => {
          if (activo) setEstado(respuesta)
        })
        .catch(() => {
          // Sin red o backend caído: simplemente no se muestra el aviso
        })
    }

    let timer: ReturnType<typeof setTimeout>
    const programar = () => {
      timer = setTimeout(() => {
        consultar()
        programar()
      }, proximoIntervaloMs())
    }

    // Botón Actualizar: preguntarle a GitHub ya, salteando el caché del backend
    const alActualizar = () => consultar(true)

    // Se re-chequea con la app abierta: si sale una versión nueva, la pill aparece sola
    consultar()
    programar()
    window.addEventListener(EVENTO_ACTUALIZAR, alActualizar)
    return () => {
      activo = false
      clearTimeout(timer)
      window.removeEventListener(EVENTO_ACTUALIZAR, alActualizar)
    }
  }, [])

  return estado
}
