import { createApp } from 'vue'
import { createPinia } from 'pinia'
import {
  ElBreadcrumb,
  ElBreadcrumbItem,
  ElButton,
  ElButtonGroup,
  ElCard,
  ElCheckbox,
  ElConfigProvider,
  ElDescriptions,
  ElDescriptionsItem,
  ElDialog,
  ElDivider,
  ElDrawer,
  ElDropdown,
  ElDropdownItem,
  ElDropdownMenu,
  ElForm,
  ElFormItem,
  ElIcon,
  ElInput,
  ElInputNumber,
  ElLoading,
  ElOption,
  ElPagination,
  ElSelect,
  ElSwitch,
  ElTabPane,
  ElTable,
  ElTableColumn,
  ElTabs,
  ElTag,
  ElTimeline,
  ElTimelineItem,
  ElTooltip,
  ElTree,
  ElUpload,
} from 'element-plus'
import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'

import App from './App.vue'
import router from './router'
import i18n from './locales'
import './styles/global.css'
import './styles/chat-theme.css'
import './styles/admin.css'

// Logger — initialize early so all startup errors are captured
import { createLogger } from './logger'
import { LoggerPlugin } from './plugins/logger-plugin'
import { initTheme } from './composables/useTheme'
import { initPWA } from './pwa'

const logger = createLogger()
initTheme()

// Reporter — start async batch upload to backend
import { Reporter } from './logger/reporter'
const reporter = new Reporter(logger.config)
logger.setReporter(reporter)
reporter.start()

const app = createApp(App)

app.use(createPinia())
app.use(router)
app.use(i18n)
app.use(LoggerPlugin)

// 只注册实际用到的 Element Plus 组件/指令，避免全量引入进入首屏包。
for (const component of [
  ElBreadcrumb, ElBreadcrumbItem, ElButton, ElButtonGroup, ElCard, ElCheckbox,
  ElConfigProvider, ElDescriptions, ElDescriptionsItem, ElDialog, ElDivider,
  ElDrawer, ElDropdown, ElDropdownItem, ElDropdownMenu, ElForm, ElFormItem,
  ElIcon, ElInput, ElInputNumber, ElOption, ElPagination, ElSelect, ElSwitch,
  ElTabPane, ElTable, ElTableColumn, ElTabs, ElTag, ElTimeline, ElTimelineItem,
  ElTooltip, ElTree, ElUpload,
]) {
  app.use(component)
}
app.use(ElLoading)

app.mount('#app')
initPWA(router)

logger.info('App mounted successfully', 'business', { url: window.location.href })
