// Гейт прав панели подключений: прокси хоста не должен пропускать произвольный путь
// на порт службы. Проверяем и то, что разрешено, и то, что обязано быть отбито.
import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { fileURLToPath, pathToFileURL } from 'node:url'

// В рабочем дереве плагин лежит в plugins/, в репозитории — в panel/.
const candidates = ['../plugins/connectors-panel/index.js', '../panel/connectors-panel/index.js']
const found = candidates.find((rel) => existsSync(new URL(rel, import.meta.url)))
assert.ok(found, 'не найден index.js панели подключений')
const { pathAllowed } = await import(pathToFileURL(fileURLToPath(new URL(found, import.meta.url))).href)

test('operations разрешены — с параметром и без', () => {
  assert.equal(pathAllowed('/operations'), true)
  assert.equal(pathAllowed('/operations?provider=github'), true)
  assert.equal(pathAllowed('/operations?provider=google-workspace'), true)
})

test('справочник и подключения разрешены', () => {
  for (const p of ['/health', '/providers', '/check-all', '/connections',
    '/providers/brevo', '/connections/4b7358f9-0000-4000-8000-000000000001',
    '/connections/4b7358f9-0000-4000-8000-000000000001/secrets']) {
    assert.equal(pathAllowed(p), true, p)
  }
})

test('чужие и подозрительные пути отбиты', () => {
  for (const p of ['/metrics', '/operations/1', '/operations?provider=GitHub',
    '/operations?x=1', '/..', '/connections/../providers', '//providers',
    '/connections/zzz', '/admin']) {
    assert.equal(pathAllowed(p), false, p)
  }
})
