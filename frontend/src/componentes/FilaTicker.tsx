import LogoTicker from './LogoTicker'
import type { Precio } from '../api/tipos'

interface Props {
  simbolo: string
  precio: Precio | undefined
  activo: boolean
  favorito: boolean
  alElegir: (simbolo: string) => void
  alAlternarFavorito: (simbolo: string) => void
}

function formatearVariacion(pct: number): string {
  return `${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%`
}

function diaCorto(fecha: string): string {
  // 'AAAA-MM-DD' sin pasar por Date: evita el corrimiento de zona horaria
  const [anio, mes, dia] = fecha.split('-')
  return `${dia}/${mes}/${anio.slice(2)}`
}

function FilaTicker({ simbolo, precio, activo, favorito, alElegir, alAlternarFavorito }: Props) {
  const variacion = precio && precio.variacion_pct !== null ? precio.variacion_pct : null
  // Una serie que Yahoo dejó de dar: su última variación no es la de hoy
  const sinDatosDesde = precio?.sin_datos_desde ?? null

  return (
    <div className={`fila-ticker${activo ? ' activo' : ''}`}>
      <button
        type="button"
        className={`estrella${favorito ? ' marcada' : ''}`}
        title={favorito ? 'Quitar de favoritos' : 'Agregar a favoritos'}
        onClick={() => alAlternarFavorito(simbolo)}
      >
        {favorito ? '★' : '☆'}
      </button>
      <button type="button" className="fila-seleccion" onClick={() => alElegir(simbolo)}>
        <LogoTicker ticker={simbolo} tamano={18} />
        <span className="ticker-simbolo">{simbolo}</span>
        {sinDatosDesde !== null ? (
          <span
            className="ticker-variacion sin-datos"
            title={`Sin datos desde el ${diaCorto(sinDatosDesde)}: Yahoo dejó de dar esta serie`}
          >
            sin datos
          </span>
        ) : variacion !== null && (
          <span className={`ticker-variacion ${variacion >= 0 ? 'var-verde' : 'var-roja'}`}>
            {formatearVariacion(variacion)}
          </span>
        )}
      </button>
    </div>
  )
}

export default FilaTicker
