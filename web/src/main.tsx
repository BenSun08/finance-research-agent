import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Provider } from '@radix-ui/react-tooltip'
import App from './App'
import './style.css'

const client = new QueryClient({
  defaultOptions: {
    queries: { networkMode: 'always', retry: false, refetchOnWindowFocus: false, refetchOnReconnect: false },
    mutations: { retry: false },
  },
})

createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={client}>
    <Provider delayDuration={300}>
      <App />
    </Provider>
  </QueryClientProvider>,
)
