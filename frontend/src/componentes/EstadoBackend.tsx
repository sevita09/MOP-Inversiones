import { useState } from 'react'
import { usarEstadoBackend } from '../hooks/usarEstadoBackend'
import { actualizarAhora, usarEstadoSync } from '../hooks/usarEstadoSync'
import { usarVersion } from '../hooks/usarVersion'
import './EstadoBackend.css'

function formatearMomento(iso: string): string {
  return new Date(iso).toLocaleString('es-AR', {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

/** Estado en el header: versión + punto de conexión + última actualización + botón Actualizar. */
function EstadoBackend() {
  const conexion = usarEstadoBackend()
  const { version } = usarVersion()
  const { enCurso, ultimaSync, porcentaje, etapa } = usarEstadoSync()
  const [pidiendo, setPidiendo] = useState(false)

  const actualizar = () => {
    setPidiendo(true)
    actualizarAhora()
      .catch(() => {
        // Backend caído: el punto rojo ya lo dice, no hay nada más que mostrar
      })
      .finally(() => setPidiendo(false))
  }

  if (conexion === 'sin_conexion') {
    return (
      <span className="estado-backend estado-sin_conexion">
        <span className="punto" />
        Backend no conectado
      </span>
    )
  }

  return (
    <span className={`estado-backend estado-${conexion}`}>
      {version && <span className="version-app">v{version}</span>}
      <span className="punto" title={conexion === 'conectado' ? 'Backend conectado' : 'Verificando…'} />
      {!enCurso && ultimaSync && (
        <span className="ultima-sync" title="Última actualización de datos">
          Últ. act.: {formatearMomento(ultimaSync)}
        </span>
      )}
      <button
        className={`boton-actualizar${enCurso ? ' girando' : ''}`}
        onClick={actualizar}
        disabled={enCurso || pidiendo}
        title={
          enCurso
            ? `Actualizando${etapa ? `: ${etapa}` : '…'}`
            : 'Bajar los precios de todos los papeles y buscar una versión nueva'
        }
      >
        <span className="icono-actualizar" aria-hidden="true">↻</span>
        {enCurso ? (
          <>
            Actualizando <span className="porcentaje-actualizar">{porcentaje}%</span>
          </>
        ) : (
          'Actualizar'
        )}
      </button>
    </span>
  )
}

export default EstadoBackend
