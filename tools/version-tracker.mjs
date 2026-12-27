#!/usr/bin/env node
import { execFileSync } from 'node:child_process'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const ROOT_DIR = path.resolve(__dirname, '..')
const VERSION_FILE = path.join(ROOT_DIR, 'version.json')
const PACKAGE_FILE = path.join(ROOT_DIR, 'package.json')
const PACKAGE_LOCK_FILE = path.join(ROOT_DIR, 'package-lock.json')
const VALID_TYPES = new Set(['build', 'update', 'development', 'commit'])

function parseVersion(version) {
  const match = /^(\d+)\.(\d+)\.(\d+)$/.exec(String(version || '').trim())
  if (!match) {
    throw new Error(`Invalid semantic version: "${version}"`)
  }
  return [Number(match[1]), Number(match[2]), Number(match[3])]
}

function compareVersions(a, b) {
  const pa = parseVersion(a)
  const pb = parseVersion(b)
  for (let i = 0; i < 3; i += 1) {
    if (pa[i] !== pb[i]) return pa[i] - pb[i]
  }
  return 0
}

function incrementPatch(version) {
  const [major, minor, patch] = parseVersion(version)
  return `${major}.${minor}.${patch + 1}`
}

function readJson(filePath) {
  return JSON.parse(readFileSync(filePath, 'utf8'))
}

function writeJson(filePath, data) {
  writeFileSync(filePath, `${JSON.stringify(data, null, 2)}\n`, 'utf8')
}

function git(args, { allowFailure = false } = {}) {
  try {
    return execFileSync('git', args, {
      cwd: ROOT_DIR,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'pipe'],
    }).trim()
  } catch (error) {
    if (allowFailure) return null
    throw error
  }
}

function isGitRepo() {
  return git(['rev-parse', '--is-inside-work-tree'], { allowFailure: true }) === 'true'
}

function getGitAuthor() {
  return (
    process.env.GIT_AUTHOR_NAME ||
    git(['config', 'user.name'], { allowFailure: true }) ||
    git(['log', '-1', '--format=%an'], { allowFailure: true }) ||
    'unknown'
  )
}

function getHeadVersion() {
  const raw = git(['show', 'HEAD:version.json'], { allowFailure: true })
  if (!raw) return null
  try {
    const parsed = JSON.parse(raw)
    parseVersion(parsed.version)
    return parsed.version
  } catch {
    return null
  }
}

function getCommitVersion(hash) {
  const raw = git(['show', `${hash}:version.json`], { allowFailure: true })
  if (!raw) return null
  try {
    const parsed = JSON.parse(raw)
    parseVersion(parsed.version)
    return parsed.version
  } catch {
    return null
  }
}

function getGitCommits() {
  const output = git(['log', '--reverse', '--format=%H%x1f%h%x1f%aI%x1f%an%x1f%s'], {
    allowFailure: true,
  })
  if (!output) return []
  return output
    .split(/\r?\n/)
    .filter(Boolean)
    .map((line) => {
      const [hash, shortHash, date, author, summary] = line.split('\x1f')
      return { hash, shortHash, date, author, summary }
    })
}

function syncPackageFiles(version) {
  if (existsSync(PACKAGE_FILE)) {
    const pkg = readJson(PACKAGE_FILE)
    if (pkg.version !== version) {
      pkg.version = version
      writeJson(PACKAGE_FILE, pkg)
    }
  }
  if (existsSync(PACKAGE_LOCK_FILE)) {
    const lock = readJson(PACKAGE_LOCK_FILE)
    let changed = false
    if (lock.version !== version) {
      lock.version = version
      changed = true
    }
    if (lock.packages && lock.packages[''] && lock.packages[''].version !== version) {
      lock.packages[''].version = version
      changed = true
    }
    if (changed) {
      writeJson(PACKAGE_LOCK_FILE, lock)
    }
  }
}

function stageVersionFiles() {
  const files = ['version.json', 'package.json']
  if (existsSync(PACKAGE_LOCK_FILE)) {
    const tracked = git(['ls-files', '--error-unmatch', 'package-lock.json'], {
      allowFailure: true,
    })
    if (tracked !== null) {
      files.push('package-lock.json')
    }
  }
  git(['add', ...files])
}

function readManifestOrNull() {
  if (!existsSync(VERSION_FILE)) return null
  return readJson(VERSION_FILE)
}

function createEmptyManifest() {
  return {
    version: '0.0.0',
    increment: '0.0.1',
    buildCount: 0,
    updatedAt: new Date().toISOString(),
    history: [],
  }
}

function defaultSummaryForType(type) {
  switch (type) {
    case 'build':
      return 'Application build'
    case 'development':
      return 'Development update'
    case 'commit':
      return 'Repository commit'
    default:
      return 'Project update'
  }
}

function cmdSync({ tag = false, silent = false } = {}) {
  const existing = readManifestOrNull() || createEmptyManifest()
  const history = Array.isArray(existing.history) ? existing.history.map((item) => ({ ...item })) : []
  const byCommit = new Map()
  const byVersion = new Map()

  for (const entry of history) {
    if (entry.commit) byCommit.set(entry.commit, entry)
    if (entry.version) byVersion.set(entry.version, entry)
  }

  let currentVersion = existing.version && existing.version !== '0.0.0' ? existing.version : '0.0.0'
  for (const entry of history) {
    if (compareVersions(entry.version, currentVersion) > 0) {
      currentVersion = entry.version
    }
  }

  if (isGitRepo()) {
    const commits = getGitCommits()
    let prevCommitVersion = '0.0.0'

    for (const commit of commits) {
      const existingByCommit = byCommit.get(commit.shortHash)
      if (existingByCommit) {
        if (compareVersions(existingByCommit.version, prevCommitVersion) > 0) {
          prevCommitVersion = existingByCommit.version
        }
        continue
      }

      const versionInCommit = getCommitVersion(commit.hash)
      if (versionInCommit && compareVersions(versionInCommit, prevCommitVersion) > 0) {
        const existingByVersion = byVersion.get(versionInCommit)
        if (existingByVersion) {
          existingByVersion.commit = commit.shortHash
          existingByVersion.date = commit.date
          existingByVersion.author = commit.author
          if (!existingByVersion.summary || existingByVersion.summary === 'Repository commit') {
            existingByVersion.summary = commit.summary
          }
          byCommit.set(commit.shortHash, existingByVersion)
        } else {
          const entry = {
            version: versionInCommit,
            commit: commit.shortHash,
            date: commit.date,
            author: commit.author,
            type: 'commit',
            summary: commit.summary,
          }
          history.push(entry)
          byCommit.set(commit.shortHash, entry)
          byVersion.set(entry.version, entry)
        }
        prevCommitVersion = versionInCommit
        if (compareVersions(versionInCommit, currentVersion) > 0) {
          currentVersion = versionInCommit
        }
      } else {
        const nextVersion = incrementPatch(currentVersion)
        const entry = {
          version: nextVersion,
          commit: commit.shortHash,
          date: commit.date,
          author: commit.author,
          type: 'commit',
          summary: commit.summary,
        }
        history.push(entry)
        byCommit.set(commit.shortHash, entry)
        byVersion.set(entry.version, entry)
        currentVersion = nextVersion
        prevCommitVersion = nextVersion
      }
    }
  }

  history.sort((a, b) => compareVersions(b.version, a.version))

  const manifest = {
    version: currentVersion,
    increment: '0.0.1',
    buildCount: history.length,
    updatedAt: history[0]?.date || new Date().toISOString(),
    history,
  }

  writeJson(VERSION_FILE, manifest)
  syncPackageFiles(manifest.version)

  if (tag && isGitRepo()) {
    cmdTag({ all: true, silent: true })
  }

  if (!silent) {
    console.log(`Version synced: v${manifest.version} (${manifest.buildCount} tracked entries)`)
  }
  return manifest
}

function cmdBump({ type = 'update', summary = '', stage = false, skipIfEnv = false, silent = false } = {}) {
  if (skipIfEnv && process.env.SKIP_VERSION_BUMP === '1') {
    if (!silent) {
      const current = readManifestOrNull()?.version || '0.0.0'
      console.log(`Version bump skipped (SKIP_VERSION_BUMP=1), staying at v${current}`)
    }
    return readManifestOrNull()
  }

  const normalizedType = VALID_TYPES.has(type) ? type : 'update'
  const manifest = readManifestOrNull() || cmdSync({ silent: true })
  const nextVersion = incrementPatch(manifest.version)
  const now = new Date().toISOString()

  const entry = {
    version: nextVersion,
    commit: null,
    date: now,
    author: getGitAuthor(),
    type: normalizedType,
    summary: summary.trim() || defaultSummaryForType(normalizedType),
  }

  const updated = {
    version: nextVersion,
    increment: '0.0.1',
    buildCount: (Array.isArray(manifest.history) ? manifest.history.length : 0) + 1,
    updatedAt: now,
    history: [entry, ...(Array.isArray(manifest.history) ? manifest.history : [])],
  }

  writeJson(VERSION_FILE, updated)
  syncPackageFiles(updated.version)

  if (stage && isGitRepo()) {
    stageVersionFiles()
  }

  if (!silent) {
    console.log(`Version bumped: v${manifest.version} -> v${updated.version} (${normalizedType})`)
  }
  return updated
}

function backfillHeadCommit(manifest) {
  if (!isGitRepo() || !Array.isArray(manifest.history)) return false
  const headVersion = getHeadVersion()
  if (!headVersion) return false
  const headInfo = git(['log', '-1', '--format=%h%x1f%aI%x1f%an%x1f%s'], { allowFailure: true })
  if (!headInfo) return false
  const [shortHash, date, author, summary] = headInfo.split('\x1f')
  const entry = manifest.history.find((item) => item.version === headVersion && !item.commit)
  if (!entry) return false
  entry.commit = shortHash
  entry.date = date
  entry.author = author
  if (!entry.summary || entry.summary === 'Repository commit' || entry.summary === 'Application build') {
    entry.summary = summary
  }
  return true
}

function cmdPreCommit() {
  if (process.env.SKIP_VERSION_BUMP === '1') {
    return
  }

  const headVersion = getHeadVersion()
  const manifest = readManifestOrNull() || cmdSync({ silent: true })
  const backfilled = backfillHeadCommit(manifest)
  if (backfilled) {
    writeJson(VERSION_FILE, manifest)
  }

  const hasPendingEntry =
    Array.isArray(manifest.history) && manifest.history.length > 0 && manifest.history[0].commit === null
  const alreadyBumped =
    headVersion !== null ? compareVersions(manifest.version, headVersion) > 0 : hasPendingEntry

  if (!alreadyBumped) {
    cmdBump({
      type: 'commit',
      summary: 'Repository commit',
      stage: true,
    })
  } else {
    syncPackageFiles(manifest.version)
    stageVersionFiles()
    console.log(`Version already bumped to v${manifest.version} for this commit`)
  }
}

function cmdTag({ all = false, silent = false } = {}) {
  if (!isGitRepo()) {
    if (!silent) console.log('Not inside a git repository; skipping tagging.')
    return
  }
  const manifest = readManifestOrNull()
  if (!manifest) {
    throw new Error('version.json not found; run sync first.')
  }

  if (all) {
    let tagged = 0
    for (const entry of manifest.history || []) {
      if (entry.commit) {
        git(['tag', '-f', `v${entry.version}`, entry.commit])
        tagged += 1
      }
    }
    if (!silent) console.log(`Tagged ${tagged} historical commits (latest: v${manifest.version})`)
    return
  }

  git(['tag', '-f', `v${manifest.version}`, 'HEAD'])
  if (!silent) console.log(`Tagged HEAD as v${manifest.version}`)
}

function cmdInstallHooks() {
  if (!isGitRepo()) return
  git(['config', 'core.hooksPath', '.githooks'])
  console.log('Git hooks configured: core.hooksPath = .githooks')
}

function cmdStatus() {
  const manifest = readManifestOrNull()
  const pkgVersion = existsSync(PACKAGE_FILE) ? readJson(PACKAGE_FILE).version : null
  if (!manifest) {
    console.log('version.json not found. Run: npm run version:sync')
    return
  }
  console.log(`Version:      v${manifest.version} (step +${manifest.increment})`)
  console.log(`package.json: v${pkgVersion}`)
  console.log(`Tracked:      ${manifest.buildCount} builds/updates/commits`)
  console.log(`Updated:      ${manifest.updatedAt}`)
  console.log('Recent history:')
  for (const entry of (manifest.history || []).slice(0, 5)) {
    const ref = entry.commit ? entry.commit : 'pending'
    console.log(`  v${entry.version} [${entry.type}] (${ref}) ${entry.summary}`)
  }
}

function parseArgs(argv) {
  const [command = 'status', ...rest] = argv
  const flags = {}
  for (let i = 0; i < rest.length; i += 1) {
    const token = rest[i]
    if (token === '--type' && rest[i + 1]) {
      flags.type = rest[i + 1]
      i += 1
    } else if (token === '--summary' && rest[i + 1]) {
      flags.summary = rest[i + 1]
      i += 1
    } else if (token === '--stage') {
      flags.stage = true
    } else if (token === '--tag') {
      flags.tag = true
    } else if (token === '--all') {
      flags.all = true
    } else if (token === '--skip-if-env') {
      flags.skipIfEnv = true
    }
  }
  return { command, flags }
}

const { command, flags } = parseArgs(process.argv.slice(2))

switch (command) {
  case 'sync':
    cmdSync({ tag: Boolean(flags.tag) })
    break
  case 'bump':
    cmdBump({
      type: flags.type || 'update',
      summary: flags.summary || '',
      stage: Boolean(flags.stage),
      skipIfEnv: Boolean(flags.skipIfEnv),
    })
    break
  case 'pre-commit':
    cmdPreCommit()
    break
  case 'tag':
    cmdTag({ all: Boolean(flags.all) })
    break
  case 'install-hooks':
    cmdInstallHooks()
    break
  case 'status':
    cmdStatus()
    break
  default:
    console.error(`Unknown command: ${command}`)
    console.error('Usage: node tools/version-tracker.mjs <status|sync|bump|pre-commit|tag|install-hooks>')
    process.exit(1)
}
