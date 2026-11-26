<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowDown, ArrowUp, Check, Delete, Notebook, Plus } from '@element-plus/icons-vue'
import { ElMessageBox } from 'element-plus'
import type { AgentSkill, ScrapeProvider } from '../types'

type SkillInput = Omit<AgentSkill, 'id'> & { id?: string }
type SkillSeed = Partial<Omit<AgentSkill, 'id'>>

const props = defineProps<{
  modelValue: boolean
  skills: AgentSkill[]
  providers: { id: ScrapeProvider; label: string }[]
  seed?: SkillSeed | null
  busy?: boolean
  error?: string
}>()
const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  save: [skill: SkillInput]
  remove: [id: string]
}>()

const scopeLabels: Record<AgentSkill['scope'], string> = {
  organize: '漫画整理',
  search: '站点刮削',
  both: '整理和刮削',
}
const draft = ref<SkillInput>(blank())
const heading = computed(() => draft.value.id ? '编辑技能' : '新建技能')
const usesSearch = computed(() => draft.value.scope !== 'organize')
const usesOrganize = computed(() => draft.value.scope !== 'search')
const providerLabels = computed(() => new Map(props.providers.map(({ id, label }) => [id, label])))
const canSave = computed(() => !props.busy
  && !!draft.value.name.trim()
  && (!usesOrganize.value || !!draft.value.instructions.trim())
  && (!usesSearch.value || draft.value.providers.length > 0))
let submitted: SkillInput | undefined

function blank(): SkillInput {
  return { name: '', description: '', instructions: '', scope: 'organize', providers: [], enabled: true }
}

function edit(skill?: AgentSkill, seed?: SkillSeed | null) {
  const values = { ...blank(), ...skill, ...seed }
  draft.value = { ...values, providers: values.providers.filter(id => providerLabels.value.has(id)) }
  submitted = undefined
}

function moveProvider(index: number, offset: -1 | 1) {
  const ordered = draft.value.providers.slice()
  const destination = index + offset
  if (props.busy || destination < 0 || destination >= ordered.length) return
  const [provider] = ordered.splice(index, 1)
  ordered.splice(destination, 0, provider)
  draft.value.providers = ordered
}

function save() {
  if (!canSave.value) return
  submitted = {
    ...draft.value,
    name: draft.value.name.trim(),
    description: draft.value.description.trim(),
    instructions: draft.value.instructions.trim(),
    providers: usesSearch.value ? draft.value.providers.slice() : [],
  }
  emit('save', submitted)
}

async function remove() {
  const { id, name } = draft.value
  if (!id || props.busy) return
  try {
    await ElMessageBox.confirm(`删除「${name}」后，Agent 将无法再选用该技能。`, '删除技能？', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
  } catch {
    return
  }
  if (props.modelValue && !props.busy && draft.value.id === id) emit('remove', id)
}

function visibility(value: boolean) {
  if (value || !props.busy) emit('update:modelValue', value)
}

watch([() => props.modelValue, () => props.seed], ([visible, seed], [wasVisible, previousSeed]) => {
  if (visible && (!wasVisible || seed !== previousSeed)) edit(seed ? undefined : props.skills[0], seed)
}, { immediate: true })

watch(() => props.skills, skills => {
  if (!props.modelValue) return
  if (submitted) {
    const { id, name } = submitted
    const saved = skills.find(skill => id ? skill.id === id : skill.name === name)
    if (saved) edit(saved)
  }
  if (draft.value.id && !skills.some(skill => skill.id === draft.value.id)) edit(skills[0])
})

watch(() => props.error, value => {
  if (value) submitted = undefined
})
</script>

<template>
  <el-dialog class="agent-skills-dialog" title="技能管理" width="min(860px, 94vw)" top="6vh"
    :model-value="modelValue" :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy"
    @update:model-value="visibility" append-to-body destroy-on-close>
    <div class="skill-layout" data-testid="agent-skills-dialog" :aria-busy="!!busy">
      <aside class="skills-list" aria-label="已保存的技能">
        <div class="skills-list-heading">
          <h3>我的技能 <span v-if="skills.length">{{ skills.length }}</span></h3>
          <el-button size="small" :disabled="busy" :icon="Plus" @click="edit()" data-testid="agent-skill-new">新建</el-button>
        </div>
        <div v-if="skills.length" class="skills-items">
          <button v-for="skill in skills" :key="skill.id" type="button" :disabled="busy"
            class="skill-item" :class="{ current: draft.id === skill.id }" :aria-pressed="draft.id === skill.id"
            :data-testid="'agent-skill-item-' + skill.id" @click="edit(skill)">
            <span class="skill-item-title" :title="skill.name">{{ skill.name }}</span>
            <el-tag v-if="!skill.enabled" size="small" type="info" effect="plain">已停用</el-tag>
            <span class="skill-item-scope">{{ scopeLabels[skill.scope] }}</span>
          </button>
        </div>
        <div v-else class="skills-empty">
          <el-icon :size="24"><Notebook /></el-icon>
          <p>还没有保存的技能</p>
        </div>
      </aside>

      <el-form label-position="top" class="skill-editor" :disabled="busy" @submit.prevent="save">
        <div class="skill-editor-heading">
          <h3>{{ heading }}</h3>
          <label class="skill-enabled" for="agent-skill-enabled">
            <span>启用</span>
            <el-switch id="agent-skill-enabled" v-model="draft.enabled" data-testid="agent-skill-enabled" />
          </label>
        </div>
        <el-form-item label="技能名称" required>
          <el-input v-model="draft.name" maxlength="60" show-word-limit
            placeholder="例如 日文单行本资料核对" data-testid="agent-skill-name" />
        </el-form-item>
        <el-form-item label="适用任务" required>
          <el-radio-group v-model="draft.scope" class="skill-scopes" data-testid="agent-skill-scope">
            <el-radio-button v-for="(label, scope) in scopeLabels" :key="scope" :value="scope">{{ label }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="用途说明">
          <el-input v-model="draft.description" maxlength="160"
            placeholder="例如 优先核对单行本册编号和日文原名" data-testid="agent-skill-description" />
        </el-form-item>
        <el-form-item label="整理规则或核对要点" :required="usesOrganize">
          <el-input v-model="draft.instructions" type="textarea" :autosize="{ minRows: 4, maxRows: 10 }"
            maxlength="1200" show-word-limit placeholder="例如 保留已确认的作者。标题或册编号有多个候选时，先根据出版方和出版日期核对。"
            data-testid="agent-skill-instructions" />
          <p class="skill-help">
            {{ usesSearch ? '站点刮削时会显示这些要点，便于挑选候选。' : 'Agent 生成整理建议时会参考这些规则。' }}
            <template v-if="draft.scope === 'both'">Agent 整理漫画时也会参考这些规则。</template>
          </p>
        </el-form-item>

        <el-form-item v-if="usesSearch" label="站点与优先顺序" required>
          <el-select v-model="draft.providers" multiple filterable class="skill-provider-select"
            placeholder="选择这个技能使用的刮削站点" data-testid="agent-skill-providers">
            <el-option v-for="provider in providers" :key="provider.id" :label="provider.label" :value="provider.id" />
          </el-select>
          <ul v-if="draft.providers.length" class="skill-provider-order" aria-label="刮削站点优先顺序">
            <li v-for="(provider, index) in draft.providers" :key="provider">
              <span>{{ providerLabels.get(provider) }}</span>
              <div class="provider-move-actions">
                <el-button size="small" text :icon="ArrowUp" :aria-label="'上移 ' + providerLabels.get(provider)"
                  :disabled="busy || index === 0" @click="moveProvider(index, -1)" />
                <el-button size="small" text :icon="ArrowDown" :aria-label="'下移 ' + providerLabels.get(provider)"
                  :disabled="busy || index === draft.providers.length - 1" @click="moveProvider(index, 1)" />
              </div>
            </li>
          </ul>
          <p class="skill-help">刮削会按列表顺序使用所选站点。</p>
        </el-form-item>

        <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon
          class="skill-error" data-testid="agent-skills-error" />
        <div class="skill-editor-actions">
          <el-button v-if="draft.id" type="danger" link :icon="Delete" :disabled="busy"
            @click="remove" data-testid="agent-skill-delete">删除技能</el-button>
          <el-button type="primary" native-type="submit" :icon="Check" :disabled="!canSave"
            data-testid="agent-skill-save">保存技能</el-button>
        </div>
      </el-form>
    </div>
    <template #footer>
      <div class="skills-footer">
        <p>在 Agent 中选用已启用的技能，复用核对过的整理规则和站点配置。</p>
        <el-button :disabled="busy" @click="visibility(false)" data-testid="agent-skills-close">关闭</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
:global(.agent-skills-dialog) { display: flex; flex-direction: column; max-height: 88dvh; }
:global(.agent-skills-dialog .el-dialog__body) { min-height: 0; overflow: auto; }
.skill-layout { display: grid; grid-template-columns: minmax(190px, .72fr) minmax(0, 1.7fr); gap: clamp(14px, 2vw, 28px); }
.skills-list { min-width: 0; align-self: start; padding: 14px; border: 1px solid var(--el-border-color); border-radius: 9px; background: var(--el-fill-color-lighter); }
.skills-list-heading, .skill-editor-heading { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 15px; }
.skills-list-heading h3, .skill-editor-heading h3 { display: flex; align-items: center; gap: 8px; margin: 0; font-size: 15px; color: var(--el-text-color-primary); }
.skills-list-heading h3 span { font-size: 11px; font-weight: 500; color: var(--el-text-color-secondary); }
.skills-items { display: grid; gap: 6px; max-height: 52dvh; overflow-y: auto; padding: 3px; margin: -3px; }
.skill-item { display: grid; grid-template-columns: minmax(0, 1fr) auto; text-align: left; align-items: center; gap: 5px 8px; border: 1px solid transparent; border-radius: 7px; padding: 10px; background: transparent; color: var(--el-text-color-primary); }
.skill-item:hover:not(:disabled), .skill-item.current { border-color: var(--el-color-primary-light-7); background: var(--el-color-primary-light-9); }
.skill-item-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; }
.skill-item-scope { grid-column: 1 / -1; color: var(--el-text-color-secondary); font-size: 11px; }
.skills-empty { display: grid; justify-items: center; gap: 7px; margin: 20px 0 14px; color: var(--el-text-color-secondary); }
.skills-empty p { margin: 0; font-size: 12px; }
.skill-editor { min-width: 0; }
.skill-editor-heading { min-height: 28px; margin-bottom: 12px; }
.skill-enabled { display: flex; align-items: center; gap: 8px; color: var(--el-text-color-regular); font-size: 12px; }
.skill-editor :deep(.el-form-item) { margin-bottom: 16px; }
.skill-editor :deep(.el-form-item__content) { display: block; }
.skill-help { margin: 7px 0 0; line-height: 1.5; color: var(--el-text-color-regular); font-size: 12px; }
.skill-provider-select { width: 100%; }
.skill-provider-order { display: grid; gap: 4px; list-style: none; padding: 5px 8px; margin: 8px 0 0; border: 1px solid var(--el-border-color); border-radius: 7px; background: var(--el-fill-color-lighter); }
.skill-provider-order li { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding-left: 6px; line-height: 1.35; }
.provider-move-actions, .skill-editor-actions, .skills-footer { display: flex; align-items: center; gap: 10px; }
.provider-move-actions { gap: 2px; }
.provider-move-actions .el-button, .skill-editor-actions .el-button { margin-left: 0; }
.skill-editor-actions { justify-content: flex-end; }
.skill-editor-actions .el-button--danger { margin-right: auto; }
.skill-error { margin-bottom: 16px; overflow-wrap: anywhere; }
.skills-footer { justify-content: space-between; text-align: left; }
.skills-footer p { margin: 0; color: var(--el-text-color-regular); line-height: 1.5; font-size: 12px; }
@media (max-width: 700px) {
  .skill-layout { grid-template-columns: minmax(0, 1fr); }
  .skills-items { max-height: 24dvh; }
}
@media (max-width: 420px) {
  .skill-scopes :deep(.el-radio-button__inner) { padding-inline: 7px; }
}
</style>
