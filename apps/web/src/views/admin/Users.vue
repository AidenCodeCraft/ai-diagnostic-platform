<template>
  <div class="admin-page users-page">
    <div class="page-head">
      <h2 class="page-title">用户管理</h2>
    </div>

    <!-- 工具栏 -->
    <div class="users-toolbar">
      <el-input v-model="searchText" placeholder="搜索用户名..." clearable style="width:240px" @clear="doSearch"
        @keyup.enter="doSearch">
        <template #prefix><el-icon>
            <Search />
          </el-icon></template>
      </el-input>
      <el-button type="primary" @click="openCreate">新增用户</el-button>
    </div>

    <!-- 用户表格 -->
    <div ref="tableWrapRef" class="users-table-wrap">
      <el-table :data="users" stripe v-loading="loading" row-key="id" :fit="false" style="width: 100%">
        <el-table-column prop="id" label="ID" :width="colWidths.id" />
        <el-table-column prop="username" label="用户名" :width="colWidths.username" show-overflow-tooltip />
        <!-- 企业/单位：超长名称省略 + 悬浮查看，列宽有上限，不再随内容撑开 -->
        <el-table-column prop="organization" label="企业/单位" :width="colWidths.organization" show-overflow-tooltip>
          <template #default="{ row }">{{ row.organization || '—' }}</template>
        </el-table-column>
        <el-table-column prop="role" label="角色" :width="colWidths.role">
          <template #default="{ row }">{{ roleLabel(row.role) }}</template>
        </el-table-column>
        <!-- 权限列：展示「角色默认 + 额外配置」合并后的摘要，点文字进入该用户的独立权限配置 -->
        <el-table-column label="权限" :width="colWidths.permission" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="cell-link" role="button" tabindex="0" @click="handleRowAction('permissions', row)"
              @keydown.enter.prevent="handleRowAction('permissions', row)"
              @keydown.space.prevent="handleRowAction('permissions', row)">{{ permissionLabel(row) }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="is_active" label="状态" :width="colWidths.status">
          <template #default="{ row }">
            <el-tag :type="row.is_active ? 'success' : 'info'" size="small">{{ row.is_active ? '启用' : '禁用' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="created_at" label="创建时间" :width="colWidths.time">
          <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" :width="colWidths.action" fixed="right" align="center">
          <template #default="{ row }">
            <el-dropdown trigger="click" @command="(cmd: string) => handleRowAction(cmd, row)">
              <button class="row-more-btn">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <circle cx="12" cy="5" r="1" />
                  <circle cx="12" cy="12" r="1" />
                  <circle cx="12" cy="19" r="1" />
                </svg>
              </button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="permissions">🔐 权限</el-dropdown-item>
                  <el-dropdown-item command="edit" divided>✏️ 编辑</el-dropdown-item>
                  <el-dropdown-item v-if="isDeveloper" command="delete"
                    style="color:var(--chat-popup-danger-hover-text)">🗑️ 删除</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 分页：与「对话内容」同一版式（总数在分页条左侧，支持每页条数切换） -->
    <div class="conv-pager">
      <el-pagination background layout="slot, prev, pager, sizes, next" :total="total" :page-size="pageSize"
        :page-sizes="PAGE_SIZES" :current-page="page" :pager-count="7" @size-change="onPageSizeChange"
        @current-change="onPageChange">
        <span class="pager-total">共 {{ total }} 个用户</span>
      </el-pagination>
    </div>

    <!-- 新增 / 编辑 弹窗（共用） -->
    <el-dialog v-model="dialogVisible" class="admin-dialog" :title="dialogMode === 'create' ? '新增用户' : '编辑用户'"
      width="480px" :key="dialogMode + '-' + (editingUserId ?? 'new')" destroy-on-close>
      <el-form label-width="80px">
        <el-form-item label="用户名" required>
          <el-input v-model="form.username" placeholder="3-50 字符" maxlength="50" :disabled="dialogMode === 'edit'" />
        </el-form-item>
        <el-form-item label="密码" :required="dialogMode === 'create'">
          <div style="width:100%">
            <div style="display:flex;gap:8px">
              <el-input v-model="form.password" type="password" show-password
                :placeholder="dialogMode === 'create' ? '至少12位，含大小写字母+数字+特殊字符' : '留空则不修改密码'" maxlength="128"
                style="flex:1" />
              <el-button v-if="dialogMode === 'create'" @click="generatePassword"
                :loading="generatingPwd">随机生成</el-button>
            </div>
          </div>
        </el-form-item>
        <el-form-item label="角色" required>
          <el-select v-model="form.role" style="width:100%">
            <el-option label="开发" value="developer" />
            <el-option label="管理员" value="admin" />
            <el-option label="用户" value="user" />
          </el-select>
        </el-form-item>
        <el-form-item label="企业/单位">
          <el-input v-model="form.organization" placeholder="选填" maxlength="100" />
        </el-form-item>
        <el-form-item label="状态">
          <el-switch v-model="form.is_active" active-text="启用" inactive-text="禁用" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="handleSubmit">{{ dialogMode === 'create' ? '创建' : '保存'
        }}</el-button>
      </template>
    </el-dialog>

    <!-- 独立权限配置：页面内侧边详情区（与「对话内容」查看同一交互，不使用弹窗） -->
    <AdminDetailDrawer v-model="permVisible" title="权限配置" :subtitle="permSubtitle"
      storage-key="dsh:userPermissionDrawerWidth" :preferred-width="640" :min-width="480" :loading="permLoading"
      @closed="onPermClosed">
      <div v-if="perm" class="perm-body">
        <table class="perm-table">
          <thead>
            <tr>
              <th class="perm-module">模块</th>
              <th v-for="act in perm.actions" :key="act.key">{{ act.label }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="mod in perm.modules" :key="mod.key">
              <td class="perm-module">
                <div class="perm-module-name">{{ mod.label }}</div>
                <div class="perm-module-desc">{{ mod.description }}</div>
              </td>
              <td v-for="act in perm.actions" :key="act.key" class="perm-cell">
                <el-checkbox v-model="editMatrix[mod.key][act.key]" :disabled="!perm.editable || permSaving" />
                <span v-if="isOverridden(mod.key, act.key)" class="perm-tag" :class="cellSourceClass(mod.key, act.key)">
                  {{ cellSourceLabel(mod.key, act.key) }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>

        <div class="perm-foot">
          <el-button @click="resetToRoleDefault" :disabled="!perm.editable || permSaving">
            恢复默认
          </el-button>
          <el-button type="primary" :loading="permSaving" :disabled="!perm.editable"
            @click="savePermissions">保存</el-button>
        </div>
      </div>
    </AdminDetailDrawer>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { adminApi, UserInfo } from '@/api/admin'
import type { UserPermissionMatrix } from '@/api/admin'
import AdminDetailDrawer from '@/components/admin/AdminDetailDrawer.vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { useUserStore } from '@/stores/user'
import { COL_BASE, layoutColumns, textMax } from '@/utils/tableLayout'
import { useTableWidth } from '@/composables/useTableWidth'

const userStore = useUserStore()
const isDeveloper = computed(() => userStore.user?.role === 'developer')

const users = ref<UserInfo[]>([])
const loading = ref(false)
const page = ref(1)
/** 默认每页条数（与「对话内容」页一致） */
const pageSize = ref(10)
/** 每页条数可选项（与「对话内容」页一致） */
const PAGE_SIZES = [10, 50, 100]
const total = ref(0)
const searchText = ref('')

// Dialog — 新增和编辑共用
const dialogVisible = ref(false)
const dialogMode = ref<'create' | 'edit'>('create')
const editingUserId = ref<number | null>(null)
const submitting = ref(false)
const generatingPwd = ref(false)
const form = ref({ username: '', password: '', role: 'user', organization: '', is_active: true })

// ── 权限配置抽屉 ─────────────────────────────────────────────
const permVisible = ref(false)
const permLoading = ref(false)
const permSaving = ref(false)
const perm = ref<UserPermissionMatrix | null>(null)
/** 正在编辑的矩阵（模块 → 动作 → 是否勾选）；提交时整体折算成增量 */
const editMatrix = ref<Record<string, Record<string, boolean>>>({})

const permSubtitle = computed(() => {
  if (!perm.value) return ''
  return `${perm.value.username} · ${roleLabel(perm.value.role)} · ${perm.value.summary.label}`
})

function roleLabel(r: string) {
  if (r === 'developer') return '开发'
  if (r === 'admin') return '管理员'
  if (r === 'user') return '用户'
  return r
}

/** 「权限」列的展示文本：优先用后端算好的摘要 */
function permissionLabel(row: UserInfo) {
  const summary = row.permission_summary
  if (summary?.label) return summary.label
  if (row.role === 'developer') return '全部权限'
  return '角色默认'
}

/* 列宽：全部走全局基准（与其余四个后台表格同宽）。
 * - ID 70 / 用户名 140 / 角色 100 / 权限 120 / 状态 100 / 创建时间 170 / 操作 72，乘统一缩放 k；
 * - 企业/单位是这张表的文本列，也是此前「一列独大」的反例：旧实现靠 el-table 默认 fit 把
 *   整表余量全塞给它。现在按**普通文本列**收敛到 textMax（可用宽 30%、硬顶 480px）——
 *   它属于「短事实文本」，不该享受主文本列（对话标题/会话/问题）那条 560 的额度；
 *   超长名称靠 show-overflow-tooltip 省略 + 悬浮查看，不再用列宽去容纳文本；
 * - 表格 :fit="false"，顶到上限后余量表现为右侧留白，不再由某一列吞掉。 */
const TABLE_FALLBACK_WIDTH = 1184

const { tableWrapRef, tableWidth } = useTableWidth()

const colWidths = computed(() => {
  const total = tableWidth.value || TABLE_FALLBACK_WIDTH
  return layoutColumns(
    total,
    [
      { key: 'id', width: COL_BASE.id },
      { key: 'username', width: COL_BASE.name },
      { key: 'role', width: COL_BASE.short },
      { key: 'permission', width: COL_BASE.permission },
      { key: 'status', width: COL_BASE.short },
      { key: 'time', width: COL_BASE.time },
      { key: 'action', width: COL_BASE.action },
    ],
    [{ key: 'organization', weight: 3, min: 160, max: textMax(total) }],
  ) as Record<'id' | 'username' | 'organization' | 'role' | 'permission' | 'status' | 'time' | 'action', number>
})

/** 该格是否被单独覆盖（与角色默认不同） */
function isOverridden(module: string, action: string): boolean {
  const base = perm.value?.role_defaults?.[module]?.[action]
  return !!editMatrix.value[module]?.[action] !== !!base
}

/** 覆盖方向：授予（绿）/ 收回（红）—— isOverridden 为真时当前值必与角色默认相反 */
function cellSourceClass(module: string, action: string): string {
  return editMatrix.value[module]?.[action] ? 'is-granted' : 'is-revoked'
}

function cellSourceLabel(_module?: string, _action?: string): string {
  return '单独设置'
}

function generatePassword() {
  generatingPwd.value = true
  const upper = 'ABCDEFGHJKLMNPQRSTUVWXYZ'
  const lower = 'abcdefghjkmnpqrstuvwxyz'
  const digits = '23456789'
  const special = '!@#$%&*_+-='
  const all = upper + lower + digits + special
  const parts = [
    upper[Math.floor(Math.random() * upper.length)],
    lower[Math.floor(Math.random() * lower.length)],
    digits[Math.floor(Math.random() * digits.length)],
    special[Math.floor(Math.random() * special.length)],
  ]
  for (let i = 0; i < 8; i++) {
    parts.push(all[Math.floor(Math.random() * all.length)])
  }
  for (let i = parts.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [parts[i], parts[j]] = [parts[j], parts[i]]
  }
  form.value.password = parts.join('')
  generatingPwd.value = false
}

function openCreate() {
  dialogMode.value = 'create'
  editingUserId.value = null
  form.value = { username: '', password: '', role: 'user', organization: '', is_active: true }
  dialogVisible.value = true
}

function openEdit(row: UserInfo) {
  dialogMode.value = 'edit'
  editingUserId.value = row.id
  form.value = {
    username: row.username,
    password: '',
    role: row.role,
    organization: row.organization || '',
    is_active: row.is_active,
  }
  dialogVisible.value = true
}

const _uTimeFmt = new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
function formatTime(ts: string) { if (!ts) return ''; try { return _uTimeFmt.format(new Date(ts)) } catch { return ts } }

async function fetchUsers() {
  loading.value = true
  try {
    const params: any = { page: page.value, page_size: pageSize.value }
    if (searchText.value) params.search = searchText.value
    const { data } = await adminApi.listUsers(params)
    users.value = data.items
    total.value = data.total
    page.value = data.page || page.value
  } catch { users.value = []; total.value = 0 } finally { loading.value = false }
}

function doSearch() { page.value = 1; fetchUsers() }

function onPageChange(next: number) {
  if (!Number.isFinite(next) || next < 1 || next === page.value) return
  page.value = next
  fetchUsers()
}

function onPageSizeChange(next: number) {
  const size = PAGE_SIZES.includes(next) ? next : 10
  if (size === pageSize.value) return
  pageSize.value = size
  // 改变每页条数后回到第 1 页，避免落在空页上
  page.value = 1
  fetchUsers()
}

async function openPermissions(row: UserInfo) {
  permVisible.value = true
  permLoading.value = true
  perm.value = null
  editMatrix.value = {}
  try {
    const { data } = await adminApi.getUserPermissions(row.id)
    perm.value = data
    const matrix: Record<string, Record<string, boolean>> = {}
    for (const mod of data.modules) {
      matrix[mod.key] = {}
      for (const act of data.actions) {
        matrix[mod.key][act.key] = !!data.effective?.[mod.key]?.[act.key]
      }
    }
    editMatrix.value = matrix
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '读取权限失败')
    permVisible.value = false
  } finally {
    permLoading.value = false
  }
}

function onPermClosed() {
  perm.value = null
  editMatrix.value = {}
}

/** 把勾选矩阵整体恢复成角色默认 */
function resetToRoleDefault() {
  if (!perm.value) return
  const matrix: Record<string, Record<string, boolean>> = {}
  for (const mod of perm.value.modules) {
    matrix[mod.key] = {}
    for (const act of perm.value.actions) {
      matrix[mod.key][act.key] = !!perm.value.role_defaults?.[mod.key]?.[act.key]
    }
  }
  editMatrix.value = matrix
}

async function savePermissions() {
  if (!perm.value || !perm.value.editable) return
  permSaving.value = true
  try {
    const { data } = await adminApi.saveUserPermissions(perm.value.user_id, editMatrix.value)
    perm.value = data
    const matrix: Record<string, Record<string, boolean>> = {}
    for (const mod of data.modules) {
      matrix[mod.key] = {}
      for (const act of data.actions) {
        matrix[mod.key][act.key] = !!data.effective?.[mod.key]?.[act.key]
      }
    }
    editMatrix.value = matrix
    ElMessage.success('权限已保存')
    fetchUsers()
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '保存权限失败')
  } finally {
    permSaving.value = false
  }
}

function handleRowAction(cmd: string, row: UserInfo) {
  if (cmd === 'edit') {
    openEdit(row)
  } else if (cmd === 'delete') {
    handleDelete(row)
  } else if (cmd === 'permissions') {
    openPermissions(row)
  }
}

const PWD_RE = /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[!@#$%^&*()_+\[\]{}|;:,.<>?]).{12,}$/

function validatePassword(pwd: string): string | null {
  if (!pwd) return '请输入密码'
  if (pwd.length < 12) return '密码至少12位'
  if (!/[a-z]/.test(pwd)) return '密码需包含小写字母'
  if (!/[A-Z]/.test(pwd)) return '密码需包含大写字母'
  if (!/\d/.test(pwd)) return '密码需包含数字'
  if (!/[!@#$%^&*()_+\[\]{}|;:,.<>?]/.test(pwd)) return '密码需包含特殊字符'
  return null
}

async function handleSubmit() {
  if (!form.value.username.trim()) { ElMessage.warning('请输入用户名'); return }
  if (form.value.username.trim().length < 3 || form.value.username.trim().length > 50) { ElMessage.warning('用户名需 3-50 个字符'); return }

  if (dialogMode.value === 'create') {
    const pwdErr = validatePassword(form.value.password)
    if (pwdErr) { ElMessage.warning(pwdErr); return }
  } else if (form.value.password) {
    // 编辑模式下输入了新密码也校验
    const pwdErr = validatePassword(form.value.password)
    if (pwdErr) { ElMessage.warning(pwdErr); return }
  }

  submitting.value = true
  try {
    if (dialogMode.value === 'create') {
      await adminApi.createUser({
        username: form.value.username,
        password: form.value.password,
        role: form.value.role,
        organization: form.value.organization || undefined,
        is_active: form.value.is_active,
      })
      ElMessage.success('用户创建成功')
    } else {
      const updateData: Record<string, any> = {
        role: form.value.role,
        organization: form.value.organization || null,
        is_active: form.value.is_active,
      }
      if (form.value.password) {
        // 编辑模式下输入了新密码才更新
        updateData.password = form.value.password
      }
      await adminApi.updateUser(editingUserId.value!, updateData)
      ElMessage.success('已保存')
    }
    dialogVisible.value = false
    fetchUsers()
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '操作失败')
  } finally { submitting.value = false }
}

async function handleDelete(row: UserInfo) {
  try {
    await ElMessageBox.confirm(`确定删除用户「${row.username}」？此操作不可恢复。`, '确认删除', { type: 'warning' })
  } catch { return }
  try {
    await adminApi.deleteUser(row.id)
    ElMessage.success('已删除')
    fetchUsers()
  } catch (e: any) {
    ElMessage.error(e.response?.data?.detail || '删除失败')
  }
}

onMounted(fetchUsers)
</script>

<style scoped>
.users-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}

.users-table-wrap {
  width: 100%;
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  overflow: hidden;
}

/* 分页区：与其余四个后台表格一致（总数在左、分页在右） */
.conv-pager {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-top: 16px;
  flex-wrap: wrap;
}

.pager-total {
  margin-right: 12px;
  font-size: 13px;
  color: var(--chat-source-muted);
  line-height: 32px;
}

/* 更多按钮 */
.row-more-btn {
  width: 28px;
  height: 28px;
  border-radius: 6px;
  border: none;
  background: transparent;
  color: var(--chat-copy-text);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: background 0.12s;
}

.row-more-btn:hover {
  background: var(--chat-sidebar-icon-hover-bg);
  color: var(--chat-sidebar-icon-hover);
}

/* ── 权限配置抽屉正文 ─────────────────────────────────── */
.perm-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.perm-hint {
  margin: 0;
  font-size: 12px;
  line-height: 1.7;
  color: var(--chat-source-muted);
}

.perm-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.perm-table th,
.perm-table td {
  border-bottom: 1px solid var(--chat-popup-border);
  padding: 10px 8px;
  text-align: center;
}

.perm-table thead th {
  font-weight: 600;
  color: var(--chat-layout-text);
  font-size: 12px;
}

.perm-table th.perm-module,
.perm-table td.perm-module {
  text-align: left;
  width: 46%;
}

.perm-module-name {
  font-weight: 600;
  color: var(--chat-layout-text);
}

.perm-module-desc {
  margin-top: 2px;
  font-size: 11px;
  color: var(--chat-source-muted);
}

.perm-cell {
  vertical-align: middle;
}

/* 与角色默认不同的格子打标记，避免管理员误以为是角色自带 */
.perm-tag {
  display: block;
  margin-top: 2px;
  font-size: 10px;
  line-height: 1.4;
}

.perm-tag.is-granted {
  color: var(--el-color-success);
}

.perm-tag.is-revoked {
  color: var(--el-color-danger);
}

.perm-foot {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 4px;
}
</style>
