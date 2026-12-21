import { useContext } from 'react'
import { StreamCtx, type StreamState } from './context'

export function useStream(): StreamState {
  const s = useContext(StreamCtx)
  if (!s) throw new Error('useStream outside StreamProvider')
  return s
}
