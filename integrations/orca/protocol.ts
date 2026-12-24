// What the panel asks and the worker answers.
export {}

export type EditorState =
  | { state: 'stopped' | 'starting' | 'no-uv' }
  | { state: 'running'; url: string }
  | { state: 'failed'; error: string }

declare module 'orca' {
  interface PluginRequests {
    'editor.state': { output: EditorState }
    'editor.start': { output: EditorState }
    'editor.stop': { output: EditorState }
    /** Opens a terminal that runs uv's own installer. */
    'uv.install': { output: { ok: true } }
    'agent.clip': { input: { agent: string; video: string; wish: string }; output: { ok: true } }
  }
}
