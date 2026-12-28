import { useCallback, useEffect, useLayoutEffect, useState } from 'react'

export const COLOR_SCHEME_STORAGE_KEY = 'color-scheme'
export const COLOR_SCHEME_CHANGED_EVENT = 'moneymore-color-scheme-changed'

export function normalizeColorScheme(value) {
  return value === 'light' || value === 'dark' ? value : null
}

function readStoredColorScheme() {
  try {
    return normalizeColorScheme(window.localStorage.getItem(COLOR_SCHEME_STORAGE_KEY))
  } catch {
    return null
  }
}

function readSystemColorScheme() {
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

function persistColorScheme(value) {
  try {
    if (value) window.localStorage.setItem(COLOR_SCHEME_STORAGE_KEY, value)
    else window.localStorage.removeItem(COLOR_SCHEME_STORAGE_KEY)
    window.dispatchEvent(new Event(COLOR_SCHEME_CHANGED_EVENT))
    return true
  } catch {
    return false
  }
}

export function useColorScheme() {
  const [storedColorScheme, setStoredColorScheme] = useState(readStoredColorScheme)
  const [systemColorScheme, setSystemColorScheme] = useState(readSystemColorScheme)
  const renderedColorScheme = storedColorScheme || systemColorScheme

  useEffect(() => {
    const systemMedia = window.matchMedia('(prefers-color-scheme: dark)')
    const handleSystemChange = (event) => {
      setSystemColorScheme(event.matches ? 'dark' : 'light')
    }
    const handleStorage = (event) => {
      if (event.key !== null && event.key !== COLOR_SCHEME_STORAGE_KEY) return
      setStoredColorScheme(normalizeColorScheme(event.newValue))
    }
    const handleInWindowChange = () => {
      setStoredColorScheme(readStoredColorScheme())
    }
    systemMedia.addEventListener('change', handleSystemChange)
    window.addEventListener('storage', handleStorage)
    window.addEventListener(COLOR_SCHEME_CHANGED_EVENT, handleInWindowChange)
    return () => {
      systemMedia.removeEventListener('change', handleSystemChange)
      window.removeEventListener('storage', handleStorage)
      window.removeEventListener(COLOR_SCHEME_CHANGED_EVENT, handleInWindowChange)
    }
  }, [])

  useLayoutEffect(() => {
    const colorSchemeMeta = document.querySelector('meta[name="color-scheme"]')
    if (colorSchemeMeta) colorSchemeMeta.content = storedColorScheme || 'light dark'
    const themeColorMeta = document.querySelector('meta[name="theme-color"]')
    if (themeColorMeta) themeColorMeta.content = renderedColorScheme === 'dark' ? '#090c0f' : '#ffffff'
  }, [storedColorScheme, renderedColorScheme])

  const toggleColorScheme = useCallback(() => {
    const targetScheme = renderedColorScheme === 'dark' ? 'light' : 'dark'
    const nextStoredScheme = targetScheme === systemColorScheme ? null : targetScheme
    persistColorScheme(nextStoredScheme)
    setStoredColorScheme(nextStoredScheme)
  }, [renderedColorScheme, systemColorScheme])

  const setColorScheme = useCallback((value) => {
    const nextStoredScheme = normalizeColorScheme(value)
    persistColorScheme(nextStoredScheme)
    setStoredColorScheme(nextStoredScheme)
  }, [])

  return { renderedColorScheme, storedColorScheme, setColorScheme, toggleColorScheme }
}
