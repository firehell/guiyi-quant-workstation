import { execFileSync, spawn } from 'node:child_process'
import { join, delimiter } from 'node:path'
import { createInterface } from 'node:readline'
import type { Plugin } from 'vite'

/** Start the read-only workstation API from the same checkout. */
export function marketDevelop(root: string): Plugin {
  let stopMarket: (() => Promise<void>) | undefined
  let stopWatching: (() => void) | undefined
  return {
    name: 'workstation-develop-market',
    async configureServer(server) {
      const api = join(root, 'services/quant-api')
      const python = process.env.GUIYI_DEVELOP_PYTHON || join(api, '.venv/bin/python')
      function startMarket(requestedPort = 0) {
        const child = spawn(python, ['-m', 'app.market_develop'], {
          cwd: root,
          env: {
            ...process.env,
            GUIYI_DEVELOP_MARKET_PORT: String(requestedPort),
            GUIYI_DEVELOP_CHECKOUT_COMMIT: execFileSync('git', ['rev-parse', 'HEAD'], { cwd: root, encoding: 'utf8' }).trim(),
            PYTHONPATH: [api, join(root, 'packages/quant-core')].join(delimiter),
          },
          stdio: ['ignore', 'pipe', 'inherit'],
        })
        const stop = () => {
          if (!child.killed) child.kill()
        }
        const closed = new Promise<void>(resolve => child.once('close', () => resolve()))
        stopMarket = () => {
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
        return new Promise<number>((resolve, reject) => {
          const timer = setTimeout(() => finish(new Error('DEVELOP_MARKET_START_TIMEOUT')), 30_000)
          const fail = () => finish(new Error('DEVELOP_MARKET_START_FAILED'))
          const ready = (line: string) => {
            const match = /^MARKET_DEVELOP_PORT=(\d+)$/.exec(line)
            if (match) finish(Number(match[1]))
          }
          function finish(result: number | Error) {
            clearTimeout(timer)
            child.off('error', fail)
            child.off('close', fail)
            output.off('line', ready)
            if (result instanceof Error) {
              stop()
              reject(result)
            } else resolve(result)
          }
          child.once('error', fail)
          child.once('close', fail)
          output.on('line', ready)
        })
      }
      const port = await startMarket()
      // Reload the API without changing Vite's proxy port.
      const paths = [join(api, 'app'), join(root, 'packages/quant-core')]
      server.watcher.add(paths)
      let reload: ReturnType<typeof setTimeout> | undefined
      let disposed = false
      let restarting = Promise.resolve()
      const reloadMarket = (event: string, file: string) => {
        if (!['add', 'change', 'unlink'].includes(event) || !file.endsWith('.py')
          || !paths.some(dir => file === dir || file.startsWith(dir + '/'))) return
        clearTimeout(reload)
        reload = setTimeout(() => {
          restarting = restarting.then(async () => {
            if (disposed) return
            await stopMarket?.()
            if (!disposed) await startMarket(port)
          }).catch(() => server.config.logger.error('DEVELOP_MARKET_RESTART_FAILED'))
        }, 300)
      }
      server.watcher.on('all', reloadMarket)
      stopWatching = () => {
        disposed = true
        server.watcher.off('all', reloadMarket)
        clearTimeout(reload)
      }
      server.httpServer?.once('close', stopWatching)
      const target = 'http://127.0.0.1:' + port
      server.config.server.proxy = {
        '/api': { target, changeOrigin: true, ws: true },
        '/healthz': { target, changeOrigin: true },
        '/ws': { target, changeOrigin: true, ws: true },
      }
    },
    async closeBundle() {
      stopWatching?.()
      await stopMarket?.()
    },
  }
}
