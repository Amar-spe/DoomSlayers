const el = id => document.getElementById(id)
let run = sessionStorage.getItem('phoenix.v5')
async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
  if (!res.ok) throw Object.assign(new Error((await res.json().catch(() => ({}))).detail || 'Request failed'), {code:res.status})
  return res.json()
}
async function init() {
  let user
  try { user=await api('/api/session') }
  catch(e) {
    if(e.code !== 401) throw e
    location.replace('/')
    return
  }
  if(user.providers?.gemini) el('planner').add(new Option('Gemini · paid','LLM'))
  if(user.providers?.olostep) el('proof').add(new Option('Require Olostep · paid','LIVE'))
  const enabled=[user.providers?.gemini && 'Gemini',user.providers?.olostep && 'Olostep'].filter(Boolean)
  el('providers').textContent=enabled.length?'Optional paid services: '+enabled.join(' and '):'Local planning and verification only. No provider credits will be used.'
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
function card(label,value,note) {
  const article=document.createElement('article')
  const title=document.createElement('small')
  const amount=document.createElement('b')
  title.textContent=label
  amount.textContent=value
  article.append(title,amount,note)
  return article
}
function render(data) {
  el('run').hidden=false
  el('reveal').textContent=data.reveal?'Fault revealed · '+(Array.from(el('scenario').options).find(o => o.value === data.reveal)?.textContent ?? data.reveal):'Fault revealed when the run ends'
  el('trial').hidden=!data.report
  el('receipt').hidden=!data.report
  if(data.report){
    const r=data.report
    el('audit').textContent=(r.auditValid?'Event chain intact':'Event chain invalid')+' · Proposed action: '+(r.proposedAction || 'None')
    el('timeline').textContent=r.timeline.map(e=>e.kind).join(' → ')
    el('download').href='/v5/receipt/'+data.runId
  }
  const m=data.impact
  el('story').textContent=({
    RESOLVED:'The original tickets and three new bookings passed verification.',
    PARTIAL:'Verification is incomplete. Review the evidence before closing.',
    ESCALATED:'Human review required. Do not replay payment.',
    WATCHING:'Checking whether the problem comes back.',
    VERIFYING:'Checking original tickets and three new bookings.'
  })[data.status] || (data.ghosts?'Paid bookings missed their deadline. Investigating delivery.':'Following each booking from payment to ticket delivery.')
  el('decision').textContent=data.proposal?'Planner proposal · '+data.proposal+'  /  Repairs recorded · '+m.repairs:'Waiting for measured evidence'
  const money=n=>'₹'+n.toLocaleString('en-IN')
  const cards=[
    ['CUSTOMERS AFFECTED',m.affected,'At the delivery deadline'],
    ['VALUE AT RISK',money(m.atRisk),m.oldest?'Oldest booking · '+m.oldest+' ticks':'No overdue payments'],
    ['TICKETS RESTORED',m.restored+' / '+m.affected,money(m.restoredValue)+' in fulfilled orders'],
    ['VERIFIED RECOVERY',m.recoveryTicks===null?'—':m.recoveryTicks+' ticks',m.verification]
  ]
  el('metrics').replaceChildren(...cards.map(([label,value,note])=>card(label,value,note)))
  el('progress').textContent=[m.planner==='LLM'?'Gemini':'Offline planner',m.repairs+' repairs',m.fresh+'/3 fresh journeys',m.watch+'/2 watch ticks','External: '+m.external.replaceAll('_',' ')].join('   ·   ')
  const p=data.payments
  el('charges').textContent=p.charges+' payments · ₹'+p.amount.toLocaleString('en-IN')
  el('blocked').textContent=p.prevented+' duplicate attempts blocked'
  el('replay').disabled=!p.charges
  el('source').textContent=data.evidence[0]?.source==='Olostep'?'External observations · Olostep':'Local snapshots only · No external verification'
  el('evidence').replaceChildren(...data.evidence.map(item=>{
    const card=document.createElement('article')
    const title=document.createElement('small')
    title.textContent=item.purpose.replaceAll('_',' ')+' · '+item.source
    const state=document.createElement('b')
    state.textContent=item.ticket || item.status
    state.className=item.ticket==='Available'?'good':'warn'
    card.append(title,state)
    if(item.reference) card.append('Booking '+item.reference+' · '+item.payment)
    if(item.receiptId) {
      const line=document.createElement('p')
      line.textContent=item.receiptId+' · '+item.latencyMs+' ms · '+item.country
      card.append(line)
    }
    if(item.screenshot){
      const link=document.createElement('a')
      link.href=item.screenshot
      link.target='_blank'
      link.rel='noopener noreferrer'
      link.textContent='View Olostep screenshot ↗'
      card.append(link)
    }
    return card
  }))
  el('phase').textContent=data.status+' · TICK '+data.tick
  el('notice').textContent=data.ghosts+' overdue paid bookings without a verified ticket'
  el('orders').replaceChildren(...data.orders.map(o=>{
    const article=card('BOOKING · '+o.id.slice(0,8),o.status,o.paid?'₹5,000 paid':'Awaiting checkout')
    article.querySelector('b').className=o.status==='DELIVERED'?'good':'warn'
    const age=document.createElement('small')
    age.textContent=o.age+' ticks since booking'
    article.append(document.createElement('br'),age)
    return article
  }))
}
el('challenge').onsubmit=async event=>{
  event.preventDefault()
  const button=event.submitter
  button.disabled=true
  try {
    const result=await api('/v5/start',{requestKey:crypto.randomUUID(),scenario:el('scenario').value,plannerMode:el('planner').value,externalMode:el('proof').value})
    el('scores').replaceChildren()
    run=result.runId
    el("retryResult").textContent=""
    sessionStorage.setItem('phoenix.v5',run)
    await refresh()
  } catch(e) {el('notice').textContent=e.message}
  finally {button.disabled=false}
}
init().catch(e=>el('notice').textContent=e.message)
el('print').onclick=()=>window.print()
el('replay').onclick=async ()=>{
  if(!run) return
  el('replay').disabled=true
  try{
    const result=await api('/v5/replay/'+run,{requestKey:crypto.randomUUID()})
    el('retryResult').textContent='Booking '+result.booking+' · duplicate rejected · ₹0 added'
    await refresh()
  }catch(e){el('retryResult').textContent=e.message}
  finally{el('replay').disabled=false}
}
el('compare').onclick=async ()=>{
  const id=run
  el('compare').disabled=true
  try{
    const result=await api('/v5/benchmark/'+id,{})
    if(run!==id) return
    el('scores').replaceChildren(...Object.entries(result).map(([name,r])=>{
      const card=document.createElement('article')
      const verdict=document.createElement('b')
      verdict.textContent=r.outcome.replaceAll('_',' ')
      verdict.className=r.verified?'good':'warn'
      card.append(name.toUpperCase(),verdict,'Detection tick '+(r.detectedTick??'—')+' · Recovery ticks '+(r.recoveryTicks??'—'),
        document.createElement('br'),r.attempts+(r.attempts===1?' repair':' repairs')+' · '+r.unresolved+' unresolved · '+r.duplicates+(r.duplicates===1?' duplicate':' duplicates'))
      return card
    }))
  }catch(e){if(id===run) el('scores').textContent=e.message}
  finally{el('compare').disabled=false}
}
