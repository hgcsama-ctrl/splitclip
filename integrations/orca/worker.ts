// Starts the splitclip editor with uv, and hands clips to coding agents.
import { spawn, type ChildProcess } from 'node:child_process'
import { existsSync } from 'node:fs'
import { homedir } from 'node:os'
import { delimiter, join } from 'node:path'
import type { OrcaWorkerApi } from 'orca/worker'
import type { EditorState } from './protocol'

const WINDOWS = process.platform === 'win32'
const PACKAGE = 'splitclip[all]>=0.4'

let child: ChildProcess | null = null
let current: EditorState = { state: 'stopped' }

/** Apps started from the desktop get a short PATH, so look where uv installs itself too. */
function findUv(): string | null {
  const name = WINDOWS ? 'uv.exe' : 'uv'
  const usual = [join(homedir(), '.local', 'bin'), join(homedir(), '.cargo', 'bin'), '/opt/homebrew/bin', '/usr/local/bin']
  const folders = [...(process.env.PATH ?? '').split(delimiter), ...usual]
  return folders.filter(Boolean).map((folder) => join(folder, name)).find(existsSync) ?? null
}

function start(): EditorState {
  if (child) return current
  const uv = findUv()
  if (!uv) return (current = { state: 'no-uv' })
  current = { state: 'starting' }
  // --idle: the editor stops by itself if Orca goes away without telling it to.
  const args = ['tool', 'run', '--python', '3.12', '--from', PACKAGE, 'splitclip']
  const started = spawn(uv, [...args, 'ui', '--no-browser', '--json', '--idle', '30'], { windowsHide: true })
  child = started
  let out = ''
  let err = ''
  started.stdout.on('data', (chunk) => {
    out += chunk
    const url = /"url": "(http:\/\/127\.0\.0\.1:\d+\/[^"]*)"/.exec(out)?.[1]
    if (url) current = { state: 'running', url }
  })
  started.stderr.on('data', (chunk) => (err = (err + chunk).slice(-2000)))
  started.on('error', (error) => finish(String(error)))
  started.on('exit', (code) => finish(code ? err.trim() || `splitclip stopped with code ${code}` : ''))
  function finish(error: string): void {
    if (child !== started) return
    child = null
    current = error ? { state: 'failed', error } : { state: 'stopped' }
  }
  return current
}

function stop(): EditorState {
  const running = child
  child = null
  running?.kill()
  return (current = { state: 'stopped' })
}

async function workspace(orca: OrcaWorkerApi): Promise<string> {
  const context = await orca.host.call('workspace.readContext')
  if (!context?.workspaceId) throw new Error('Open a workspace in Orca first.')
  return context.workspaceId
}

export function clipPrompt(video: string, wish: string): string {
  const command = `uvx --python 3.12 --from "${PACKAGE}" splitclip`
  return [
    'Make a short clip with splitclip.',
    `Run it as: ${command} (instead of plain \`splitclip\`).`,
    `First read its guide: ${command} skill`,
    `Video: ${video}`,
    `What I want: ${wish || 'pick the best 20 to 60 seconds and add subtitles'}`,
    'Show me the finished file. Do not post it anywhere.'
  ].join('\n')
}

export default function activate(orca: OrcaWorkerApi): void {
  orca.panels.handle('editor.state', async () => {
    if (current.state === 'no-uv' && findUv()) current = { state: 'stopped' }
    return current
  })
  orca.panels.handle('editor.start', async () => start())
  orca.panels.handle('editor.stop', async () => stop())

  orca.panels.handle('uv.install', async () => {
    const command = WINDOWS
      ? 'powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"'
      : 'curl -LsSf https://astral.sh/uv/install.sh | sh'
    await orca.host.call('terminal.create', { workspaceId: await workspace(orca), title: 'Install uv', command })
    return { ok: true as const }
  })

  orca.panels.handle('agent.clip', async ({ agent, video, wish }) => {
    await orca.host.call('agent.launch', {
      workspaceId: await workspace(orca),
      agent,
      prompt: clipPrompt(video.trim(), wish.trim())
    })
    return { ok: true as const }
  })
}

export function deactivate(): void {
  stop()
}
