import { spawn } from 'node:child_process'
import { join, delimiter } from 'node:path'
import { createInterface } from 'node:readline'
import type { Plugin } from 'vite'

/** Start the market reader from the same checkout and bind its proxy to that process. */
export function marketDevelop(root: string): Plugin {
  return {
    name: 'workstation-develop-market',
    async configureServer(server) {
      const api = join(root, 'services/quant-api')
      const python = process.env.GUIYI_DEVELOP_PYTHON || join(api, '.venv/bin/python')
      const child = spawn(python, ['-m', 'app.market_develop'], {
        cwd: root,
        env: { ...process.env, PYTHONPATH: [api, join(root, 'packages/quant-core')].join(delimiter) },
        stdio: ['ignore', 'pipe', 'inherit'],
      })
      const stop = () => { child.kill() }
      process.once('exit', stop)
      server.httpServer?.once('close', stop)
      child.once('exit', () => { process.removeListener('exit', stop) })
      const output = createInterface({ input: child.stdout })
      const port = await new Promise<number>((resolve, reject) => {
        const timer = setTimeout(() => { stop(); reject(new Error('DEVELOP_MARKET_START_TIMEOUT')) }, 30000)
        function fail() { clearTimeout(timer); reject(new Error('DEVELOP_MARKET_START_FAILED')) }
        child.once('error', fail)
        child.once('exit', fail)
        output.on('line', line => {
          const match = /^MARKET_DEVELOP_PORT=(\d+)$/.exec(line)
          if (!match) return
          clearTimeout(timer)
          child.off('exit', fail)
          resolve(Number(match[1]))
        })
      })
      // Vite already watches the frontend. Restart the same pair on edits to
      // Python market readers so a refreshed tab cannot keep old API code.
      const paths = ['market_data', 'api', 'reference_trading'].map(dir => join(api, 'app', dir))
      paths.push(join(api, 'app/market_develop.py'), join(root, 'packages/quant-core'))
      server.watcher.add(paths)
      let reload: ReturnType<typeof setTimeout> | undefined
      server.watcher.on('all', (event, file) => {
        if (!['add', 'change', 'unlink'].includes(event) || !file.endsWith('.py')
          || !paths.some(dir => file === dir || file.startsWith(dir + '/'))) return
        clearTimeout(reload)
        reload = setTimeout(() => { void server.restart() }, 300)
      })
      server.httpServer?.once('close', () => clearTimeout(reload))
      const target = 'http://127.0.0.1:' + port
      const { '/api': defaultApi, ...ownedRoutes } = server.config.server.proxy ?? {}
      server.config.server.proxy = {
        ...ownedRoutes,
        '^/api/(?:market/|v1/(?:market/|reference-trading/|newow/backtests/|trade-journal/observations(?:\\?|$)))': {
          target, changeOrigin: true, ws: true,
        },
        // The overlay uses published fills. The develop Backtest Center has its own store.
        '^/api/v1/backtests/runs/[0-9a-f]{32}/fills\\?(?:[^&]*&)*chart_anchors=true(?:&|$)': {
          target, changeOrigin: true,
        },
        ...(defaultApi ? { '/api': defaultApi } : {}),
      }
    },
  }
}
