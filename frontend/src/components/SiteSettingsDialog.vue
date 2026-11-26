<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Check, Connection, FolderOpened } from '@element-plus/icons-vue'
import { ElMessageBox } from 'element-plus'
import { invoke } from '../api'
import { errorMessage } from '../types'
import type { SiteConfiguration } from '../types'

const props = defineProps<{ modelValue: boolean; disabled?: boolean }>()
const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  updated: [value: SiteConfiguration]
}>()

const methods = {
  load: 'site_config_get',
  save: 'site_config_save',
  clear: 'site_config_clear',
  'catalog-choose': 'doujinshi_catalog_choose',
  'catalog-clear': 'doujinshi_catalog_clear',
} as const
type Task = keyof typeof methods
const confirmations = {
  clear: { message: '再次使用这组凭据时需要重新填写。', title: '清除 nhentai 凭据？', button: '清除' },
  'catalog-clear': { message: '恢复离线搜索时需要重新选择归档文件。', title: '断开 Doujinshi 归档？', button: '断开' },
}

const configuration = ref<SiteConfiguration | null>(null)
const apiKey = ref('')
const task = ref<Task | ''>('')
const feedback = ref('')
const problem = ref('')
const busy = computed(() => !!task.value || props.disabled)
const canClose = computed(() => !task.value || task.value === 'load')
const canSave = computed(() => !busy.value && !!apiKey.value.trim())
let session = 0

function visibility(value: boolean) {
  if (value || canClose.value) emit('update:modelValue', value)
}

async function run(action: Task) {
  const current = session
  const previousCatalog = configuration.value?.doujinshi
  task.value = action
  problem.value = ''
  feedback.value = ''
  const parameters = action === 'save' ? { provider: 'nhentai', apiKey: apiKey.value.trim() }
    : action === 'clear' ? { provider: 'nhentai' } : undefined
  try {
    const result = await invoke<SiteConfiguration>(methods[action], parameters)
    if (session !== current) return
    configuration.value = result
    emit('updated', result)
    if (action === 'save' || action === 'clear') apiKey.value = ''
    if (action === 'save') feedback.value = '凭据已加密保存。'
    if (action === 'clear') feedback.value = '已清除保存的凭据。'
    if (action === 'catalog-clear') feedback.value = '已断开归档。'
    if (action === 'catalog-choose' && result.doujinshi.configured
      && (!previousCatalog?.configured || previousCatalog.filename !== result.doujinshi.filename)) {
      feedback.value = 'Doujinshi 归档已就绪。'
    }
  } catch (reason) {
    if (session === current) problem.value = errorMessage(reason)
  } finally {
    if (session === current) task.value = ''
  }
}

async function confirmClear(action: keyof typeof confirmations) {
  if (busy.value) return
  const current = session
  const { message, title, button } = confirmations[action]
  try {
    await ElMessageBox.confirm(message, title, { type: 'warning', confirmButtonText: button, cancelButtonText: '取消' })
  } catch {
    return
  }
  if (session === current && !busy.value) await run(action)
}

watch(() => props.modelValue, visible => {
  session++
  if (visible) {
    void run('load')
  } else {
    configuration.value = null
    task.value = ''
    feedback.value = ''
    problem.value = ''
    apiKey.value = ''
  }
}, { immediate: true, flush: 'sync' })
</script>

<template>
  <el-dialog class="site-settings-dialog" title="刮削站点设置" width="min(660px, 94vw)" top="8vh"
    :model-value="modelValue" :close-on-click-modal="false" :close-on-press-escape="canClose" :show-close="canClose"
    @update:model-value="visibility" append-to-body destroy-on-close>
    <div aria-label="刮削站点设置" :aria-busy="!!task" data-testid="site-settings-dialog">
      <form class="credentials-provider" aria-labelledby="site-settings-heading-nhentai" @submit.prevent="canSave && run('save')">
        <div class="credentials-heading">
          <h3 id="site-settings-heading-nhentai">nhentai</h3>
          <el-tag v-if="configuration" size="small" effect="plain"
            :type="configuration.nhentai.configured ? 'success' : 'info'" data-testid="site-settings-nhentai-status">
            {{ configuration.nhentai.configured ? '已保存' : '未配置' }}
          </el-tag>
        </div>
        <p class="credentials-help">可选。配置后，Agent 搜索和读取详情时会自动使用本机加密保存的凭据。未配置时使用公开搜索。</p>
        <div class="credentials-field">
          <label for="site-settings-nhentai-input">API Key</label>
          <el-input id="site-settings-nhentai-input" v-model="apiKey" type="password" autocomplete="new-password"
            maxlength="512" :disabled="busy" data-testid="site-settings-nhentai-key"
            :placeholder="configuration?.nhentai.configured ? '输入新凭据' : undefined" />
        </div>
        <div class="credentials-actions">
          <el-button v-if="configuration?.nhentai.configured" type="danger" link :disabled="busy"
            :loading="task === 'clear'" data-testid="site-settings-nhentai-clear" @click="confirmClear('clear')">清除凭据</el-button>
          <el-button type="primary" native-type="submit" :icon="Check" :disabled="!canSave"
            :loading="task === 'save'" data-testid="site-settings-nhentai-save">保存</el-button>
        </div>
      </form>

      <section class="credentials-provider" aria-labelledby="site-settings-heading-doujinshi">
        <div class="credentials-heading">
          <h3 id="site-settings-heading-doujinshi">Doujinshi（离线归档）</h3>
          <el-tag v-if="configuration" size="small" effect="plain"
            :type="configuration.doujinshi.configured ? 'success' : 'info'" data-testid="site-settings-doujinshi-status">
            {{ configuration.doujinshi.configured ? '已连接' : '未连接' }}
          </el-tag>
        </div>
        <p class="credentials-help">从 LexiDou <code class="catalog-address">https://lexidou.moe</code> 下载 SQLite 归档（约 1.4 GB），再选择下载后的文件。Agent 会在本机查询这份作品目录。</p>
        <p v-if="configuration?.doujinshi.filename" class="catalog-file" data-testid="site-settings-doujinshi-filename">
          {{ configuration.doujinshi.filename }}
        </p>
        <div class="credentials-actions">
          <el-button v-if="configuration?.doujinshi.configured" type="danger" link :disabled="busy"
            :loading="task === 'catalog-clear'" data-testid="site-settings-doujinshi-clear" @click="confirmClear('catalog-clear')">断开归档</el-button>
          <el-button :disabled="busy" :icon="FolderOpened" :loading="task === 'catalog-choose'"
            data-testid="site-settings-doujinshi-choose" @click="run('catalog-choose')">
            {{ configuration?.doujinshi.configured ? '更换归档' : '选择归档文件' }}
          </el-button>
        </div>
      </section>

      <el-alert v-if="problem" :title="problem" type="error" :closable="false" show-icon
        class="credentials-feedback" data-testid="site-settings-feedback" />
      <el-alert v-else-if="feedback" :title="feedback" type="success" :closable="false" show-icon
        class="credentials-feedback" data-testid="site-settings-feedback" />
    </div>
    <template #footer>
      <div class="credentials-footer">
        <el-button v-if="problem && !configuration" :icon="Connection" :disabled="busy" @click="run('load')">重新读取</el-button>
        <el-button :disabled="!canClose" data-testid="site-settings-close" @click="visibility(false)">关闭</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
:global(.site-settings-dialog) { display: flex; flex-direction: column; max-height: 84dvh; }
:global(.site-settings-dialog .el-dialog__body) { min-height: 0; overflow: auto; }
.credentials-provider { padding: 16px; border: 1px solid var(--el-border-color); border-radius: 8px; background: var(--el-fill-color-lighter); }
.credentials-provider + .credentials-provider { margin-top: 14px; }
.credentials-heading { display: flex; align-items: center; gap: 10px; }
.credentials-heading h3 { margin: 0; color: var(--el-text-color-primary); font-size: 15px; }
.credentials-help { margin: 7px 0 14px; color: var(--el-text-color-regular); font-size: 12px; line-height: 1.6; }
.credentials-field { display: grid; gap: 5px; min-width: 0; }
.credentials-field label { color: var(--el-text-color-primary); font-size: 12px; }
.credentials-actions, .credentials-footer { display: flex; justify-content: flex-end; gap: 10px; }
.credentials-actions { margin-top: 12px; }
.credentials-actions .el-button, .credentials-footer .el-button { margin: 0; }
.credentials-feedback { margin-top: 12px; overflow-wrap: anywhere; }
.catalog-address { color: var(--el-color-primary); user-select: all; white-space: nowrap; }
.catalog-file { margin: 0; min-width: 0; overflow-wrap: anywhere; color: var(--el-text-color-primary); font-size: 12px; }
</style>
