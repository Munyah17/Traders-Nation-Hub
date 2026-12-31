// Canonical graduated autonomy ladder, least-to-most trading authority.
// Mirrors backend/app/services/control_plane.py (AUTONOMY_LEVELS + aliases).
export const AUTONOMY_LEVEL_ALIASES = {
  'manual-guarded': 'analysis-only',
  'guarded-autonomous': 'full-autonomous',
  'ml-gated-autonomous': 'guided-autonomous',
}

export const normalizeAutonomyLevel = (value) =>
  AUTONOMY_LEVEL_ALIASES[String(value || '').toLowerCase()] || String(value || 'full-autonomous').toLowerCase()

export const AUTONOMY_LEVEL_OPTIONS = [
  { value: 'analysis-only', label: 'Analysis only (no entries)' },
  { value: 'analysis-signal', label: 'Analysis & signal (advisory filter)' },
  { value: 'semi-autonomous', label: 'Semi-autonomous (gated, 50% risk)' },
  { value: 'guided-autonomous', label: 'Guided autonomy (fully ML-gated)' },
  { value: 'full-autonomous', label: 'Full autonomy (the app decides for itself)' },
]
