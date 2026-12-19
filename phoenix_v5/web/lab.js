const el = id => document.getElementById(id)
let run = sessionStorage.getItem('phoenix.v5')
async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
  if (!res.ok) throw Object.assign(new Error((await res.json()).detail || 'Request failed'), {code:res.status})
  return res.json()
}
async function init() {
  try { await api('/api/session') }
  catch(e) {
    if(e.code !== 401) throw e
    await api('/api/session', {})
    run = null
  }
  await refresh()
}
let timer
async function refresh() {
  clearTimeout(timer)
  if(!run) return
  const id = run
  try {
    const data = await api('/v5/state/'+id)
    if(id !== run) return
    render(data)
    if(!['RESOLVED','PARTIAL','ESCALATED'].includes(data.status)) timer=setTimeout(refresh,1500)
  } catch(e) { el('notice').textContent=e.message }
}
function render(data) {
  el('run').hidden=false
  el('phase').textContent=data.status+' · TICK '+data.tick
  el('notice').textContent=data.ghosts+' overdue paid bookings without a verified ticket'
  el('orders').innerHTML=data.orders.map(o=>`<article><small>BOOKING · ${o.id.slice(0,8)}</small><b class="${o.status==='DELIVERED'?'good':'warn'}">${o.status}</b>${o.paid?'₹5,000 paid':'Awaiting checkout'}<br><small>${o.age} ticks since booking</small></article>`).join('')
}
el('challenge').onsubmit=async event=>{
  event.preventDefault()
  const button=event.submitter
  button.disabled=true
  try {
    const result=await api('/v5/start',{requestKey:crypto.randomUUID()})
    run=result.runId
    sessionStorage.setItem('phoenix.v5',run)
    await refresh()
  } catch(e) {el('notice').textContent=e.message}
  finally {button.disabled=false}
}
init().catch(e=>el('notice').textContent=e.message)
