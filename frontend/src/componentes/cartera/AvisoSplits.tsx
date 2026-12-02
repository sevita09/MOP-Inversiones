import { useEffect, useState } from 'react'
import {
  descartarSplitPropuesto,
  motivoDelError,
  obtenerSplitsPropuestos,
  registrarSplitPropuesto,
} from '../../api/cliente'
import type { SplitPropuesto } from '../../api/tipos'
import LogoTicker from '../LogoTicker'
import './AvisoSplits.css'

interface Props {
  alCambiar: () => void // para refrescar las tenencias
}

function fecha(texto: string): string {
  const [anio, mes, dia] = texto.split('-')
  return `${dia}/${mes}/${anio.slice(2)}`
}

/** 10 → "10:1"; 0,333 → "1:3"; un ajuste que no es un split redondo → "×0,888". */
function textoRatio(ratio: number): string {
  if (ratio >= 1 && Number.isInteger(ratio)) return `${ratio}:1`
  const inverso = 1 / ratio
  if (ratio < 1 && Math.abs(inverso - Math.round(inverso)) < 0.01) return `1:${Math.round(inverso)}`
  return `×${ratio.toLocaleString('es-AR', { maximumFractionDigits: 3 })}`
}

/** Splits que informó Yahoo sobre papeles con operaciones de antes. No se
 *  aplican solos: solo vos sabés si ya cargaste esas operaciones en la escala
 *  nueva. Registrarlo es lo mismo que cargarlo a mano en el panel de splits. */
function AvisoSplits({ alCambiar }: Props) {
  const [propuestos, setPropuestos] = useState<SplitPropuesto[]>([])
  const [ocupado, setOcupado] = useState<number | null>(null)
  const [rechazo, setRechazo] = useState<{ id: number; texto: string } | null>(null)

  const cargar = () => {
    obtenerSplitsPropuestos()
      .then(setPropuestos)
      .catch(() => setPropuestos([]))
  }

  useEffect(cargar, [])

  const resolver = async (id: number, accion: 'registrar' | 'descartar') => {
    setOcupado(id)
    setRechazo(null)
    try {
      if (accion === 'registrar') {
        await registrarSplitPropuesto(id)
        alCambiar()
      } else {
        await descartarSplitPropuesto(id)
      }
    } catch (error) {
      // Un split inverso puede dejar sin papeles a una venta de después
      setRechazo({ id, texto: motivoDelError(error, 'No se pudo resolver el split') })
    } finally {
      setOcupado(null)
      cargar()
    }
  }

  if (propuestos.length === 0) return null

  return (
    <ul className="aviso-splits">
      {propuestos.map((propuesto) => (
        <li key={propuesto.id}>
          <LogoTicker ticker={propuesto.ticker} tamano={18} />
          <span className="texto-aviso-split">
            Yahoo informó un split <strong>{textoRatio(propuesto.ratio)}</strong> de{' '}
            <strong>{propuesto.ticker}</strong> el {fecha(propuesto.fecha)}, y tenés operaciones
            de antes. Registrarlo ajusta su cantidad y su precio sin cambiar el costo.
            {rechazo?.id === propuesto.id && (
              <span className="rechazo-aviso-split">{rechazo.texto}</span>
            )}
          </span>
          <button
            type="button"
            className="registrar-aviso-split"
            disabled={ocupado === propuesto.id}
            onClick={() => void resolver(propuesto.id, 'registrar')}
          >
            Registrar split
          </button>
          <button
            type="button"
            className="descartar-aviso-split"
            data-tooltip="Ya cargué esas operaciones en la escala nueva"
            disabled={ocupado === propuesto.id}
            onClick={() => void resolver(propuesto.id, 'descartar')}
          >
            Descartar
          </button>
        </li>
      ))}
    </ul>
  )
}

export default AvisoSplits
