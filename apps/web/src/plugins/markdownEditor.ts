/**
 * 知识库 Markdown 编辑器（仅知识库页面使用）。
 *
 * 模块只会在懒加载 KnowledgeBase 路由时执行一次，插件注册在此完成；
 * 编辑器、主题、Prism 语言包与样式都不再进入首屏入口包。
 */
import VMdEditor from '@kangc/v-md-editor'
import '@kangc/v-md-editor/lib/style/base-editor.css'
import vuepressTheme from '@kangc/v-md-editor/lib/theme/vuepress.js'
import '@kangc/v-md-editor/lib/theme/style/vuepress.css'
import createCopyCodePlugin from '@kangc/v-md-editor/lib/plugins/copy-code/index'
import '@kangc/v-md-editor/lib/plugins/copy-code/copy-code.css'
import Prism from 'prismjs'
import 'prismjs/components/prism-python'
import 'prismjs/components/prism-javascript'
import 'prismjs/components/prism-bash'
import 'prismjs/components/prism-json'
import 'prismjs/components/prism-yaml'
import 'prismjs/components/prism-markdown'
import 'prismjs/components/prism-css'
import 'prismjs/components/prism-sql'

VMdEditor.use(vuepressTheme, { Prism })
VMdEditor.use(createCopyCodePlugin())

export default VMdEditor
