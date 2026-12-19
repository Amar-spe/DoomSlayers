import React, {useEffect, useState} from 'react'
import {createRoot} from 'react-dom/client'
import {api, command} from './api'
import './style.css'
import {Workspace} from './Workspace'

function Console() {
  const [selected, select] = useState('')
  const [user, setUser] = useState(null)
  const [snapshot, setSnapshot] = useState({})
  const [status, setStatus] = useState('Connecting')
  const [feedback, setFeedback] = useState('')
  const [busy, setBusy] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const {state, control, services} = snapshot
  useEffect(() => {
    let active = true, timer, delay = 2500
    async function poll() {
      try {
        if (!user) {
          const session = await api('session')
          if (active) setUser(session)
          return
        }
        const [state, catalog] = await Promise.all([api(selected ? 'state?runId=' + encodeURIComponent(selected) : 'state'), api('services')])
        const control = state
        if (!active) return
        const services = Array.isArray(catalog) ? catalog : catalog.services
        if (!Array.isArray(services) || !['NORMAL','SAFE','STOP'].includes(control.mode))
          throw Error('Incomplete snapshot')
        setSnapshot({state, control, services})
        setStatus('Connected')
        delay = 2500
      } catch (e) {
        if (!active) return
        setSnapshot({})
        setStatus(e.status ? e.message : 'Connection unavailable')
        if (e.status === 401) { select(''); setUser(null); return }
        delay = Math.min(30000, delay * 2)
      }
      if (active) timer = setTimeout(poll, delay)
    }
    poll()
    return () => {active = false; clearTimeout(timer)}
  }, [user, refresh, selected])

  async function submit(event) {
    event.preventDefault()
    const form = event.currentTarget
    const mode = event.nativeEvent.submitter.value
    const credential = new FormData(form).get('credential')
    form.reset()
    if (busy) return
    setBusy(true)
    setFeedback('')
    try {
      if (mode === 'session') {
        setUser(await api('session', credential ? {credential} : {}))
      } else if (mode === 'logout') {
        await api('logout', {})
        select(''); setUser(null)
      } else {
        const action = command(mode, state, control)
        if (!action || !credential) throw Error('Review current state and enter the operator credential.')
        if (action.path === 'control') Object.assign(action.body, {requestKey:crypto.randomUUID(), runId:state.runId})
        await api(action.path, {...action.body, credential})
        setFeedback('Request received. Checking current state.')
      }
    } catch (e) {
      setFeedback(e.status ? e.message : 'Request unconfirmed. Review current state before retrying.')
    } finally {
      setBusy(false)
      setSnapshot({})
      setRefresh(n => n + 1)
    }
  }
  const buttons = modes => modes.map(m => <button key={m} value={m}
    disabled={busy || !state?.runId || !command(m, state, control)}>{m}</button>)
  return <main>
    <header><strong><i/> Phoenix AI</strong><span>Simulation console</span>
      {user && <form onSubmit={submit}><button disabled={busy} value="logout">Sign out</button></form>}
    </header>
    <section><small>Operations / Overview</small><h1>Service recovery</h1>
      <div role="status">{status}{user && ' · ' + (user.presenter ? 'Presenter' : 'Guest')}</div>
      {feedback && <p role="alert">{feedback}</p>}
    </section>
    {!user ? <article><h2>Open a simulation room</h2>
      <p>Leave the field blank for a guest session. Live providers are disabled.</p>
      <form onSubmit={submit}><input name="credential" type="password" autoComplete="off"
        aria-label="Presenter credential" placeholder="Presenter credential (optional)"/>
        <button disabled={busy} value="session">Open room</button></form></article> :
    <div className="grid">

      <article><small>01 / Registry</small><h2>Services</h2>
        {services?.map(s => <div className="row" key={s.serviceId}>
          {s.displayName || s.serviceId}<b>{state?.runs?.find(r => r.service === s.serviceId)?.status || 'UNKNOWN'}</b></div>)}
        {!services?.length && <p>{services ? 'No registered services.' : 'Waiting for the simulation engine.'}</p>}
      </article>
      <article><small>02 / Investigation</small><h2>{state?.status || 'No run data'}</h2>
        <p>{state?.serviceId || 'No service selected'}</p>
        <div className="row">Planner<b>{state?.plannerMode || 'Unknown'}</b></div>
        <div className="row">Verification<b>{state?.verification?.status || 'Unmeasured'}</b></div>
      </article>
      <article className="wide"><small>03 / Operator</small><h2>Recovery controls</h2>
        <p>Selected run only · Current mode: {control?.mode || 'Unknown'}. SAFE blocks new repairs. STOP halts automated work.</p>
        <form key={[state?.runId,control?.controlEpoch,state?.approval?.approvalId].join(':')} onSubmit={submit}>
          <input type="password" name="credential" autoComplete="off" required disabled={!control || busy}
            placeholder="Operator credential" aria-label="Operator credential"/>
          {buttons(['NORMAL','SAFE','STOP'])}
          {state?.approval?.status === 'PENDING' && <div className="wide">
            <p>Review {state.decision?.command.name} for {state.serviceId} · {state.decision?.reason} · Expires {new Date(state.approval.expires * 1000).toLocaleTimeString()}</p>
            {buttons(['APPROVE','DENY'])}</div>}
        </form>
      </article>
      <Workspace services={services} state={state} select={id => {setSnapshot({}); select(id)}}/>
    </div>}
  </main>
}
createRoot(document.getElementById('root')).render(<Console/>)
