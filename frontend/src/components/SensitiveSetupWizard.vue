<script setup>
import { ref, computed, watch } from 'vue'
import { useSensitiveSetupStore } from '@/stores/sensitiveSetup.js'
import { useToastStore } from '@/stores/toast.js'
import OwnerVoiceSetup from '@/components/OwnerVoiceSetup.vue'

const store = useSensitiveSetupStore()
const toast = useToastStore()

const STEPS = [
  { id: 'credentials', label: '1. 模型与桌宠凭据' },
  { id: 'owner', label: '2. 主人声音记忆' },
  { id: 'voice', label: '3. 语音模式' },
  { id: 'permissions', label: '4. 系统权限' },
  { id: 'confirm', label: '5. 确认并应用' },
]

const stepIdx = ref(0)
const submitError = ref('')
const submitSuccess = ref(null)

// 草稿字段（Key 永不回显明文；留空表示保持不变，clearFlag=true 表示清除）
const largeKey = ref('')
const largeKeyClear = ref(false)
const largeUrl = ref('')
const largeModel = ref('')

const petKey = ref('')
const petKeyClear = ref(false)
const petUrl = ref('')
const petModel = ref('')

// 主人声纹草稿
const ownerName = ref('主人')
const replaceExistingOwner = ref(false)
const oldOwnerAction = ref('demote')
const deleteOwnerFlag = ref(false)
const ownerSamples = ref([null, null, null])

// 语音模式草稿
const voiceprintEnabled = ref(true)
const requestedMode = ref('manual')
const voiceEnabled = ref(false)
const autoSpeak = ref(false)

// 权限草稿
const requestPerms = ref([])

function _syncFromStatus() {
  const st = store.status
  if (!st) return
  largeKey.value = ''
  largeKeyClear.value = false
  largeUrl.value = st.models?.large?.api_url || ''
  largeModel.value = st.models?.large?.model || ''

  petKey.value = ''
  petKeyClear.value = false
  petUrl.value = st.pet?.api_url || ''
  petModel.value = st.pet?.model || ''

  ownerName.value = st.voice?.owner_name || '主人'
  replaceExistingOwner.value = false
  deleteOwnerFlag.value = false
  ownerSamples.value = [null, null, null]

  voiceprintEnabled.value = Boolean(st.voice?.voiceprint_enabled ?? true)
  requestedMode.value = st.voice?.requested_mode || 'manual'
  voiceEnabled.value = Boolean(st.voice?.voice_enabled)
  autoSpeak.value = Boolean(st.voice?.auto_speak)
  requestPerms.value = []
  submitError.value = ''
  submitSuccess.value = null
}

watch(() => store.wizardOpen, (open) => {
  if (open) {
    const idx = STEPS.findIndex((s) => s.id === store.initialStep)
    stepIdx.value = idx >= 0 ? idx : 0
    _syncFromStatus()
  }
})

watch(() => store.status, () => {
  if (store.wizardOpen && !submitSuccess.value) {
    _syncFromStatus()
  }
})

const hasReadySamples = computed(() => ownerSamples.value.filter(Boolean).length >= 3)
const willHaveOwner = computed(() => {
  if (deleteOwnerFlag.value) return false
  return Boolean(store.ownerConfigured || hasReadySamples.value)
})
const canEnableAlwaysOn = computed(() => willHaveOwner.value && voiceprintEnabled.value)

watch(canEnableAlwaysOn, (allowed) => {
  if (!allowed && requestedMode.value === 'always_on') {
    requestedMode.value = 'manual'
  }
})

function buildPayload() {
  const payload = {}
  const st = store.status || {}

  // models.large
  const large = {}
  if (largeKeyClear.value) large.api_key = { clear: true }
  else if (largeKey.value.trim()) large.api_key = { set: largeKey.value.trim() }
  if (largeUrl.value.trim() !== (st.models?.large?.api_url || '')) large.api_url = largeUrl.value.trim()
  if (largeModel.value.trim() !== (st.models?.large?.model || '')) large.model = largeModel.value.trim()
  if (Object.keys(large).length) payload.models = { large }

  // pet
  const pet = {}
  if (petKeyClear.value) pet.api_key = { clear: true }
  else if (petKey.value.trim()) pet.api_key = { set: petKey.value.trim() }
  if (petUrl.value.trim() !== (st.pet?.api_url || '')) pet.api_url = petUrl.value.trim()
  if (petModel.value.trim() !== (st.pet?.model || '')) pet.model = petModel.value.trim()
  if (Object.keys(pet).length) payload.pet = pet

  // voice
  const voice = {
    voiceprint_enabled: voiceprintEnabled.value,
    requested_mode: canEnableAlwaysOn.value ? requestedMode.value : 'manual',
    voice_enabled: voiceEnabled.value,
    auto_speak: autoSpeak.value,
  }
  if (hasReadySamples.value) {
    voice.owner_name = ownerName.value.trim() || '主人'
    voice.replace_existing_owner = replaceExistingOwner.value
    voice.old_owner_action = oldOwnerAction.value
  }
  if (deleteOwnerFlag.value) {
    voice.delete_owner = true
  }
  payload.voice = voice

  if (requestPerms.value.length) {
    payload.permissions = { request: [...requestPerms.value] }
  }
  return payload
}

const summaryLines = computed(() => {
  const lines = []
  if (largeKeyClear.value) lines.push('主模型 API Key：清除')
  else if (largeKey.value.trim()) lines.push('主模型 API Key：更新为新密钥（不显示明文）')
  if (petKeyClear.value) lines.push('桌宠 API Key：清除')
  else if (petKey.value.trim()) lines.push('桌宠 API Key：更新为新密钥（不显示明文）')
  if (deleteOwnerFlag.value) lines.push('主人声纹：删除现有主人声纹（常开麦克风将停用）')
  else if (hasReadySamples.value) lines.push(`主人声纹：提交 3 段语音样本（称呼：${ownerName.value || '主人'}）`)
  lines.push(`语音模式：${(canEnableAlwaysOn.value && requestedMode.value === 'always_on') ? '常开（仅主人）' : '手动录音'}`)
  lines.push(`声纹识别开关：${voiceprintEnabled.value ? '开启' : '关闭'}`)
  if (requestPerms.value.length) lines.push(`申请系统权限：${requestPerms.value.join(', ')}`)
  return lines
})

function toggleRequestAllPerms() {
  requestPerms.value = ['microphone', 'screen_recording', 'accessibility']
}

async function recheckPermissions() {
  await store.fetchStatus()
  toast.show('已重新检测系统权限状态', 'info')
}

async function openSettings(perm) {
  try {
    await store.openSystemSettings(perm)
  } catch {}
}

function markDeleteOwner() {
  deleteOwnerFlag.value = true
  ownerSamples.value = [null, null, null]
  requestedMode.value = 'manual'
}

async function submitApply() {
  submitError.value = ''
  submitSuccess.value = null
  const samples = hasReadySamples.value ? ownerSamples.value.filter(Boolean) : []
  try {
    const res = await store.applyAll(buildPayload(), samples)
    submitSuccess.value = res
    toast.show('敏感配置已统一应用', 'success')
  } catch (e) {
    submitError.value = e?.body?.message || e?.body?.error?.message || e?.message || '应用失败'
  }
}

function permLabel(state) {
  const map = {
    granted: '已授权',
    denied: '已拒绝',
    not_determined: '未申请',
    restricted: '受限制',
    unknown: '未知（需手动确认）',
  }
  return map[state] || state || '未知'
}
</script>

<template>
  <div v-if="store.wizardOpen" class="modal-overlay" data-test="sensitive-setup-wizard">
    <div class="modal ssw-modal">
      <div class="modal-header ssw-header">
        <span>敏感配置与系统权限向导</span>
        <button type="button" class="btn btn-sm" data-test="wizard-close-btn" @click="store.closeWizard()">关闭</button>
      </div>

      <div class="ssw-steps">
        <button
          v-for="(s, idx) in STEPS"
          :key="s.id"
          type="button"
          class="ssw-step-tab"
          :class="{ active: stepIdx === idx }"
          :data-test="`wizard-tab-${s.id}`"
          @click="stepIdx = idx"
        >
          {{ s.label }}
        </button>
      </div>

      <div class="modal-body ssw-body">
        <!-- Step 1: 模型与桌宠凭据 -->
        <div v-if="stepIdx === 0" class="ssw-section" data-test="wizard-step-credentials">
          <div class="ssw-card">
            <div class="ssw-card-title">主模型凭据 (Large Model)</div>
            <div class="ssw-status-line">
              状态：{{ store.status?.models?.large?.configured ? `已配置（尾号 ${store.status.models.large.key_last4}）` : '未配置' }}
            </div>
            <div class="ssw-field">
              <label>API Key（留空保持不变）</label>
              <div class="ssw-inline">
                <input
                  type="password"
                  class="input"
                  data-test="large-api-key-input"
                  v-model="largeKey"
                  :disabled="largeKeyClear"
                  placeholder="输入新 API Key（不回显旧值）"
                />
                <button type="button" class="btn btn-sm" @click="largeKeyClear = !largeKeyClear; if (largeKeyClear) largeKey = ''">
                  {{ largeKeyClear ? '取消清除' : '清除' }}
                </button>
              </div>
            </div>
            <div class="ssw-field">
              <label>API URL</label>
              <input class="input" v-model="largeUrl" placeholder="https://..." />
            </div>
            <div class="ssw-field">
              <label>模型名称</label>
              <input class="input" v-model="largeModel" placeholder="例如 gemini-2.5-flash / deepseek-chat" />
            </div>
          </div>

          <div class="ssw-card">
            <div class="ssw-card-title">桌宠独立凭据</div>
            <div class="ssw-status-line">
              状态：{{ store.status?.pet?.configured ? `已配置（尾号 ${store.status.pet.key_last4}）` : '未配置（回退主模型）' }}
            </div>
            <div class="ssw-field">
              <label>桌宠 API Key（留空保持不变）</label>
              <div class="ssw-inline">
                <input
                  type="password"
                  class="input"
                  data-test="pet-api-key-input"
                  v-model="petKey"
                  :disabled="petKeyClear"
                  placeholder="输入新桌宠 API Key"
                />
                <button type="button" class="btn btn-sm" @click="petKeyClear = !petKeyClear; if (petKeyClear) petKey = ''">
                  {{ petKeyClear ? '取消清除' : '清除' }}
                </button>
              </div>
            </div>
            <div class="ssw-field">
              <label>桌宠 API URL</label>
              <input class="input" v-model="petUrl" placeholder="https://..." />
            </div>
            <div class="ssw-field">
              <label>桌宠模型名称</label>
              <input class="input" v-model="petModel" placeholder="例如 deepseek-chat" />
            </div>
          </div>
        </div>

        <!-- Step 2: 主人声音记忆 -->
        <div v-else-if="stepIdx === 1" class="ssw-section" data-test="wizard-step-owner">
          <OwnerVoiceSetup
            :existing-owner="store.ownerConfigured && !deleteOwnerFlag"
            :existing-owner-name="store.status?.voice?.owner_name || ''"
            v-model:model-owner-name="ownerName"
            v-model:model-replace-existing="replaceExistingOwner"
            v-model:model-old-owner-action="oldOwnerAction"
            v-model:samples="ownerSamples"
            @delete-owner="markDeleteOwner"
          />
          <div v-if="deleteOwnerFlag" class="ssw-warn">
            已标记删除现有主人声纹，点击最后一步「确认并应用」后立即生效并停用常开麦克风。
          </div>
        </div>

        <!-- Step 3: 语音模式 -->
        <div v-else-if="stepIdx === 2" class="ssw-section" data-test="wizard-step-voice">
          <div class="ssw-card">
            <label class="ssw-check-row">
              <input type="checkbox" v-model="voiceprintEnabled" data-test="wizard-voiceprint-enabled" />
              <span>启用声纹识别验证（开启常开麦克风的必要条件）</span>
            </label>

            <div class="ssw-radio-group">
              <label class="ssw-radio">
                <input type="radio" value="manual" v-model="requestedMode" data-test="wizard-mode-manual" />
                <span>手动录音（点击录音，录完即停）</span>
              </label>
              <label class="ssw-radio" :class="{ disabled: !canEnableAlwaysOn }">
                <input
                  type="radio"
                  value="always_on"
                  v-model="requestedMode"
                  :disabled="!canEnableAlwaysOn"
                  data-test="wizard-mode-always-on"
                />
                <span>常开麦克风（仅主人声音进入上下文）</span>
              </label>
            </div>
            <div v-if="!canEnableAlwaysOn" class="ssw-warn" data-test="wizard-always-on-blocked">
              {{ !willHaveOwner ? '先录入主人声音记忆，才能开启常开麦克风。' : '请先开启声纹识别开关，才能开启常开麦克风。' }}
            </div>

            <label class="ssw-check-row">
              <input type="checkbox" v-model="voiceEnabled" />
              <span>启用桌宠语音回复播报</span>
            </label>
            <label class="ssw-check-row">
              <input type="checkbox" v-model="autoSpeak" />
              <span>自动朗读桌宠文本输出</span>
            </label>
          </div>
        </div>

        <!-- Step 4: 系统权限 -->
        <div v-else-if="stepIdx === 3" class="ssw-section" data-test="wizard-step-permissions">
          <div class="ssw-perm-toolbar">
            <button type="button" class="btn btn-primary btn-sm" data-test="request-all-perms-btn" @click="toggleRequestAllPerms">
              {{ requestPerms.length ? '已加入提交：申请全部权限' : '申请全部权限（随提交触发）' }}
            </button>
            <button type="button" class="btn btn-sm" data-test="recheck-perms-btn" @click="recheckPermissions">
              重新检测（不弹窗）
            </button>
          </div>

          <div class="ssw-perm-list">
            <div
              v-for="(info, key) in (store.status?.permissions || {})"
              :key="key"
              class="ssw-perm-item"
              :data-test="`perm-row-${key}`"
            >
              <div>
                <div class="ssw-perm-name">
                  {{ key === 'microphone' ? '麦克风' : (key === 'screen_recording' ? '屏幕录制' : (key === 'accessibility' ? '辅助功能' : '系统通知')) }}
                  <span class="ssw-perm-badge">{{ permLabel(info.state) }}</span>
                  <span v-if="info.restart_required && info.state !== 'granted'" class="ssw-perm-restart">需重启生效</span>
                </div>
                <div class="ssw-perm-msg">{{ info.message }}</div>
              </div>
              <button
                v-if="info.state !== 'granted' && info.settings_url"
                type="button"
                class="btn btn-sm"
                @click="openSettings(key)"
              >
                打开系统设置
              </button>
            </div>
          </div>
        </div>

        <!-- Step 5: 确认并应用 -->
        <div v-else class="ssw-section" data-test="wizard-step-confirm">
          <div class="ssw-card">
            <div class="ssw-card-title">变更摘要（不展示任何密钥明文）</div>
            <ul class="ssw-summary-list">
              <li v-for="(line, i) in summaryLines" :key="i">{{ line }}</li>
            </ul>
          </div>

          <div v-if="submitError" class="ssw-error" data-test="wizard-submit-error">{{ submitError }}</div>
          <div v-if="submitSuccess" class="ssw-success" data-test="wizard-submit-success">
            <div>已成功应用配置！</div>
            <div v-if="submitSuccess.requires_restart" class="ssw-warn" data-test="wizard-restart-notice">
              部分系统权限（如屏幕录制/辅助功能）需要重启应用后生效。
            </div>
          </div>
        </div>
      </div>

      <div class="modal-footer ssw-footer">
        <button type="button" class="btn" :disabled="stepIdx === 0" @click="stepIdx--">上一步</button>
        <div style="flex:1"></div>
        <button
          v-if="stepIdx < STEPS.length - 1"
          type="button"
          class="btn btn-primary"
          data-test="wizard-next-btn"
          @click="stepIdx++"
        >
          下一步
        </button>
        <button
          v-else
          type="button"
          class="btn btn-primary"
          data-test="wizard-apply-btn"
          :disabled="store.applying"
          @click="submitApply"
        >
          {{ store.applying ? '应用中...' : '确认并一次性应用' }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.ssw-modal { max-width: 720px; width: 94vw; max-height: 86vh; display: flex; flex-direction: column; }
.ssw-header { display: flex; justify-content: space-between; align-items: center; }
.ssw-steps { display: flex; gap: 6px; padding: 8px 16px; border-bottom: 1px solid var(--border-color, #30363d); flex-wrap: wrap; }
.ssw-step-tab { padding: 4px 10px; border-radius: 6px; border: 1px solid transparent; background: transparent; color: inherit; cursor: pointer; font-size: 12px; }
.ssw-step-tab.active { background: rgba(88, 166, 255, 0.16); border-color: #58a6ff; font-weight: 600; }
.ssw-body { overflow-y: auto; padding: 14px 16px; display: flex; flex-direction: column; gap: 12px; }
.ssw-section { display: flex; flex-direction: column; gap: 12px; }
.ssw-card { padding: 12px; border: 1px solid var(--border-color, #30363d); border-radius: 8px; display: flex; flex-direction: column; gap: 8px; }
.ssw-card-title { font-weight: 600; font-size: 13px; }
.ssw-status-line { font-size: 12px; color: var(--text-muted, #8b949e); }
.ssw-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
.ssw-inline { display: flex; gap: 8px; }
.ssw-inline .input { flex: 1; }
.ssw-check-row { display: flex; align-items: center; gap: 8px; font-size: 13px; cursor: pointer; }
.ssw-radio-group { display: flex; flex-direction: column; gap: 6px; padding: 6px 0; }
.ssw-radio { display: flex; align-items: center; gap: 8px; font-size: 13px; cursor: pointer; }
.ssw-radio.disabled { opacity: 0.55; cursor: not-allowed; }
.ssw-perm-toolbar { display: flex; gap: 8px; }
.ssw-perm-list { display: flex; flex-direction: column; gap: 8px; }
.ssw-perm-item { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 10px; border: 1px solid var(--border-color, #30363d); border-radius: 8px; }
.ssw-perm-name { font-weight: 600; font-size: 13px; display: flex; align-items: center; gap: 8px; }
.ssw-perm-badge { font-size: 11px; padding: 2px 6px; border-radius: 4px; background: rgba(139, 148, 158, 0.2); }
.ssw-perm-restart { font-size: 11px; color: #d29922; }
.ssw-perm-msg { font-size: 12px; color: var(--text-muted, #8b949e); margin-top: 2px; }
.ssw-summary-list { margin: 0; padding-left: 18px; font-size: 13px; line-height: 1.7; }
.ssw-warn { padding: 8px 10px; border-radius: 6px; background: rgba(210, 153, 34, 0.14); color: #d29922; font-size: 12px; }
.ssw-error { padding: 8px 10px; border-radius: 6px; background: rgba(248, 81, 73, 0.14); color: #f85149; font-size: 12px; }
.ssw-success { padding: 10px; border-radius: 6px; background: rgba(63, 185, 80, 0.14); color: #3fb950; font-size: 13px; display: flex; flex-direction: column; gap: 6px; }
.ssw-footer { display: flex; align-items: center; gap: 8px; padding: 12px 16px; border-top: 1px solid var(--border-color, #30363d); }
</style>
