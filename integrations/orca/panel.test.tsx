import { assert, mockHost, mount, test } from 'orca/testing'
import * as panel from './panel'
import type { EditorState } from './protocol'

test('starts the editor and opens its page', async () => {
  let state: EditorState = { state: 'stopped' }
  const url = 'http://127.0.0.1:5000/?token=x'
  const host = mockHost({
    requests: { 'editor.state': () => state, 'editor.start': () => (state = { state: 'running', url }) },
    results: { 'shell.openExternal': { opened: true } }
  })
  const view = await mount(panel, { host })
  await view.press({ text: 'Start editor' })
  await view.press({ text: 'Open editor' })
  assert.equal(host.callsOf('shell.openExternal').length, 1)
  assert.deepEqual(view.errors, [])
  assert.deepEqual(view.refusals, [])
  await view.unmount()
})

test('hands a clip to the chosen agent', async () => {
  const asked: unknown[] = []
  const host = mockHost({
    requests: {
      'editor.state': (): EditorState => ({ state: 'no-uv' }),
      'agent.clip': (input: unknown) => {
        asked.push(input)
        return { ok: true }
      }
    }
  })
  const view = await mount(panel, { host })
  assert.ok(view.find({ role: 'button', text: 'Install uv' }))
  await view.type({ label: 'Video file or link' }, 'talk.mp4')
  await view.press({ text: 'Make the clip' })
  assert.deepEqual(asked, [{ agent: 'claude', video: 'talk.mp4', wish: '' }])
  await view.unmount()
})
