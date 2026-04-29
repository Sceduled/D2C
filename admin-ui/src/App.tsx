import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import Layout from '@/components/Layout'
import Login from '@/pages/Login'
import Dashboard from '@/pages/Dashboard'
import Sequences from '@/pages/Sequences'
import Conversations from '@/pages/Conversations'
import CRM from '@/pages/CRM'
import Customers from '@/pages/Customers'
import Queue from '@/pages/Queue'

const qc = new QueryClient({
  defaultOptions: { queries: { retry: 1, staleTime: 10_000 } },
})

export default function App() {
  return (
    <QueryClientProvider client={qc}>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route element={<Layout />}>
            <Route index element={<Navigate to="/dashboard" replace />} />
            <Route path="/dashboard" element={<Dashboard />} />
            <Route path="/sequences" element={<Sequences />} />
            <Route path="/conversations" element={<Conversations />} />
            <Route path="/crm" element={<CRM />} />
            <Route path="/customers" element={<Customers />} />
            <Route path="/queue" element={<Queue />} />
          </Route>
          <Route path="*" element={<Navigate to="/dashboard" replace />} />
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  )
}
