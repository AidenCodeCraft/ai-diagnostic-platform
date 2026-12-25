<template>
  <div class="admin-page quality-page">
    <div class="page-head">
      <h2 class="page-title">黄金集</h2>
    </div>

    <!-- 工具条：搜索框 →（仅「全部样本」时）状态筛选 → 新增 → 刷新，按钮均为 primary 默认尺寸 -->
    <div v-if="activeTab !== 'attribution'" class="quality-toolbar">
      <el-input v-model="keyword" placeholder="搜索问题文本..." clearable style="width: 240px" @keyup.enter="searchNow"
        @clear="searchNow">
        <template #prefix><el-icon>
            <Search />
          </el-icon></template>
      </el-input>
      <el-select v-if="activeTab === 'all'" v-model="statusFilter" placeholder="状态筛选" clearable style="width: 150px"
        @change="onStatusChange">
        <el-option label="草稿" value="draft" />
        <el-option label="审核中" value="in_review" />
        <el-option label="已生效" value="approved" />
        <el-option label="已驳回" value="rejected" />
        <el-option label="已失效" value="superseded" />
      </el-select>
      <el-button type="primary" @click="openCreate">新增</el-button>
      <el-button type="primary" @click="openImport">批量导入</el-button>
      <el-dropdown trigger="click" @command="onExport">
        <el-button type="primary">
          导出<el-icon class="el-icon--right">
            <ArrowDown />
          </el-icon>
        </el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item command="jsonl">JSONL（CI 用，带标准答案）</el-dropdown-item>
            <el-dropdown-item command="json">JSON（人工审阅）</el-dropdown-item>
            <el-dropdown-item command="md">Markdown 表格（贴文档）</el-dropdown-item>
            <el-dropdown-item command="advanced" divided>高级导出（选择范围与格式）…</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <el-button type="primary" @click="refresh">刷新</el-button>
    </div>

    <!-- 体检条：把检查清单里的硬性项做成一眼可见的进度，不用翻文档对数字 -->
    <div v-if="activeTab !== 'attribution' && stats" class="quality-health">
      <div class="health-cell">
        <span class="health-label">已生效样本</span>
        <span class="health-value">{{ stats.approved }}<span class="health-sub">/ {{ stats.total }}</span></span>
      </div>
      <div class="health-cell">
        <span class="health-label">标准答案覆盖</span>
        <span class="health-value" :class="ratioClass(stats.coverage.expected_answer, stats.total, 0.6)">
          {{ stats.coverage.expected_answer }}<span class="health-sub">/ {{ stats.total }}</span>
        </span>
      </div>
      <div class="health-cell">
        <span class="health-label">证据快照</span>
        <span class="health-value" :class="ratioClass(stats.coverage.replay_snapshot_ref, stats.total, 1)">
          {{ stats.coverage.replay_snapshot_ref }}<span class="health-sub">/ {{ stats.total }}</span>
        </span>
      </div>
      <div class="health-cell">
        <span class="health-label">三版本溯源</span>
        <span class="health-value" :class="ratioClass(stats.coverage.pipeline_version, stats.total, 1)">
          {{ stats.coverage.pipeline_version }}<span class="health-sub">/ {{ stats.total }}</span>
        </span>
      </div>
      <div class="health-cell">
        <span class="health-label">槽位标注</span>
        <span class="health-value" :class="ratioClass(stats.coverage.slots, stats.total, 1)">
          {{ stats.coverage.slots }}<span class="health-sub">/ {{ stats.total }}</span>
        </span>
      </div>
      <div class="health-cell health-wide">
        <span class="health-label">结论缺口</span>
        <span v-if="stats.missing_conclusions.length === 0" class="health-value health-ok">五类均已覆盖</span>
        <span v-else class="health-value health-warn">
          {{ stats.missing_conclusions.map(conclusionLabel).join('、') }}
        </span>
      </div>
      <div class="health-cell health-wide">
        <span class="health-label">上次回归</span>
        <span v-if="!gate || !gate.last_status" class="health-value health-sub">尚无记录</span>
        <span v-else class="health-value" :class="gate.consecutive_failures > 0 ? 'health-bad' : 'health-ok'">
          {{ gate.last_status === 'passed' ? '通过' : gate.last_status === 'failed' ? '未通过' : gate.last_status }}
          <span v-if="gate.consecutive_failures > 0" class="health-sub">
            连续失败 {{ gate.consecutive_failures }} 次
          </span>
        </span>
      </div>
    </div>

    <el-tabs v-model="activeTab" @tab-change="onTabChange">
      <el-tab-pane label="我创建" name="mine">
        <div class="mine-status-bar" role="tablist" aria-label="我创建的状态分类">
          <button v-for="opt in MINE_STATUS_OPTIONS" :key="opt.value" type="button" role="tab" class="mine-status-btn"
            :class="{ active: mineStatus === opt.value }" :aria-selected="mineStatus === opt.value"
            @click="onMineStatusChange(opt.value)">
            {{ opt.label }}
          </button>
        </div>
        <div ref="mineWrapRef" class="quality-table-wrap">
          <el-table :data="mineItems" stripe v-loading="loading" :fit="false" style="width: 100%">
            <el-table-column prop="id" label="ID" :width="mineCols.id" />
            <el-table-column prop="question" label="问题" :width="mineCols.question" show-overflow-tooltip>
              <template #default="{ row }">
                <!-- 点问题直接看详情：与行内「更多 → 详情」共用 onMineAction，只有一处实现 -->
                <span class="cell-link" role="button" tabindex="0" @click="onMineAction('detail', row)"
                  @keydown.enter.prevent="onMineAction('detail', row)"
                  @keydown.space.prevent="onMineAction('detail', row)">{{ row.question }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="category" label="类别" :width="mineCols.category">
              <template #default="{ row }">{{ row.category || '—' }}</template>
            </el-table-column>
            <el-table-column label="状态" :width="mineCols.status">
              <template #default="{ row }">
                <el-tag size="small" :type="sampleStatusLabel(row.status).type">
                  {{ sampleStatusLabel(row.status).text }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="device_model" label="产品" :width="mineCols.product">
              <template #default="{ row }">{{ row.device_model || '—' }}</template>
            </el-table-column>
            <el-table-column label="结论" :width="mineCols.conclusion">
              <template #default="{ row }">{{ conclusionLabel(row.expected_conclusion) }}</template>
            </el-table-column>
            <el-table-column prop="sample_version" label="版本" :width="mineCols.version" />
            <el-table-column prop="creator" label="创建人" :width="mineCols.creator" show-overflow-tooltip>
              <template #default="{ row }">{{ row.creator || '—' }}</template>
            </el-table-column>
            <el-table-column label="操作" :width="mineCols.action" fixed="right" align="center">
              <template #default="{ row }">
                <el-dropdown trigger="click" @command="(cmd: string) => onMineAction(cmd, row)">
                  <button class="row-more-btn">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                      <circle cx="12" cy="5" r="1" />
                      <circle cx="12" cy="12" r="1" />
                      <circle cx="12" cy="19" r="1" />
                    </svg>
                  </button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item command="detail">🔍 详情</el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
              </template>
            </el-table-column>
          </el-table>
        </div>
        <div v-if="!loading && mineItems.length === 0" class="empty-hint">{{ mineEmptyHint }}</div>

        <div class="conv-pager">
          <span class="snapshot-time">快照时间：{{ snapshotLabel }}</span>
          <el-pagination background layout="slot, prev, pager, sizes, next" :total="mineTotal" :page-size="mineSize"
            :page-sizes="PAGE_SIZES" :current-page="minePage" :pager-count="7" @size-change="onMineSizeChange"
            @current-change="onMinePageChange">
            <span class="pager-total">共 {{ mineTotal }} 个样本</span>
          </el-pagination>
        </div>
      </el-tab-pane>

      <el-tab-pane :label="'待我审核 (' + (loadedTabs.pending ? pendingTotal : '—') + ')'" name="pending">
        <div ref="pendingWrapRef" class="quality-table-wrap">
          <el-table :data="pending" stripe v-loading="loading" :fit="false" style="width: 100%">
            <el-table-column prop="id" label="ID" :width="pendingCols.id" />
            <el-table-column prop="question" label="问题" :width="pendingCols.question" show-overflow-tooltip>
              <template #default="{ row }">
                <!-- 点问题直接看详情：与行内「更多 → 详情」共用 onPendingAction，只有一处实现 -->
                <span class="cell-link" role="button" tabindex="0" @click="onPendingAction('detail', row)"
                  @keydown.enter.prevent="onPendingAction('detail', row)"
                  @keydown.space.prevent="onPendingAction('detail', row)">{{ row.question }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="category" label="类别" :width="pendingCols.category">
              <template #default="{ row }">{{ row.category || '—' }}</template>
            </el-table-column>
            <el-table-column label="状态" :width="pendingCols.status">
              <template #default="{ row }">
                <el-tag size="small" :type="sampleStatusLabel(row.status).type">
                  {{ sampleStatusLabel(row.status).text }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="device_model" label="产品" :width="pendingCols.product">
              <template #default="{ row }">{{ row.device_model || '—' }}</template>
            </el-table-column>
            <el-table-column label="结论" :width="pendingCols.conclusion">
              <template #default="{ row }">{{ conclusionLabel(row.expected_conclusion) }}</template>
            </el-table-column>
            <el-table-column prop="sample_version" label="版本" :width="pendingCols.version" />
            <el-table-column prop="creator" label="创建人" :width="pendingCols.creator" show-overflow-tooltip>
              <template #default="{ row }">{{ row.creator || '—' }}</template>
            </el-table-column>
            <el-table-column label="审核进度" :width="pendingCols.progress">
              <template #default="{ row }">
                {{ row.review_step }}/{{ row.review_chain.length }}
                <el-tag v-if="row.next_reviewer" size="small" type="warning" style="margin-left:6px">
                  待{{ roleLabel(row.next_reviewer) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" :width="pendingCols.action" fixed="right" align="center">
              <template #default="{ row }">
                <el-dropdown trigger="click" @command="(cmd: string) => onPendingAction(cmd, row)">
                  <button class="row-more-btn">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                      <circle cx="12" cy="5" r="1" />
                      <circle cx="12" cy="12" r="1" />
                      <circle cx="12" cy="19" r="1" />
                    </svg>
                  </button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item command="detail">🔍 详情</el-dropdown-item>
                      <el-dropdown-item command="approve" divided>✅ 通过</el-dropdown-item>
                      <el-dropdown-item command="reject" style="color:var(--chat-popup-danger-hover-text)">🚫
                        驳回</el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
              </template>
            </el-table-column>
          </el-table>
        </div>
        <div v-if="!loading && pending.length === 0" class="empty-hint">当前没有待你审核的样本</div>

        <div class="conv-pager">
          <span class="snapshot-time">快照时间：{{ snapshotLabel }}</span>
          <el-pagination background layout="slot, prev, pager, sizes, next" :total="pendingTotal"
            :page-size="pendingSize" :page-sizes="PAGE_SIZES" :current-page="pendingPage" :pager-count="7"
            @size-change="onPendingSizeChange" @current-change="onPendingPageChange">
            <span class="pager-total">共 {{ pendingTotal }} 个样本</span>
          </el-pagination>
        </div>
      </el-tab-pane>

      <el-tab-pane label="待复核" name="recheck">
        <div ref="recheckWrapRef" class="quality-table-wrap">
          <el-table :data="recheck" stripe v-loading="loading" :fit="false" style="width: 100%">
            <el-table-column prop="id" label="ID" :width="recheckCols.id" />
            <el-table-column prop="question" label="问题" :width="recheckCols.question" show-overflow-tooltip>
              <template #default="{ row }">
                <!-- 点问题直接看详情：与行内「更多 → 详情」共用 onRecheckAction，只有一处实现 -->
                <span class="cell-link" role="button" tabindex="0" @click="onRecheckAction('detail', row)"
                  @keydown.enter.prevent="onRecheckAction('detail', row)"
                  @keydown.space.prevent="onRecheckAction('detail', row)">{{ row.question }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="category" label="类别" :width="recheckCols.category">
              <template #default="{ row }">{{ row.category || '—' }}</template>
            </el-table-column>
            <el-table-column label="状态" :width="recheckCols.status">
              <template #default="{ row }">
                <el-tag size="small" :type="sampleStatusLabel(row.status).type">
                  {{ sampleStatusLabel(row.status).text }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="device_model" label="产品" :width="recheckCols.product">
              <template #default="{ row }">{{ row.device_model || '—' }}</template>
            </el-table-column>
            <el-table-column label="结论" :width="recheckCols.conclusion">
              <template #default="{ row }">{{ conclusionLabel(row.expected_conclusion) }}</template>
            </el-table-column>
            <el-table-column prop="sample_version" label="版本" :width="recheckCols.version" />
            <el-table-column prop="creator" label="创建人" :width="recheckCols.creator" show-overflow-tooltip>
              <template #default="{ row }">{{ row.creator || '—' }}</template>
            </el-table-column>
            <el-table-column label="操作" :width="recheckCols.action" fixed="right" align="center">
              <template #default="{ row }">
                <el-dropdown trigger="click" @command="(cmd: string) => onRecheckAction(cmd, row)">
                  <button class="row-more-btn">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                      <circle cx="12" cy="5" r="1" />
                      <circle cx="12" cy="12" r="1" />
                      <circle cx="12" cy="19" r="1" />
                    </svg>
                  </button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item command="detail">🔍 详情</el-dropdown-item>
                      <el-dropdown-item command="confirm" divided>✅ 确认仍有效</el-dropdown-item>
                      <el-dropdown-item command="supersede" style="color:var(--chat-popup-danger-hover-text)">🚫
                        标记失效</el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
              </template>
            </el-table-column>
          </el-table>
        </div>
        <div v-if="!loading && recheck.length === 0" class="empty-hint">没有待复核样本</div>

        <div class="conv-pager">
          <span class="snapshot-time">快照时间：{{ snapshotLabel }}</span>
          <el-pagination background layout="slot, prev, pager, sizes, next" :total="recheckTotal"
            :page-size="recheckSize" :page-sizes="PAGE_SIZES" :current-page="recheckPage" :pager-count="7"
            @size-change="onRecheckSizeChange" @current-change="onRecheckPageChange">
            <span class="pager-total">共 {{ recheckTotal }} 个样本</span>
          </el-pagination>
        </div>
      </el-tab-pane>

      <el-tab-pane label="全部样本" name="all">
        <div v-if="focusSampleId != null" class="focus-sample-banner" role="status" data-testid="sample-focus-banner">
          <span>已定位到样本 #{{ focusSampleId }}<template v-if="focusFeedbackId != null">（来源反馈 #{{ focusFeedbackId
              }}）</template>，已在上方列表高亮；详情已打开，可继续完善样本。</span>
          <el-button link type="primary" size="small" data-testid="clear-sample-focus"
            @click="clearFocus">清除定位</el-button>
        </div>
        <div ref="allWrapRef" class="quality-table-wrap">
          <el-table :data="allItems" stripe v-loading="loading" :fit="false" :row-class-name="allRowClassName"
            style="width: 100%">
            <el-table-column prop="id" label="ID" :width="allCols.id" />
            <el-table-column prop="question" label="问题" :width="allCols.question" show-overflow-tooltip>
              <template #default="{ row }">
                <!-- 点问题直接看详情：与行内「更多 → 详情」共用 onAllAction，只有一处实现 -->
                <span class="cell-link" role="button" tabindex="0" @click="onAllAction('detail', row)"
                  @keydown.enter.prevent="onAllAction('detail', row)"
                  @keydown.space.prevent="onAllAction('detail', row)">{{ row.question }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="category" label="类别" :width="allCols.category">
              <template #default="{ row }">{{ row.category || '—' }}</template>
            </el-table-column>
            <el-table-column label="状态" :width="allCols.status">
              <template #default="{ row }">
                <el-tag size="small" :type="sampleStatusLabel(row.status).type">
                  {{ sampleStatusLabel(row.status).text }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="device_model" label="产品" :width="allCols.product">
              <template #default="{ row }">{{ row.device_model || '—' }}</template>
            </el-table-column>
            <el-table-column label="结论" :width="allCols.conclusion">
              <template #default="{ row }">{{ conclusionLabel(row.expected_conclusion) }}</template>
            </el-table-column>
            <el-table-column prop="sample_version" label="版本" :width="allCols.version" />
            <el-table-column prop="creator" label="创建人" :width="allCols.creator" show-overflow-tooltip>
              <template #default="{ row }">{{ row.creator || '—' }}</template>
            </el-table-column>
            <el-table-column label="操作" :width="allCols.action" fixed="right" align="center">
              <template #default="{ row }">
                <el-dropdown trigger="click" @command="(cmd: string) => onAllAction(cmd, row)">
                  <button class="row-more-btn">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                      <circle cx="12" cy="5" r="1" />
                      <circle cx="12" cy="12" r="1" />
                      <circle cx="12" cy="19" r="1" />
                    </svg>
                  </button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item command="detail">🔍 详情</el-dropdown-item>
                      <el-dropdown-item v-if="row.status === 'superseded'" command="edit" divided>
                        ✏️ 编辑
                      </el-dropdown-item>
                      <el-dropdown-item v-if="row.status === 'approved'" command="supersede" divided>
                        🚫 标记失效
                      </el-dropdown-item>
                      <el-dropdown-item v-if="row.status === 'superseded'" command="delete"
                        style="color:var(--chat-popup-danger-hover-text)">🗑️ 删除</el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
              </template>
            </el-table-column>
          </el-table>
        </div>
        <div v-if="!loading && allItems.length === 0" class="empty-hint">暂无样本</div>

        <div class="conv-pager">
          <span class="snapshot-time">快照时间：{{ snapshotLabel }}</span>
          <el-pagination background layout="slot, prev, pager, sizes, next" :total="allTotal" :page-size="allSize"
            :page-sizes="PAGE_SIZES" :current-page="allPage" :pager-count="7" @size-change="onAllSizeChange"
            @current-change="onAllPageChange">
            <span class="pager-total">共 {{ allTotal }} 个样本</span>
          </el-pagination>
        </div>
      </el-tab-pane>

      <!-- 失败归因：懒加载独立工作台，仅该页签激活时挂载，不参与黄金样本取数/导出 -->
      <el-tab-pane label="失败归因" name="attribution">
        <RegressionFailures v-if="activeTab === 'attribution'" embedded />
      </el-tab-pane>
    </el-tabs>

    <!-- 新增 / 编辑黄金集：实现全部在独立组件里，本页只持有开关与回显数据 -->
    <GoldenSampleDialog v-model="createVisible" :sample="editingSample" :source-feedback-id="editingSourceFeedbackId"
      @saved="onSampleSaved" />

    <!-- 批量导入：先预演看清单，再提交落库 -->
    <el-dialog v-model="importVisible" class="admin-dialog" title="批量导入黄金集" width="780px" top="6vh">
      <div class="create-form">
        <div class="form-row">
          <label class="form-label">导入文件</label>
          <el-upload :auto-upload="false" :limit="1" :on-change="onImportFileChange" :on-remove="onImportFileClear"
            accept=".md,.markdown,.csv,.jsonl,.txt" drag>
            <div class="upload-hint">
              拖入或点击选择：Markdown 管道表 / CSV（首行表头）/ JSONL（每行一个对象）
            </div>
          </el-upload>
          <div class="form-hint">
            <el-button link type="primary" @click="downloadTemplate">下载模板</el-button>
            可看到全部列名与示例行。列名支持中文别名（问题 / 标准答案 / 城市 / 现象 / 文档ID / 章节）。
          </div>
        </div>

        <div v-if="importResult" class="import-result">
          <div class="import-summary">
            共 {{ importResult.total }} 行 · 可导入 <strong>{{ importResult.valid }}</strong> 行 · 有问题
            <strong>{{ importResult.invalid }}</strong> 行
            <span v-if="importResult.committed">· 已创建 {{ importResult.created }} 条</span>
          </div>
          <div class="import-rows">
            <div v-for="row in importResult.rows" :key="row.row" class="import-row"
              :class="row.ok ? 'import-row-ok' : 'import-row-bad'">
              <span class="import-row-no">第 {{ row.row }} 行</span>
              <span class="import-row-q">{{ row.question || '（无问题文本）' }}</span>
              <span class="import-row-state">{{ row.ok ? '可导入' : row.errors.join('；') }}</span>
            </div>
          </div>
        </div>
      </div>
      <template #footer>
        <el-button @click="importVisible = false">关闭</el-button>
        <el-button :loading="importing" :disabled="!importFile" @click="doImport(false)">预演</el-button>
        <el-button type="primary" :loading="importing"
          :disabled="!importResult || importResult.valid === 0 || importResult.committed" @click="doImport(true)">
          确认导入 {{ importResult ? importResult.valid : 0 }} 条
        </el-button>
      </template>
    </el-dialog>

    <!-- 查看：与「对话内容」一致，右侧滑出页面内详情区（不使用弹窗） -->
    <AdminDetailDrawer v-model="detailVisible" title="样本详情" :subtitle="detailSubtitle"
      :storage-key="CONVERSATION_DRAWER_WIDTH_KEY" chat-layout @closed="onDetailClosed">
      <div v-if="current">
        <el-descriptions :column="1" border size="small">
          <el-descriptions-item label="问题">{{ current.question }}</el-descriptions-item>
          <el-descriptions-item label="来源反馈">
            <template v-if="currentSourceFeedbackId != null">
              <span data-testid="sample-source-feedback">反馈 #{{ currentSourceFeedbackId }}</span>
              <span v-if="current.source_type" class="source-type-text">（{{ current.source_type }}）</span>
              <el-button link type="primary" size="small" class="return-feedback-btn"
                data-testid="sample-return-feedback" @click="goBackToFeedback">返回原反馈</el-button>
            </template>
            <span v-else>—</span>
          </el-descriptions-item>
          <el-descriptions-item label="标准答案">
            <pre v-if="current.expected_answer" class="json-block">{{ current.expected_answer }}</pre>
            <span v-else class="missing-answer">未填写 —— 该样本无法判定答案对错</span>
          </el-descriptions-item>
          <el-descriptions-item label="期望结论">{{ conclusionLabel(current.expected_conclusion) }}</el-descriptions-item>
          <el-descriptions-item label="类别 / 设备">
            {{ current.category || '—' }} / {{ current.device_model || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="状态">
            {{ sampleStatusLabel(current.status).text }}
          </el-descriptions-item>
          <el-descriptions-item label="审核链">
            <span v-if="current.review_chain.length === 0">无需审核（管理员提交）</span>
            <span v-else>
              {{ current.review_chain.map(roleLabel).join(' → ') }}
              （已过 {{ current.review_step }} 级）
            </span>
          </el-descriptions-item>
          <el-descriptions-item label="槽位">
            <div v-if="current.slots" class="slot-readout">
              <span v-for="(label, key) in slotLabelMap" :key="key" class="slot-readout-item"
                v-show="current.slots[key] != null && current.slots[key] !== ''">
                {{ label }}：{{ current.slots[key] }}
              </span>
            </div>
            <span v-else>—</span>
          </el-descriptions-item>
          <el-descriptions-item label="期望章节">
            <div v-if="Array.isArray(current.kb_expected) && current.kb_expected.length" class="kb-chips">
              <el-tag v-for="(ref, i) in current.kb_expected" :key="i" size="small" type="success">
                #{{ ref.doc_id }} · {{ ref.section || '整篇' }}
              </el-tag>
            </div>
            <span v-else>—</span>
          </el-descriptions-item>
          <el-descriptions-item label="期望日志">
            <pre class="json-block">{{ pretty(current.log_expected) }}</pre>
          </el-descriptions-item>
          <el-descriptions-item label="溯源">
            <div class="trace-stamp">
              <span>样本 v{{ current.sample_version }}</span>
              <span>轨迹 #{{ current.trace_id ?? '—' }}</span>
              <span>流水线 {{ current.pipeline_version || '—' }}</span>
              <span>知识库 {{ current.kb_version || '—' }}</span>
              <span>提示词 {{ current.prompt_version || '—' }}</span>
            </div>
            <div class="form-hint">
              三个版本用于区分「模型退化」与「知识库被改」——只对得上其中之一才能定位病因。
            </div>
          </el-descriptions-item>
        </el-descriptions>

        <h4 class="section-title">审核轨迹</h4>
        <el-timeline v-if="reviews.length">
          <el-timeline-item v-for="item in reviews" :key="item.id" :timestamp="formatTime(item.created_at)">
            <strong>{{ actionLabel(item.action) }}</strong>
            · {{ item.actor_name || '—' }}（{{ roleLabel(item.role) }}）
            <span v-if="item.reason">：{{ item.reason }}</span>
          </el-timeline-item>
        </el-timeline>

        <template v-if="current.trace_id">
          <h4 class="section-title">当时的检索轨迹</h4>
          <div v-if="trace" class="trace-box">
            <div class="trace-line">
              结论分支：{{ trace.conclusion || '—' }} · 流水线：{{ trace.pipeline_version || '—' }}
            </div>
            <div class="trace-line">召回候选：</div>
            <ul class="trace-list">
              <li v-for="(cand, idx) in (trace.kb_candidates?.candidates || [])" :key="idx">
                #{{ idx + 1 }} {{ cand.title || cand.doc_id }} · {{ cand.section || '—' }}
                <span v-if="cand.score">（{{ Number(cand.score).toFixed(2) }}）</span>
              </li>
            </ul>
          </div>
          <div v-else class="empty-hint">加载中…</div>
        </template>

        <!-- 证据快照：日志有 30 天 ILM，过期后这里是唯一能证明「当时凭什么这么判」的东西 -->
        <h4 class="section-title">证据快照</h4>
        <div class="snapshot-block">
          <div class="snapshot-head">
            <span v-if="current.replay_snapshot_ref" class="snapshot-ref">
              已固化：{{ current.replay_snapshot_ref }}
            </span>
            <span v-else class="missing-answer">未固化 —— 日志过期后该样本将无法重放</span>
            <el-button link type="primary" size="small" :loading="snapshotLoading" @click="reloadSnapshot">
              {{ current.replay_snapshot_ref ? '重新读取' : '立即固化' }}
            </el-button>
          </div>
          <div v-if="snapshot" class="snapshot-body">
            <div class="snapshot-line">
              采集于 {{ formatTime(snapshot.captured_at) }} ·
              期望章节 {{ snapshot.kb_evidence.length }} 段 ·
              日志证据 {{ snapshot.log_evidence?.slices?.length || 0 }} 片
            </div>
            <div v-if="snapshot.log_evidence && snapshot.log_evidence.status !== 'ok'" class="snapshot-warn">
              日志不可用：{{ snapshot.log_evidence.status }}
              <span v-if="snapshot.log_evidence.error">（{{ snapshot.log_evidence.error }}）</span>
              —— 这正是快照存在的意义：原始日志已不在，但证据副本还在。
            </div>
            <div v-for="(blk, i) in snapshot.kb_evidence" :key="'kb' + i" class="snapshot-card">
              <div class="snapshot-card-title">
                知识库 #{{ blk.doc_id }} · {{ blk.doc_title }}
                <span v-if="blk.section_title"> › {{ blk.section_title }}</span>
              </div>
              <pre class="json-block snapshot-text">{{ blk.text }}</pre>
            </div>
            <div v-for="(blk, i) in (snapshot.log_evidence?.slices || [])" :key="'log' + i" class="snapshot-card">
              <div class="snapshot-card-title">
                日志 {{ blk.line_start }}–{{ blk.line_end }} 行
              </div>
              <pre class="json-block snapshot-text">{{ blk.text }}</pre>
            </div>
          </div>
        </div>
      </div>
    </AdminDetailDrawer>

    <el-dialog v-model="exportDialogVisible" title="导出评测集" width="560px" :close-on-click-modal="!exporting">
      <div class="export-dialog-body">
        <p class="export-hint">
          将按所选范围生成可复现的评测集。导出前请确认范围；导出不包含模型思考过程。
        </p>
        <div class="export-row">
          <span class="export-label">当前范围</span>
          <span class="export-value">{{ currentTabLabel }} · 共 {{ currentListTotal }} 条 · 当前页 {{ currentPageItems.length
            }}
            条</span>
        </div>
        <div class="export-row">
          <span class="export-label">范围</span>
          <el-radio-group v-model="exportScope">
            <el-radio value="page">仅当前页（{{ currentPageItems.length }} 条）</el-radio>
            <el-radio value="filtered">当前筛选全部（{{ currentListTotal }} 条）</el-radio>
          </el-radio-group>
        </div>
        <div v-if="exportScope === 'filtered'" class="export-scope-note">
          状态：{{ exportStatusSummary }}；关键词：{{ keyword.trim() || '（无）' }}。修改列表筛选请先关闭弹窗。
        </div>
        <div class="export-row">
          <span class="export-label">格式</span>
          <el-select v-model="exportFormat" style="width: 240px">
            <el-option label="JSONL（评测/自动化，逐行一条）" value="jsonl" />
            <el-option label="JSON（带导出元信息）" value="json" />
            <el-option label="CSV（表格审阅）" value="csv" />
            <el-option label="Markdown（文档审阅）" value="md" />
          </el-select>
        </div>
        <div class="export-options">
          <el-checkbox v-model="exportIncludeAnswer">包含标准答案</el-checkbox>
          <el-checkbox v-model="exportIncludeTrace">包含检索轨迹证据</el-checkbox>
          <el-checkbox v-model="exportIncludeReview">包含审核链</el-checkbox>
        </div>
        <p v-if="exportError" class="export-error" role="alert">{{ exportError }}</p>
        <p v-if="currentListTotal === 0" class="export-hint">当前范围没有可导出的样本，请调整列表筛选后再导出。</p>
      </div>
      <template #footer>
        <el-button :disabled="exporting" @click="exportDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="exporting"
          :disabled="currentPageItems.length === 0 && (exportScope === 'page' || currentListTotal === 0)"
          @click="confirmAdvancedExport">开始导出</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search, ArrowDown } from '@element-plus/icons-vue'
import {
  confirmGoldenSample,
  captureSampleSnapshot,
  deleteGoldenSample,
  getGoldenSample,
  getGoldenStats,
  getImportTemplate,
  getRegressionGate,
  getRetrievalTrace,
  getSampleSnapshot,
  getSlotVocabulary,
  exportGoldenSamples,
  importGoldenSamples,
  listGoldenSamples,
  listPendingSamples,
  listSampleReviews,
  reviewGoldenSample,
  roleLabel,
  sampleStatusLabel,
  supersedeGoldenSample,
  type GoldenSample,
  type GoldenStats,
  type ImportResult,
  type RegressionRun,
  type ReplaySnapshot,
  type RetrievalTrace,
  type SampleReviewItem,
  type SlotVocabulary,
} from '@/api/quality'
import { formatUtcDateTime } from '@/utils/format'
import { COL_BASE, absorbMax, layoutColumns, type FixedSpec, type FlexSpec } from '@/utils/tableLayout'
import { CONVERSATION_DRAWER_WIDTH_KEY } from '@/utils/drawerWidth'
import { useTableWidth } from '@/composables/useTableWidth'
import AdminDetailDrawer from '@/components/admin/AdminDetailDrawer.vue'
import GoldenSampleDialog from '@/components/admin/GoldenSampleDialog.vue'

const RegressionFailures = defineAsyncComponent(() => import('./RegressionFailures.vue'))

// ── 路由 query 定位：/admin/quality?sample_id=<id>&feedback_id=<原反馈数字 id> ──
// 未安装路由（单测直接挂载）时为 undefined，所有使用处均可选链兜底
const route = useRoute() as ReturnType<typeof useRoute> | undefined
const router = useRouter() as ReturnType<typeof useRouter> | undefined

type QualityTab = 'mine' | 'pending' | 'recheck' | 'all' | 'attribution'
/** 只有这四个黄金样本页签参与列表取数；归因页签由 RegressionFailures 自行取数。 */
type GoldenTab = Exclude<QualityTab, 'attribution'>
const GOLDEN_TABS: GoldenTab[] = ['mine', 'pending', 'recheck', 'all']
/** 直达链接 `/admin/quality?tab=attribution`；其余 query 或无参数仍默认「我创建」 */
const activeTab = ref<QualityTab>(route?.query?.tab === 'attribution' ? 'attribution' : 'mine')
const loading = ref(false)
const statusFilter = ref<string | undefined>(undefined)
/** 问题文本模糊搜索关键词（与对话内容页搜索框同一套交互） */
const keyword = ref('')
/** 0 表示尚未加载（或数据已失效），非 0 表示该页签已有可展示的缓存。 */
const loadedTabs = reactive<Record<GoldenTab, number>>({ mine: 0, pending: 0, recheck: 0, all: 0 })

// 旧路由 /admin/regression-failures 重定向后 query.tab 才变成 attribution，需跟随切换
watch(
  () => route?.query?.tab,
  (tab) => {
    if (tab === 'attribution') activeTab.value = 'attribution'
  },
)

/* 「我创建」页签的状态分类：统一用「我创建」（mine=true）向服务端取数，
 * 前端不按 submitted_by 再过滤，保证分页 total 与筛选口径都以后端为准。 */
const MINE_STATUS_OPTIONS = [
  { value: '', label: '全部' },
  { value: 'draft', label: '草稿' },
  { value: 'in_review', label: '审核中' },
  { value: 'approved', label: '已生效' },
  { value: 'needs_recheck', label: '待复核' },
  { value: 'rejected', label: '已驳回' },
  { value: 'superseded', label: '已失效' },
] as const
type MineStatus = typeof MINE_STATUS_OPTIONS[number]['value']
const mineStatus = ref<MineStatus>('')
const mineStatusLabel = computed(
  () => MINE_STATUS_OPTIONS.find((opt) => opt.value === mineStatus.value)?.label || '',
)
const mineEmptyHint = computed(() =>
  mineStatus.value ? `暂无我创建的${mineStatusLabel.value}样本` : '暂无由我创建的样本',
)

const mineItems = ref<GoldenSample[]>([])
const mineTotal = ref(0)
const minePage = ref(1)
const mineSize = ref(10)

/* ── 体检条与回归门禁 ─────────────────────────────────────────────
 * 数字由后端 `/stats` 与 `/regression-runs/gate` 提供，前端不自己算：
 * 口径只有一处，才不会出现「页面说达标、CI 说没达标」。 */
const stats = ref<GoldenStats | null>(null)
const gate = ref<{
  latest: RegressionRun[]
  last_status: string | null
  consecutive_failures: number
  total: number
  gates: Record<string, number>
} | null>(null)

async function loadHealth() {
  // 两者都不阻断页面主体：拿不到数字就不显示体检条，绝不能因此打不开黄金集
  const [statsResult, gateResult] = await Promise.allSettled([getGoldenStats(), getRegressionGate()])
  stats.value = statsResult.status === 'fulfilled' ? statsResult.value : null
  gate.value = gateResult.status === 'fulfilled' ? gateResult.value : null
}

/** 从归因直达页切回黄金页签时补拉一次体检条；正常入口仍由 mount 时的 refresh 负责。 */
let healthRequested = false
function ensureHealthLoaded() {
  if (healthRequested) return
  healthRequested = true
  void loadHealth()
}

/** 覆盖率配色：达标记绿，不达标记橙（阈值按项目约定传入，避免各处口径不一） */
function ratioClass(done: number, total: number, target: number): string {
  if (!total) return ''
  return done / total >= target ? 'health-ok' : 'health-warn'
}

function saveDownload(blob: Blob, filename: string) {
  const objectUrl = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = objectUrl
  anchor.download = filename
  anchor.style.display = 'none'
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 0)
}

function errorDetail(error: any): string {
  const detail = error?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') return detail.message || JSON.stringify(detail)
  return error?.message || '未知错误'
}

/* ── 高级导出：先确认范围，再按范围与格式导出，避免把其他页签的数据误导出 ── */
const exportDialogVisible = ref(false)
const exporting = ref(false)
const exportScope = ref<'page' | 'filtered'>('page')
const exportFormat = ref<'jsonl' | 'json' | 'csv' | 'md'>('jsonl')
const exportIncludeAnswer = ref(true)
const exportIncludeTrace = ref(true)
const exportIncludeReview = ref(true)
const exportError = ref('')

const currentTabLabel = computed(() => ({
  mine: '我创建', pending: '待我审核', recheck: '待复核', all: '全部样本', attribution: '失败归因',
}[activeTab.value]))
const currentPageItems = computed<GoldenSample[]>(() => {
  if (activeTab.value === 'mine') return mineItems.value
  if (activeTab.value === 'pending') return pending.value
  if (activeTab.value === 'recheck') return recheck.value
  if (activeTab.value === 'all') return allItems.value
  return []
})
const currentListTotal = computed(() => {
  if (activeTab.value === 'mine') return mineTotal.value
  if (activeTab.value === 'pending') return pendingTotal.value
  if (activeTab.value === 'recheck') return recheckTotal.value
  if (activeTab.value === 'all') return allTotal.value
  return 0
})
const exportStatusSummary = computed(() => {
  if (activeTab.value === 'mine') return mineStatusLabel.value || '全部状态'
  if (activeTab.value === 'pending') return '待我审核'
  if (activeTab.value === 'recheck') return '待复核'
  if (activeTab.value === 'all') return statusFilter.value ? `状态=${statusFilter.value}` : '全部状态'
  return ''
})

function openAdvancedExport() {
  if (activeTab.value === 'attribution') return
  exportError.value = ''
  exportScope.value = 'page'
  exportDialogVisible.value = true
}

function exportFilename(format: string) {
  return `golden_samples_${activeTab.value}_${new Date().toISOString().slice(0, 10)}.${format === 'md' ? 'md' : format}`
}

async function confirmAdvancedExport() {
  if (exporting.value || activeTab.value === 'attribution') return
  exportError.value = ''
  const pageIds = currentPageItems.value.map(item => item.id).filter((id): id is number => typeof id === 'number')
  if (exportScope.value === 'page' && pageIds.length === 0) {
    exportError.value = '当前页没有可导出的样本，请切换范围或先刷新列表。'
    return
  }
  if (exportScope.value === 'filtered' && currentListTotal.value === 0) {
    exportError.value = '当前筛选没有可导出的样本。'
    return
  }
  const options: Parameters<typeof exportGoldenSamples>[2] = {
    include_trace: exportIncludeTrace.value,
    include_review_chain: exportIncludeReview.value,
  }
  if (exportScope.value === 'page') {
    options.sample_ids = pageIds
    options.status = 'all'
  } else {
    // 与当前列表同口径：所有已加载页签共享同一关键词。
    if (keyword.value.trim()) options.keyword = keyword.value.trim()
    if (activeTab.value === 'mine') {
      options.mine = true
      options.status = mineStatus.value || 'all'
    } else if (activeTab.value === 'pending') {
      options.pending_for_me = true
    } else if (activeTab.value === 'recheck') {
      options.status = 'needs_recheck'
    } else {
      options.status = statusFilter.value || 'all'
    }
  }
  exporting.value = true
  try {
    const blob = await exportGoldenSamples(
      exportFormat.value, exportIncludeAnswer.value, options,
    )
    saveDownload(blob, exportFilename(exportFormat.value))
    exportDialogVisible.value = false
    ElMessage.success(`已导出${currentTabLabel.value}样本 ${exportScope.value === 'page' ? pageIds.length : currentListTotal.value} 条`)
  } catch (error: any) {
    exportError.value = '导出失败：' + errorDetail(error)
  } finally {
    exporting.value = false
  }
}

async function onExport(format: string) {
  if (activeTab.value === 'attribution') return
  if (format === 'advanced') {
    openAdvancedExport()
    return
  }
  const kind = (format === 'json' || format === 'md') ? format : 'jsonl'
  try {
    const blob = await exportGoldenSamples(kind, true)
    saveDownload(blob, `golden_samples.${kind}`)
  } catch (error: any) {
    ElMessage.error('导出失败：' + errorDetail(error))
  }
}

const pending = ref<GoldenSample[]>([])
const pendingTotal = ref(0)
const pendingPage = ref(1)
const pendingSize = ref(10)

const recheck = ref<GoldenSample[]>([])
const recheckTotal = ref(0)
const recheckPage = ref(1)
const recheckSize = ref(10)

const allItems = ref<GoldenSample[]>([])
const allTotal = ref(0)
const allPage = ref(1)
const allSize = ref(10)

const PAGE_SIZES = [10, 50, 100]

/* 列宽：四个页签的表格共用同一套规范（短列取 COL_BASE 基准，问题列是唯一文本列），
 * 并且**平铺填满容器**。
 * - ID 70 / 类别 110 / 状态 100 / 产品（设备型号）100 / 结论 100 / 版本 70 / 创建人 140 /
 *   审核进度 150 / 操作 72 —— 与其余四个后台表格同类列同宽（乘统一缩放系数 k）；
 * - 四个页签统一列集合：ID、问题、类别、状态、产品、结论、版本、创建人、操作，
 *   仅「待我审核」额外多一列「审核进度」；问题列吸收短列之外的全部宽度，右侧不留白；
 * - 超长问题靠 show-overflow-tooltip 省略 + 悬浮查看；
 * - 四个页签各自探测容器宽度，未激活页签测得 0 时用 TABLE_FALLBACK_WIDTH 兜底。 */
const TABLE_FALLBACK_WIDTH = 1184

const { tableWrapRef: mineWrapRef, tableWidth: mineWidth } = useTableWidth()
const { tableWrapRef: pendingWrapRef, tableWidth: pendingWidth } = useTableWidth()
const { tableWrapRef: recheckWrapRef, tableWidth: recheckWidth } = useTableWidth()
const { tableWrapRef: allWrapRef, tableWidth: allWidth } = useTableWidth()

function buildCols(total: number, fixed: readonly FixedSpec<string>[], flex: readonly FlexSpec<string>[]) {
  return layoutColumns(total || TABLE_FALLBACK_WIDTH, fixed, flex)
}

/** 四个页签共用的固定列（顺序即表头顺序）；待我审核在结论之后额外插入「审核进度」。 */
function commonFixed(withProgress = false): FixedSpec<string>[] {
  const cols: FixedSpec<string>[] = [
    { key: 'id', width: COL_BASE.id },
    { key: 'category', width: COL_BASE.category },
    { key: 'status', width: COL_BASE.short },
    { key: 'product', width: COL_BASE.device },
    { key: 'conclusion', width: COL_BASE.short },
    { key: 'version', width: COL_BASE.version },
    { key: 'creator', width: COL_BASE.name },
  ]
  if (withProgress) cols.push({ key: 'progress', width: COL_BASE.progress })
  cols.push({ key: 'action', width: COL_BASE.action })
  return cols
}

const QUESTION_FLEX = (total: number): FlexSpec<string>[] => [
  { key: 'question', weight: 1, min: 220, max: absorbMax(total) },
]

const mineCols = computed(() => {
  const total = mineWidth.value || TABLE_FALLBACK_WIDTH
  return buildCols(total, commonFixed(), QUESTION_FLEX(total)) as Record<
    'id' | 'question' | 'category' | 'status' | 'product' | 'conclusion' | 'version' | 'creator' | 'action',
    number
  >
})

const pendingCols = computed(() => {
  const total = pendingWidth.value || TABLE_FALLBACK_WIDTH
  return buildCols(total, commonFixed(true), QUESTION_FLEX(total)) as Record<
    'id' | 'question' | 'category' | 'status' | 'product' | 'conclusion' | 'version' | 'creator'
    | 'progress' | 'action',
    number
  >
})

const recheckCols = computed(() => {
  const total = recheckWidth.value || TABLE_FALLBACK_WIDTH
  return buildCols(total, commonFixed(), QUESTION_FLEX(total)) as Record<
    'id' | 'question' | 'category' | 'status' | 'product' | 'conclusion' | 'version' | 'creator' | 'action',
    number
  >
})

const allCols = computed(() => {
  const total = allWidth.value || TABLE_FALLBACK_WIDTH
  return buildCols(total, commonFixed(), QUESTION_FLEX(total)) as Record<
    'id' | 'question' | 'category' | 'status' | 'product' | 'conclusion' | 'version' | 'creator' | 'action',
    number
  >
})

const detailVisible = ref(false)
const current = ref<GoldenSample | null>(null)
const reviews = ref<SampleReviewItem[]>([])
const trace = ref<RetrievalTrace | null>(null)

const focusSampleId = ref<number | null>(null)
const focusFeedbackId = ref<number | null>(null)

function positiveIntQuery(raw: unknown): number | null {
  let text = ''
  if (Array.isArray(raw)) text = raw.length ? String(raw[0] ?? '') : ''
  else if (raw !== null && raw !== undefined) text = String(raw)
  text = text.trim().replace(/^fb-/i, '')
  if (!/^\d+$/.test(text)) return null
  const n = Number(text)
  return Number.isSafeInteger(n) && n > 0 ? n : null
}

function allRowClassName({ row }: { row: GoldenSample }): string {
  return focusSampleId.value !== null && Number(row.id) === focusSampleId.value ? 'row-focus-sample' : ''
}

function clearFocus() {
  focusSampleId.value = null
  focusFeedbackId.value = null
}

function sourceFeedbackIdOf(row: GoldenSample | null | undefined): number | null {
  if (!row) return null
  // 优先后端真实返回的 source_feedback_id；没有时仅对 query 定位到的样本回退上下文
  if (typeof row.source_feedback_id === 'number' && row.source_feedback_id > 0) return row.source_feedback_id
  if (focusSampleId.value !== null && Number(row.id) === focusSampleId.value) return focusFeedbackId.value
  return null
}

/** 详情区「来源反馈」：API 返回优先，否则用反馈页 query 带来的上下文（兼容后端暂未返回的情况） */
const currentSourceFeedbackId = computed<number | null>(() => sourceFeedbackIdOf(current.value))
/** 编辑弹窗同样展示来源反馈（兼容 API 未返回时沿用 query 上下文） */
const editingSourceFeedbackId = computed<number | null>(() => sourceFeedbackIdOf(editingSample.value))

/** 返回原反馈：只带 query 打开审核页，由审核页读取/定位并预填，绝不自动关闭反馈。 */
function goBackToFeedback() {
  const id = currentSourceFeedbackId.value
  if (id === null) return
  void router?.push({ path: '/admin/audit', query: { feedback_id: String(id) } })
}

/** 识别 query sample_id：定位/高亮/打开对应样本详情（不重写页面，仅复用既有详情与列表）。 */
async function locateSampleFromQuery() {
  const sampleId = positiveIntQuery(route?.query?.sample_id)
  if (sampleId === null) return
  focusSampleId.value = sampleId
  focusFeedbackId.value = positiveIntQuery(route?.query?.feedback_id)
  try {
    const sample = await getGoldenSample(sampleId)
    if (!sample) throw new Error('empty sample')
    activeTab.value = 'all'
    if (!allItems.value.some(item => Number(item.id) === sampleId)) {
      try {
        await loadAll()
      } catch {
        /* 列表加载失败不阻断按 id 打开详情 */
      }
    }
    await openDetail(sample)
  } catch (error: any) {
    ElMessage.warning('定位样本失败：' + errorDetail(error))
  }
}

function onMountedLoad() {
  // 归因页签由 RegressionFailures 自行加载，不碰黄金样本列表与体检条
  if (activeTab.value === 'attribution') return
  void refresh()
  void locateSampleFromQuery()
}

const createVisible = ref(false)
/** 非 null 表示弹窗处于「编辑已失效样本」模式。表单状态、校验、预填全部封在
 * 《GoldenSampleDialog.vue》里，本页只传入开关与要编辑的样本，避免同一套出题口径在两处各写一份。 */
const editingSample = ref<GoldenSample | null>(null)

/* ---- 详情区展示用：槽位五键与词表 ---- */
const SLOT_KEYS = ['city', 'device', 'phenomenon', 'time', 'attachment'] as const

const vocab = reactive<SlotVocabulary>({
  keys: [...SLOT_KEYS],
  labels: {},
  cities: [],
  phenomenons: [],
  legacy_keys: {},
  categories: [],
  category_descriptions: {},
})
const slotLabelMap = computed<Record<string, string>>(() => {
  const out: Record<string, string> = {}
  for (const key of SLOT_KEYS) out[key] = vocab.labels[key] || key
  return out
})

/** 词表只拉一次：五个槽位键与后端 slot_gate 同源，避免前端自己抄一份 */
let vocabLoaded = false
async function loadVocabulary() {
  if (vocabLoaded) return
  try {
    const data = await getSlotVocabulary()
    vocab.keys = data.keys?.length ? data.keys : [...SLOT_KEYS]
    vocab.labels = data.labels || {}
    vocab.cities = data.cities || []
    vocab.phenomenons = data.phenomenons || []
    vocab.legacy_keys = data.legacy_keys || {}
    vocabLoaded = true
  } catch {
    /* 词表拉不到不影响手填 */
  }
}

function openCreate() {
  editingSample.value = null
  createVisible.value = true
  void loadVocabulary()
}

/** 编辑：仅「已失效」样本可进。保存后版本号 +1 并重回审核链起点。 */
function openEdit(row: GoldenSample) {
  editingSample.value = row
  createVisible.value = true
  void loadVocabulary()
}

/** 子组件保存成功：清空编辑态并拉回最新列表 */
async function onSampleSaved() {
  editingSample.value = null
  await refresh()
}

function conclusionLabel(value: string): string {
  switch (value) {
    case 'answered': return '应作答'
    case 'refused': return '应拒答'
    case 'ask_slot': return '应追问'
    case 'time_mismatch': return '时间不符'
    case 'no_kb_entry': return '知识库无条目'
    case 'partially_answered': return '答不全'
    default: return value
  }
}

function actionLabel(action: string): string {
  switch (action) {
    case 'submit': return '提交'
    case 'approve': return '审核通过'
    case 'reject': return '驳回'
    case 'revise': return '内容修改'
    case 'recheck': return '标记待复核'
    case 'recheck_confirmed': return '复核确认'
    case 'supersede': return '标记失效'
    case 'draft': return '保存草稿'
    default: return action
  }
}

function formatTime(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN')
}

/**
 * 列表快照时间：取后端随列表返回的 snapshot_at（与「运行监控」的 generated_at
 * 同源同格式），三个页签共用一个取值，切换页签不会跳动。
 */
const snapshotAt = ref<string | null>(null)
const snapshotLabel = computed(() => formatUtcDateTime(snapshotAt.value))

async function loadMine() {
  const data = await listGoldenSamples({
    mine: true,
    status: mineStatus.value || undefined,
    keyword: keyword.value.trim() || undefined,
    page: minePage.value,
    page_size: mineSize.value,
  })
  mineItems.value = data.items
  mineTotal.value = data.total
  loadedTabs.mine = Date.now()
  if (data.snapshot_at) snapshotAt.value = data.snapshot_at
}

async function loadPending() {
  const data = await listPendingSamples({
    page: pendingPage.value,
    page_size: pendingSize.value,
    keyword: keyword.value.trim() || undefined,
  })
  pending.value = data.items
  pendingTotal.value = data.total
  loadedTabs.pending = Date.now()
  if (data.snapshot_at) snapshotAt.value = data.snapshot_at
}

async function loadRecheck() {
  const data = await listGoldenSamples({
    status: 'needs_recheck',
    keyword: keyword.value.trim() || undefined,
    page: recheckPage.value,
    page_size: recheckSize.value,
  })
  recheck.value = data.items
  recheckTotal.value = data.total
  loadedTabs.recheck = Date.now()
  if (data.snapshot_at) snapshotAt.value = data.snapshot_at
}

async function loadAll() {
  const data = await listGoldenSamples({
    status: statusFilter.value,
    keyword: keyword.value.trim() || undefined,
    page: allPage.value,
    page_size: allSize.value,
  })
  allItems.value = data.items
  allTotal.value = data.total
  loadedTabs.all = Date.now()
  if (data.snapshot_at) snapshotAt.value = data.snapshot_at
}

function pretty(value: unknown): string {
  if (value == null) return '—'
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

/** 搜索：重置四个列表到第 1 页后只重拉当前 tab（关键词对所有 tab 生效）。 */
async function searchNow() {
  if (activeTab.value === 'attribution') return
  minePage.value = 1
  pendingPage.value = 1
  recheckPage.value = 1
  allPage.value = 1
  // 关键词是所有页签共享的筛选，其他页签缓存随即失效，切到时再取数。
  loadedTabs.mine = 0
  loadedTabs.pending = 0
  loadedTabs.recheck = 0
  loadedTabs.all = 0
  loading.value = true
  try {
    await loadCurrentTab()
  } catch (error: any) {
    ElMessage.error('搜索失败：' + (error?.response?.data?.detail || error?.message || '未知错误'))
  } finally {
    loading.value = false
  }
}

/* 输入即搜：与对话内容页一致，1 秒防抖后在当前 tab 重新查询 */
let searchTimer: number | undefined
watch(keyword, () => {
  if (searchTimer) window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => searchNow(), 1000)
})

async function loadCurrentTab(): Promise<void> {
  if (activeTab.value === 'mine') await loadMine()
  else if (activeTab.value === 'pending') await loadPending()
  else if (activeTab.value === 'recheck') await loadRecheck()
  else if (activeTab.value === 'all') await loadAll()
}

/**
 * 刷新当前页签与健康摘要：保留各页签的页码/条数/状态筛选。
 * 其余页签不是每次刷新都请求，只标记缓存失效，切过去时再取数。
 */
async function refresh() {
  if (activeTab.value === 'attribution') return
  loading.value = true
  try {
    await loadCurrentTab()
    // 样本变更可能影响待办数量：其他列表缓存失效但延后到切换页签时再拉取
    for (const tab of GOLDEN_TABS) {
      if (tab !== activeTab.value) loadedTabs[tab] = 0
    }
    // 体检条随数据一起刷新：样本变了覆盖率就变了，两边不能不同步
    healthRequested = true
    void loadHealth()
  } catch (error: any) {
    ElMessage.error('刷新失败：' + (error?.response?.data?.detail || error?.message || '未知错误'))
  } finally {
    loading.value = false
  }
}

function onTabChange(name: string) {
  // 归因页签由嵌入的 RegressionFailures 自己取数，不触发黄金样本加载
  if (name === 'attribution') return
  ensureHealthLoaded()
  const tab = name as GoldenTab
  // 已加载的页签直接展示其缓存；点击顶部刷新才强制重拉当前页签。
  if (loadedTabs[tab]) return
  loading.value = true
  void loadCurrentTab()
    .catch((error: any) => {
      ElMessage.error('加载失败：' + (error?.response?.data?.detail || error?.message || '未知错误'))
    })
    .finally(() => { loading.value = false })
}

function onStatusChange() {
  allPage.value = 1
  loadAll()
}

function onMineStatusChange(value: MineStatus) {
  if (mineStatus.value === value) return
  mineStatus.value = value
  minePage.value = 1
  loadMine()
}

/** 分页：与对话内容页一致，翻页保留筛选条件；条数变化回到第 1 页。 */
function onMinePageChange(next: number) {
  if (next === minePage.value) return
  minePage.value = next
  loadMine()
}
function onMineSizeChange(next: number) {
  if (next === mineSize.value) return
  mineSize.value = next
  minePage.value = 1
  loadMine()
}
function onPendingPageChange(next: number) {
  if (next === pendingPage.value) return
  pendingPage.value = next
  loadPending()
}
function onPendingSizeChange(next: number) {
  if (next === pendingSize.value) return
  pendingSize.value = next
  pendingPage.value = 1
  loadPending()
}
function onRecheckPageChange(next: number) {
  if (next === recheckPage.value) return
  recheckPage.value = next
  loadRecheck()
}
function onRecheckSizeChange(next: number) {
  if (next === recheckSize.value) return
  recheckSize.value = next
  recheckPage.value = 1
  loadRecheck()
}
function onAllPageChange(next: number) {
  if (next === allPage.value) return
  allPage.value = next
  loadAll()
}
function onAllSizeChange(next: number) {
  if (next === allSize.value) return
  allSize.value = next
  allPage.value = 1
  loadAll()
}

function onPendingAction(cmd: string, row: GoldenSample) {
  if (cmd === 'detail') openDetail(row)
  else if (cmd === 'approve') doReview(row, true)
  else if (cmd === 'reject') doReject(row)
}

/** 「我创建」页签的行操作：与「全部样本」共用同一套处理器（详情 / 编辑 / 失效 / 删除） */
function onMineAction(cmd: string, row: GoldenSample) {
  onAllAction(cmd, row)
}

function onRecheckAction(cmd: string, row: GoldenSample) {
  if (cmd === 'detail') openDetail(row)
  else if (cmd === 'confirm') doConfirm(row)
  else if (cmd === 'supersede') doSupersede(row)
}

function onAllAction(cmd: string, row: GoldenSample) {
  if (cmd === 'detail') openDetail(row)
  else if (cmd === 'edit') openEdit(row)
  else if (cmd === 'supersede') doSupersede(row)
  else if (cmd === 'delete') doDelete(row)
}

async function doReview(row: GoldenSample, approve: boolean) {
  try {
    await reviewGoldenSample(row.id, approve)
    ElMessage.success(approve ? '已通过' : '已驳回')
    await refresh()
  } catch (error: any) {
    ElMessage.error(error?.response?.data?.detail || '操作失败')
  }
}

async function doReject(row: GoldenSample) {
  try {
    const { value } = await ElMessageBox.prompt('请填写驳回原因（必填）', '驳回样本', {
      inputValidator: (val: string) => (val && val.trim() ? true : '原因不能为空'),
    })
    await reviewGoldenSample(row.id, false, value)
    ElMessage.success('已驳回')
    await refresh()
  } catch (error: any) {
    if (error === 'cancel' || error === 'close') return
    ElMessage.error(error?.response?.data?.detail || '驳回失败')
  }
}

async function doConfirm(row: GoldenSample) {
  try {
    await confirmGoldenSample(row.id, '复核确认期望仍成立')
    ElMessage.success('已恢复生效')
    await refresh()
  } catch (error: any) {
    ElMessage.error(error?.response?.data?.detail || '操作失败')
  }
}

async function doSupersede(row: GoldenSample) {
  try {
    const { value } = await ElMessageBox.prompt('请填写失效原因（必填）', '标记失效', {
      inputValidator: (val: string) => (val && val.trim() ? true : '原因不能为空'),
    })
    await supersedeGoldenSample(row.id, value)
    ElMessage.success('已标记失效')
    await refresh()
  } catch (error: any) {
    if (error === 'cancel' || error === 'close') return
    ElMessage.error(error?.response?.data?.detail || '操作失败')
  }
}

/** 删除：仅「已失效」样本可删，二次确认后执行。 */
async function doDelete(row: GoldenSample) {
  try {
    await ElMessageBox.confirm(
      '确定删除样本 #' + row.id + '「' + row.question + '」？删除后不可恢复。',
      '删除黄金集样本',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await deleteGoldenSample(row.id)
    ElMessage.success('已删除')
    /* 删除后当前页可能为空，回退一页再刷新 */
    if (allItems.value.length === 1 && allPage.value > 1) allPage.value -= 1
    await refresh()
  } catch (error: any) {
    ElMessage.error('删除失败：' + (error?.response?.data?.detail || error?.message || '未知错误'))
  }
}

/* ---- 批量导入 ---- */
const importVisible = ref(false)
const importing = ref(false)
const importFile = ref<File | null>(null)
const importResult = ref<ImportResult | null>(null)

function openImport() {
  importResult.value = null
  importFile.value = null
  importVisible.value = true
}

function onImportFileChange(uploadFile: { raw?: File }) {
  importFile.value = uploadFile.raw || null
  importResult.value = null
}

function onImportFileClear() {
  importFile.value = null
  importResult.value = null
}

async function doImport(commit: boolean) {
  if (!importFile.value) return
  importing.value = true
  try {
    const result = await importGoldenSamples(importFile.value, { commit, submit: true })
    importResult.value = result
    if (commit) {
      ElMessage.success(`已导入 ${result.created} 条`)
      await refresh()
    } else {
      ElMessage.info(`预演完成：${result.valid} 行可导入，${result.invalid} 行需修正`)
    }
  } catch (error: any) {
    ElMessage.error('导入失败：' + (error?.response?.data?.detail || error?.message || '未知错误'))
  } finally {
    importing.value = false
  }
}

/** 下载模板：用后端给的原始 Markdown，列名与导入解析器同源，不会对不上 */
async function downloadTemplate() {
  try {
    const tpl = await getImportTemplate()
    const blob = new Blob([tpl.markdown], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'golden-samples-template.md'
    a.click()
    URL.revokeObjectURL(url)
  } catch (error: any) {
    ElMessage.error('获取模板失败：' + (error?.response?.data?.detail || error?.message || '未知错误'))
  }
}

async function openDetail(row: GoldenSample) {
  current.value = row
  detailVisible.value = true
  reviews.value = []
  trace.value = null
  snapshot.value = null
  try {
    const data = await listSampleReviews(row.id)
    reviews.value = data.items
  } catch {
    /* 轨迹缺失不影响详情展示 */
  }
  if (row.trace_id) {
    try {
      trace.value = await getRetrievalTrace(row.trace_id)
    } catch {
      trace.value = null
    }
  }
  void loadSnapshot(row)
}

/* ── 证据快照 ─────────────────────────────────────────────────────
 * 读取是只读的；「立即固化」才会写一份新快照。这两个操作分开，是因为查看详情
 * 属于日常高频操作，不该顺手产生写副作用。 */
const snapshot = ref<ReplaySnapshot | null>(null)
const snapshotLoading = ref(false)

async function loadSnapshot(row: GoldenSample) {
  if (!row.replay_snapshot_ref) {
    snapshot.value = null
    return
  }
  snapshotLoading.value = true
  try {
    const data = await getSampleSnapshot(row.id)
    snapshot.value = data.snapshot
  } catch {
    // 快照引用失效（对象被清、桶换过）不应打断详情查看，只在区块内提示
    snapshot.value = null
  } finally {
    snapshotLoading.value = false
  }
}

/** 「重新读取」与「立即固化」共用按钮：没快照就固化，有快照就重读 */
async function reloadSnapshot() {
  const row = current.value
  if (!row) return
  snapshotLoading.value = true
  try {
    const result = await captureSampleSnapshot(row.id)
    row.replay_snapshot_ref = result.reference
    const data = await getSampleSnapshot(row.id)
    snapshot.value = data.snapshot
    ElMessage.success('证据快照已固化')
    void loadHealth()
  } catch (error: any) {
    ElMessage.error('固化失败：' + (error?.response?.data?.detail || error?.message || '未知错误'))
  } finally {
    snapshotLoading.value = false
  }
}

/** 详情区副标题：状态 · 类别，与标题同处一行便于确认当前查看的是哪条样本 */
const detailSubtitle = computed(() => {
  const row = current.value
  if (!row) return ''
  const parts = [sampleStatusLabel(row.status).text]
  if (row.category) parts.push(row.category)
  return parts.join(' · ')
})

/** 详情区关闭后清空，避免下次打开先闪上一份内容 */
function onDetailClosed() {
  current.value = null
  reviews.value = []
  trace.value = null
  snapshot.value = null
}

onMounted(onMountedLoad)
onBeforeUnmount(() => {
  if (searchTimer) window.clearTimeout(searchTimer)
})
</script>

<style scoped>
/* 工具条：紧贴标题下方，与对话内容页的按钮同样的 primary 默认尺寸 */
.quality-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}

/* 「我创建」下的状态分类：一组可点击的胶囊，切换即按「当前用户 + 该状态」重新取数 */
.mine-status-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.mine-status-btn {
  height: 30px;
  padding: 0 14px;
  border-radius: 15px;
  border: 1px solid var(--chat-popup-border);
  background: var(--chat-popup-bg);
  color: var(--chat-popup-text);
  font-size: 13px;
  cursor: pointer;
  transition: background 0.12s, color 0.12s, border-color 0.12s;
}

.mine-status-btn:hover {
  color: var(--el-color-primary);
  border-color: var(--el-color-primary-light-5);
}

.mine-status-btn.active {
  color: #fff;
  background: var(--el-color-primary);
  border-color: var(--el-color-primary);
}

/* 四个页签的表格统一圆角容器：与「对话内容」页 .conv-table-wrap 保持一致 */
.quality-table-wrap {
  width: 100%;
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  overflow: hidden;
}

.empty-hint {
  padding: 20px;
  text-align: center;
  font-size: 13px;
  color: #909399;
}

/* 分页：位于表格右下角，顺序固定为 共 N 个样本 / 上一页 / 页码 / 每页条数 / 下一页 */
.conv-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 16px;
}

/* 快照时间：贴左下角，样式与「运行监控」页脚的快照时间保持一致 */
.snapshot-time {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  line-height: 32px;
}

.conv-pager .pager-total {
  margin-right: 12px;
  font-size: 13px;
  color: var(--chat-source-muted);
  line-height: 32px;
}

/* 「更多」按钮：与内容审核模块完全一致 */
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

.json-block {
  margin: 0;
  max-height: 160px;
  overflow: auto;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
}

.section-title {
  margin: 18px 0 8px;
  font-size: 14px;
  font-weight: 600;
}

.trace-box {
  font-size: 12px;
  line-height: 1.7;
}

.trace-line {
  color: var(--el-text-color-regular, #606266);
}

.trace-list {
  margin: 4px 0 0;
  padding-left: 18px;
}

/* 新增表单 */
.form-row {
  margin-bottom: 14px;
}

.form-label {
  display: block;
  margin-bottom: 6px;
  font-size: 13px;
  color: var(--chat-popup-text, #303133);
}

.form-label em {
  color: #f56c6c;
  font-style: normal;
}

.form-hint {
  margin-top: 4px;
  font-size: 12px;
  color: var(--chat-source-muted, #909399);
}

.kb-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 6px;
}

.slot-readout {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.slot-readout-item {
  font-size: 12px;
}

.missing-answer {
  font-size: 12px;
  color: #f56c6c;
}

/* ── 体检条 ──────────────────────────────────────────────────────
 * 一行放 5~7 小格：用 flex-wrap 而不是固定网格，窄屏自动折行而不挤压数字。 */
.quality-health {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 24px;
  padding: 12px 16px;
  margin-bottom: 16px;
  background: var(--chat-source-bg, #fafafa);
  border: 1px solid var(--chat-source-border, #ebeef5);
  border-radius: 6px;
}

.health-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 96px;
}

.health-label {
  font-size: 12px;
  color: var(--chat-source-muted, #909399);
}

.health-value {
  font-size: 18px;
  font-weight: 600;
  line-height: 1.2;
  color: var(--el-text-color-primary, #303133);
}

.health-sub {
  margin-left: 4px;
  font-size: 12px;
  font-weight: 400;
  color: var(--chat-source-muted, #909399);
}

.health-ok {
  color: #67c23a;
}

.health-warn {
  color: #e6a23c;
}

.health-bad {
  color: #f56c6c;
}

/* 结论缺口 / 上次回归占位后，文字比数字长，单独放宽 */
.health-wide {
  min-width: 140px;
}

.health-wide .health-value {
  font-size: 14px;
  font-weight: 500;
}

/* ── 溯源戳与证据快照 ─────────────────────────────────────────── */
.trace-stamp {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  font-size: 12px;
  font-family: var(--app-mono-font, ui-monospace, SFMono-Regular, Menlo, monospace);
  color: var(--chat-source-muted, #909399);
}

.snapshot-block {
  margin-top: 4px;
}

.snapshot-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}

.snapshot-ref {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--chat-source-muted, #909399);
}

.snapshot-line {
  margin-bottom: 8px;
  font-size: 12px;
  color: var(--chat-source-muted, #909399);
}

.snapshot-warn {
  padding: 8px 10px;
  margin-bottom: 8px;
  font-size: 12px;
  line-height: 1.5;
  color: #b88230;
  background: #fdf6ec;
  border-radius: 4px;
}

.snapshot-card {
  margin-bottom: 8px;
}

.snapshot-card-title {
  margin-bottom: 4px;
  font-size: 12px;
  font-weight: 600;
  color: var(--el-text-color-regular, #606266);
}

/* 证据原文可能很长：限高+滚动，避免详情抽屉被一份章节正文撑爆 */
.snapshot-text {
  max-height: 220px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-all;
}

.upload-hint {
  padding: 12px 0;
  font-size: 13px;
  color: #909399;
}

.import-result {
  margin-top: 8px;
}

.import-summary {
  margin-bottom: 6px;
  font-size: 13px;
}

.import-rows {
  max-height: 240px;
  overflow: auto;
  font-size: 12px;
}

.import-row {
  display: flex;
  gap: 10px;
  padding: 3px 6px;
  line-height: 1.6;
}

.import-row-ok {
  color: #67c23a;
}

.import-row-bad {
  color: #f56c6c;
  background: #fef0f0;
}

.import-row-no {
  flex: 0 0 64px;
  color: #909399;
}

.import-row-q {
  flex: 1;
  min-width: 0;
  color: #303133;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 导出范围确认弹窗 */
.export-dialog-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.export-hint {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--chat-sidebar-section, #909399);
}

.export-row {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.export-label {
  flex: 0 0 68px;
  font-size: 13px;
  font-weight: 600;
  color: var(--chat-layout-text, #303133);
}

.export-value {
  font-size: 13px;
  line-height: 1.5;
  color: var(--chat-sidebar-nav-text, #606266);
}

.export-scope-note {
  padding: 8px 10px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  background: var(--adm-page-bg, #f5f7fa);
  color: var(--chat-sidebar-nav-text, #606266);
  word-break: break-word;
}

.export-options {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
  padding-top: 2px;
}

.export-error {
  margin: 0;
  padding: 8px 10px;
  border-radius: 6px;
  font-size: 13px;
  line-height: 1.5;
  color: #f56c6c;
  background: #fef0f0;
  word-break: break-word;
}

.focus-sample-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  padding: 8px 12px;
  border-radius: 6px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--el-color-primary);
  background: var(--el-color-primary-light-9, #ecf5ff);
}

.source-type-text {
  margin-left: 6px;
  font-size: 12px;
  color: var(--chat-sidebar-section, #909399);
}

.return-feedback-btn {
  margin-left: 10px;
}

.quality-table-wrap :deep(.row-focus-sample td.el-table__cell) {
  background: var(--el-color-primary-light-9, #ecf5ff) !important;
}

.quality-table-wrap :deep(.row-focus-sample td.el-table__cell:first-child) {
  box-shadow: inset 3px 0 0 var(--el-color-primary);
}

@media (max-width: 600px) {
  .export-label {
    flex-basis: 100%;
  }
}
</style>
