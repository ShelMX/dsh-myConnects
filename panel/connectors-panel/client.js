// Connectors — browser half of the DSH plugin.
//
// Two seats: a full page in the `main` slot (opened from the sidebar row that the shell
// renders for `sidebar.panellist`) and one pill in the composer row that jumps there. The
// rule this file follows: a secret is typed here and leaves the browser exactly once, inside
// one POST body for the whole form; the answer carries only hints (`…AB12`). Stored secrets
// are never read back into the page.

window.__ModuleLoader__.load({
  id: '@local/connectors-panel',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const { useEffect, useMemo, useState } = React

    const API = '/plugin/connectors-panel/api'
    const PANEL = 'dsh-connectors'
    const LOG = '[connectors-panel]'

    async function api(path, method = 'GET', body) {
      const res = await fetch(API + path, {
        method,
        headers: body === undefined ? undefined : { 'content-type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`)
      return data
    }

    // ---- palette: the page lives inside the shipped shell, so tokens come from CSS vars
    // with explicit fallbacks (the old overlay broke on light themes without them).
    const C = {
      text: 'var(--dsh-text, #e6e8ec)',
      dim: 'var(--dsh-text-secondary, rgba(230,232,236,0.62))',
      line: 'var(--dsh-border, rgba(160,170,190,0.28))',
      card: 'var(--dsh-surface, rgba(160,170,190,0.06))',
      accent: 'var(--dsh-accent, #6aa9ff)',
      ok: '#4caf6a',
      bad: '#e0574f',
      warn: '#c9a227',
    }
    const SCOPE = { common: 'общая', personal: 'личная' }
    const TRANSPORT = { direct: 'напрямую', vps: 'через релей' }
    // Политика конфиденциальности вынесена в интерфейс: этого требует проверка Google OAuth
    // (страница политики должна быть доступна прямо из приложения, а не только с сайта).
    const PRIVACY_URL = 'https://usemyai.online/privacy'
    const STATUS = {
      ok: { label: 'связь есть', tone: C.ok },
      fail: { label: 'нет связи', tone: C.bad },
      unchecked: { label: 'не проверялся', tone: C.warn },
    }

    const btn = (extra) => ({
      padding: '6px 12px', fontSize: 12, borderRadius: 7, cursor: 'pointer', font: 'inherit',
      border: `1px solid ${C.line}`, background: 'transparent', color: C.text, ...extra,
    })
    const field = {
      width: '100%', boxSizing: 'border-box', padding: '7px 9px', fontSize: 12.5, borderRadius: 7,
      border: `1px solid ${C.line}`, background: 'rgba(160,170,190,0.08)', color: C.text, font: 'inherit',
    }
    const labelText = { fontSize: 11, color: C.dim, marginBottom: 4, display: 'block' }
    const chipStyle = (active) => ({
      padding: '4px 10px', fontSize: 11.5, borderRadius: 999, cursor: 'pointer', font: 'inherit',
      border: `1px solid ${active ? C.accent : C.line}`,
      background: active ? 'rgba(106,169,255,0.16)' : 'transparent',
      color: active ? C.accent : C.dim,
    })

    // ------------------------------------------------------------------ shared store

    const store = {
      providers: [], connections: [], operations: [], loading: false, error: '', notice: '', loaded: false,
      listeners: new Set(),
    }
    const emit = () => { for (const fn of store.listeners) fn() }

    async function load() {
      store.loading = true
      store.error = ''
      emit()
      try {
        const [p, c, o] = await Promise.all([api('/providers'), api('/connections'), api('/operations')])
        store.providers = p.providers || []
        store.connections = c.connections || []
        store.operations = o.operations || []
        store.loaded = true
      } catch (err) {
        store.error = err.message
      } finally {
        store.loading = false
        emit()
      }
    }

    function useStore() {
      const [, bump] = useState(0)
      useEffect(() => {
        const fn = () => bump((n) => n + 1)
        store.listeners.add(fn)
        if (!store.loaded && !store.loading) load()
        return () => { store.listeners.delete(fn) }
      }, [])
      return store
    }

    function say(text) {
      store.notice = text
      emit()
      window.setTimeout(() => { if (store.notice === text) { store.notice = ''; emit() } }, 5000)
    }

    const providerOf = (code) => store.providers.find((p) => p.code === code)

    // ------------------------------------------------------------------ page pieces

    function StatusBadge({ status }) {
      const spec = STATUS[status] || STATUS.unchecked
      return h('span', {
        style: { fontSize: 10.5, padding: '2px 8px', borderRadius: 999, border: `1px solid ${spec.tone}`, color: spec.tone, whiteSpace: 'nowrap' },
      }, spec.label)
    }

    function Row({ item, active, onPick }) {
      const p = providerOf(item.provider)
      return h('button', {
        onClick: () => onPick(item.id),
        style: {
          display: 'block', width: '100%', textAlign: 'left', cursor: 'pointer', font: 'inherit',
          padding: '9px 10px', borderRadius: 8, marginBottom: 4,
          border: `1px solid ${active ? C.accent : 'transparent'}`,
          background: active ? 'rgba(106,169,255,0.10)' : 'transparent', color: C.text,
        },
      },
        h('div', { style: { display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 } },
          h('span', { style: { fontSize: 12.5, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } }, item.label),
          h('span', { style: { marginLeft: 'auto' } }, h(StatusBadge, { status: item.status }))),
        h('div', { style: { fontSize: 11, color: C.dim, marginTop: 3, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } },
          (p && p.title) || item.provider),
        h('div', { style: { fontSize: 10.5, color: C.dim, marginTop: 2 } },
          `${SCOPE[item.scope] || item.scope} · ${TRANSPORT[item.transport] || item.transport} · полей ${item.secrets.length}`,
          item.used ? ` · использован ${item.used}` : ' · не использовался'),
        // Ссылки и число методов видны в списке, не только в карточке: иначе
        // «где документация» — законный вопрос.
        (p && (p.docsUrl || store.operations.some((o) => o.provider === item.provider)))
          ? h('div', { style: { display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'baseline', marginTop: 3, fontSize: 10.5 } },
              h('span', { style: { color: C.dim } }, `методов ${store.operations.filter((o) => o.provider === item.provider).length}`),
              p && p.docsUrl ? h('a', {
                href: p.docsUrl, target: '_blank', rel: 'noreferrer',
                onClick: (e) => e.stopPropagation(),
                style: { color: C.accent, textDecoration: 'none' },
              }, 'документация API') : null)
          : null)
    }

    function Editor({ item }) {
      const provider = providerOf(item.provider)
      const fields = (provider && provider.fields) || []
      const [draft, setDraft] = useState({})
      const [meta, setMeta] = useState({ label: item.label, description: item.description || '' })
      const [busy, setBusy] = useState('')
      const [result, setResult] = useState(null)

      useEffect(() => {
        setDraft({})
        setMeta({ label: item.label, description: item.description || '' })
        setResult(null)
      }, [item.id, item.label, item.description])

      const run = async (name, fn) => {
        setBusy(name)
        try {
          const out = await fn()
          if (out && out.note) setResult({ ok: out.ok !== false, note: out.note })
          await load()
        } catch (err) {
          setResult({ ok: false, note: err.message })
        } finally {
          setBusy('')
        }
      }

      const missing = fields.filter((f) => !item.secrets.includes(f))

      const saveAll = () => run('save', async () => {
        const values = Object.fromEntries(Object.entries(draft).filter(([, v]) => String(v).trim()))
        let savedFields = []
        if (Object.keys(values).length) {
          const out = await api(`/connections/${item.id}/secrets`, 'POST', { values })
          savedFields = out.saved || []
          setDraft({})
        }
        if (meta.label !== item.label || (meta.description || '') !== (item.description || '')) {
          await api(`/connections/${item.id}/edit`, 'POST', meta)
        }
        say(savedFields.length ? `сохранено: ${savedFields.join(', ')}` : 'название и описание обновлены')
        return { ok: true, note: savedFields.length ? `поля: ${savedFields.join(', ')}` : 'текст обновлён' }
      })

      return h('div', null,
        h('div', { style: { display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' } },
          h('div', { style: { fontSize: 15, fontWeight: 650 } }, item.label),
          h(StatusBadge, { status: item.status }),
          h('span', { style: { fontSize: 11.5, color: C.dim } }, (provider && provider.title) || item.provider),
          (provider && (provider.docsUrl || provider.supportUrl)) ? h('div', { style: { fontSize: 11, display: 'flex', gap: 10, flexWrap: 'wrap', width: '100%' } },
            provider.docsUrl ? h('a', { href: provider.docsUrl, target: '_blank', rel: 'noreferrer', style: { color: C.accent } }, 'документация API') : null,
            provider.supportUrl ? h('a', { href: provider.supportUrl, target: '_blank', rel: 'noreferrer', style: { color: C.accent } }, 'техподдержка') : null,
            provider.supportNote ? h('span', { style: { color: C.dim } }, provider.supportNote) : null) : null,
          (() => {
            const ops = store.operations.filter((o) => o.provider === item.provider)
            if (!ops.length) return null
            const tone = { read: C.dim, write: C.accent, irreversible: C.bad }
            return h('div', { style: { width: '100%', marginTop: 6, fontSize: 11 } },
              h('div', { style: { color: C.dim, marginBottom: 4 } }, `Операции (${ops.length}) — что агенту разрешено делать через этот доступ`),
              h('div', { style: { display: 'grid', gap: 3 } },
                ops.map((o) => h('div', { key: o.id, style: { display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap' } },
                  h('span', { style: { fontSize: 9.5, padding: '1px 6px', borderRadius: 999, border: `1px solid ${tone[o.side] || C.dim}`, color: tone[o.side] || C.dim } }, o.side),
                  h('span', { style: { color: C.text } }, o.id),
                  h('span', { style: { color: C.dim } }, o.title),
                  o.limit && o.limit.requests ? h('span', { style: { color: C.dim } }, `${o.limit.requests}/${o.limit.per || ''}`) : null))))
          })(),
          h('div', { style: { marginLeft: 'auto', display: 'flex', gap: 6 } },
            h('button', {
              style: btn(), disabled: busy === 'check',
              onClick: () => run('check', () => api(`/connections/${item.id}/check`, 'POST', {})),
            }, busy === 'check' ? 'Проверяю…' : 'Проверить'),
            h('button', {
              style: btn({ borderColor: C.bad, color: C.bad }),
              onClick: () => {
                if (!window.confirm(`Удалить подключение «${item.label}»?`)) return
                run('del', async () => { await api(`/connections/${item.id}`, 'DELETE'); return { ok: true, note: 'удалено' } })
              },
            }, 'Удалить'))),

        item.note ? h('div', { style: { marginTop: 8, fontSize: 11.5, color: item.status === 'ok' ? C.ok : C.bad } }, item.note) : null,
        result ? h('div', { style: { marginTop: 6, fontSize: 11.5, color: result.ok ? C.ok : C.bad } }, result.note) : null,

        h('div', { style: { display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, marginTop: 14 } },
          h('div', null, h('span', { style: labelText }, 'Название'), h('input', {
            style: field, value: meta.label, onChange: (e) => setMeta({ ...meta, label: e.target.value }),
          })),
          h('div', null, h('span', { style: labelText }, 'Для чего этот доступ'), h('input', {
            style: field, value: meta.description, placeholder: 'например: отправка рассылки Times',
            onChange: (e) => setMeta({ ...meta, description: e.target.value }),
          }))),

        h('div', { style: { display: 'flex', gap: 6, marginTop: 12, flexWrap: 'wrap', alignItems: 'center' } },
          h('button', {
            style: chipStyle(false),
            onClick: () => run('scope', () => api(`/connections/${item.id}/scope`, 'POST', { kind: item.scope === 'common' ? 'personal' : 'common' })),
          }, `доступ: ${SCOPE[item.scope] || item.scope}`),
          h('button', {
            style: chipStyle(item.transport === 'vps'),
            onClick: () => run('transport', () => api(`/connections/${item.id}/transport`, 'POST', { kind: item.transport === 'vps' ? 'direct' : 'vps' })),
          }, `транспорт: ${TRANSPORT[item.transport] || item.transport}`),
          h('span', { style: { fontSize: 11, color: C.dim } },
            item.used ? `последнее использование: ${item.used}` : 'ещё не использовался')),

        h('div', { style: { marginTop: 16, display: 'flex', gap: 8, alignItems: 'baseline' } },
          h('div', { style: { fontSize: 12, fontWeight: 600 } }, 'Поля'),
          missing.length ? h('span', { style: { fontSize: 11.5, color: C.warn } }, `не заполнено: ${missing.join(', ')}`) : null),
        h('div', { style: { display: 'grid', gap: 8, marginTop: 8 } },
          fields.map((f) => {
            const stored = item.secrets.includes(f)
            const hint = (item.hints && item.hints[f]) || ''
            return h('div', { key: f, style: { display: 'grid', gridTemplateColumns: '190px 1fr', gap: 10, alignItems: 'center' } },
              h('div', { style: { fontSize: 11.5, color: stored ? C.text : C.dim, overflowWrap: 'anywhere' } },
                f,
                stored ? h('span', { style: { color: C.ok, marginLeft: 6 } }, `✓ ${hint}`) : null),
              h('input', {
                style: field, type: 'password', autoComplete: 'off',
                placeholder: stored ? 'заменить значение (пусто — оставить как есть)' : 'вставьте значение',
                value: draft[f] || '',
                onChange: (e) => setDraft({ ...draft, [f]: e.target.value }),
              }))
          })),

        h('div', { style: { display: 'flex', gap: 8, marginTop: 14, alignItems: 'center' } },
          h('button', {
            style: btn({ background: 'rgba(106,169,255,0.16)', borderColor: C.accent, color: C.accent }),
            disabled: busy === 'save', onClick: saveAll,
          }, busy === 'save' ? 'Сохраняю…' : 'Сохранить'),
          h('span', { style: { fontSize: 11, color: C.dim } },
            'одна кнопка на всю форму; значения уходят зашифрованными и обратно не читаются')))
    }

    function NewConnection({ onNeedProvider }) {
      const providers = store.providers
      const [form, setForm] = useState({ provider: '', label: '', description: '', scope: 'common', transport: '' })
      const [open, setOpen] = useState(false)
      const [error, setError] = useState('')
      if (!open) {
        return h('button', { style: btn({ width: '100%', marginTop: 6 }), onClick: () => setOpen(true) }, '＋ Новое подключение')
      }
      const p = providers.find((x) => x.code === form.provider)
      return h('div', { style: { border: `1px solid ${C.line}`, borderRadius: 9, padding: 12, marginTop: 8 } },
        h('div', { style: { fontSize: 12.5, fontWeight: 600, marginBottom: 8 } }, 'Новое подключение'),
        h('div', { style: { display: 'grid', gap: 8 } },
          h('div', null, h('span', { style: labelText }, 'Провайдер'), h('select', {
            style: field, value: form.provider, onChange: (e) => setForm({ ...form, provider: e.target.value }),
          }, h('option', { value: '' }, 'выберите…'), providers.map((x) => h('option', { key: x.code, value: x.code }, x.title)))),
          h('div', null, h('span', { style: labelText }, 'Метка (что это за доступ)'), h('input', {
            style: field, value: form.label, placeholder: 'например: рассылка Times',
            onChange: (e) => setForm({ ...form, label: e.target.value }),
          })),
          h('div', null, h('span', { style: labelText }, 'Описание (необязательно)'), h('input', {
            style: field, value: form.description, onChange: (e) => setForm({ ...form, description: e.target.value }),
          }))),
        // Каталог закрыт: провайдера может не быть вовсе (как было с Календарём Яндекса).
        h('div', { style: { display: 'flex', alignItems: 'center', gap: 8, marginTop: 10, flexWrap: 'wrap' } },
          h('span', { style: { fontSize: 11.5, color: C.dim } }, 'Нет нужного провайдера?'),
          h('button', {
            style: btn({ padding: '3px 10px', fontSize: 11.5 }),
            onClick: () => { setOpen(false); if (onNeedProvider) onNeedProvider() },
          }, '＋ Своя интеграция'),
          h('span', { style: { fontSize: 11.5, color: C.dim } }, '— задать свои поля и адрес проверки')),
        p && p.fields.length ? h('div', { style: { fontSize: 11, color: C.dim, marginTop: 8 } }, `поля появятся после создания: ${p.fields.join(', ')}`) : null,
        error ? h('div', { style: { fontSize: 11.5, color: C.bad, marginTop: 8 } }, error) : null,
        h('div', { style: { display: 'flex', gap: 8, marginTop: 12 } },
          h('button', {
            style: btn({ background: 'rgba(106,169,255,0.16)', borderColor: C.accent, color: C.accent }),
            onClick: async () => {
              setError('')
              try {
                await api('/connections', 'POST', {
                  provider: form.provider, label: form.label, description: form.description, scope: form.scope,
                  transport: form.transport || (p && p.transport) || 'direct',
                })
                setForm({ provider: '', label: '', description: '', scope: 'common', transport: '' })
                setOpen(false)
                await load()
              } catch (err) { setError(err.message) }
            },
          }, 'Добавить'),
          h('button', { style: btn(), onClick: () => setOpen(false) }, 'Отмена')))
    }

    function NewProvider({ autoOpen, onOpened }) {
      const [open, setOpen] = useState(false)
      React.useEffect(() => {
        if (autoOpen) {
          setOpen(true)
          if (onOpened) onOpened()
        }
      }, [autoOpen])
      const [error, setError] = useState('')
      const [f, setF] = useState({ code: '', title: '', transport: 'direct', fields: '', checkUrl: '', checkHeader: '', notes: '' })
      if (!open) {
        return h('button', { style: btn(), onClick: () => setOpen(true) }, '＋ Своя интеграция')
      }
      const create = async () => {
        setError('')
        try {
          await api('/providers', 'POST', {
            ...f, fields: f.fields.split(',').map((x) => x.trim()).filter(Boolean),
            checkHeader: f.checkHeader || undefined, checkUrl: f.checkUrl || undefined,
          })
          setOpen(false)
          await load()
          say('своя интеграция создана — добавьте подключение')
        } catch (err) { setError(err.message) }
      }
      return h('div', { style: { border: `1px dashed ${C.line}`, borderRadius: 9, padding: 12, marginTop: 8 } },
        h('div', { style: { fontSize: 12.5, fontWeight: 600, marginBottom: 8 } }, 'Своя интеграция'),
        h('div', { style: { display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 } },
          h('div', null, h('span', { style: labelText }, 'Код (латиница)'), h('input', { style: field, value: f.code, onChange: (e) => setF({ ...f, code: e.target.value }) })),
          h('div', null, h('span', { style: labelText }, 'Название'), h('input', { style: field, value: f.title, onChange: (e) => setF({ ...f, title: e.target.value }) }))),
        h('div', { style: { marginTop: 8 } }, h('span', { style: labelText }, 'Поля через запятую (A-Z, цифры, _)'), h('input', {
          style: field, value: f.fields, placeholder: 'API_KEY, BASE_URL', onChange: (e) => setF({ ...f, fields: e.target.value }),
        })),
        h('div', { style: { display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginTop: 8 } },
          h('div', null, h('span', { style: labelText }, 'Адрес проверки (https://, можно пусто)'), h('input', { style: field, value: f.checkUrl, onChange: (e) => setF({ ...f, checkUrl: e.target.value }) })),
          h('div', null, h('span', { style: labelText }, 'Заголовок проверки'), h('input', {
            style: field, value: f.checkHeader, placeholder: 'Authorization: Bearer {API_KEY}', onChange: (e) => setF({ ...f, checkHeader: e.target.value }),
          }))),
        h('div', { style: { marginTop: 8 } }, h('span', { style: labelText }, 'Заметки (как получить значения)'), h('input', {
          style: field, value: f.notes, onChange: (e) => setF({ ...f, notes: e.target.value }),
        })),
        error ? h('div', { style: { fontSize: 11.5, color: C.bad, marginTop: 8 } }, error) : null,
        h('div', { style: { display: 'flex', gap: 8, marginTop: 12 } },
          h('button', { style: btn({ background: 'rgba(106,169,255,0.16)', borderColor: C.accent, color: C.accent }), onClick: create }, 'Создать'),
          h('button', { style: btn(), onClick: () => setOpen(false) }, 'Отмена')))
    }

    function Page() {
      const s = useStore()
      const [selected, setSelected] = useState(null)
      const [filter, setFilter] = useState('all')
      const [checkingAll, setCheckingAll] = useState(false)
      const [catalogOpen, setCatalogOpen] = useState(false)
      const [newProvider, setNewProvider] = useState(false)

      const items = useMemo(() => {
        if (filter === 'problems') return s.connections.filter((c) => c.status === 'fail')
        if (filter === 'unchecked') return s.connections.filter((c) => c.status === 'unchecked')
        if (filter === 'used') return s.connections.filter((c) => c.used)
        return s.connections
      }, [s.connections, filter])

      const current = s.connections.find((c) => c.id === selected) || null

      return h('div', {
        style: { height: '100%', overflow: 'auto', padding: '22px 26px 40px', color: C.text, maxWidth: 1180, margin: '0 auto', boxSizing: 'border-box' },
      },
        h('div', { style: { display: 'flex', alignItems: 'baseline', gap: 12, flexWrap: 'wrap' } },
          h('div', { style: { fontSize: 20, fontWeight: 650 } }, 'Подключения'),
          h('div', { style: { fontSize: 12, color: C.dim } }, 'реестр доступов: что есть, что проверено, где сломано'),
          h('div', { style: { marginLeft: 'auto', display: 'flex', gap: 8 } },
            h('button', {
              style: btn(), disabled: checkingAll,
              onClick: async () => {
                setCheckingAll(true)
                try {
                  const out = await api('/check-all', 'POST', {})
                  say(`проверено ${out.results.length}, в порядке ${out.ok}`)
                  await load()
                } catch (err) { say(err.message) } finally { setCheckingAll(false) }
              },
            }, checkingAll ? 'Проверяю все…' : 'Проверить все'),
            h('button', { style: btn(), onClick: () => load() }, 'Обновить'))),

        s.error ? h('div', { style: { marginTop: 12, color: C.bad, fontSize: 12 } }, s.error) : null,
        s.notice ? h('div', { style: { marginTop: 12, color: C.ok, fontSize: 12 } }, s.notice) : null,

        h('div', { style: { display: 'flex', gap: 6, marginTop: 16, flexWrap: 'wrap' } },
          [['all', 'все'], ['problems', 'проблемы'], ['unchecked', 'не проверены'], ['used', 'используются']].map(([id, text]) =>
            h('button', { key: id, style: chipStyle(filter === id), onClick: () => setFilter(id) }, text))),

        h('div', { style: { display: 'grid', gridTemplateColumns: 'minmax(280px, 320px) minmax(0, 1fr)', gap: 22, marginTop: 16, alignItems: 'start' } },
          h('div', null,
            s.loading && !s.connections.length ? h('div', { style: { fontSize: 12, color: C.dim } }, 'Загружаю…') : null,
            !s.connections.length && !s.loading ? h('div', { style: { fontSize: 12, color: C.dim } }, 'Пока ни одного подключения.') : null,
            items.map((item) => h(Row, { key: item.id, item, active: item.id === selected, onPick: setSelected })),
            h(NewConnection, { onNeedProvider: () => setNewProvider(true) }),
            h(NewProvider, { autoOpen: newProvider, onOpened: () => setNewProvider(false) }),
            h('div', { style: { marginTop: 18 } },
              h('button', { style: chipStyle(catalogOpen), onClick: () => setCatalogOpen(!catalogOpen) }, `какие бывают (${s.providers.length})`),
              catalogOpen ? h('div', { style: { marginTop: 8, display: 'grid', gap: 5 } },
                s.providers.map((p) => h('div', { key: p.code, style: { fontSize: 11.5, color: C.dim } },
                  h('span', { style: { color: C.text } }, p.title),
                  p.custom ? h('span', { style: { color: C.accent, marginLeft: 6 } }, 'своя') : null,
                  h('span', { style: { marginLeft: 6 } }, `· ${(p.fields || []).length} полей · ${TRANSPORT[p.transport] || p.transport}`),
                  p.notes ? h('div', { style: { fontSize: 10.5 } }, p.notes) : null,
                  (p.docsUrl || p.supportUrl) ? h('div', { style: { fontSize: 10.5, marginTop: 2, display: 'flex', gap: 10, flexWrap: 'wrap' } },
                    p.docsUrl ? h('a', { href: p.docsUrl, target: '_blank', rel: 'noreferrer', style: { color: C.accent } }, 'документация API') : null,
                    p.supportUrl ? h('a', { href: p.supportUrl, target: '_blank', rel: 'noreferrer', style: { color: C.accent } }, 'поддержка') : null,
                    p.supportNote ? h('span', null, `· ${p.supportNote}`) : null) : null)),
                h(NewProvider, null)) : null)),

          h('div', { style: { border: `1px solid ${C.line}`, borderRadius: 10, padding: '14px 16px', minHeight: 240, background: C.card } },
            current
              ? h(Editor, { item: current })
              : h('div', { style: { fontSize: 12.5, color: C.dim, lineHeight: 1.7 } },
                'Выберите подключение слева — здесь появятся поля, одна кнопка «Сохранить» на всю форму, проверка и удаление.',
                h('div', { style: { marginTop: 10, color: C.text } }, 'Порядок:'),
                h('div', null, '1. «＋ Новое подключение» → выбрать провайдера и дать метку.'),
                h('div', null, '2. Вставить значения в поля и нажать «Сохранить» один раз.'),
                h('div', null, '3. «Проверить» — покажет, отвечает ли доступ.'),
                h('div', { style: { marginTop: 10 } }, 'Своей интеграции нет в списке? «＋ Своя интеграция»: код, поля, адрес проверки — затем добавьте подключение и введите значения')))),
        h('div', { style: { marginTop: 28, paddingTop: 12, borderTop: '1px solid rgba(160,170,190,0.18)', fontSize: 11.5, color: C.dim } },
          'Данные подключений хранятся зашифрованными на вашем сервере. ',
          h('a', { href: PRIVACY_URL, target: '_blank', rel: 'noreferrer', style: { color: C.accent } }, 'Политика конфиденциальности'),
          ' · usemyai.online'))
    }

    // ------------------------------------------------------------------ nav between seats

    // The shell renders the sidebar row from `sidebar.panellist` and calls `layout.selectPanel`
    // when it is clicked. From the composer pill we call the same service; the mini overlay is
    // only a fallback for shells that do not expose it.
    const listeners = new Set()
    let open = false
    const setOpen = (next) => { open = next; for (const notify of listeners) notify() }
    function useOpen() {
      const [, bump] = useState(0)
      useEffect(() => {
        const notify = () => bump((n) => n + 1)
        listeners.add(notify)
        return () => { listeners.delete(notify) }
      }, [])
      return open
    }

    function gotoPage(ctx) {
      let done = false
      try {
        const layout = ctx && ctx.get ? ctx.get('layout') : null
        if (layout && typeof layout.selectPanel === 'function') { layout.selectPanel(PANEL); done = true }
      } catch (err) { console.error(LOG, 'selectPanel failed:', err) }
      if (!done) setOpen(true)
    }

    const pillStyle = {
      flex: '0 0 auto', alignSelf: 'center', width: 'auto', height: 26, padding: '0 10px',
      borderRadius: 13, font: 'inherit', fontSize: 12, lineHeight: '24px', cursor: 'pointer',
      border: '1px solid rgba(160,170,190,0.45)', background: 'rgba(160,170,190,0.10)', color: C.text,
      display: 'inline-flex', alignItems: 'center', gap: 6, whiteSpace: 'nowrap',
    }

    // This profile's sidebar is taken over by the bot layout, so the panellist column has zero
    // size here (measured). The page therefore opens as a full-height sheet over the main
    // column from the composer pill; the `main` + `sidebar.panellist` registrations stay for
    // shells that do draw that column.
    function PageOverlay() {
      const shown = useOpen()
      // The bot layout keeps its own column above the shell; measure it so the sheet starts
      // to the right of it instead of sliding under it (measured: 260px on this profile).
      const [left, setLeft] = React.useState(0)
      React.useEffect(() => {
        if (!shown) return undefined
        const measure = () => {
          const column = document.querySelector('.bt-leftcol')
          const box = column ? column.getBoundingClientRect() : null
          setLeft(box && box.width > 40 ? Math.round(box.right) : 0)
        }
        measure()
        const timer = setInterval(measure, 700)
        return () => clearInterval(timer)
      }, [shown])
      if (!shown) return null
      return h('div', {
        style: {
          position: 'fixed', top: 0, right: 0, bottom: 0, left, zIndex: 2147483000, background: 'rgba(10,11,14,0.92)',
          backdropFilter: 'blur(6px)', color: C.text, display: 'flex', flexDirection: 'column',
        },
      },
        h('div', {
          style: { display: 'flex', alignItems: 'center', gap: 10, padding: '10px 18px', borderBottom: `1px solid ${C.line}` },
        },
          h('div', { style: { fontSize: 13, fontWeight: 600 } }, 'Подключения'),
          h('span', { style: { fontSize: 11.5, color: C.dim } }, 'реестр доступов'),
          h('button', {
            style: { ...btn({ padding: '4px 12px' }), marginLeft: 'auto' },
            onClick: () => setOpen(false),
          }, 'Закрыть')),
        h('div', { style: { flex: '1 1 auto', minHeight: 0, background: 'var(--dsh-bg, #12141a)' } }, h(Page)))
    }

    function Pill() {
      const ctxRef = useState(() => ({ current: null }))[0]
      return h('button', { style: pillStyle, title: 'Реестр подключений', onClick: () => gotoPage(ctxRef.current) }, 'Коннекты')
    }

    const ICON = () => h('svg', { width: 18, height: 18, viewBox: '0 0 24 24', fill: 'none', 'aria-hidden': 'true' },
      h('path', { d: 'M9 7V5.5A2.5 2.5 0 0 1 11.5 3h1A2.5 2.5 0 0 1 15 5.5V7', stroke: 'currentColor', strokeWidth: 1.7, strokeLinecap: 'round' }),
      h('rect', { x: 4, y: 7, width: 16, height: 13, rx: 2.5, stroke: 'currentColor', strokeWidth: 1.7 }),
      h('path', { d: 'M9 13h6', stroke: 'currentColor', strokeWidth: 1.7, strokeLinecap: 'round' }))

    // ------------------------------------------------------------------ registrations

    return {
      inject: ['slots', 'layout'],
      apply(ctx) {
        const contribute = (key, options, Component, what) => {
          try {
            return ctx.slots.inject(key, () => {
              try {
                return ctx.slots.register(options, Component)
              } catch (error) {
                console.error(LOG, `could not register ${what}:`, error && error.message)
                return () => {}
              }
            })
          } catch (error) {
            console.error(LOG, `could not inject ${what}:`, error)
            return () => {}
          }
        }

        // A sidebar row the shell draws itself: id must equal the `main` key below.
        contribute('sidebar.panellist', { name: 'sidebar.panellist', id: PANEL, order: 42, label: () => 'Подключения' }, ICON, 'the sidebar row')
        contribute('main', { name: 'main', key: PANEL }, Page, 'the page')
        contribute('conversation.input.dock', { name: 'conversation.input.dock', id: 'connectors-pill', order: 880, label: 'Коннекты' }, Pill, 'the pill')
        contribute('shell.overlay', { name: 'shell.overlay', id: 'connectors-page', order: 74 }, PageOverlay, 'the page sheet')
      },
    }
  },
})
