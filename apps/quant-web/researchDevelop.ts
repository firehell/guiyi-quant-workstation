import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import type { Plugin } from 'vite'

export function researchPreviewConfigured(root: string): boolean {
  return existsSync(join(root, '.run/research-preview/preview-backtest.sqlite3'))
}

export function researchDevelop(root: string): Plugin {
  let stopPreview: (() => Promise<void>) | undefined
  return {
    name: 'workstation-develop-research',
    async configureServer(server) {
      const python = process.env.GUIYI_DEVELOP_PYTHON || join(root, 'services/quant-api/.venv/bin/python')
      const child = spawn(python, ['-B', join(root, 'scripts/research/start_develop_preview.py')], {
        cwd: root, stdio: ['ignore', 'pipe', 'inherit'],
      })
      const stop = () => {
        if (!child.killed) child.kill()
      }
      const closed = new Promise<void>(resolve => child.once('close', () => resolve()))
      stopPreview = () => {
        stop()
        return closed
      }
      process.once('exit', stop)
      server.httpServer?.once('close', stop)
      child.once('close', () => {
        process.off('exit', stop)
        server.httpServer?.off('close', stop)
      })
      const output = createInterface({ input: child.stdout })
      try {
        await new Promise<void>((resolve, reject) => {
          const timer = setTimeout(() => finish(new Error('DEVELOP_RESEARCH_START_TIMEOUT')), 55000)
          const fail = () => finish(new Error('DEVELOP_RESEARCH_START_FAILED'))
          const ready = (line: string) => {
            if (line === 'RESEARCH_DEVELOP_READY=8013') finish()
          }
          function finish(error?: Error) {
            clearTimeout(timer)
            child.off('close', fail)
            output.off('line', ready)
            if (error) reject(error)
            else resolve()
          }
          child.once('close', fail)
          child.on('error', fail)
          output.on('line', ready)
        })
      } catch (error) {
        await stopPreview()
        throw error
      }
    },
    async closeBundle() {
      await stopPreview?.()
    },
  }
}
