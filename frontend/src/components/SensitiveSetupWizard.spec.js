import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import SensitiveSetupWizard from './SensitiveSetupWizard.vue'
import { useSensitiveSetupStore, SENSITIVE_CONFIG_KEYS } from '@/stores/sensitiveSetup.js'
import { endpoints } from '@/api.js'

describe('SensitiveSetupWizard', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  function mockStatus(overrides = {}) {
    return {
      success: true,
      data: {
        setup_completed_at: null,
        requires_setup: true,
        models: {
          large: { configured: true, key_last4: 'ab12', api_url: 'https://api.example.com', model: 'gemini-2.5' },
        },
        pet: { configured: false, key_last4: '', api_url: '', model: '' },
        voice: {
          owner_configured: false,
          owner_name: '',
          voiceprint_enabled: true,
          requested_mode: 'manual',
          effective_mode: 'manual',
          always_on_allowed: false,
          blocked_reason: 'owner_voiceprint_required',
          voice_enabled: false,
          auto_speak: false,
        },
        permissions: {
          microphone: { state: 'not_determined', can_request: true, restart_required: false, settings_url: 'x-apple://mic', message: '未申请' },
          screen_recording: { state: 'denied', can_request: true, restart_required: true, settings_url: 'x-apple://sc', message: '需重启' },
        },
        ...overrides,
      },
    }
  }

  it('does not echo plaintext API keys and disables always_on when owner is missing', async () => {
    vi.spyOn(endpoints, 'sensitiveSetupStatus').mockResolvedValue(mockStatus())
    const store = useSensitiveSetupStore()
    store.openWizard('credentials')

    const wrapper = mount(SensitiveSetupWizard)
    await flushPromises()

    // Key 输入框绝不回显明文，只展示 last4
    expect(wrapper.find('[data-test="large-api-key-input"]').element.value).toBe('')
    expect(wrapper.text()).toContain('尾号 ab12')

    // 切到语音模式步骤：无主人时常开选项必须 disabled
    await wrapper.find('[data-test="wizard-tab-voice"]').trigger('click')
    const alwaysOnRadio = wrapper.find('[data-test="wizard-mode-always-on"]')
    expect(alwaysOnRadio.element.disabled).toBe(true)
    expect(wrapper.find('[data-test="wizard-always-on-blocked"]').exists()).toBe(true)
  })

  it('submits apply once with key changes and shows restart warning', async () => {
    const statusSpy = vi.spyOn(endpoints, 'sensitiveSetupStatus').mockResolvedValue(mockStatus({
      voice: {
        owner_configured: true,
        owner_name: '主人',
        voiceprint_enabled: true,
        requested_mode: 'manual',
        effective_mode: 'manual',
        always_on_allowed: true,
        blocked_reason: '',
      },
    }))
    const applySpy = vi.spyOn(endpoints, 'applySensitiveSetup').mockResolvedValue({
      success: true,
      applied: ['models.large', 'voice.mode', 'permissions'],
      requires_restart: true,
      warnings: ['屏幕录制权限需要重启应用后生效'],
    })

    const store = useSensitiveSetupStore()
    store.openWizard('credentials')
    const wrapper = mount(SensitiveSetupWizard)
    await flushPromises()

    // 输入新 Key
    await wrapper.find('[data-test="large-api-key-input"]').setValue('sk-new-secret-9999')

    // 切到权限页：重新检测只调用 GET status，不调用 apply
    await wrapper.find('[data-test="wizard-tab-permissions"]').trigger('click')
    const beforeRecheck = statusSpy.mock.calls.length
    await wrapper.find('[data-test="recheck-perms-btn"]').trigger('click')
    await flushPromises()
    expect(statusSpy.mock.calls.length).toBe(beforeRecheck + 1)
    expect(applySpy).not.toHaveBeenCalled()

    // 勾选申请全部权限并进入最后一步提交
    await wrapper.find('[data-test="request-all-perms-btn"]').trigger('click')
    await wrapper.find('[data-test="wizard-tab-confirm"]').trigger('click')
    await wrapper.find('[data-test="wizard-apply-btn"]').trigger('click')
    await flushPromises()

    expect(applySpy).toHaveBeenCalledTimes(1)
    const [payload] = applySpy.mock.calls[0]
    expect(payload.models.large.api_key).toEqual({ set: 'sk-new-secret-9999' })
    expect(payload.permissions.request).toContain('microphone')
    expect(wrapper.find('[data-test="wizard-restart-notice"]').exists()).toBe(true)
  })

  it('exports SENSITIVE_CONFIG_KEYS covering model keys and voiceprint switches', () => {
    expect(SENSITIVE_CONFIG_KEYS.has('LARGE_MODEL_API_KEY')).toBe(true)
    expect(SENSITIVE_CONFIG_KEYS.has('VOICEPRINT_ENABLED')).toBe(true)
    expect(SENSITIVE_CONFIG_KEYS.has('SIMPLE_API_KEY')).toBe(true)
    expect(SENSITIVE_CONFIG_KEYS.has('USER_NAME')).toBe(false)
  })
})
