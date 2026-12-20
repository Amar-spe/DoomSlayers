import React, { useEffect, useState, useRef } from 'react'
import {
  LayoutDashboard,
  FlaskConical,
  Network,
  Activity,
  Receipt,
  ShieldCheck,
  History,
  ChartNoAxesCombined,
  Shield,
  LogOut,
  Trash2,
  Plus,
  Play,
  MonitorPlay,
  ArrowRight,
  Workflow,
  Layers,
  CheckCircle2,
  Radio,
  Ticket,
  Package,
  Bike,
  Menu,
  X,
  Search,
} from 'lucide-react'
import { api } from './api'
import { Theme, Mark } from './Identity'
import { Workspace } from './Workspace'
import { Verification } from './Verification'

const nav = [
  ['Overview', LayoutDashboard],
  ['Simulation Lab', FlaskConical],
  ['Live Investigation', Activity],
  ['Services', Layers],
  ['Customer Journeys', Receipt],
  ['Verification', ShieldCheck],
  ['Incident History', History],
  ['Benchmarks', ChartNoAxesCombined],
  ['Security', Shield],
]
const icons = { ticket: Ticket, commerce: Package, food: Bike }
const done = (checks) => checks?.filter((c) => c.completed).length || 0

function Universe({ service, state }) {
  const [node, focus] = useState(null)
  const stages = service?.workflows[0]?.stageIds || []
  const index = stages.indexOf(node)
  const ops = state?.operations || []
  return (
    <article className="universe">
      <div className="row">
        <h2>
          <Network /> Service Universe
        </h2>
        <small>{service?.displayName}</small>
      </div>
      <p>Select a stage to inspect its dependencies.</p>
      <div className="map">
        {stages.map((stage, i) => {
          const count = ops.filter((o) => o.effects > i).length
          const active =
            state?.decision?.command.target?.componentId ===
            service.components[i]?.componentId
          return (
            <React.Fragment key={stage}>
              {i > 0 && <div className="pipe" />}
              <button
                aria-pressed={node === stage}
                className={
                  'node ' +
                  (count === ops.length && count ? 'ok' : active ? 'warn' : '')
                }
                onClick={() => focus(stage)}
              >
                {i === 0 ? (
                  <Workflow />
                ) : i === stages.length - 1 ? (
                  <Receipt />
                ) : (
                  <Layers />
                )}
                <b>{stage.replaceAll('-', ' ')}</b>
                <span>
                  {ops.length
                    ? count + ' / ' + ops.length + ' effects'
                    : 'Unmeasured'}
                </span>
              </button>
            </React.Fragment>
          )
        })}
      </div>
      <div className="caption">
        {index >= 0
          ? node +
            ' · ' +
            (service.workflows[0].dependencies[node]?.join(', ') ||
              'Entry point') +
            ' → ' +
            (stages[index + 1] || 'Customer view')
          : state?.runId
            ? 'Tick ' + state.tick + ' · ' + state.status
            : 'Preview · Start a simulation to observe traffic'}
      </div>
    </article>
  )
}

function Timeline({ state }) {
  return (
    <article>
      <h2>
        <Radio /> Phoenix Intelligence
      </h2>
      <p>{state?.decision?.reason || 'Waiting for diagnostic evidence.'}</p>
      <div className="timeline">
        {state?.events?.map((e) => (
          <details key={e.seq}>
            <summary>
              <b>{e.kind}</b>
              <small>#{e.seq}</small>
            </summary>
            <code>{e.detail}</code>
          </details>
        ))}
      </div>
      {state?.decision && (
        <details>
          <summary>Evidence references</summary>
          {state.decision.evidenceIds.map((id) => (
            <p key={id}>
              <code>{id}</code>
            </p>
          ))}
        </details>
      )}
    </article>
  )
}

export function Dashboard({
  user,
  services = [],
  state,
  status,
  feedback,
  submit,
  busy,
  buttons,
  choose,
  refreshServices,
}) {
  const [page, go] = useState('Overview'),
    [modal, open] = useState(''),
    [menu, toggle] = useState(false),
    [demo, present] = useState(false)
  const [bench, load] = useState(null)
  const [target, setTarget] = useState(null)
  const [removing, setRemoving] = useState(false)
  const [removeError, setRemoveError] = useState('')
  const [notice, setNotice] = useState('')
  const dialog = useRef()
  async function removeService() {
    if (!target || removing) return
    setRemoving(true)
    setRemoveError('')
    try {
      await api('services/' + encodeURIComponent(target.serviceId) + '/remove', {})
      setNotice(target.displayName + ' removed from this room.')
      open('')
      refreshServices()
    } catch (error) {
      setRemoveError(error.status === 409
        ? 'This service has an active simulation. Wait for it to finish, then try again.'
        : error.status === 404 ? 'This service is no longer available.' : error.message)
    } finally {
      setRemoving(false)
    }
  }
  const run = state?.runId
  useEffect(() => {
    if (!run) present(false)
  }, [run])
  const current =
    services.find((s) => s.serviceId === state?.serviceId) || state?.runService || services[0]
  const verification = state?.verification
  const proofLabel = state?.externalMode === 'LIVE'
    ? ({
        VERIFIED: 'Olostep verified',
        INCOMPLETE: 'Olostep proof incomplete',
      }[verification?.externalStatus] ?? 'Olostep selected')
    : 'Local verification'
  const runs = state?.runs || []
  const incident = runs.filter((r) =>
    [
      'DETECTED',
      'VERIFYING',
      'WATCHING',
      'AWAITING_APPROVAL',
      'RECOVERING',
      'INVESTIGATING',
    ].includes(r.status),
  )
  const select = (id) => {
    choose(id)
    jump('Overview')
  }
  function jump(name) {
    setNotice('')
    go(name)
    toggle(false)
    open('')
    window.scrollTo(0, 0)
  }
  useEffect(() => {
    function key(e) {
      if ((e.ctrlKey || e.metaKey) && e.key === 'k') {
        e.preventDefault()
        open('Navigate')
      }
      if (e.key === 'Escape') {
        present(false)
        toggle(false)
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [])
  useEffect(() => {
    if (modal) dialog.current?.showModal()
    else dialog.current?.close()
  }, [modal])
  useEffect(() => {
    if (page === 'Benchmarks')
      api('benchmarks')
        .then(load)
        .catch(() => load(null))
  }, [page])
  const runPicker = runs.length ? (
    <select
      aria-label="Select run"
      value={run || ''}
      onChange={(e) => select(e.target.value)}
    >
      {runs.map((r) => (
        <option key={r.id} value={r.id}>
          {services.find((s) => s.serviceId === r.service)?.displayName ||
            r.displayName || r.service}{' '}
          · {r.id.slice(0, 6)}
        </option>
      ))}
    </select>
  ) : (
    <small>Isolated sandbox</small>
  )
  const controls = (
    <article className="controls">
      <h2>
        <Shield /> Operator controls
      </h2>
      <p>
        {run
          ? 'Selected run · ' + state.mode
          : 'Start a simulation to enable controls.'}{' '}
        SAFE blocks repairs. STOP halts processing for this run.
      </p>
      <form
        key={[run, state?.controlEpoch, state?.approval?.approvalId].join(':')}
        onSubmit={submit}
      >
        {state?.approval?.status === 'PENDING' && (
          <div className="notice">
            <b>Approval required · {state.decision?.command.name}</b>
            <p>
              {state.decision?.reason} · Expires{' '}
              {new Date(state.approval.expires * 1000).toLocaleTimeString()}
            </p>
          </div>
        )}
        <input
          type="password"
          name="credential"
          required
          disabled={!run || busy}
          autoComplete="off"
          placeholder="Operator credential"
          aria-label="Operator credential"
        />
        {state?.approval?.status === 'PENDING' && buttons(['APPROVE', 'DENY'])}
        {buttons(['NORMAL', 'SAFE', 'STOP'])}
      </form>
      {feedback && <p role="status">{feedback}</p>}
    </article>
  )
  const actions = (
    <div className="actions">
      <button onClick={() => open('Register service')}>
        <Plus />
        Register service
      </button>
      <button
        disabled={!services.length}
        className="primary"
        onClick={() => open('Start simulation')}
      >
        <Play />
        Start simulation
      </button>
      <a href="/v6" className="labLink">Live concert sandbox →</a>
      <a href="/v5" className="labLink">Ticket recovery lab →</a>
    </div>
  )
  const workspace = (mode) => (
    <Workspace
      providers={user.providers}
      mode={mode}
      services={services}
      state={state}
      select={select}
      registered={() => {
        refreshServices()
        jump('Services')
      }}
    />
  )
  const timeline = <Timeline state={state} />
  const universe = <Universe key={run} state={state} service={current} />
  const blank = (
    <article>
      <h2>No selected run</h2>
      <p>Start a simulation or choose a previous run to view its evidence.</p>
      {actions}
    </article>
  )
  if (demo)
    return (
      <main className="presentation">
        <header>
          <strong>
            <Mark /> Live demonstration
          </strong>
          {runPicker}
          <button onClick={() => present(false)}>
            <X /> Exit presentation
          </button>
        </header>
        <div className="steps">
          {['Detect', 'Investigate', 'Authorize', 'Recover', 'Verify'].map(
            (s, i) => (
              <span
                key={s}
                className={
                  state?.status === 'RESOLVED' ||
                  [
                    !!state?.events?.some((e) => e.kind === 'detected'),
                    !!state?.decision,
                    !!state?.approval ||
                      !!state?.events?.some((e) => e.kind === 'repaired'),
                    !!state?.events?.some((e) => e.kind === 'repaired'),
                    !!verification?.fresh.length,
                  ][i]
                    ? 'lit'
                    : ''
                }
              >
                {i + 1}. {s}
              </span>
            ),
          )}
        </div>
        <div className="showcase">
          <article>
            <h2>Customer view</h2>
            <p>{current?.displayName}</p>
            {state?.operations?.map((o) => (
              <div className="row" key={o.operationId}>
                {o.operationId.slice(0, 7)}
                <b>{o.projection ? 'Delivered' : 'Pending'}</b>
              </div>
            ))}
          </article>
          {universe}
          {timeline}
        </div>
        {verification && <Verification state={state} />}{' '}
        {state?.approval && controls}
      </main>
    )
  return (
    <div className={'shell ' + (menu ? 'expanded' : '')}>
      <aside>
        <strong>
          <Mark /> Phoenix AI
        </strong>
        {nav.map(([name, Icon], i) => (
          <React.Fragment key={name}>
            {(i === 0 || i === 5) && (
              <small>{i ? 'Intelligence' : 'Workspace'}</small>
            )}
            <button
              className={page === name ? 'selected' : ''}
              onClick={() => jump(name)}
            >
              <Icon />
              {name}
            </button>
          </React.Fragment>
        ))}
        <form onSubmit={submit}>
          <small>{user.method || 'Guest'} · {state?.externalMode === 'LIVE' ? 'Olostep' : 'Local verification'}</small>
          <button value="logout">
            <LogOut /> Sign out
          </button>
        </form>
      </aside>
      <main className="console">
        <header>
          <button
            className="mobile"
            onClick={() => toggle(!menu)}
            aria-label="Menu"
          >
            <Menu />
          </button>
          {runPicker}
          <div className="actions">
            <button className="icon search" aria-label="Navigate" title="Navigate" onClick={() => open('Navigate')}>
              <Search />
            </button>
            <Theme />
          </div>
        </header>
        <div className="content">
          <div className="heading">
            <div>
              <small>
                <i />
                {status}{status === 'Connected' && run ? ' · ' + proofLabel : ''}
              </small>
              <h1>
                {page === 'Overview'
                  ? 'Good ' +
                    (new Date().getHours() < 12
                      ? 'morning'
                      : new Date().getHours() < 18
                        ? 'afternoon'
                        : 'evening') +
                    '.'
                  : page}
              </h1>
              {page === 'Overview' && (
                <p>Here’s what’s happening across your services.</p>
              )}
            </div>
            {actions}
          </div>
          {state?.approval && page !== 'Security' && controls}
          {page === 'Overview' && (
            <div className="metrics">
              {[
                [
                  Layers,
                  'Services',
                  services.length,
                  'Registered in this room',
                ],
                [
                  Activity,
                  'Active incidents',
                  incident.length,
                  incident.length
                    ? 'Under investigation'
                    : 'No active incident',
                ],
                [
                  CheckCircle2,
                  'Recoveries',
                  runs.filter((r) => r.status === 'RESOLVED').length,
                  'Resolved in recent runs',
                ],
                [
                  ShieldCheck,
                  'Verification',
                  verification
                    ? done(verification.original) +
                      done(verification.fresh) +
                      ' / ' +
                      (verification.original.length + 3)
                    : '—',
                  'Original requests and 3 new checks',
                ],
              ].map(([Icon, label, value, sub]) => (
                <article key={label}>
                  <h3>
                    <Icon />
                    {label}
                  </h3>
                  <strong>{state ? value : '—'}</strong>
                  <p>{sub}</p>
                </article>
              ))}
            </div>
          )}
          {['Overview', 'Live Investigation'].includes(page) && (
            <>
              <div className="split">
                {universe}
                {timeline}
              </div>
              {run && (
                <article className="result">
                  <div className="row">
                    <h2>{state.status}</h2>
                    {page === 'Live Investigation' && (
                      <button onClick={() => present(true)}>
                        <MonitorPlay /> Present run
                      </button>
                    )}
                  </div>
                  {verification && <Verification state={state} />}
                  <button onClick={() => jump('Customer Journeys')}>
                    Inspect customer journey <ArrowRight />
                  </button>
                </article>
              )}
            </>
          )}
          {page === 'Services' && notice && <p role="status">{notice}</p>}
          {page === 'Services' && (
            <div className="cards">
              {services.map((s) => {
                const Icon = icons[s.serviceId] || Workflow
                return (
                  <article key={s.serviceId}>
                    <Icon />
                    <h2>{s.displayName}</h2>
                    <p>{s.workflows[0].stageIds.join(' → ')}</p>
                    <div className="serviceFooter">
                      <small>{runs.find((r) => r.service === s.serviceId)?.status || 'Unmeasured'}</small>
                      {s.removable && (
                        <button className="danger" aria-label={'Remove ' + s.displayName}
                          onClick={() => {
                            setTarget(s)
                            setRemoveError('')
                            setNotice('')
                            open('Remove service')
                          }}>
                          <Trash2 /> Remove
                        </button>
                      )}
                    </div>
                  </article>
                )
              })}
            </div>
          )}
          {page === 'Simulation Lab' && workspace('Start simulation')}
          {page === 'Customer Journeys' &&
            (run ? workspace('customer') : blank)}
          {page === 'Verification' &&
            (run ? (
              <article>
                <Verification state={state} />
                {workspace('customer')}
              </article>
            ) : (
              blank
            ))}
          {page === 'Incident History' &&
            (runs.length ? (
              <article>
                {runs.map((r) => (
                  <button
                    className="row history"
                    key={r.id}
                    onClick={() => select(r.id)}
                  >
                    {r.displayName || r.service} · {r.id.slice(0, 8)}
                    <b>{r.status}</b>
                    <ArrowRight />
                  </button>
                ))}
              </article>
            ) : (
              blank
            ))}
          {page === 'Security' && (
            <>
              {controls}
              <article>
                <h2>Audit integrity</h2>
                <p>
                  {state?.auditValid === true
                    ? 'Verified'
                    : state?.auditValid === false
                      ? 'Failed'
                      : 'Unmeasured'}
                </p>
              </article>
            </>
          )}
          {page === 'Benchmarks' && (
            <article>
              <h2>Recovery vs restart</h2>
              {bench && Object.keys(bench).length ? (
                <pre>{JSON.stringify(bench, null, 2)}</pre>
              ) : (
                <p>No measured trials in this room.</p>
              )}
            </article>
          )}
        </div>
      </main>
      <dialog ref={dialog} aria-label={modal} onCancel={e => removing ? e.preventDefault() : open('')}>
        <div className="row">
          <h2>{modal}</h2>
          <button aria-label="Close" disabled={removing} onClick={() => open('')}>
            <X />
          </button>
        </div>
        {modal === 'Remove service' ? (
          <>
            <p>Remove <b>{target.displayName}</b> from this room? Past runs and reports will stay available. To start new runs, register the service again.</p>
            {removeError && <p role="alert">{removeError}</p>}
            <div className="actions">
              <button disabled={removing} onClick={() => open('')}>Cancel</button>
              <button className="danger" disabled={removing} onClick={removeService}>
                <Trash2 /> {removing ? 'Removing…' : 'Remove service'}
              </button>
            </div>
          </>
        ) : modal === 'Navigate'
          ? nav.map(([name, Icon]) => (
              <button className="history" key={name} onClick={() => jump(name)}>
                <Icon />
                {name}
              </button>
            ))
          : modal && workspace(modal)}
      </dialog>
    </div>
  )
}
