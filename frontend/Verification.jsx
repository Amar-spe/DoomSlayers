import React from 'react'

function Group({label, checks, expected}) {
  const completed = checks.filter(check => check.completed).length
  return <details>
    <summary>{label} · {completed} / {expected} completed</summary>
    {checks.map(check => <div key={check.operationId} className="row">
      <code>{check.operationId.slice(0, 8)}</code>
      <span>{check.completed ? 'All checks passed' :
        check.invariants.filter(item => !item.passed).map(item => item.invariantId).join(', ')}</span>
    </div>)}
  </details>
}

export function Verification({state}) {
  const result = state.verification
  if (!result) return <p>Independent verification unavailable</p>
  return <section className="verification">
    <h3>Independent verification · {result.status}</h3>
    <Group label="Original operations" checks={result.original} expected={result.original.length}/>
    <Group label="Fresh operations" checks={result.fresh} expected={3}/>
    <p>Duplicates: {result.duplicateCount} · Outstanding: {result.remainingOperationIds.length}
      {' · '}Audit: {state.auditValid === true ? 'Valid' : state.auditValid === false ? 'Failed' : 'Unavailable'}</p>
    {state.externalMode === 'LIVE' && <p>Olostep · {result.externalStatus}</p>}
    {state.providerCalls?.map((call, index) =>
      <div key={index} className="row">
        <span>{call.provider} · {call.purpose}</span>
        <span>{call.status}{call.receipt && ' · ' + call.receipt.receiptId + ' · ' + call.receipt.latencyMs + ' ms'}</span>
      </div>)}
    {result.reason && <p>{result.reason}</p>}
    {state.status === 'WATCHING' && <p>Checking for recurrence before closing the incident.</p>}
  </section>
}
