import React, { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'

function Console() {
  const [status, setStatus] = useState('Checking API...')
  useEffect(() => {
    fetch('/api/health').then(async response => {
      if (!response.ok) throw Error()
      const data = await response.json()
      if (data.contractVersion !== '4.0') throw Error()
      setStatus('API v4 connected / Engine ' + data.engine)
    }).catch(() => setStatus('API unavailable'))
  }, [])
  return <main><h1>Phoenix AI</h1><p role="status">{status}</p></main>
}

createRoot(document.getElementById('root')).render(<Console />)
