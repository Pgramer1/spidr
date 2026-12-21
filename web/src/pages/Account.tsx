import { useParams } from 'react-router-dom'
import { NeighborhoodGraph } from '../components/Neighborhood'
import { Card } from '../components/ui'

export function Account() {
  const account = decodeURIComponent(useParams().account ?? '')
  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">
        Account <span className="font-mono">{account}</span>
      </h1>
      <Card title="2-hop neighbourhood in the current window">
        <NeighborhoodGraph account={account} />
      </Card>
    </div>
  )
}
