import React, { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api, command } from './api'
import './style.css'
import { Dashboard } from './Dashboard'
import { Login } from './Identity'
import '@fontsource-variable/inter/index.css'
import '@fontsource-variable/space-grotesk/index.css'
import '@fontsource-variable/jetbrains-mono/index.css'
document.documentElement.dataset.theme =
  localStorage.getItem('phoenix-theme') || 'dark'

function Console() {
  const [selected, select] = useState('')
  const [entering, setEntering] = useState(false)
  const [user, setUser] = useState(null)
  const [snapshot, setSnapshot] = useState({})
  const [status, setStatus] = useState('Connecting')
  const [feedback, setFeedback] = useState('')
  const [busy, setBusy] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const { state, control, services } = snapshot
  useEffect(() => {
    let active = true,
      timer,
      delay = 2800
    async function poll() {
      try {
        if (!user) {
          const session = await api('session')
          if (active) setUser(session)
          return
        }
        const [state, catalog] = await Promise.all([
          api(
            selected ? 'state?runId=' + encodeURIComponent(selected) : 'state',
          ),
          api('services'),
        ])
        const control = state
        if (!active) return
        const services = Array.isArray(catalog) ? catalog : catalog.services
        if (
          !Array.isArray(services) ||
          !['NORMAL', 'SAFE', 'STOP'].includes(control.mode)
        )
          throw Error('Incomplete snapshot')
        setSnapshot({ state, control, services })
        setStatus('Connected')
        delay = 2800
      } catch (e) {
        if (!active) return
        setSnapshot({})
        setStatus(e.status ? e.message : 'Connection unavailable')
        if (e.status === 401) {
          select('')
          setUser(null)
          return
        }
        delay = Math.min(30000, delay * 2)
      }
      if (active) timer = setTimeout(poll, delay)
    }
    poll()
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [user, refresh, selected])

  async function submit(event) {
    event.preventDefault()
    const form = event.currentTarget
    const mode = event.nativeEvent.submitter?.value || 'session'
    const presenterId = new FormData(form).get('presenterId')
    const credential = new FormData(form).get('credential')
    if (
      mode === 'STOP' &&
      !window.confirm('Stop processing for this selected run?')
    )
      return
    form.reset()
    if (busy) return
    setBusy(true)
    setFeedback('')
    try {
      if (mode === 'session' || mode === 'guest') {
        const session = await api(
            'session',
            mode === 'session' ? { presenterId, credential } : {},
          )
        setEntering(!matchMedia('(prefers-reduced-motion: reduce)').matches)
        setUser(session)
      } else if (mode === 'logout') {
        await api('logout', {})
        select('')
        setUser(null)
      } else {
        const action = command(mode, state, control)
        if (!action || !credential)
          throw Error('Review current state and enter the operator credential.')
        if (action.path === 'control')
          Object.assign(action.body, {
            requestKey: crypto.randomUUID(),
            runId: state.runId,
          })
        await api(action.path, { ...action.body, credential })
        setFeedback('Request received. Checking current state.')
      }
    } catch (e) {
      setFeedback(
        e.status
          ? e.message
          : 'Request unconfirmed. Review current state before retrying.',
      )
    } finally {
      setBusy(false)
      setSnapshot({})
      setRefresh((n) => n + 1)
    }
  }
  useEffect(() => {
    if (!entering) return
    const finish = window.setTimeout(() => setEntering(false), 1250)
    return () => window.clearTimeout(finish)
  }, [entering])

  const buttons = (modes) =>
    modes.map((m) => (
      <button
        key={m}
        value={m}
        disabled={busy || !state?.runId || !command(m, state, control)}
      >
        {m}
      </button>
    ))

  return <>
    {user && <div className={entering ? "console-arriving" : undefined} inert={entering}>
      <Dashboard {...{ user, services, state, status, feedback, busy, submit, buttons }}
        refreshServices={() => setRefresh(n => n + 1)}
        choose={id=>{select(id);setRefresh(n=>n+1)}}/>
    </div>}
    {(!user || entering) && <div key="login" className={entering ? "leaving-login" : undefined}
      inert={entering} aria-hidden={entering || undefined}
      onAnimationEnd={event=>{
        if(event.target===event.currentTarget && event.animationName==="lift-screen") setEntering(false)
      }}>
      <Login {...{feedback,status,submit}} busy={busy || entering} departing={entering}/>
    </div>}
  </>
}
createRoot(document.getElementById('root')).render(<Console />)
