import React, {useEffect, useRef} from 'react'

// Coordinates in the illustration's 500 x 480 design space. Cubic feather
// spines carry rows of copper particles, tapering toward each outer tip.
function plumage() {
  const points = []
  function feather(start, bend, lift, tip, width, tone) {
    for (let row = -3; row <= 3; row++) {
      for (let index = 0; index <= 50; index++) {
        const t = (index + (Math.abs(row)%2)*0.4)/51
        const s = 1-t
        const x = s**3*start[0]+3*s*s*t*bend[0]+3*s*t*t*lift[0]+t**3*tip[0]
        const y = s**3*start[1]+3*s*s*t*bend[1]+3*s*t*t*lift[1]+t**3*tip[1]
        const dx = s*s*(bend[0]-start[0])+2*s*t*(lift[0]-bend[0])+t*t*(tip[0]-lift[0])
        const dy = s*s*(bend[1]-start[1])+2*s*t*(lift[1]-bend[1])+t*t*(tip[1]-lift[1])
        const spread = Math.sin(t*Math.PI)*width*row/3 / (Math.hypot(dx,dy)||1)
        points.push({x:x-dy*spread,y:y+dx*spread,tone:(tone+Math.abs(row))%5,
          r:row===0?1.05:0.65, wing:Math.min(1,Math.abs(x-250)/200)})
      }
    }
  }
  for (const side of [-1,1]) {
    for(let i=0;i<12;i++){
      const fraction=i/11
      feather([247+side*9,228+fraction*19],[246+side*57,184+fraction*50],
        [248+side*(126+fraction*44),175+fraction*48],
        [248+side*(168+40*Math.sin(fraction*Math.PI)-fraction*36),29+fraction*222],5+i*.2,i)
    }
  }
  for(let i=-3;i<=3;i++) feather([245+i*2,246],[217+i*8,295],[285+i*14,345],
    [237+i*30,432-Math.abs(i)*20],6,i+4)
  feather([240,262],[265,238],[257,204],[271,176],13,1)
  feather([255,211],[258,171],[271,155],[296,175],6,1)
  feather([271,166],[257,156],[252,148],[246,135],3,1)
  return points
}

export default function PhoenixField({departing = false}){
  const ref=useRef(null)
  const departure=useRef(null)
  useEffect(()=>{
    departure.current=departing ? performance.now() : null
  },[departing])
  useEffect(()=>{
    const canvas=ref.current,ctx=canvas.getContext('2d')
    if(!ctx)return
    const reduced=matchMedia('(prefers-reduced-motion: reduce)')
    const feathers=plumage(),rings=[]
    const cursor={x:-999,y:-999}
    let grid=[],width,height,frame=0,last=0,pulse=0
    function size(){
      width=canvas.clientWidth;height=canvas.clientHeight
      const ratio=Math.min(devicePixelRatio,1.5)
      canvas.width=Math.round(width*ratio);canvas.height=Math.round(height*ratio)
      ctx.setTransform(ratio,0,0,ratio,0,0)
      grid=[]
      const step=width<640?19:24
      for(let y=-step;y<height+40;y+=step*.85)
        for(let x=-step;x<width+step;x+=step)grid.push({x:x+(y%2)*2,y,z:0,v:0})
    }
    function move(e){
      cursor.x=e.clientX;cursor.y=e.clientY
      const now=performance.now()
      if(now-pulse>135 && !reduced.matches){
        rings.push({x:cursor.x,y:cursor.y,time:now});pulse=now
      }
    }
    function leave(){cursor.x=cursor.y=-999}
    function draw(now){
      frame=requestAnimationFrame(draw)
      if(document.hidden||now-last<(reduced.matches?160:26))return
      last=now
      const light=document.documentElement.dataset.theme==='light'
      ctx.clearRect(0,0,width,height)
      while(rings.length&&now-rings[0].time>730)rings.shift()
      for(const pin of grid){
        const d=Math.hypot(pin.x-cursor.x,pin.y-cursor.y)
        let target=reduced.matches?0:36*Math.max(0,1-d/155)**2
        for(const wave of rings){
          const age=(now-wave.time)/730
          const crest=1-Math.abs(Math.hypot(pin.x-wave.x,pin.y-wave.y)-age*208)/22
          if(crest>0)target+=crest*(1-age)*11
        }
        pin.v=(pin.v+(target-pin.z)*.16)*.73;pin.z+=pin.v
        const z=Math.max(0,pin.z),x=pin.x+z*.28,y=pin.y-z
        if(z>2){
          ctx.strokeStyle=light?'#ad602750':'#fc843f65'
          ctx.beginPath();ctx.moveTo(pin.x,pin.y);ctx.lineTo(x,y);ctx.stroke()
        }
        ctx.fillStyle=z>4?(light?'#c45421':'#ffa658'):(light?'#7a736d45':'#8c8f9b4a')
        ctx.fillRect(x,y,1.45+z*.048,1.45+z*.048)
      }
      const mobile=width<790
      const scale=mobile?Math.min(width/490,height/910):Math.min(width*.55/470,height*.84/480)
      const cx=mobile?width*.5:width*.31,cy=mobile?height*.21:height*.52
      const colors=light?['#8c361a','#bf5021','#cc6326','#a9411c','#de8841']:
        ['#f29b50','#b45129','#ffbe76','#d57132','#ffdeaa']
      const beat=reduced.matches?0:Math.sin(now/1400)
      ctx.save();ctx.translate(cx,cy);ctx.scale(scale,scale)
      const elapsed = departure.current === null ? 0 : Math.max(0, now - departure.current)
      for(const p of feathers){
        const x=p.x-250,y=p.y-235+beat*4*p.wing
        const dist=Math.hypot(cx+x*scale-cursor.x,cy+y*scale-cursor.y)
        const lift=reduced.matches?0:Math.max(0,1-dist/110)**2*24
        const release = Math.min(1, Math.max(0,(elapsed - p.wing*155 - p.tone*15)/650))
        const drift = release*release
        const curl = release * Math.sin(p.x*.11+p.y*.07+release*6)
        const emberX = x*(1+drift*.58)+curl*27
        const emberY = y-lift-drift*(135+p.wing*86+p.tone*10)
        ctx.globalAlpha = 1-release
        ctx.fillStyle = release>.12 && release<.36 ? colors[4] : colors[p.tone]
        ctx.fillRect(emberX+lift*.2,emberY,p.r*(1.6+release),p.r*(1.6+drift*2))
      }
      ctx.restore()
    }
    size();frame=requestAnimationFrame(draw)
    const observer=new ResizeObserver(size);observer.observe(canvas)
    window.addEventListener('pointermove',move);document.addEventListener('pointerleave',leave)
    return ()=>{cancelAnimationFrame(frame);observer.disconnect()
      window.removeEventListener('pointermove',move);document.removeEventListener('pointerleave',leave)}
  },[])
  return <canvas className="wings" ref={ref} aria-hidden="true"/>
}
