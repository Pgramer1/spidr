import cytoscape from 'cytoscape'
import { useEffect, useRef } from 'react'

export interface GNode {
  id: string
  label?: string
  color?: string
  size?: number
  border?: string
}

export interface GEdge {
  id: string
  source: string
  target: string
  color?: string
  width?: number
  label?: string
}

/** A small directed graph (Cytoscape, force layout). Click a node to call onNode. */
export function Graph({
  nodes,
  edges,
  height = 420,
  onNode,
}: {
  nodes: GNode[]
  edges: GEdge[]
  height?: number
  onNode?: (id: string) => void
}) {
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!ref.current) return
    const cy = cytoscape({
      container: ref.current,
      elements: [
        ...nodes.map((n) => ({
          data: { id: n.id, label: n.label ?? '', color: n.color ?? '#94a3b8', size: n.size ?? 18, border: n.border ?? '#fff' },
        })),
        ...edges.map((e) => ({
          data: { id: e.id, source: e.source, target: e.target, color: e.color ?? '#cbd5e1', width: e.width ?? 1.5, label: e.label ?? '' },
        })),
      ],
      style: [
        {
          selector: 'node',
          style: {
            'background-color': 'data(color)',
            width: 'data(size)',
            height: 'data(size)',
            'border-width': 2,
            'border-color': 'data(border)',
            label: 'data(label)',
            'font-size': 9,
            color: '#334155',
            'text-valign': 'bottom',
            'text-margin-y': 3,
          },
        },
        {
          selector: 'edge',
          style: {
            'line-color': 'data(color)',
            'target-arrow-color': 'data(color)',
            'target-arrow-shape': 'triangle',
            'arrow-scale': 0.8,
            width: 'data(width)',
            'curve-style': 'bezier',
            label: 'data(label)',
            'font-size': 8,
            color: '#64748b',
            'text-background-color': '#ffffff',
            'text-background-opacity': 0.85,
            'text-background-padding': '1px',
          },
        },
      ],
      layout: { name: 'cose', animate: false, nodeRepulsion: () => 9000, idealEdgeLength: () => 70 },
      wheelSensitivity: 0.3,
      maxZoom: 1.6, // small rings would otherwise be blown up to fill the box
    })
    if (onNode) cy.on('tap', 'node', (ev) => onNode(ev.target.id() as string))
    return () => cy.destroy()
  }, [nodes, edges, onNode])

  return <div ref={ref} data-testid="graph" className="w-full rounded border border-slate-200 bg-white" style={{ height }} />
}
