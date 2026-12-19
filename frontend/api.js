export async function api(path, body) {
  const response = await fetch('/api/' + path, {
    cache: 'no-store', signal: AbortSignal.timeout(6000),
    ...(body === undefined ? {} : {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    })
  })
  if (!response.ok) {
    const message = {401: 'Session required', 403: 'Access denied', 409: 'State changed. Review again.',
      422: 'Invalid request', 429: 'Rate limit reached', 503: 'Simulation engine unavailable'}
    throw Object.assign(new Error(message[response.status] || 'Request failed'), {status: response.status})
  }
  return response.json()
}

export function command(mode, state, control) {
  const expectedControlEpoch = control?.controlEpoch
  if (!Number.isSafeInteger(expectedControlEpoch) || expectedControlEpoch < 0) return null
  if (['SAFE', 'STOP', 'NORMAL'].includes(mode)) {
    if (mode === control.mode) return null
    return {path: 'control', body: {mode, expectedControlEpoch}}
  }
  const a = state?.approval
  if (!['APPROVE', 'DENY'].includes(mode) || a?.status !== 'PENDING' ||
    !a.approvalId || !a.runId || !a.serviceId || a.runId !== state.runId ||
    a.serviceId !== state.serviceId || a.expectedControlEpoch !== expectedControlEpoch ||
    !Number.isSafeInteger(state.revision) || a.expectedRevision !== state.revision ||
    (mode === 'APPROVE' && control.mode !== 'NORMAL')) return null
  const {approvalId, runId, serviceId, expectedRevision} = a
  return {path: 'approve', body: {approvalId, runId, serviceId, expectedRevision,
    expectedControlEpoch, decision: mode}}
}
