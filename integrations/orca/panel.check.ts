import { defineCheck } from 'orca/testing'

export default defineCheck({
  ready: { requests: { 'editor.state': () => ({ state: 'running', url: 'http://127.0.0.1:5000/' }) } },
  missing: { requests: { 'editor.state': () => ({ state: 'no-uv' }) } },
  failed: { requests: { 'editor.state': () => ({ state: 'failed', error: 'No CJK font was found' }) } }
})
