import {
  atom, Button, Card, Code, env, Input, plugin, read, Row, Select, set, shell, Spinner, Stack, Text, Textarea,
  type PanelContext
} from 'orca'
import type { EditorState } from './protocol'

const zh = env.locale.toLowerCase().startsWith('zh')
const t = (en: string, cn: string): string => (zh ? cn : en)

const editor = atom<EditorState | null>(null)
const video = atom('video', '')
const wish = atom('wish', '')
const agent = atom('agent', 'claude', { persist: 'plugin' })
const note = atom<{ text: string; bad: boolean } | null>(null)

const AGENTS = [
  { value: 'claude', label: 'Claude Code' },
  { value: 'codex', label: 'Codex' },
  { value: 'gemini', label: 'Gemini CLI' },
  { value: 'opencode', label: 'OpenCode' },
  { value: 'cursor', label: 'Cursor' }
]

const message = (error: unknown): string => (error instanceof Error ? error.message : String(error))

async function act(name: 'editor.state' | 'editor.start' | 'editor.stop'): Promise<void> {
  try {
    set(editor, await plugin.request(name))
  } catch (error) {
    set(editor, { state: 'failed', error: message(error) })
  }
}

async function installUv(): Promise<void> {
  try {
    await plugin.request('uv.install')
    set(note, { text: t('Installing in a terminal. Come back here when it finishes.', '正在终端里安装，装完回到这里继续。'), bad: false })
  } catch (error) {
    set(note, { text: message(error), bad: true })
  }
}

async function askAgent(): Promise<void> {
  try {
    await plugin.request('agent.clip', { agent: read(agent), video: read(video), wish: read(wish) })
    set(note, { text: t('The agent is working in a new terminal.', 'AI 已在新终端里开始工作。'), bad: false })
  } catch (error) {
    set(note, { text: message(error), bad: true })
  }
}

export function setup(ctx: PanelContext): void {
  void act('editor.state')
  // The first start downloads packages, which can outlast one request.
  const timer = setInterval(() => {
    const state = read(editor)?.state
    if (read(ctx.visible) && state && state !== 'stopped' && state !== 'failed') void act('editor.state')
  }, 2000)
  ctx.subscriptions.push({ dispose: () => clearInterval(timer) })
}

function Editor() {
  const now = read(editor)
  if (!now) return <Spinner label={t('Loading', '加载中')} />
  if (now.state === 'no-uv')
    return (
      <Stack gap="sm">
        <Text>{t('splitclip needs uv, a small free tool that sets up everything else.', 'splitclip 需要 uv：一个免费小工具，其余的它会自动装好。')}</Text>
        <Button onPress={installUv}>{t('Install uv', '安装 uv')}</Button>
      </Stack>
    )
  if (now.state === 'starting')
    return <Spinner label={t('Starting. The first time takes a few minutes.', '正在启动，第一次需要几分钟。')} />
  if (now.state === 'running')
    return (
      <Row gap="xs">
        <Button icon="open-external" onPress={() => shell.openExternal(now.url)}>{t('Open editor', '打开编辑器')}</Button>
        <Button variant="ghost" onPress={() => act('editor.stop')}>{t('Stop', '停止')}</Button>
      </Row>
    )
  return (
    <Stack gap="sm">
      {now.state === 'failed' ? <Code block>{now.error}</Code> : null}
      <Button icon="play" onPress={() => act('editor.start')}>{t('Start editor', '启动编辑器')}</Button>
    </Stack>
  )
}

export default function Panel() {
  const said = read(note)
  return (
    <Stack gap="md">
      <Card title={t('Do it yourself', '自己剪')} description={t('Choose a video, mark the part, export. Your video stays on this computer.', '选视频、标片段、导出。视频不会离开这台电脑。')}>
        <Editor />
      </Card>
      <Card title={t('Let an agent do it', '让 AI 剪')} description={t('It runs in the open workspace.', '在当前打开的工作区里运行。')}>
        <Stack gap="sm">
          <Input label={t('Video file or link', '视频文件或链接')} value={read(video)} onChange={(v) => set(video, v)} />
          <Textarea label={t('What do you want?', '想要什么样的？')} rows={3} value={read(wish)} onChange={(v) => set(wish, v)}
            placeholder={t('The funniest 40 seconds, with Chinese subtitles', '最好笑的 40 秒，配中文字幕')} />
          <Select label={t('Agent', '用哪个 AI')} value={read(agent)} options={AGENTS} onChange={(v) => set(agent, v)} />
          <Button icon="agent" disabled={!read(video).trim()} onPress={askAgent}>{t('Make the clip', '开始剪')}</Button>
        </Stack>
      </Card>
      {said ? <Text size="sm" tone={said.bad ? 'danger' : 'neutral'}>{said.text}</Text> : null}
    </Stack>
  )
}
