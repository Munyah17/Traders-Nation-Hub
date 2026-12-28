import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import { useColorScheme } from '../lib/useColorScheme'

const PROFILE_NAME_KEY = 'moneymore_profile_name'
const REFRESH_INTERVAL_KEY = 'moneymore_refresh_interval_ms'

function readProfileName() {
  try {
    return (window.localStorage.getItem(PROFILE_NAME_KEY) || '').trim()
  } catch {
    return ''
  }
}

function PersonIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="8" r="3.6" />
      <path d="M5.5 19.5c.8-3.2 3.4-5 6.5-5s5.7 1.8 6.5 5" />
    </svg>
  )
}

function BellIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
      <path d="M13.7 21a2 2 0 0 1-3.4 0" />
    </svg>
  )
}

function GearIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h.01a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
    </svg>
  )
}

function LogoutIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
      <path d="M16 17l5-5-5-5M21 12H9" />
    </svg>
  )
}

function formatEventTime(value) {
  if (!value) return ''
  const date = new Date(String(value).replace(' ', 'T') + (String(value).includes('Z') || /[+-]\d{2}:?\d{2}$/.test(String(value)) ? '' : 'Z'))
  if (Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

function severityTone(severity) {
  if (severity === 'critical') return 'bad'
  if (severity === 'warning') return 'warn'
  return 'neutral'
}

function MenuDialog({ title, onClose, children }) {
  const dialogRef = useRef(null)

  useEffect(() => {
    const el = dialogRef.current
    if (el && !el.open) el.showModal()
  }, [])

  useEffect(() => {
    const el = dialogRef.current
    if (!el) return undefined
    const handleCancel = (event) => {
      event.preventDefault()
      onClose()
    }
    el.addEventListener('cancel', handleCancel)
    return () => el.removeEventListener('cancel', handleCancel)
  }, [onClose])

  return (
    <dialog
      ref={dialogRef}
      className="menu-dialog"
      aria-label={title}
      onClick={(event) => { if (event.target === dialogRef.current) onClose() }}
    >
      <div className="menu-dialog-card">
        <header className="menu-dialog-header">
          <h2>{title}</h2>
          <button type="button" className="menu-dialog-close" aria-label={`Close ${title}`} onClick={onClose}>×</button>
        </header>
        <div className="menu-dialog-body">{children}</div>
      </div>
    </dialog>
  )
}

function ProfileDialog({ accounts, profileName, onSaveName, onClose }) {
  const [name, setName] = useState(profileName)
  const initial = (profileName || '?').trim().charAt(0).toUpperCase()

  return (
    <MenuDialog title="My Profile" onClose={onClose}>
      <div className="profile-summary">
        <span className="profile-avatar-large" aria-hidden="true">{profileName ? initial : <PersonIcon />}</span>
        <div>
          <strong>{profileName || 'No display name set'}</strong>
          <span className="profile-summary-sub">Local dashboard operator</span>
        </div>
      </div>
      <form
        className="profile-name-form"
        onSubmit={(event) => {
          event.preventDefault()
          onSaveName(name)
        }}
      >
        <label htmlFor="profile-name-input">Display name</label>
        <div className="profile-name-row">
          <input
            id="profile-name-input"
            autoComplete="off"
            spellCheck={false}
            maxLength={40}
            placeholder="e.g. Munyah"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
          <button type="submit" className="primary">Save</button>
        </div>
      </form>
      <div className="profile-accounts">
        <h3>Terminal accounts</h3>
        {!accounts.length && <p className="menu-dialog-muted">No accounts configured yet.</p>}
        {accounts.map((account) => (
          <div className="profile-account-row" key={account.id}>
            <div>
              <strong>{account.label}</strong>
              <span className="menu-dialog-muted">{account.server} · login {account.login}</span>
            </div>
            <span className={`pill pill-${account.environment === 'live' ? 'warn' : 'neutral'}`}>{account.environment}</span>
          </div>
        ))}
      </div>
    </MenuDialog>
  )
}

function NotificationsDialog({ onClose }) {
  const [state, setState] = useState({ loading: true, error: '', events: [] })

  useEffect(() => {
    let cancelled = false
    api.get('/api/risk/events?limit=30')
      .then((data) => {
        if (cancelled) return
        setState({ loading: false, error: '', events: Array.isArray(data) ? data : [] })
      })
      .catch((error) => {
        if (cancelled) return
        setState({ loading: false, error: error.message || 'Failed to load notifications', events: [] })
      })
    return () => { cancelled = true }
  }, [])

  return (
    <MenuDialog title="Notifications" onClose={onClose}>
      {state.loading && <p className="menu-dialog-muted">Loading recent system events…</p>}
      {state.error && <p className="menu-dialog-error" role="alert">{state.error}</p>}
      {!state.loading && !state.error && !state.events.length && (
        <p className="menu-dialog-muted">No events yet. Risk triggers, kill-switch actions and bot state changes appear here.</p>
      )}
      <ul className="notification-list">
        {state.events.map((item) => (
          <li key={item.id}>
            <span className={`pill pill-${severityTone(item.severity)}`}>{item.severity || 'info'}</span>
            <div className="notification-copy">
              <span>{item.message}</span>
              <small>{item.event_type} · {formatEventTime(item.created_at)}</small>
            </div>
          </li>
        ))}
      </ul>
    </MenuDialog>
  )
}

function SettingsDialog({ refreshIntervalMs, onRefreshIntervalChange, onClose }) {
  const { storedColorScheme, setColorScheme } = useColorScheme()
  const activeTheme = storedColorScheme || 'system'

  return (
    <MenuDialog title="Settings" onClose={onClose}>
      <div className="settings-group">
        <span className="settings-label" id="settings-theme-label">Theme</span>
        <div className="settings-segmented" role="group" aria-labelledby="settings-theme-label">
          {['system', 'light', 'dark'].map((option) => (
            <button
              key={option}
              type="button"
              className={activeTheme === option ? 'active' : ''}
              aria-pressed={activeTheme === option}
              onClick={() => setColorScheme(option === 'system' ? null : option)}
            >
              {option.charAt(0).toUpperCase() + option.slice(1)}
            </button>
          ))}
        </div>
        <p className="menu-dialog-muted">System follows your device appearance; light and dark pin the theme explicitly.</p>
      </div>
      <div className="settings-group">
        <label className="settings-label" htmlFor="settings-refresh-interval">Auto-refresh interval</label>
        <select
          id="settings-refresh-interval"
          value={String(refreshIntervalMs)}
          onChange={(event) => onRefreshIntervalChange(Number(event.target.value))}
        >
          <option value="5000">Every 5 seconds</option>
          <option value="10000">Every 10 seconds</option>
          <option value="30000">Every 30 seconds</option>
          <option value="60000">Every minute</option>
        </select>
        <p className="menu-dialog-muted">How often the dashboard polls the backend for fresh data.</p>
      </div>
    </MenuDialog>
  )
}

function LogoutDialog({ onClose }) {
  return (
    <MenuDialog title="Log out" onClose={onClose}>
      <p>
        This clears the locally stored API token from this browser and reloads the app.
        Your accounts, bots, and configuration on the backend are not affected.
      </p>
      <div className="menu-dialog-actions">
        <button type="button" className="secondary" onClick={onClose}>Cancel</button>
        <button
          type="button"
          className="danger"
          onClick={() => {
            try {
              window.localStorage.removeItem('moneymore_api_token')
            } catch { /* storage unavailable — reload anyway */ }
            window.location.reload()
          }}
        >
          Clear token &amp; reload
        </button>
      </div>
    </MenuDialog>
  )
}

export default function ProfileMenu({ accounts = [], refreshIntervalMs = 10000, onRefreshIntervalChange }) {
  const [menuOpen, setMenuOpen] = useState(false)
  const [dialog, setDialog] = useState(null)
  const [profileName, setProfileName] = useState(readProfileName)
  const rootRef = useRef(null)
  const triggerRef = useRef(null)
  const menuRef = useRef(null)

  const closeMenu = useCallback((restoreFocus = true) => {
    setMenuOpen(false)
    if (restoreFocus) triggerRef.current?.focus()
  }, [])

  useEffect(() => {
    if (!menuOpen) return undefined
    const handlePointerDown = (event) => {
      if (rootRef.current && !rootRef.current.contains(event.target)) closeMenu(false)
    }
    document.addEventListener('pointerdown', handlePointerDown)
    return () => document.removeEventListener('pointerdown', handlePointerDown)
  }, [menuOpen, closeMenu])

  useEffect(() => {
    if (menuOpen) menuRef.current?.querySelector('[role="menuitem"]')?.focus()
  }, [menuOpen])

  const handleMenuKeyDown = (event) => {
    const items = Array.from(menuRef.current?.querySelectorAll('[role="menuitem"]') || [])
    if (!items.length) return
    const currentIndex = items.indexOf(document.activeElement)
    if (event.key === 'Escape') {
      event.preventDefault()
      closeMenu(true)
    } else if (event.key === 'ArrowDown') {
      event.preventDefault()
      items[(currentIndex + 1) % items.length]?.focus()
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      items[(currentIndex - 1 + items.length) % items.length]?.focus()
    } else if (event.key === 'Home') {
      event.preventDefault()
      items[0]?.focus()
    } else if (event.key === 'End') {
      event.preventDefault()
      items[items.length - 1]?.focus()
    } else if (event.key === 'Tab') {
      closeMenu(false)
    }
  }

  const openDialog = (which) => {
    setMenuOpen(false)
    setDialog(which)
  }

  const saveProfileName = (value) => {
    const trimmed = (value || '').trim()
    try {
      if (trimmed) window.localStorage.setItem(PROFILE_NAME_KEY, trimmed)
      else window.localStorage.removeItem(PROFILE_NAME_KEY)
    } catch { /* storage unavailable */ }
    setProfileName(trimmed)
  }

  const initial = profileName.charAt(0).toUpperCase()

  return (
    <span className="profile-menu-root" ref={rootRef}>
      <button
        type="button"
        ref={triggerRef}
        className="mobile-appbar-avatar profile-menu-trigger"
        aria-haspopup="menu"
        aria-expanded={menuOpen}
        aria-label="Profile menu"
        onClick={() => setMenuOpen((open) => !open)}
      >
        {profileName ? <span className="profile-initial" aria-hidden="true">{initial}</span> : <PersonIcon />}
      </button>
      {menuOpen && (
        <div className="profile-menu" role="menu" aria-label="Profile" ref={menuRef} onKeyDown={handleMenuKeyDown}>
          <button type="button" role="menuitem" onClick={() => openDialog('profile')}>
            <PersonIcon /> <span>My Profile</span>
          </button>
          <button type="button" role="menuitem" onClick={() => openDialog('notifications')}>
            <BellIcon /> <span>Notifications</span>
          </button>
          <button type="button" role="menuitem" onClick={() => openDialog('settings')}>
            <GearIcon /> <span>Settings</span>
          </button>
          <button type="button" role="menuitem" className="profile-menu-danger" onClick={() => openDialog('logout')}>
            <LogoutIcon /> <span>Logout</span>
          </button>
        </div>
      )}
      {dialog === 'profile' && (
        <ProfileDialog
          accounts={accounts}
          profileName={profileName}
          onSaveName={saveProfileName}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === 'notifications' && <NotificationsDialog onClose={() => setDialog(null)} />}
      {dialog === 'settings' && (
        <SettingsDialog
          refreshIntervalMs={refreshIntervalMs}
          onRefreshIntervalChange={onRefreshIntervalChange}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === 'logout' && <LogoutDialog onClose={() => setDialog(null)} />}
    </span>
  )
}

export { REFRESH_INTERVAL_KEY }
