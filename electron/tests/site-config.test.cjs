'use strict'

const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const os = require('node:os')
const path = require('node:path')
const { createCipheriv, createDecipheriv, randomBytes } = require('node:crypto')
const { SiteConfigStore } = require('../site-config.cjs')

const nhentai = { provider: 'nhentai', apiKey: 'nh-fixture-token' }
const unset = { nhentai: { configured: false }, doujinshi: { configured: false } }

async function fixture(t) {
  const prefix = path.join(path.resolve(os.tmpdir()), 'comic-sites-test-')
  const folder = await fs.mkdtemp(prefix)
  assert.ok(path.resolve(folder).startsWith(prefix))
  t.after(() => fs.rm(folder, { recursive: true, force: true }))

  const key = randomBytes(32)
  const storage = {
    isAsyncEncryptionAvailable: async () => true,
    encryptStringAsync: async plaintext => {
      const iv = randomBytes(12)
      const cipher = createCipheriv('aes-256-gcm', key, iv)
      const ciphertext = Buffer.concat([cipher.update(plaintext, 'utf8'), cipher.final()])
      return Buffer.concat([iv, cipher.getAuthTag(), ciphertext])
    },
    decryptStringAsync: async value => {
      const decipher = createDecipheriv('aes-256-gcm', key, value.subarray(0, 12))
      decipher.setAuthTag(value.subarray(12, 28))
      return { result: Buffer.concat([decipher.update(value.subarray(28)), decipher.final()]).toString('utf8') }
    },
  }
  return { folder, storage, store: new SiteConfigStore(folder, storage) }
}

test('nhentai credentials are encrypted and legacy DMM is ignored and removed on settings update', async t => {
  const { folder, storage, store } = await fixture(t)
  assert.deepEqual(await store.get(), unset)
  await store.save(nhentai)
  const saved = JSON.parse(await fs.readFile(store.file, 'utf8'))
  saved.dmm = 'retired-legacy-entry'
  await fs.writeFile(store.file, JSON.stringify(saved))
  const reopened = new SiteConfigStore(folder, storage)
  assert.deepEqual(await reopened.get(), { ...unset, nhentai: { configured: true } })
  assert.deepEqual(await reopened.credentials(['dmm', 'nhentai']), { nhentai: { apiKey: nhentai.apiKey } })
  assert(!(await fs.readFile(store.file, 'utf8')).includes(nhentai.apiKey))
  await assert.rejects(reopened.save({ provider: 'dmm', apiKey: 'old', affiliateId: 'old-990' }), /站点/)
  await reopened.save({ ...nhentai, apiKey: 'replacement-key' })
  const after = JSON.parse(await fs.readFile(store.file, 'utf8'))
  assert(!Object.hasOwn(after, 'dmm'))
  assert.deepEqual(await reopened.clear('nhentai'), unset)
})

test('catalog file choice stays local, coexists with credentials and clearing does not delete it', async t => {
  const { folder, storage, store } = await fixture(t)
  const filename = path.join(folder, 'reference.sqlite')
  await fs.writeFile(filename, 'fixture')
  await Promise.all([store.save(nhentai), store.setDoujinshiCatalog(filename)])
  const reopened = new SiteConfigStore(folder, storage)
  const status = await reopened.get()
  assert.deepEqual(status, { nhentai: { configured: true }, doujinshi: { configured: true, filename: 'reference.sqlite' } })
  assert(!JSON.stringify(status).includes(folder))
  assert.deepEqual(await reopened.credentials(['doujinshi']), { doujinshi: { catalogPath: filename } })
  assert.deepEqual(await reopened.setDoujinshiCatalog(), { ...unset, nhentai: { configured: true } })
  assert.equal(await fs.readFile(filename, 'utf8'), 'fixture')
})

test('invalid credentials and encryption failures preserve the stored entry', async t => {
  const { store, storage } = await fixture(t)
  await store.save(nhentai)
  for (const input of [{ ...nhentai, apiKey: '' }, { ...nhentai, apiKey: 'abc\\r\\nheader' },
    { ...nhentai, affiliateId: 'old-990' }, { ...nhentai, url: 'https://third-party.test' }]) {
    await assert.rejects(store.save(input), /凭据|填写/)
  }
  storage.isAsyncEncryptionAvailable = async () => false
  await assert.rejects(store.save({ ...nhentai, apiKey: 'new-key' }), /密钥保护/)
  assert.deepEqual(await store.credentials(['nhentai']), { nhentai: { apiKey: nhentai.apiKey } })
})

test('a corrupt configuration is surfaced without reusing credentials', async t => {
  const { store } = await fixture(t)
  await fs.writeFile(store.file, '{invalid')
  await assert.rejects(store.get(), /无法读取/)
  assert.deepEqual(await store.credentials(['nhentai', 'doujinshi']), {})
})
