import React, { useState } from 'react'
import { api } from './api'

export function Workspace({ services, state, select, mode, registered, providers }) {
  const [message, setMessage] = useState('')
  const [saving, setSaving] = useState(false)
  const [id, setId] = useState('')
  const service = services?.find((s) => s.serviceId === id) || services?.[0]
  const current = services?.find((s) => s.serviceId === state?.serviceId) || state?.runService
  if (!service) return <p>Waiting for the service catalog...</p>
  async function submit(event) {
    event.preventDefault()
    const form = event.currentTarget
    const data = Object.fromEntries(new FormData(form))
    const requestKey = crypto.randomUUID()
    setSaving(true)
    setMessage('')
    try {
      if (form.name === 'register') {
        const result = await api('services', {
          ...data,
          requestKey,
          config: { workflowLabel: data.displayName },
        })
        registered()
        setMessage('Service registered. Catalog updates on the next refresh.')
      } else if (form.name === 'start') {
        const result = await api('start', {
          ...data,
          requestKey,
          serviceId: service.serviceId,
          workflowId: service.workflows[0].workflowId,
          plannerMode: data.plannerMode || 'FIXTURE',
          externalMode: data.externalMode || 'OFF',
        })
        select(result.runId)
        setMessage('Simulation started')
      } else {
        const result = await api('operations', {
          requestKey,
          serviceId: state.serviceId,
          runId: state.runId,
          expectedRevision: state.revision,
          workflowId: state.workflowId,
          input: data,
        })
        setMessage('Accepted ' + result.operationId)
      }
    } catch (e) {
      setMessage(
        e.status ? e.message : 'Request unconfirmed. Refresh before retrying.',
      )
    } finally {
      setSaving(false)
    }
  }
  if (mode === 'Start simulation')
    return (
      <article className="wide">
        <small>Simulation / Synthetic workflows</small>
        <h2>Start an incident</h2>
        <form name="start" onSubmit={submit}>
          <select
            aria-label="Service"
            value={service.serviceId}
            onChange={(e) => setId(e.target.value)}
          >
            {services.map((s) => (
              <option key={s.serviceId} value={s.serviceId}>
                {s.displayName}
              </option>
            ))}
          </select>
          <select
            name="scenarioId"
            aria-label="Scenario"
            defaultValue="queueBlocked"
          >
            {Object.entries({
              queueBlocked: 'Blocked queue',
              workerStopped: 'Stopped worker',
              restrictedRepair: 'Repair requiring approval',
              staleProjection: 'Outdated customer view',
              normal: 'Normal operation',
              delayed: 'Delayed processing',
              blind: 'Hidden fault',
            }).map(([value, label]) => (
              <option key={value} value={value}>{label}</option>
            ))}
          </select>
          {providers?.gemini && <label>Planner
            <select aria-label="Planner" name="plannerMode" defaultValue="FIXTURE">
              <option value="FIXTURE">Offline planner</option>
              <option value="LLM">Gemini · live</option>
            </select>
          </label>}
          {providers?.olostep && <label>Verification
            <select aria-label="Verification" name="externalMode" defaultValue="OFF">
              <option value="OFF">Local only</option>
              <option value="LIVE">Require Olostep proof</option>
            </select>
          </label>}
          {providers && (providers.gemini || providers.olostep) &&
            <p>Live options use provider credits. Missing required proof prevents resolution.</p>}
          <button disabled={saving}>Start run</button>
        </form>
        <p>{service.workflows[0].stageIds.join(' → ')}</p>
        <p role="status">{message}</p>
      </article>
    )
  if (mode === 'Register service')
    return (
      <article>
        <p>Register a custom service using a trusted workflow.</p>
        <form name="register" onSubmit={submit}>
          <input
            name="displayName"
            placeholder="Service name"
            aria-label="Service name"
            maxLength="80"
            required
          />
          <select name="templateId" aria-label="Workflow template">
            <option>asynchronous-processing</option>
            <option>transaction-pipeline</option>
          </select>
          <button disabled={saving}>Register</button>
        </form>
        <p role="status">{message}</p>
      </article>
    )
  return (
    <>
      <p role="status">{message}</p>
      {state?.runId && (
        <>
          <article className="wide">
            <small>Selected run / tick {state.tick}</small>
            <h2>{current?.displayName}</h2>
            <select
              aria-label="Select run"
              value={state.runId}
              onChange={(e) => select(e.target.value)}
            >
              {state.runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.displayName || r.service} · {r.status} · {r.id.slice(0, 8)}
                </option>
              ))}
            </select>
            {state.status === 'HEALTHY' &&
              state.mode === 'NORMAL' &&
              current && (
                <form name="operation" onSubmit={submit}>
                  {current.workflows[0].inputFields.map((field) => (
                    <input
                      key={field}
                      name={field}
                      placeholder={field}
                      required
                      maxLength="80"
                    />
                  ))}
                  <button disabled={saving}>Submit operation</button>
                </form>
              )}
            <h3>Customer results</h3>
            {state.operations.map((op) => (
              <div className="row" key={op.operationId}>
                <span>
                  Accepted · {op.operationId.slice(0, 8)} · {op.effects} effects
                </span>
                <b>
                  {op.projection
                    ? op.projection.ticket ||
                      op.projection.shipment ||
                      op.projection.ref
                    : 'Awaiting delivery'}
                </b>
              </div>
            ))}

            <button
              onClick={() => {
                const link = document.createElement('a')
                link.href = URL.createObjectURL(
                  new Blob([JSON.stringify(state, null, 2)], {
                    type: 'application/json',
                  }),
                )
                link.download = 'phoenix-snapshot.json'
                link.click()
                setTimeout(() => URL.revokeObjectURL(link.href), 1000)
              }}
            >
              Download snapshot
            </button>
          </article>
        </>
      )}
    </>
  )
}
