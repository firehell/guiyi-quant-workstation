import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { marketDevelop } from './marketDevelop.ts'
import { readReleaseVersion } from './scripts/readReleaseVersion.mjs'
import { fileURLToPath, URL } from 'node:url'
import { execFileSync } from 'node:child_process'
import { candidatePreviewPlugin, candidatePreviewProxy, candidatePreviewWebPort, resolveCandidateOrigin } from './previewProxy.ts'
import { previewInstant } from './src/utils/candidatePreviewInstant.ts'


// https://vite.dev/config/
export default defineConfig(({ mode, command }) => {
  const apiProxyTarget = mode === 'develop' ? 'http://127.0.0.1:8002' : process.env.VITE_PROXY_API_TARGET || 'http://127.0.0.1:8000'
  const wsProxyTarget = mode === 'develop' ? 'ws://127.0.0.1:8002' : process.env.VITE_PROXY_WS_TARGET || apiProxyTarget.replace(/^http/, 'ws')
  const strategyProxyTarget = mode === 'develop' ? process.env.VITE_STRATEGY_API_TARGET : undefined
  const candidate = mode === 'candidate-preview'
  const cutoff = process.env.GUIYI_PREVIEW_AS_OF || ''
  const defaultWeekly = candidate && process.env.GUIYI_PREVIEW_DEFAULT_WEEKLY === '1'
  const instant = candidate && !defaultWeekly ? previewInstant(cutoff) : null
  if (candidate && (command !== 'serve'
    || (defaultWeekly ? cutoff !== '' : instant === null || instant > BigInt(Date.now()) * 1_000_000n))) {
    throw new Error('PREVIEW_CUTOFF_INVALID_OR_NOT_DEV_SERVER')
  }
  const candidateOrigin = candidate ? resolveCandidateOrigin() : 'http://127.0.0.1:8010'
  if (candidate && !/^http:\/\/127\.0\.0\.1:801[012]$/.test(candidateOrigin)) {
    throw new Error('PREVIEW_CANDIDATE_ORIGIN_INVALID')
  }
  const useLocalMarket = mode === 'develop' && command === 'serve'
  const codeSha = candidate ? execFileSync('git', ['rev-parse', 'HEAD'], {
    cwd: fileURLToPath(new URL('../../', import.meta.url)), encoding: 'utf8',
  }).trim() : ''
  if (candidate && !/^[0-9a-f]{40}$/.test(codeSha)) throw new Error('PREVIEW_CODE_IDENTITY_UNAVAILABLE')
  return {
    envDir: fileURLToPath(new URL('../../', import.meta.url)),
    plugins: [
      vue(),
      ...(useLocalMarket ? [marketDevelop(fileURLToPath(new URL('../../', import.meta.url)))] : []),
      ...(candidate ? [candidatePreviewPlugin(candidateOrigin)] : []),
    ],
    define: {
      'import.meta.env.VITE_APP_VERSION': JSON.stringify(readReleaseVersion()),
      'import.meta.env.VITE_CANDIDATE_PREVIEW': JSON.stringify(candidate ? '1' : '0'),
      'import.meta.env.VITE_PREVIEW_AS_OF': JSON.stringify(candidate ? cutoff : ''),
      'import.meta.env.VITE_PREVIEW_DEFAULT_WEEKLY': JSON.stringify(defaultWeekly ? '1' : '0'),
      'import.meta.env.VITE_PREVIEW_CODE_SHA': JSON.stringify(codeSha),
      ...(useLocalMarket ? {
        'import.meta.env.VITE_GUIYI_MARKET_FOUNDATION': JSON.stringify('1'),
      } : {}),
      ...(mode === 'develop' ? {
        'import.meta.env.VITE_API_BASE_URL': JSON.stringify('/api/v1'),
        'import.meta.env.VITE_MARKET_WS_URL': JSON.stringify(''),
      } : {}),
      ...(candidate ? {
        'import.meta.env.VITE_PREVIEW_CANDIDATE_ORIGIN': JSON.stringify(candidateOrigin),
        'import.meta.env.VITE_API_BASE_URL': JSON.stringify('/api/v1'),
        'import.meta.env.VITE_MARKET_WS_URL': JSON.stringify(''),
      } : {}),
    },
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    build: {
      chunkSizeWarningLimit: 600,
      rolldownOptions: {
        output: {
          codeSplitting: {
            groups: [
              {
                name: 'date-vendor',
                test: /node_modules[\\/](date-fns|date-fns-tz)[\\/]/,
                priority: 10,
                maxSize: 350 * 1024,
              },
            ],
          },
        },
      },
    },
    server: {
      host: candidate ? '127.0.0.1' : '0.0.0.0',
      port: candidate ? candidatePreviewWebPort(candidateOrigin) : 5173,
      strictPort: candidate,
      proxy: candidate ? candidatePreviewProxy(candidateOrigin) : {
        ...(strategyProxyTarget ? {
          '^/api/v1/strategies(?:[/?]|$)': { target: strategyProxyTarget, changeOrigin: true },
          '^/api/v1/reference-trading/newow/trade-endpoint(?:[?]|$)': { target: strategyProxyTarget, changeOrigin: true },
          '^/api/v1/reference-trading/streams(?:/[^/?]+/(?:trades|signals|summary))?(?:[?]|$)': { target: strategyProxyTarget, changeOrigin: true },
        } : {}),
        '/api': {
          target: apiProxyTarget,
          changeOrigin: true,
          ws: true,
        },
        '/healthz': {
          target: apiProxyTarget,
          changeOrigin: true,
        },
        '/ws': {
          target: wsProxyTarget,
          ws: true,
        },
      },
    },
  }
})
