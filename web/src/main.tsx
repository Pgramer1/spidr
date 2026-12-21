import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { HashRouter } from 'react-router-dom'
import App from './App'
import { makeSource } from './data'
import { StreamProvider } from './data/stream'
import './index.css'

const queryClient = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } })
const source = makeSource()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <StreamProvider source={source}>
        <HashRouter>
          <App />
        </HashRouter>
      </StreamProvider>
    </QueryClientProvider>
  </StrictMode>,
)
