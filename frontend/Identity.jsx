import PhoenixField from './PhoenixField'
import React, { useState } from 'react'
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

export function Login({ busy, feedback, status, submit, departing = false }) {
  const [show, reveal] = useState(false)
  return (
    <main className="login">
      <PhoenixField departing={departing} />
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
        <a href="/v6" className="labLink">Live concert sandbox →</a>
        <a href="/v5" className="labLink">Ticket recovery lab →</a>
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
