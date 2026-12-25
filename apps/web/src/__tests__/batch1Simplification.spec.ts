import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'

import HelpDialog from '@/components/common/HelpDialog.vue'
import UserMenu from '@/components/common/UserMenu.vue'

const mounted: VueWrapper<any>[] = []

function mountAttached(component: any, props: Record<string, any>) {
  const wrapper = mount(component, { props, attachTo: document.body })
  mounted.push(wrapper)
  return wrapper
}

describe('第一批精简：用户菜单与帮助弹窗', () => {
  afterEach(() => {
    while (mounted.length) mounted.pop()!.unmount()
    document.body.innerHTML = ''
  })

  it('用户菜单不再出现下载/客户端入口，仅保留设置、帮助、退出', async () => {
    const wrapper = mountAttached(UserMenu, { visible: true })
    const buttons = Array.from(document.body.querySelectorAll('.user-menu-popup button'))
    expect(buttons.map(b => b.textContent?.trim())).toEqual(['⚙️ 设置', '❓ 帮助', '🚪 退出登录'])
    expect(document.body.textContent).not.toMatch(/下载|客户端|Download/)

    await buttons[1].dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect(wrapper.emitted('action')).toEqual([['help']])
    expect(wrapper.emitted('close')).toHaveLength(1)
    expect(wrapper.emitted('action')!.flat()).not.toContain('download')
  })

  it('帮助弹窗保留常见问题/关于我们，但不再有反馈 tab、假联系方式或反馈死代码', async () => {
    mountAttached(HelpDialog, { visible: true })
    await nextTick()
    await flushPromises()

    expect(document.body.querySelector('.help-header h3')?.textContent).toBe('帮助')
    const tabs = Array.from(document.body.querySelectorAll('.help-nav-item'))
    expect(tabs.map(t => t.textContent?.replace(/\s+/g, ''))).toEqual(['❓常见问题', 'ℹ️关于我们'])
    const text = document.body.textContent || ''
    expect(text).not.toMatch(/问题反馈|意见反馈|提交反馈|反馈社区|support@ai-diagnostic\.com|GitHub Issues|联系我们/)
    expect(document.body.querySelector('.help-feedback')).toBeNull()
    expect(document.body.querySelector('.contact-list')).toBeNull()

    // 常见问题仍可展开
    const firstFaq = document.body.querySelector('.faq-q') as HTMLElement
    firstFaq.click()
    await nextTick()
    const firstAnswer = document.body.querySelector('.faq-a') as HTMLElement
    expect(firstAnswer.style.display).not.toBe('none')
    expect(firstAnswer.textContent).toContain('上传设备日志')

    // 切换到关于我们仍正常，且切回后 FAQ 折叠状态被重置
    ;(tabs[1] as HTMLElement).click()
    await nextTick()
    const sections = Array.from(document.body.querySelectorAll('.help-section')) as HTMLElement[]
    expect(sections[0].style.display).toBe('none')
    expect(sections[1].style.display).not.toBe('none')
    expect(sections[1].textContent).toContain('AI Diagnostic Platform')
    expect(sections[1].textContent).toContain('Vue 3 + FastAPI + PostgreSQL')

    ;(tabs[0] as HTMLElement).click()
    await nextTick()
    expect(sections[0].style.display).not.toBe('none')
    expect(firstAnswer.style.display).toBe('none')
  })
})
