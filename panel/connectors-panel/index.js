// Connectors panel — Host half.
//
// The panel is a thin proxy: the registry, encryption and database live in
// `conn_api.py` on 127.0.0.1:8010 (one implementation for CLI and browser), and this
// file only forwards `/api/connectors/…` to it, adding the shared token from
// `~/.dsh/conn/api-token`. Nothing secret passes through the browser: the client sends
// a value once, the Host hands it to the service, the service encrypts it and answers
// with a hint only.

import { readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

const PREFIX = '/plugin/connectors-panel'
const API = `${PREFIX}/api`
const UPSTREAM = 'http://127.0.0.1:8010'
const TOKEN_FILE = join(homedir(), '.dsh', 'conn', 'api-token')
const MAX_BODY = 8192
const TIMEOUT_MS = 20_000

/** JSON answer, never cached: the panel refreshes after every write. */
function send(res, code, payload) {
  res.writeHead(code, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
  })
  res.end(JSON.stringify(payload))
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    let size = 0
    const parts = []
    req.on('data', (chunk) => {
      size += chunk.length
      if (size > MAX_BODY) {
        reject(new Error('request body is too large'))
        req.destroy()
        return
      }
      parts.push(chunk)
    })
    req.on('end', () => resolve(Buffer.concat(parts).toString('utf8')))
    req.on('error', reject)
  })
}

/**
 * Only the paths the service actually serves are forwarded: a path that escaped the
 * prefix could otherwise reach an unrelated endpoint on the same port.
 */
export function pathAllowed(rest) {
  if (typeof rest !== 'string' || !rest.startsWith('/')) return false
  if (rest.includes('..') || rest.includes('//')) return false
  if (rest === '/health' || rest === '/providers' || rest === '/check-all' || rest === '/connections') return true
  // Операции: без параметра — весь справочник, с параметром — один провайдер.
  if (rest === '/operations' || /^\/operations\?provider=[a-z][a-z0-9-]{1,30}$/.test(rest)) return true
  if (/^\/providers\/[a-z][a-z0-9-]{1,30}$/.test(rest)) return true
  return /^\/connections\/[0-9a-f-]{36}(\/(secret|secrets|check|scope|transport|edit|touch))?$/.test(rest)
}

function tokenOf() {
  return readFileSync(TOKEN_FILE, 'utf8').trim()
}

async function forward(req, res, rest) {
  if (!pathAllowed(rest)) {
    send(res, 400, { error: 'path not allowed' })
    return
  }
  const method = req.method === 'POST' || req.method === 'DELETE' ? req.method : 'GET'
  const headers = { 'x-conn-token': tokenOf() }
  let body
  if (method !== 'GET') {
    body = await readBody(req)
    headers['content-type'] = 'application/json'
  }
  const upstream = await fetch(UPSTREAM + rest, {
    method,
    headers,
    body,
    signal: AbortSignal.timeout(TIMEOUT_MS),
  })
  const text = await upstream.text()
  res.writeHead(upstream.status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
  })
  res.end(text)
}

export function apply(ctx) {
  const routes = [
    {
      kind: 'exact',
      path: `${PREFIX}/ready`,
      handler(_req, res) {
        try {
          tokenOf()
          send(res, 200, { ready: true })
        } catch (error) {
          send(res, 503, { ready: false, error: String(error?.message ?? error) })
        }
      },
    },
    {
      kind: 'prefix',
      path: API,
      async handler(req, res) {
        try {
          const url = new URL(req.url ?? '/', 'http://127.0.0.1')
          await forward(req, res, url.pathname.slice(API.length) || '/health')
        } catch (error) {
          send(res, 502, { error: String(error?.message ?? error) })
        }
      },
    },
  ]

  let webCtx = null
  try {
    webCtx = typeof ctx.inject === 'function' ? null : { webServer: ctx.get?.('webServer') }
  } catch {
    webCtx = null
  }

  const mount = (server) => {
    if (server === null || server === undefined || typeof server.register !== 'function') return
    const disposers = []
    for (const route of routes) {
      try {
        disposers.push(server.register(route))
      } catch (error) {
        ctx.logger?.warn?.(`connectors-panel: could not register ${route.path}: ${String(error?.message ?? error)}`)
      }
    }
    ctx.effect(() => () => {
      for (const dispose of disposers) {
        try { dispose() } catch { /* unloading twice must not throw */ }
      }
    }, 'connectors-panel routes')
    ctx.logger?.info?.(`connectors-panel: ${API} → ${UPSTREAM}`)
  }

  if (webCtx !== null) {
    mount(webCtx.webServer)
    return
  }
  if (typeof ctx.inject === 'function') {
    ctx.inject(['webServer'], (injected) => { mount(injected?.webServer) })
  }
}
