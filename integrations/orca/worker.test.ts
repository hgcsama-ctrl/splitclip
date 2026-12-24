import { assert, mockHost, mountWorker, test } from 'orca/testing'
import * as main from './worker'

test('launches an agent in the open workspace with the splitclip guide', async () => {
  const host = mockHost({
    results: {
      'workspace.readContext': { workspaceId: 'w1', branch: 'main', displayName: 'demo', terminals: [] },
      'agent.launch': { terminalId: 't1' }
    }
  })
  const worker = await mountWorker(main, { host })
  await worker.request('agent.clip', { agent: 'codex', video: ' talk.mp4 ', wish: '' })
  const [call] = host.callsOf('agent.launch')
  assert.match(JSON.stringify(call), /"workspaceId":"w1"/)
  assert.match(JSON.stringify(call), /Video: talk\.mp4\\n/)
  assert.deepEqual(worker.refusals, [])
  await worker.deactivate()
})
