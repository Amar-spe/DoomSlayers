import React, { useEffect, useRef, useState } from 'react'
import {
  Sun,
  Moon,
  ArrowRight,
  Eye,
  EyeOff,
  LockKeyhole,
  ShieldCheck,
} from 'lucide-react'

export function Mark() {
  return (
    <svg
      aria-hidden="true"
      width="36"
      height="36"
      viewBox="0 0 48 48"
      fill="currentColor"
    >
      <path d="M1 5Q7 12 19 15L23 25Q6 20 1 5M5 19L22 28 17 31Q10 29 5 19M47 5Q41 12 29 15L25 25Q42 20 47 5M43 19L26 28 31 31Q38 29 43 19M19 8L28 10 24 20ZM24 27L31 35 25 32 24 46 22 32 16 35Z" />
    </svg>
  )
}
export function Theme() {
  const [light, set] = useState(
    document.documentElement.dataset.theme === 'light',
  )
  function change(e) {
    const root = document.documentElement
    const rect = e.currentTarget.getBoundingClientRect()
    root.style.setProperty('--x', rect.x + rect.width / 2 + 'px')
    root.style.setProperty('--y', rect.y + rect.height / 2 + 'px')
    function apply() {
      root.dataset.theme = light ? 'dark' : 'light'
      localStorage.setItem('phoenix-theme', root.dataset.theme)
      set(!light)
    }
    if (
      document.startViewTransition &&
      !matchMedia('(prefers-reduced-motion: reduce)').matches
    )
      document.startViewTransition(apply)
    else apply()
  }
  return (
    <button
      type="button"
      className="icon"
      aria-label="Toggle theme"
      onClick={change}
    >
      {light ? <Moon /> : <Sun />}
    </button>
  )
}

function Wings() {
  const ref = useRef(null)
  useEffect(() => {
    const canvas = ref.current,
      ctx = canvas.getContext('2d')
    if (!ctx) return
    const motion = matchMedia('(prefers-reduced-motion: reduce)')
    let w,
      h,
      dots,
      frame,
      px = -500,
      py = -500,
      last = 0
    function size() {
      const ratio = Math.min(devicePixelRatio, 1.6)
      w = innerWidth
      h = innerHeight
      canvas.width = w * ratio
      canvas.height = h * ratio
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
      dots = []
      for (let y = 10; y < h; y += 24)
        for (let x = 10; x < w; x += 24) dots.push({ x, y, z: 0, v: 0 })
    }
    function move(e) {
      px = e.clientX
      py = e.clientY
    }
    function leave() {
      px = py = -500
    }
    function draw(ms) {
      frame = requestAnimationFrame(draw)
      if (ms - last < (motion.matches ? 160 : 24)) return
      last = ms
      const light = document.documentElement.dataset.theme === 'light'
      const t = motion.matches ? 0 : ms * 0.001
      ctx.clearRect(0, 0, w, h)
      for (const p of dots) {
        const dx = p.x - px,
          dy = p.y - py
        const a = motion.matches
          ? 0
          : Math.max(0, 1 - (dx * dx + dy * dy) / 31000) ** 3
        p.v = (p.v + (a - p.z) * 0.12) * 0.78
        p.z += p.v
        ctx.fillStyle =
          p.z > 0.12 ? '#ff753b' : light ? '#93877c55' : '#8a9db53b'
        const r = 1.45 + 3 * p.z
        ctx.fillRect(p.x + dx * 0.17 * p.z, p.y - 36 * p.z, r, r)
      }
      const span = w * 0.485,
        cy = h * 0.53,
        amp = Math.min(h * 0.36, w * 0.25)
      for (const side of [-1, 1]) {
        for (let i = 0; i < 36; i++) {
          const f = i / 36
          ctx.beginPath()
          for (let j = 0; j <= 120; j++) {
            const u = j / 120
            let x = w / 2 + side * span * (0.13 + u * (0.87 - f * 0.26))
            let y =
              cy +
              amp *
                (0.38 -
                  1.28 * u +
                  (0.49 + f * 0.46) * Math.sin(5.9 * u + f * 0.55) +
                  f * 0.69 * u +
                  0.048 * Math.sin(t + u * 4) * u)
            const dist = (x - px) ** 2 + (y - py) ** 2
            if (!motion.matches && dist < 24000)
              y -= 36 * (1 - dist / 24000) ** 3
            ctx.lineTo(x, y)
            if ((i + j) % 3 === 0) {
              const k = 0.8 + Math.sin(i * 53 + j * 37 + t) * 0.55
              ctx.fillStyle = light ? '#cb4e18' : i % 3 ? '#ff8547' : '#ffce8a'
              ctx.fillRect(x, y, k * 1.6, k * 1.6)
            }
          }
          ctx.strokeStyle = light ? '#c34f252f' : '#ff742938'
          ctx.lineWidth = 0.65
          ctx.stroke()
        }
      }
    }
    size()
    frame = requestAnimationFrame(draw)
    window.addEventListener('resize', size)
    window.addEventListener('pointermove', move)
    document.addEventListener('pointerleave', leave)
    return () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('resize', size)
      window.removeEventListener('pointermove', move)
      document.removeEventListener('pointerleave', leave)
    }
  }, [])
  return <canvas className="wings" ref={ref} aria-hidden="true" />
}
export function Login({ busy, feedback, status, submit }) {
  const [show, reveal] = useState(false)
  return (
    <main className="login">
      <Wings />
      <header>
        <strong>
          <Mark /> PHOENIX AI
        </strong>
        <Theme />
      </header>
      <section className="glass">
        <div className="emblem">
          <Mark />
        </div>
        <small>PHOENIX AI</small>
        <h1>
          Welcome to Phoenix<span>.</span>
        </h1>
        <p>Your autonomous reliability workspace.</p>
        <form onSubmit={submit}>
          <label htmlFor="key">
            Presenter credential <em>Optional</em>
          </label>
          <div className="field">
            <LockKeyhole />
            <input
              id="key"
              name="credential"
              autoComplete="off"
              placeholder="Enter access key"
              type={show ? 'text' : 'password'}
            />
            <button
              type="button"
              aria-label={show ? 'Hide key' : 'Show key'}
              onClick={() => reveal(!show)}
            >
              {show ? <EyeOff /> : <Eye />}
            </button>
          </div>
          {feedback && <div role="alert">{feedback}</div>}
          <button className="primary" disabled={busy} value="session">
            {busy ? 'Connecting…' : 'Launch Console'} <ArrowRight />
          </button>
          <button disabled={busy} value="guest">
            Continue as Guest
          </button>
        </form>
        <p className="note">
          <ShieldCheck />
          Guest sessions run in an isolated simulation.
        </p>
      </section>
      <footer>
        <i />
        {status === 'Session required'
          ? 'Simulation environment ready'
          : status}
      </footer>
    </main>
  )
}
