'use strict'

const fs = require('node:fs/promises')
const path = require('node:path')
const { randomUUID } = require('node:crypto')

const SEARCH_SITES = Object.freeze(['dlsite', 'bookwalker', 'bangumi', 'doujinshi', 'ehentai', 'nhentai'])
const MAX_SKILLS = 100
const SKILL_ID = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/
const FIELDS = ['id', 'name', 'description', 'instructions', 'scope', 'providers', 'enabled']
const CONTROLS = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\uD800-\uDFFF\uFFFE\uFFFF]/u
const isRecord = value => !!value && typeof value === 'object' && !Array.isArray(value)
const validSkillId = value => typeof value === 'string' && SKILL_ID.test(value)

function skillText(value, name, limit, required = false, multiline = false) {
  if (typeof value !== 'string' || value.length > limit * 2 || CONTROLS.test(value)
      || (!multiline && /[\r\n\t]/.test(value))) throw new Error(name + '格式无效。')
  const text = value.trim()
  if ([...text].length > limit || (required && !text)) throw new Error('请填写' + name + '，最多 ' + limit + ' 字。')
  return text
}

function skillInput(input) {
  if (!isRecord(input) || Object.keys(input).some(key => !FIELDS.includes(key))
      || (input.id !== undefined && !validSkillId(input.id))
      || !['organize', 'search', 'both'].includes(input.scope) || typeof input.enabled !== 'boolean'
      || !Array.isArray(input.providers) || input.providers.length > SEARCH_SITES.length
      || input.providers.some(provider => !SEARCH_SITES.includes(provider))
      || new Set(input.providers).size !== input.providers.length
      || (input.scope !== 'organize' && !input.providers.length)) throw new Error('技能设置无效，请核对适用范围和搜索来源。')
  return {
    id: input.id,
    name: skillText(input.name, '技能名称', 60, true),
    description: skillText(input.description, '技能说明', 160),
    instructions: skillText(input.instructions, '操作规则', 1200, input.scope !== 'search', true),
    scope: input.scope,
    providers: input.scope === 'organize' ? [] : [...input.providers],
    enabled: input.enabled,
  }
}

class AgentSkillStore {
  constructor(dataDir) {
    this.file = path.join(dataDir, 'agent-skills.json')
    this.pending = Promise.resolve()
  }

  async read() {
    try {
      const { version, skills } = JSON.parse(await fs.readFile(this.file, 'utf8'))
      if (version !== 1 || !Array.isArray(skills) || skills.length > MAX_SKILLS) throw new Error()
      const items = skills.map(skillInput)
      if (items.some(item => !item.id) || new Set(items.map(item => item.id)).size !== items.length) throw new Error()
      return items
    } catch (error) {
      if (error.code === 'ENOENT') return []
      throw new Error('本机技能文件无法读取。')
    }
  }

  async get() {
    await this.pending
    return this.read()
  }

  async forOrganize(id) {
    if (!validSkillId(id)) throw new Error('请选择有效的技能。')
    const skill = (await this.get()).find(item => item.id === id && item.enabled && item.scope !== 'search')
    if (!skill) throw new Error('这项整理技能已停用或移除，请重新选择。')
    return skill.instructions
  }

  change(update) {
    const result = this.pending.then(async () => {
      const skills = update(await this.read())
      const temporary = this.file + '.' + randomUUID() + '.partial'
      try {
        await fs.mkdir(path.dirname(this.file), { recursive: true })
        await fs.writeFile(temporary, JSON.stringify({ version: 1, skills }, null, 2) + '\n', { mode: 0o600, flag: 'wx' })
        await fs.rename(temporary, this.file)
      } catch {
        throw new Error('无法保存本机技能。')
      } finally {
        await fs.unlink(temporary).catch(() => {})
      }
      return skills
    })
    this.pending = result.catch(() => {})
    return result
  }

  save(input) {
    return this.change(skills => {
      const skill = skillInput(input)
      const index = skills.findIndex(item => item.id === skill.id)
      if (skill.id && index < 0) throw new Error('这项技能已移除。')
      if (index < 0 && skills.length >= MAX_SKILLS) throw new Error('已达到本机技能数量上限。')
      if (skills.some(item => item.id !== skill.id && item.name.toLocaleLowerCase() === skill.name.toLocaleLowerCase())) {
        throw new Error('已有同名技能。')
      }
      if (index < 0) return [...skills, { ...skill, id: randomUUID() }]
      return skills.map((item, position) => position === index ? skill : item)
    })
  }

  remove(id) {
    if (!validSkillId(id)) throw new Error('请选择有效的技能。')
    return this.change(skills => skills.filter(item => item.id !== id))
  }
}

module.exports = { AgentSkillStore, SEARCH_SITES, validSkillId }
