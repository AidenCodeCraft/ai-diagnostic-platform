<template>
  <div class="admin-page audit-page">
    <div class="page-head">
      <h2 class="page-title">用户反馈</h2>
    </div>

    <div class="feedback-view-switch" role="tablist" aria-label="用户反馈视图">
      <button type="button" role="tab" class="feedback-view-tab" :class="{ active: activeView === 'review' }"
        :aria-selected="activeView === 'review'" @click="switchView('review')">反馈处置</button>
      <button type="button" role="tab" class="feedback-view-tab" :class="{ active: activeView === 'satisfaction' }"
        :aria-selected="activeView === 'satisfaction'" @click="switchView('satisfaction')">用户满意度</button>
    </div>

    <div v-show="activeView === 'review'" class="feedback-review-view">
    <!-- 反馈聚类与处置时效（独立于下方审核列表，聚合失败不阻断审核） -->
    <section class="feedback-ops" aria-label="反馈聚类与处置时效">
      <div class="ops-head">
        <div>
          <h3 class="ops-title">反馈聚类与处置时效</h3>
          <p class="ops-desc">
            <template v-if="clusters && clusters.since">统计起点：{{ formatTime(clusters.since) }}。</template>
          </p>
        </div>
        <div class="ops-controls">
          <div class="range-switch" role="group" aria-label="统计时间范围">
            <button v-for="d in CLUSTER_DAY_OPTIONS" :key="d" type="button" class="range-btn"
              :class="{ active: clusterDays === d }" :aria-pressed="clusterDays === d" :data-days="d"
              :disabled="clusterLoading" @click="setClusterDays(d)">近{{ d }}天</button>
          </div>
          <el-button size="small" :loading="clusterLoading" @click="loadClusters">刷新聚类</el-button>
        </div>
      </div>

      <div v-if="clustersError && !clusters" class="ops-unavailable" role="alert">
        <div class="ops-unavailable-text">
          <strong>聚类数据暂不可用</strong>
          <span>{{ clustersError }}。下方审核列表不受影响，可继续审核或稍后重试。</span>
        </div>
        <el-button size="small" type="primary" plain @click="loadClusters">重试</el-button>
      </div>

      <div v-else-if="!clusters" class="ops-loading">{{ clusterLoading ? '正在加载聚类数据…' : '暂无聚类数据' }}</div>

      <template v-else>
        <div v-if="clustersError" class="ops-stale-warning" role="status">{{ clustersError }}</div>
        <div class="ops-summary">
          <div class="summary-card" data-testid="summary-negative">
            <div class="summary-label">窗口负反馈数</div>
            <div class="summary-value">{{ summary?.negative ?? 0 }}</div>
            <div class="summary-note">近 {{ clusters.window_days }} 天 source=answer 的无帮助反馈数，不是全部审核记录数。</div>
          </div>
          <div class="summary-card" :class="{ warn: (summary?.pendingClosure ?? 0) > 0 }"
            data-testid="summary-pending-closure">
            <div class="summary-label">待闭环（未关闭）</div>
            <div class="summary-value">{{ summary?.pendingClosure ?? 0 }}</div>
            <div class="summary-note">
              待分配 / 处理中 / 验证中；其中待分配 open {{ summary?.openOnly ?? 0 }}<template v-if="(summary?.ignored ?? 0) > 0">，暂不处理
                {{ summary?.ignored }}（不计入待闭环）</template>。不是待审核数。
            </div>
          </div>
          <div class="summary-card" data-testid="summary-golden">
            <div class="summary-label">已关联黄金样本</div>
            <div class="summary-value">{{ summary?.goldenLinked ?? 0 }}</div>
            <div class="summary-note">窗口内已回填 golden_sample_id 的反馈数，不代表样本已通过回归。</div>
          </div>
          <div class="summary-card" :class="{ danger: (summary?.slaOverdue ?? 0) > 0 }" data-testid="summary-sla">
            <div class="summary-label">SLA 超时数（处置 ≥3 天）</div>
            <div class="summary-value">{{ summary?.slaOverdue ?? 0 }}</div>
            <div class="summary-note">仅合计处置时效 3-7天 与 7天+ 的反馈数，不是工单总数，也不包含 0-3天内的记录。</div>
          </div>
        </div>

        <div class="ops-body">
          <div class="ops-panel">
            <div class="ops-panel-head">
              <span class="ops-panel-title">类型聚类</span>
              <span class="ops-panel-hint">点击类型筛选下方审核列表，再次点击清除</span>
            </div>
            <div v-if="!clusters.clusters.length" class="ops-empty">当前窗口暂无类型聚类数据</div>
            <div v-else class="cluster-list">
              <button v-for="c in clusters.clusters" :key="c.type_code" type="button" class="cluster-item"
                :class="{ active: filters.type_code === c.type_code }" :aria-pressed="filters.type_code === c.type_code"
                :data-type-code="c.type_code" @click="toggleClusterType(c.type_code)">
                <span class="cluster-name" :title="c.type_label || c.type_code">{{ c.type_label || c.type_code }}</span>
                <span class="cluster-count">{{ c.count }} 条</span>
                <span class="cluster-bar" aria-hidden="true"><span class="cluster-bar-fill"
                    :style="{ width: clusterBarWidth(c.count) }"></span></span>
                <span class="cluster-metrics">
                  <span>待审核 {{ c.pending }}</span><span>已通过 {{ c.approved }}</span><span>已驳回 {{ c.rejected }}</span>
                  <span>待闭环 {{ c.open }}</span><span>已关闭 {{ c.closed }}</span>
                  <span class="cluster-extra">影响消息 {{ impactMessages(c) }}</span>
                  <span class="cluster-extra">近7日增量 {{ delta7dLabel(c) }}</span>
                </span>
              </button>
            </div>
          </div>

          <div class="ops-side">
            <div class="ops-panel">
              <div class="ops-panel-head">
                <span class="ops-panel-title">模型分布</span>
                <span class="ops-panel-hint">实际回答模型</span>
              </div>
              <div v-if="!clusters.by_model.length" class="ops-empty">暂无模型分布数据</div>
              <div v-else class="model-list">
                <div v-for="m in clusters.by_model" :key="m.model || 'unknown'" class="model-row"
                  :data-model="m.model || ''">
                  <div class="model-name" :title="modelLabel(m.model)">{{ modelLabel(m.model) }}</div>
                  <div class="model-metrics">
                    <span>反馈 <b>{{ m.count }}</b></span>
                    <span>待审核 <b>{{ m.pending }}</b></span>
                    <span>影响消息 <b>{{ impactMessages(m) }}</b></span>
                    <span>近7日增量 <b>{{ delta7dLabel(m) }}</b></span>
                  </div>
                </div>
              </div>
            </div>
            <div class="ops-panel">
              <div class="ops-panel-head">
                <span class="ops-panel-title">处置流程分布</span>
                <span class="ops-panel-hint">独立于知识入库</span>
              </div>
              <div class="process-tags">
                <div v-for="p in processRows" :key="p.status" class="process-dist-item" :data-process-status="p.status">
                  <span class="process-badge" :class="'tone-' + p.tone">{{ p.label }}</span>
                  <span class="process-dist-count">{{ p.count }}</span>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="ops-panel aging-panel">
          <div class="ops-panel-head">
            <span class="ops-panel-title">处置时效（SLA）</span>
            <span class="ops-panel-hint">3-7天 与 7天+ 合计为上方 SLA 超时数；按反馈维度统计，不是工单总量</span>
          </div>
          <div class="aging-grid">
            <div v-for="a in agingRows" :key="a.key" class="aging-item" :class="{ overdue: isOverdueAging(a.key) }"
              :data-aging-key="a.key">
              <div class="aging-head"><span class="aging-label">{{ a.label }}</span><span class="aging-count">{{ a.count
                  }}
                  条</span></div>
              <span class="aging-bar" aria-hidden="true"><span class="aging-fill"
                  :style="{ width: agingBarWidth(a.count) }"></span></span>
            </div>
          </div>
        </div>
      </template>
    </section>

    <!-- 工具栏 -->
    <div class="audit-toolbar">
      <el-select v-model="filters.status" placeholder="全部状态" clearable style="width:140px" @change="reload">
        <el-option label="待审核" value="pending" />
        <el-option label="已通过" value="approved" />
        <el-option label="已驳回" value="rejected" />
      </el-select>
      <el-select v-model="filters.type_code" placeholder="全部类型" clearable style="width:150px" @change="reload">
        <el-option v-for="t in typeOptions" :key="t.code" :label="t.label" :value="t.code" />
      </el-select>
      <el-select v-model="filters.process_status" placeholder="全部问题处理状态" clearable style="width:170px" @change="reload">
        <el-option v-for="opt in PROCESS_STATUS_OPTIONS" :key="opt.value" :label="opt.label" :value="opt.value" />
      </el-select>
      <el-select v-model="filters.source" placeholder="按来源筛选" clearable style="width:170px" @change="reload">
        <el-option label="回答反馈（answer）" value="answer" />
        <el-option label="平台反馈（platform）" value="platform" />
      </el-select>
      <el-input v-model="filters.model" placeholder="模型（如 deepseek-chat）" clearable style="width:190px" @clear="reload"
        @keyup.enter="reload" />
      <el-select v-model="filters.days" placeholder="反馈时间范围" clearable style="width:140px" @change="reload">
        <el-option label="近 7 天" :value="7" />
        <el-option label="近 30 天" :value="30" />
        <el-option label="近 90 天" :value="90" />
      </el-select>
      <el-input v-model="filters.keyword" placeholder="搜索提问或内容..." clearable style="width:240px" @clear="reload"
        @keyup.enter="reload">
        <template #prefix><el-icon>
            <Search />
          </el-icon></template>
      </el-input>
      <!-- 与「用户管理」的「新建用户」按钮同款：primary + 默认尺寸 -->
      <el-button type="primary" :loading="loading" @click="fetchItems">刷新</el-button>
      <el-button v-if="selection.length" size="small" type="primary" plain @click="openBatchApprove">
        批量通过（{{ selection.length }}）
      </el-button>
      <el-button v-if="selection.length" size="small" type="danger" plain @click="openBatchReject">
        批量驳回（{{ selection.length }}）
      </el-button>
    </div>

    <!-- 审核队列 -->
    <div ref="tableWrapRef" class="audit-table-wrap">
      <el-table :data="items" row-key="id" stripe v-loading="loading" :fit="false"
        @selection-change="onSelectionChange">
        <el-table-column type="selection" :width="colWidths.selection" reserve-selection />
        <el-table-column label="ID" :width="colWidths.id">
          <template #default="{ row }">{{ row.id }}</template>
        </el-table-column>
        <el-table-column label="类型" :width="colWidths.type">
          <template #default="{ row }">{{ row.type_label || '—' }}</template>
        </el-table-column>
        <el-table-column prop="title" label="会话" :width="colWidths.title" show-overflow-tooltip>
          <template #default="{ row }">
            <!-- 点文本直接查看：与行内「更多 → 查看」共用 handleRowAction，只有一处实现 -->
            <span class="cell-link" role="button" tabindex="0" @click="handleRowAction('view', row)"
              @keydown.enter.prevent="handleRowAction('view', row)"
              @keydown.space.prevent="handleRowAction('view', row)">{{ row.title }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="username" label="提交人" :width="colWidths.username" show-overflow-tooltip />
        <el-table-column label="知识入库 / 问题处理" :width="colWidths.status">
          <template #default="{ row }">
            <div class="status-stack">
              <el-tag :type="statusTagType(row.status)" size="small" data-testid="intake-tag">知识入库：{{
                knowledgeIntakeLabel(row) }}</el-tag>
              <span class="process-badge" data-testid="process-badge"
                :class="'tone-' + processStatusTone(row.process_status)">问题处理：{{
                  processStatusLabel(row.process_status) }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="证据链" :width="colWidths.evidence">
          <template #default="{ row }">
            <div class="evidence-cell" :title="evidenceTooltip(row)">
              <div class="ev-line">
                <span class="ev-k">模型</span>
                <span class="ev-v">{{ modelLabel(row.model) }}</span>
              </div>
              <div class="ev-line">
                <span class="ev-k">回答</span><span class="ev-v">{{ answerVersionLabel(row.answer_version) }}</span>
                <span class="ev-sep">·</span><span class="ev-k">回执</span>
                <span class="ev-v">{{ row.receipt_no || '—' }}</span>
              </div>
              <div class="ev-line">
                <span class="ev-k">来源</span><span class="ev-v">{{ sourceLabel(row.feedback_source ?? row.source)
                  }}</span>
                <template v-if="row.golden_sample_id">
                  <span class="ev-sep">·</span><span class="ev-golden">样本 #{{ row.golden_sample_id }}</span>
                </template>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="提交时间" :width="colWidths.time">
          <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" :width="colWidths.action" fixed="right">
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
                  <el-dropdown-item command="view">🔍 查看</el-dropdown-item>
                  <el-dropdown-item command="edit">✏️ 编辑</el-dropdown-item>
                  <el-dropdown-item command="workflow" divided>🛠️ 处置</el-dropdown-item>
                  <el-dropdown-item v-if="canConvertGolden(row)" command="golden">⭐ 转黄金样本</el-dropdown-item>
                  <el-dropdown-item v-else-if="row.golden_sample_id" command="linked-sample" disabled>🔗
                    已关联样本 #{{ row.golden_sample_id }}</el-dropdown-item>
                  <el-dropdown-item command="approve" divided>✅ 通过</el-dropdown-item>
                  <el-dropdown-item command="reject" style="color:var(--chat-popup-danger-hover-text)">🚫
                    驳回</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!loading && items.length === 0" class="empty-hint">{{ emptyHint }}</div>
    </div>

    <!-- 分页：位于表格右下角，顺序固定为 共 N 个对话 / 上一页 / 页码 / 每页条数 / 下一页 -->
    <div class="conv-pager">
      <el-pagination background layout="slot, prev, pager, sizes, next" :total="total" :page-size="pageSize"
        :page-sizes="PAGE_SIZES" :current-page="page" :pager-count="7" @size-change="onPageSizeChange"
        @current-change="onPageChange">
        <span class="pager-total">共 {{ total }} 个对话</span>
      </el-pagination>
    </div>

    <p class="foot">快照时间：{{ formatUtcDateTime(snapshotAt) }}</p>

    <!-- 查看：与「对话内容」一致，右侧滑出页面内详情区（不使用弹窗） -->
    <AdminDetailDrawer v-model="viewVisible" title="审核详情" :subtitle="viewSubtitle"
      :storage-key="CONVERSATION_DRAWER_WIDTH_KEY" :loading="viewLoading" chat-layout @closed="onViewClosed">
      <template v-if="current">
        <div class="detail-meta">
          <span>类型：{{ current.type_label || '—' }}</span>
          <span>提交人：{{ current.username }}</span>
          <span>知识入库：<strong data-testid="knowledge-intake-state">{{ knowledgeIntakeLabel(current) }}</strong></span>
          <span>问题处理：<span class="process-badge" data-testid="process-status-badge"
              :class="'tone-' + processStatusTone(current.process_status)">{{
                processStatusLabel(current.process_status) }}</span></span>
        </div>
        <div class="status-independence-hint" data-testid="status-independence-hint">
          知识入库与问题处理相互独立：知识入库通过只表示内容写入知识库，不代表问题已处理关闭；关闭反馈需单独选择处置类型并填写处置说明，样本回归通过仍需通过逐样本回归证据校验。
        </div>
        <div class="detail-actions">
          <el-button size="small" type="primary" plain @click="openWorkflow(current)">处置</el-button>
          <el-button v-if="canConvertGolden(current)" size="small" type="primary" plain @click="openGolden(current)">
            转黄金样本
          </el-button>
          <span v-else-if="current.golden_sample_id" class="linked-sample">已关联样本 {{ goldenSampleLabel(current) }}</span>
          <el-button v-if="current.golden_sample_id" size="small" type="primary" link
            data-testid="continue-perfect-sample" @click="goCompleteSample(current)">继续完善样本 →</el-button>
          <span v-if="current.is_active === false" class="inactive-note">该反馈已失效，仅保留历史记录</span>
        </div>
        <div v-if="justConvertedSampleId && current.golden_sample_id === justConvertedSampleId"
          class="golden-next-steps" role="status" data-testid="golden-next-steps">
          <span>已创建黄金样本 #{{ justConvertedSampleId }}：期望答案未复制 AI 错误回答，留空则保持草稿；请继续完善样本，并走人工审核 / 回归验证。</span>
          <el-button size="small" type="primary" data-testid="golden-next-continue"
            @click="goCompleteSample(current)">继续完善样本</el-button>
        </div>
        <div v-if="current.status === 'approved' || current.knowledge_doc_id != null"
          class="detail-block index-status-block" data-testid="feedback-index-status">
          <div class="detail-label">知识索引状态</div>
          <template v-if="current.index_state === 'indexed'">
            <div class="index-status-line">
              <el-tag type="success" size="small" data-testid="index-state-tag">已生效</el-tag>
              <span class="detail-text">索引完成，内容可被检索。</span>
            </div>
          </template>
          <template v-else-if="current.index_state === 'pending'">
            <div class="index-status-line">
              <el-tag type="warning" size="small" data-testid="index-state-tag">待索引</el-tag>
              <span class="detail-text">内容已入库，索引尚未完成，当前不能保证可被检索。</span>
            </div>
            <div class="field-hint">待办：请稍后刷新查看；若长时间停留在待索引，请联系管理员检查索引任务。</div>
          </template>
          <template v-else-if="current.index_state === 'failed'">
            <div class="index-status-line">
              <el-tag type="danger" size="small" data-testid="index-state-tag">索引失败：{{ current.index_error || '未返回失败原因'
                }}</el-tag>
              <el-button size="small" type="primary" data-testid="retry-index-btn" :loading="indexRetrying"
                @click="retryCurrentIndex">重试索引</el-button>
            </div>
            <div class="field-hint warn-text" data-testid="index-failed-todo">
              待办：内容已入库但索引失败，当前无法被检索。请先排查失败原因（上方），再点击「重试索引」；重试成功前不要视为已生效。
            </div>
            <div v-if="current.index_attempts" class="field-hint">已尝试 {{ current.index_attempts }} 次<template
                v-if="current.index_updated_at">，最近更新：{{ formatTime(current.index_updated_at) }}</template>
            </div>
          </template>
          <template v-else-if="indexLoading">
            <div class="detail-text">正在读取索引状态…</div>
          </template>
          <template v-else-if="indexLoadError">
            <div class="field-hint warn-text" data-testid="index-load-error">
              索引状态暂不可用：{{ indexLoadError }}
              <el-button link type="primary" size="small" @click="loadKnowledgeIndex(current)">重试读取</el-button>
            </div>
          </template>
          <template v-else-if="current.knowledge_doc_id != null">
            <div class="detail-text">暂无索引状态记录（历史文档或后端未返回索引状态），暂不能确认是否可被检索。</div>
          </template>
          <template v-else>
            <div class="detail-text">审核已通过，但详情未返回知识文档编号，无法确认索引状态；请刷新后重试。</div>
          </template>
        </div>
        <div class="detail-block evidence-block">
          <div class="detail-label">证据链与闭环</div>
          <div class="evidence-grid">
            <div class="evidence-item">
              <span class="evidence-key">回答模型</span>
              <span class="evidence-val">{{ modelLabel(current.model) }}</span>
            </div>
            <div class="evidence-item">
              <span class="evidence-key">回答版本</span>
              <span class="evidence-val">{{ answerVersionLabel(current.answer_version) }}</span>
            </div>
            <div class="evidence-item">
              <span class="evidence-key">回执编号</span>
              <span class="evidence-val evidence-mono">{{ current.receipt_no || '—' }}</span>
            </div>
            <div class="evidence-item">
              <span class="evidence-key">反馈来源</span>
              <span class="evidence-val">{{ sourceLabel(current.feedback_source ?? current.source) }}</span>
            </div>
            <div class="evidence-item">
              <span class="evidence-key">负责人</span>
              <span class="evidence-val">{{ current.assigned_to ? '用户 #' + current.assigned_to : '未分配' }}</span>
            </div>
            <div class="evidence-item">
              <span class="evidence-key">处置时长</span>
              <span class="evidence-val">{{ formatAgeDays(current.age_days) }}</span>
            </div>
            <div class="evidence-item">
              <span class="evidence-key">黄金样本</span>
              <span class="evidence-val">{{ current.golden_sample_id ? '已关联样本 ' + goldenSampleLabel(current) : '未关联'
                }}</span>
            </div>
            <div v-if="current.resolved_at" class="evidence-item">
              <span class="evidence-key">关闭时间</span>
              <span class="evidence-val">{{ formatTime(current.resolved_at) }}</span>
            </div>
          </div>
        </div>
        <div v-if="current.resolution_type || current.resolution_note" class="detail-block">
          <div class="detail-label">处置记录</div>
          <div class="resolution-row">
            <span class="evidence-key">处置类型</span>
            <span class="detail-text">{{ resolutionTypeLabel(current.resolution_type) }}</span>
          </div>
          <div v-if="current.resolution_note" class="resolution-row">
            <span class="evidence-key">处置说明</span>
            <span class="detail-text">{{ current.resolution_note }}</span>
          </div>
        </div>
        <div v-if="hasRegressionEvidence(current.regression_evidence)"
          class="detail-block regression-evidence-card" data-testid="regression-evidence-card">
          <div class="detail-label">可选关联证据</div>
          <div class="resolution-row">
            <span class="evidence-key">验证范围</span>
            <span class="detail-text">{{ regressionEvidenceLabel(current.regression_evidence) }}</span>
          </div>
        </div>
        <div class="detail-block">
          <div class="detail-label">用户提问</div>
          <div class="detail-text">{{ current.question || '—' }}</div>
        </div>
        <div class="detail-block">
          <div class="detail-label">当时的回答</div>
          <div v-if="current.answer_excerpt" class="md-body" v-html="renderMarkdown(current.answer_excerpt)"></div>
          <div v-else class="detail-text">—</div>
        </div>
        <div v-if="current.content" class="detail-block">
          <div class="detail-label">用户补充说明</div>
          <div class="detail-text">{{ current.content }}</div>
        </div>
        <div v-if="current.reject_reason" class="detail-block">
          <div class="detail-label">驳回原因</div>
          <div class="detail-text">{{ current.reject_reason }}</div>
        </div>
        <div v-if="current.knowledge_path_label" class="detail-block">
          <div class="detail-label">入库路径</div>
          <div class="detail-text">{{ current.knowledge_path_label }}</div>
        </div>
      </template>
    </AdminDetailDrawer>

    <!-- 编辑 -->
    <el-dialog v-model="editVisible" class="admin-dialog" title="编辑审核内容" width="680px" top="6vh">
      <el-form label-width="90px" v-if="editForm">
        <el-form-item label="反馈类型">
          <el-select v-model="editForm.type_code" placeholder="选择类型" style="width:100%">
            <el-option v-for="t in typeOptions" :key="t.code" :label="t.label" :value="t.code" />
          </el-select>
        </el-form-item>
        <el-form-item label="用户提问">
          <el-input v-model="editForm.question" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item label="补充说明">
          <el-input v-model="editForm.content" type="textarea" :rows="6" placeholder="用户反馈的问题说明，会作为「原因」章节参与入库校验" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitEdit">保存</el-button>
      </template>
    </el-dialog>

    <!-- 通过：选择知识库路径 + 格式校验 -->
    <el-dialog v-model="approveVisible" class="admin-dialog" title="通过审核" width="720px" top="5vh"
      :close-on-click-modal="false">
      <div class="approve-hint">
        通过前会按所选「文件类型」的模板校验内容，格式不符合要求时不能通过。
      </div>
      <el-form label-width="90px">
        <el-form-item label="文件类型">
          <el-select v-model="approveForm.doc_type" style="width:100%" @change="runCheck">
            <el-option label="现场问题（case）" value="case" />
            <el-option label="FAQ（faq）" value="faq" />
            <el-option label="代码逻辑（code_logic）" value="code_logic" />
            <el-option label="基础知识（knowledge）" value="knowledge" />
          </el-select>
        </el-form-item>
        <el-form-item label="知识库路径">
          <div class="path-picker">
            <el-tree :data="pathTree" node-key="id" :props="{ label: 'title', children: 'children' }"
              :expand-on-click-node="false" highlight-current default-expand-all @node-click="onPathSelect" />
            <div v-if="pathTree.length === 0" class="path-empty">知识库暂无文件夹，将入库到根目录</div>
          </div>
        </el-form-item>
        <el-form-item label="入库路径">
          <span class="path-label">{{ approveForm.path_label || '（根目录）' }}</span>
        </el-form-item>
        <el-form-item label="校验结果" v-if="checkResult">
          <div class="check-result">
            <div class="check-score">
              质量分：{{ checkResult.quality_score != null ? Math.round(checkResult.quality_score) : '—' }}
            </div>
            <div v-if="checkResult.issues.length" class="check-issues">
              <div v-for="(it, i) in checkResult.issues" :key="i" :class="['check-issue', it.level]">
                {{ it.level === 'error' ? '✕' : '⚠' }} {{ it.message }}
              </div>
            </div>
            <div v-if="!checkResult.ok" class="check-block">
              内容不符合「{{ docTypeLabel(approveForm.doc_type) }}」的格式要求，请先在「编辑」中补全必填章节。
            </div>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="approveVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="!approveForm.parent_id && pathTree.length > 0"
          @click="submitApprove">确认通过</el-button>
      </template>
    </el-dialog>

    <!-- 驳回 -->
    <el-dialog v-model="rejectVisible" class="admin-dialog" title="驳回" width="520px">
      <el-form label-width="90px">
        <el-form-item label="驳回原因">
          <el-input v-model="rejectForm.reason" type="textarea" :rows="4" placeholder="选填，记录驳回原因" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="rejectVisible = false">取消</el-button>
        <el-button type="danger" :loading="saving" @click="submitReject">确认驳回</el-button>
      </template>
    </el-dialog>

    <!-- 处置：问题处理状态独立于知识入库状态 -->
    <el-dialog v-model="workflowVisible" class="admin-dialog" title="处置反馈" width="580px" top="6vh"
      :close-on-click-modal="false">
      <el-form label-width="120px">
        <el-form-item label="反馈问题">
          <div class="workflow-question">{{ workflowTarget?.question || '—' }}</div>
        </el-form-item>
        <el-form-item label="问题处理状态">
          <el-select v-model="workflowForm.process_status" data-testid="workflow-status" style="width:100%">
            <el-option v-for="opt in PROCESS_STATUS_OPTIONS" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
          <div class="field-hint" data-testid="manual-close-hint">
            人工关闭反馈需选择处置类型并填写处置说明；选择「样本回归通过（regression_passed）」时仍须通过后端逐样本回归证据校验，否则无法关闭。
          </div>
        </el-form-item>
        <el-form-item label="负责人">
          <FeedbackAssigneeSelect v-model="workflowForm.assigned_to" :disabled="workflowSaving" />
        </el-form-item>
        <el-form-item label="处置类型">
          <el-select v-model="workflowForm.resolution_type" data-testid="workflow-resolution-type" filterable
            allow-create default-first-option clearable placeholder="选择或输入处置类型" style="width:100%">
            <el-option v-for="opt in RESOLUTION_TYPE_OPTIONS" :key="opt.value"
              :label="opt.label + '（' + opt.value + '）'" :value="opt.value" />
          </el-select>
          <div v-if="workflowForm.resolution_type === 'regression_passed'" class="field-hint"
            data-testid="regression-evidence-hint">
            「样本回归通过（regression_passed）」须通过逐样本回归证据校验；仅确定性重放，不代表原回答模型已验证。校验不通过时后端会拒绝关闭。
          </div>
        </el-form-item>
        <el-form-item label="处置说明">
          <el-input v-model="workflowForm.resolution_note" data-testid="workflow-note" type="textarea" :rows="4"
            placeholder="记录处置说明、关联知识/模型变更等；人工关闭与选择「暂不处理」时必填" maxlength="2000"
            show-word-limit />
          <div class="field-hint">选择「暂不处理」时必须填写原因；关闭反馈须选择有效的处置类型，人工关闭（非 regression_passed）必须填写处置说明；选择「样本回归通过（regression_passed）」须通过逐样本证据校验。</div>
        </el-form-item>
      </el-form>
      <div class="field-hint">知识入库与问题处理相互独立：知识入库通过不会自动关闭问题，问题关闭也不改变知识入库结果。</div>
      <div v-if="workflowError" class="dialog-error" role="alert">{{ workflowError }}</div>
      <template #footer>
        <el-button @click="workflowVisible = false">取消</el-button>
        <el-button type="primary" data-testid="workflow-submit" :loading="workflowSaving" :disabled="workflowSaving"
          @click="submitWorkflow">
          {{ workflowSubmitLabel }}
        </el-button>
      </template>
    </el-dialog>

    <!-- 转黄金样本 -->
    <el-dialog v-model="goldenVisible" class="admin-dialog" title="转黄金样本" width="600px" top="6vh"
      :close-on-click-modal="false">
      <div class="golden-info">
        由当前反馈生成一条黄金样本，问题自动取下方用户提问，无需重复填写。
      </div>
      <el-form label-width="110px">
        <el-form-item label="用户提问">
          <div class="golden-question">{{ goldenTarget?.question || '—' }}</div>
        </el-form-item>
        <el-form-item label="期望答案">
          <el-input v-model="goldenForm.expected_answer" data-testid="golden-expected-answer" type="textarea" :rows="4"
            placeholder="请由业务填写正确答案，勿直接复制原错误回答" />
          <div class="field-hint warn-text">请由业务填写正确答案，勿直接复制原错误回答；可留空，创建后到黄金集继续完善。</div>
        </el-form-item>
        <el-form-item label="类别（可选）">
          <el-input v-model="goldenForm.category" data-testid="golden-category" placeholder="如：显示异常（可选）" clearable />
        </el-form-item>
        <el-form-item label="设备型号（可选）">
          <el-input v-model="goldenForm.device_model" data-testid="golden-device-model" placeholder="如：L13（可选）"
            clearable />
        </el-form-item>
      </el-form>
      <div v-if="goldenError" class="dialog-error" role="alert">{{ goldenError }}</div>
      <template #footer>
        <el-button @click="goldenVisible = false">取消</el-button>
        <el-button type="primary" data-testid="golden-submit" :loading="goldenSaving" :disabled="goldenSaving"
          @click="submitGolden">
          {{ goldenSaving ? '创建中…' : '创建黄金样本' }}
        </el-button>
      </template>
    </el-dialog>
    </div>

    <!-- 用户满意度（原独立「回答质量」页）：与反馈共用主入口，统计数据只在切到此视图时加载 -->
    <Stats v-if="activeView === 'satisfaction'" embedded />
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import {
  listReviewItems, getReviewItem, updateReviewItem, listKnowledgePaths,
  checkApproval, approveReviewItem, rejectReviewItem, batchReviewItems,
  type ApprovalCheck, type FeedbackType, type KnowledgePathNode, type ReviewItem,
} from '@/api/feedback'
import {
  getFeedbackClusters, updateFeedbackWorkflow, createGoldenSampleFromFeedback,
  PROCESS_STATUS_LABELS, PROCESS_STATUS_OPTIONS, PROCESS_STATUS_TONES, RESOLUTION_TYPE_OPTIONS,
  type ClusterImpactFields, type FeedbackClusters, type FeedbackLoopFields,
  type GoldenSampleConvertResponse, type GoldenSamplePayload,
  type ProcessStatus, type ProcessStatusTone, type RegressionEvidence,
  type WorkflowPayload, type WorkflowResponse,
} from '@/api/feedbackOps'
import {
  getKnowledgeIndex, retryKnowledgeIndex,
  type KnowledgeIndexRetryResponse, type KnowledgeIndexStatus,
} from '@/api/knowledge'
import { renderMarkdown } from '@/utils/markdown'
import { formatUtcDateTime } from '@/utils/format'
import { COL_BASE, absorbMax, layoutColumns } from '@/utils/tableLayout'
import { CONVERSATION_DRAWER_WIDTH_KEY } from '@/utils/drawerWidth'
import { useTableWidth } from '@/composables/useTableWidth'
import AdminDetailDrawer from '@/components/admin/AdminDetailDrawer.vue'
import FeedbackAssigneeSelect from '@/components/admin/FeedbackAssigneeSelect.vue'
import Stats from './Stats.vue'

type AuditRow = ReviewItem & Partial<FeedbackLoopFields> & KnowledgeIndexStatus & {
  /** 审核通过后生成的知识文档 id；未通过时为 null（由 p1-backend 在列表/详情中返回） */
  knowledge_doc_id?: number | null
}

// 未安装路由（单测直接挂载）时为 undefined，所有使用处均可选链兜底
const route = useRoute() as ReturnType<typeof useRoute> | undefined
const router = useRouter() as ReturnType<typeof useRouter> | undefined

type FeedbackView = 'review' | 'satisfaction'
function viewFromQuery(value: unknown): FeedbackView {
  const raw = Array.isArray(value) ? value[0] : value
  return raw === 'satisfaction' ? 'satisfaction' : 'review'
}
const activeView = ref<FeedbackView>(viewFromQuery(route?.query?.tab))

function switchView(view: FeedbackView): void {
  if (view === activeView.value) return
  activeView.value = view
  if (router && typeof router.replace === 'function') {
    const query = { ...(route?.query || {}) }
    if (view === 'satisfaction') query.tab = 'satisfaction'
    else delete query.tab
    void router.replace({ path: route?.path || '/admin/audit', query })
  }
}

watch(() => route?.query?.tab, value => { activeView.value = viewFromQuery(value) })

const items = ref<AuditRow[]>([])
const total = ref(0)
/** 本次列表查询的数据快照时间（后端返回的 UTC ISO 串） */
const snapshotAt = ref<string | null>(null)
const page = ref(1)
const PAGE_SIZES = [10, 50, 100]
const pageSize = ref(10)
const loading = ref(false)
const saving = ref(false)
const typeOptions = ref<FeedbackType[]>([])
const selection = ref<AuditRow[]>([])

/* 列宽：全部走全局基准（与其余四个后台表格同宽），并平铺填满容器。
 * 证据链列固定较宽（模型 / 回答版本 / 回执 / 来源 / 样本），会话列吸收剩余宽度。 */
const TABLE_FALLBACK_WIDTH = 1184
const EVIDENCE_COL_BASE = 236

const { tableWrapRef, tableWidth } = useTableWidth()

const colWidths = computed(() => {
  const total = tableWidth.value || TABLE_FALLBACK_WIDTH
  return layoutColumns(
    total,
    [
      { key: 'selection', width: COL_BASE.selection },
      { key: 'id', width: COL_BASE.id },
      { key: 'type', width: COL_BASE.category },
      { key: 'username', width: COL_BASE.name },
      { key: 'status', width: COL_BASE.short },
      { key: 'evidence', width: EVIDENCE_COL_BASE },
      { key: 'time', width: COL_BASE.time },
      { key: 'action', width: COL_BASE.action },
    ],
    [{ key: 'title', weight: 1, min: 200, max: absorbMax(total) }],
  ) as Record<'selection' | 'id' | 'type' | 'username' | 'status' | 'evidence' | 'time' | 'action' | 'title', number>
})

/* 列宽：全部走全局基准（与其余四个后台表格同宽），并**平铺填满容器**。
 * - 多选框 44 / ID 70 / 类型 110 / 提交人 140 / 状态 100 / 提交时间 170 / 操作 72，
 *   乘统一缩放系数 k 后跨表一致；
 * - 会话是主文本列，吸收短列之外的全部宽度（约占整表 40%），因此表格右侧不留白；
 * - 表格 :fit="false"，列宽完全由本表决定；超长会话标题靠 show-overflow-tooltip 省略 + 悬浮查看。 */
const filters = reactive({
  status: '',
  type_code: '',
  keyword: '',
  process_status: '',
  source: '',
  model: '',
  days: '' as number | '',
})

const timeFormatter = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hour12: false,
})

function formatTime(ts: string | null) {
  if (!ts) return '—'
  try { return timeFormatter.format(new Date(ts)) } catch { return ts }
}

function statusTagType(status: string) {
  if (status === 'approved') return 'success'
  if (status === 'rejected') return 'danger'
  return 'warning'
}

// ── 证据链 / 处置状态展示辅助 ─────────────────────────
const PROCESS_STATUS_KEYS: ProcessStatus[] = ['open', 'triaged', 'planned', 'verifying', 'ignored', 'closed']

function normalizeProcessKey(status: unknown): string {
  return String(status ?? '').trim().toLowerCase()
}

function processStatusLabel(status: string | null | undefined): string {
  if (!status) return PROCESS_STATUS_LABELS.open
  return PROCESS_STATUS_LABELS[normalizeProcessKey(status) as ProcessStatus] || status
}

function processStatusTone(status: string | null | undefined): ProcessStatusTone {
  if (!status) return PROCESS_STATUS_TONES.open
  return PROCESS_STATUS_TONES[normalizeProcessKey(status) as ProcessStatus] || 'gray'
}

/**
 * 知识入库（审核 status）展示名：与问题处理（process_status）是两套独立状态。
 * 以后端返回的 status 码为准（便于映射为「通过 / 驳回」），未知码回退 status_label。
 */
const INTAKE_STATUS_LABELS: Record<string, string> = {
  pending: '待审核', approved: '通过', rejected: '驳回', withdrawn: '已撤回',
}

function knowledgeIntakeLabel(row: { status?: string | null; status_label?: string | null }): string {
  const code = String(row.status ?? '').trim().toLowerCase()
  if (code && INTAKE_STATUS_LABELS[code]) return INTAKE_STATUS_LABELS[code]
  if (row.status_label) return row.status_label
  return code || '—'
}

/** 历史记录保留真实回答模型名（含内部 Mock 记录），不做演示模式包装或特殊标记 */
function modelLabel(model: string | null | undefined): string {
  if (model === null || model === undefined) return '—'
  const raw = String(model).trim()
  return raw || '—'
}

function answerVersionLabel(version: number | string | null | undefined): string {
  if (version === null || version === undefined || version === '') return '—（旧记录）'
  return `v${version}`
}

function sourceLabel(source: string | null | undefined): string {
  if (!source) return '—'
  if (source === 'answer') return '回答反馈（answer）'
  if (source === 'platform') return '平台反馈（platform）'
  return source
}

const SAMPLE_STATUS_LABELS: Record<string, string> = {
  draft: '草稿', in_review: '审核中', approved: '已生效', rejected: '已驳回',
  superseded: '已替代', needs_recheck: '待复核',
}

function sampleStatusLabel(status: string | null | undefined): string {
  if (!status) return ''
  return SAMPLE_STATUS_LABELS[status] || status
}

function goldenSampleLabel(row: { golden_sample_id?: number | null; golden_sample_status?: string | null }): string {
  if (!row.golden_sample_id) return '未关联'
  const statusText = row.golden_sample_status ? `（${sampleStatusLabel(row.golden_sample_status)}）` : ''
  return `#${row.golden_sample_id}${statusText}`
}

function resolutionTypeLabel(type: string | null | undefined): string {
  if (!type) return '—'
  return RESOLUTION_TYPE_OPTIONS.find(opt => opt.value === type)?.label || type
}

/** 只要后端返回非空普通对象，即视为可展示的可选关联证据卡（与处置类型无关）。 */
function hasRegressionEvidence(evidence: unknown): evidence is RegressionEvidence {
  return !!evidence && typeof evidence === 'object' && !Array.isArray(evidence)
}

function regressionEvidenceLabel(evidence: RegressionEvidence | null | undefined): string {
  if (!evidence || typeof evidence !== 'object') return ''
  const cfg = (evidence.tested_config && typeof evidence.tested_config === 'object') ? evidence.tested_config : {}
  const harness = [cfg.provider, cfg.model].filter(Boolean).join(' / ') || '未记录测试装置'
  const mode = typeof cfg.replay_mode === 'string' ? cfg.replay_mode : '未记录模式'
  const scope = evidence.scope || '未记录范围'
  const basis = evidence.original_answer_config_verified
    ? `已核对原回答配置（${harness}）`
    : `样本级回归测试装置（${harness}，${mode}）`
  return `仅确定性重放，不代表原回答模型已验证；${basis}；范围：${scope}。`
}

function formatAgeDays(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  const n = Number(value)
  return Number.isFinite(n) ? `${n} 天` : '—'
}

/** 仅有效的「无帮助」反馈且尚未关联样本时可转黄金样本。 */
function canConvertGolden(row: Partial<FeedbackLoopFields> & { kind?: string; status?: string } | null | undefined): boolean {
  return !!row && row.kind === 'not_helpful' && row.is_active !== false
    && !row.golden_sample_id && row.status !== 'withdrawn'
}

function evidenceTooltip(row: Partial<AuditRow>): string {
  return [
    `回答模型：${modelLabel(row.model)}`,
    `回答版本：${answerVersionLabel(row.answer_version)}`,
    `回执编号：${row.receipt_no || '—'}`,
    `来源：${sourceLabel(row.feedback_source ?? row.source)}`,
    `问题处理：${processStatusLabel(row.process_status)}`,
    row.golden_sample_id ? `黄金样本：${goldenSampleLabel(row)}` : '黄金样本：未关联',
  ].join('\n')
}

function apiErrorDetail(e: any, fallback: string): string {
  const detail = e?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (detail && typeof detail === 'object') {
    if (typeof detail.message === 'string' && detail.message.trim()) return detail.message
    if (typeof detail.msg === 'string' && detail.msg.trim()) return detail.msg
  }
  if (typeof e?.response?.data?.message === 'string' && e.response.data.message.trim()) {
    return e.response.data.message
  }
  if (typeof e?.message === 'string' && e.message.trim() && e.message !== 'Network Error') return e.message
  return fallback
}

// ── 反馈聚类与处置时效 ──────────────────────────────
type AgingKey = '0-1d' | '1-3d' | '3-7d' | '7d+'
const CLUSTER_DAY_OPTIONS = [7, 30, 90] as const
const AGING_BUCKETS: Array<{ key: AgingKey; label: string }> = [
  { key: '0-1d', label: '0-1 天' },
  { key: '1-3d', label: '1-3 天' },
  { key: '3-7d', label: '3-7 天' },
  { key: '7d+', label: '7 天以上' },
]

function finiteMetric(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function safeNumber(value: unknown, fallback = 0): number {
  const n = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(n) ? n : fallback
}

/**
 * 兼容读取影响消息数：impact_messages 优先，其次旧字段/兼容字段；
 * 所有影响面字段都缺失时显示 —，不回退为反馈数（反馈数不是影响消息数）。
 * 不把缺失值伪造成 0。
 */
function impactMessages(item: ClusterImpactFields): number | string {
  const value = finiteMetric(item.impact_messages)
    ?? finiteMetric(item.impact_message_count)
    ?? finiteMetric(item.affected_messages)
    ?? finiteMetric(item.message_count)
  return value !== null ? value : '—'
}

/** 近7日增量兼容 delta_7d（条数）与 delta_7d_pct（百分比）；均缺失显示 —，不伪造为 0。 */
function delta7dLabel(item: ClusterImpactFields): string {
  const delta = finiteMetric(item.delta_7d)
  if (delta !== null) return delta > 0 ? `+${delta}` : String(delta)
  const pct = finiteMetric(item.delta_7d_pct)
  if (pct !== null) return `${pct > 0 ? '+' : ''}${pct}%`
  return '—'
}

function canonicalAgingKey(value: unknown): AgingKey | null {
  const raw = String(value ?? '').trim().toLowerCase()
  if (!raw) return null
  const s = raw.replace(/\s+/g, '').replace(/[–—~～_]/g, '-')
  if (/^0(?:d|天|日)?[-至到]1/.test(s)) return '0-1d'
  if (/^1(?:d|天|日)?[-至到]3/.test(s)) return '1-3d'
  if (/^3(?:d|天|日)?[-至到]7/.test(s)) return '3-7d'
  if (/^7(?:d|天|日)?(?:\+|-?plus|以上|及以上|超时)/.test(s) || /^(?:over|gt|>)[-_]?7/.test(s)) return '7d+'
  return null
}

function isOverdueAging(key: unknown): boolean {
  return key === '3-7d' || key === '7d+'
}

const clusterDays = ref<number>(30)
const clusters = ref<FeedbackClusters | null>(null)
const clustersError = ref('')
const clusterLoading = ref(false)
let clusterReqSeq = 0

const summary = computed(() => {
  const c = clusters.value
  if (!c) return null
  const byStatus = new Map<string, number>()
  for (const item of c.by_process_status || []) {
    const key = normalizeProcessKey(item.status)
    byStatus.set(key, (byStatus.get(key) || 0) + safeNumber(item.count))
  }
  const hasStatusBuckets = (c.by_process_status || []).length > 0
  const pendingClosure = hasStatusBuckets
    ? Array.from(byStatus.entries())
      .filter(([status]) => status !== 'closed' && status !== 'ignored')
      .reduce((sum, [, count]) => sum + count, 0)
    : (c.clusters || []).reduce((sum, item) => sum + safeNumber(item.open), 0)
  const slaOverdue = (c.aging || []).reduce((sum, item) => {
    const key = canonicalAgingKey(item.key) || canonicalAgingKey(item.label)
    return isOverdueAging(key) ? sum + safeNumber(item.count) : sum
  }, 0)
  return {
    negative: safeNumber(c.negative_total, safeNumber(c.total)),
    pendingClosure,
    openOnly: byStatus.get('open') || 0,
    ignored: byStatus.get('ignored') || 0,
    goldenLinked: safeNumber(c.golden_linked),
    slaOverdue,
  }
})

const processRows = computed(() => {
  const source = clusters.value?.by_process_status || []
  const rows: Array<{ status: string; label: string; tone: ProcessStatusTone; count: number }> = []
  const seen = new Set<string>()
  for (const status of PROCESS_STATUS_KEYS) {
    const found = source.find(item => normalizeProcessKey(item.status) === status)
    rows.push({
      status,
      label: processStatusLabel(status),
      tone: processStatusTone(status),
      count: found ? safeNumber(found.count) : 0,
    })
    seen.add(status)
  }
  for (const item of source) {
    const key = normalizeProcessKey(item.status)
    if (seen.has(key)) continue
    seen.add(key)
    rows.push({
      status: item.status || 'unknown',
      label: processStatusLabel(item.status || null),
      tone: 'gray',
      count: safeNumber(item.count),
    })
  }
  return rows
})

const agingRows = computed(() => {
  const source = clusters.value?.aging || []
  const totals = new Map<AgingKey, number>()
  const extras: Array<{ key: string; label: string; count: number }> = []
  for (const item of source) {
    const key = canonicalAgingKey(item.key) || canonicalAgingKey(item.label)
    const count = safeNumber(item.count)
    if (key) {
      totals.set(key, (totals.get(key) || 0) + count)
    } else {
      extras.push({
        key: item.key || item.label || `other-${extras.length}`,
        label: item.label || item.key || '其他',
        count,
      })
    }
  }
  return [
    ...AGING_BUCKETS.map(bucket => ({ key: bucket.key as string, label: bucket.label, count: totals.get(bucket.key) || 0 })),
    ...extras,
  ]
})

function clusterBarWidth(count: number): string {
  const list = clusters.value?.clusters || []
  const max = Math.max(1, ...list.map(item => safeNumber(item.count)))
  return `${Math.max(0, Math.min(100, Math.round((safeNumber(count) / max) * 100)))}%`
}

function agingBarWidth(count: number): string {
  const rows = agingRows.value
  const max = Math.max(1, ...rows.map(item => item.count))
  return `${Math.max(0, Math.min(100, Math.round((safeNumber(count) / max) * 100)))}%`
}

function normalizeClusters(res: Partial<FeedbackClusters> | null | undefined, days: number): FeedbackClusters {
  const total = safeNumber(res?.total)
  const negativeRaw = res?.negative_total
  return {
    window_days: typeof res?.window_days === 'number' ? res.window_days : days,
    since: res?.since || '',
    total,
    negative_total: negativeRaw === null || negativeRaw === undefined ? total : safeNumber(negativeRaw),
    clusters: Array.isArray(res?.clusters) ? res!.clusters : [],
    by_model: Array.isArray(res?.by_model) ? res!.by_model : [],
    by_process_status: Array.isArray(res?.by_process_status) ? res!.by_process_status : [],
    aging: Array.isArray(res?.aging) ? res!.aging : [],
    golden_linked: safeNumber(res?.golden_linked),
  }
}

async function loadClusters() {
  const seq = ++clusterReqSeq
  clusterLoading.value = true
  try {
    const res = await getFeedbackClusters({ days: clusterDays.value, source: 'answer' })
    if (seq !== clusterReqSeq) return
    clusters.value = normalizeClusters(res, clusterDays.value)
    clustersError.value = ''
  } catch (e: any) {
    if (seq !== clusterReqSeq) return
    // 聚类不可用时不影响审核列表；不保留旧窗口数据冒充新窗口
    clusters.value = null
    clustersError.value = apiErrorDetail(e, '聚类数据暂不可用')
  } finally {
    if (seq === clusterReqSeq) clusterLoading.value = false
  }
}

function setClusterDays(days: number) {
  if (clusterDays.value === days) return
  clusterDays.value = days
  void loadClusters()
}

function toggleClusterType(typeCode: string) {
  filters.type_code = filters.type_code === typeCode ? '' : typeCode
  reload()
}

function docTypeLabel(code: string) {
  return {
    case: '现场问题', faq: 'FAQ', code_logic: '代码逻辑', knowledge: '基础知识',
  }[code] || code
}

async function fetchItems() {
  loading.value = true
  try {
    const query = {
      page: page.value,
      page_size: pageSize.value,
      status: filters.status || undefined,
      type_code: filters.type_code || undefined,
      keyword: filters.keyword || undefined,
      process_status: filters.process_status || undefined,
      source: filters.source || undefined,
      model: filters.model.trim() || undefined,
      days: filters.days === '' ? undefined : filters.days,
    } as Parameters<typeof listReviewItems>[0] & {
      process_status?: string
      source?: string
      model?: string
      days?: number
    }
    const res = await listReviewItems(query)
    items.value = (res.items || []) as AuditRow[]
    total.value = res.total || 0
    typeOptions.value = res.type_options || []
    snapshotAt.value = res.snapshot_at || null
  } catch (e: any) {
    items.value = []
    total.value = 0
    console.error('[Audit] fetchItems failed:', e?.response?.data?.detail || e?.message || e)
  } finally {
    loading.value = false
  }
}

function reload() {
  page.value = 1
  fetchItems()
}

/**
 * 翻页 / 切换每页条数：保留当前筛选条件与关键字，只改页码与条数后重新请求。
 * size 变化导致页码被夹紧时 el-pagination 会额外抛一次 current-change，这里做去重。
 */
let pagingGuard = false

function onPageChange(next: number) {
  if (pagingGuard) {
    pagingGuard = false
    return
  }
  const target = Math.max(1, Math.floor(next || 1))
  if (target === page.value) return
  page.value = target
  fetchItems()
}

function onPageSizeChange(next: number) {
  const size = PAGE_SIZES.includes(next) ? next : 10
  if (size === pageSize.value) return
  pagingGuard = true
  pageSize.value = size
  page.value = 1
  fetchItems()
}

/** 空态文案随当前筛选变化，避免「已驳回」视图仍提示「暂无待审核内容」 */
const emptyHint = computed(() => {
  if (filters.status === 'rejected') return '暂无已驳回内容'
  if (filters.status === 'approved') return '暂无已通过内容'
  if (filters.status === 'pending') return '暂无待审核内容'
  return '暂无审核记录'
})

function onSelectionChange(rows: AuditRow[]) {
  selection.value = rows
}

// ── 行操作 ──────────────────────────────────────────
function handleRowAction(cmd: string, row: AuditRow) {
  if (cmd === 'view') openView(row)
  else if (cmd === 'edit') openEdit(row)
  else if (cmd === 'approve') openApprove(row)
  else if (cmd === 'reject') openReject(row)
  else if (cmd === 'workflow') openWorkflow(row)
  else if (cmd === 'golden') openGolden(row)
}

// ── 查看（右侧页面内详情区，与「对话内容」同一交互）─────
const viewVisible = ref(false)
const viewLoading = ref(false)
const current = ref<AuditRow | null>(null)

/** 详情区副标题：类型 · 提交人 · 状态，一眼可见当前查看的是哪一条 */
const viewSubtitle = computed(() => {
  const row = current.value
  if (!row) return ''
  return [row.type_label || '—', row.username || '—', `知识入库：${knowledgeIntakeLabel(row)}`].join(' · ')
})

async function openView(row: AuditRow) {
  viewVisible.value = true
  viewLoading.value = true
  current.value = row
  indexLoadError.value = ''
  justConvertedSampleId.value = null
  try {
    const detail = await getReviewItem(row.id) as AuditRow
    current.value = detail
    void loadKnowledgeIndex(detail)
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '加载详情失败')
  } finally {
    viewLoading.value = false
  }
}

// ── 知识索引状态（M2）：内容入库 ≠ 可检索，索引状态以后端 /knowledge/{doc_id} 为准 ──
const indexLoading = ref(false)
const indexRetrying = ref(false)
const indexLoadError = ref('')

function mergeIndexFields(row: AuditRow | null | undefined, patch: KnowledgeIndexStatus) {
  if (!row) return
  Object.assign(row, patch)
}

async function loadKnowledgeIndex(row: AuditRow | null | undefined = current.value) {
  if (!row) return
  const docId = row.knowledge_doc_id
  if (docId === null || docId === undefined) return
  indexLoading.value = true
  try {
    const doc = await getKnowledgeIndex(docId)
    if (!doc) throw new Error('empty knowledge doc')
    const patch: KnowledgeIndexStatus = {
      index_state: doc.index_state ?? null,
      index_error: doc.index_error ?? null,
      index_attempts: doc.index_attempts,
      index_updated_at: doc.index_updated_at ?? null,
    }
    if (current.value?.id === row.id) mergeIndexFields(current.value, patch)
    const listed = items.value.find(r => r.id === row.id)
    if (listed) mergeIndexFields(listed, patch)
    indexLoadError.value = ''
  } catch (e: any) {
    // 读取失败不伪造索引状态，只给出「暂不可用」与原因
    if (current.value?.id === row.id) indexLoadError.value = apiErrorDetail(e, '索引状态读取失败')
  } finally {
    indexLoading.value = false
  }
}

async function retryCurrentIndex() {
  const row = current.value
  if (!row || row.knowledge_doc_id === null || row.knowledge_doc_id === undefined || indexRetrying.value) return
  indexRetrying.value = true
  try {
    const res: KnowledgeIndexRetryResponse = await retryKnowledgeIndex(row.knowledge_doc_id)
    const patch: KnowledgeIndexStatus = {
      index_state: res?.index_state ?? null,
      index_error: res?.index_error ?? null,
      index_attempts: res?.index_attempts,
      index_updated_at: res?.index_updated_at ?? null,
    }
    if (current.value?.id === row.id) mergeIndexFields(current.value, patch)
    const listed = items.value.find(r => r.id === row.id)
    if (listed) mergeIndexFields(listed, patch)
    if (res?.ok && res.index_state === 'indexed') {
      ElMessage.success('索引重试成功，文档已生效并可被检索')
    } else if (res?.index_state === 'failed') {
      ElMessage.error(`索引重试失败：${res.index_error || '未返回失败原因'}`)
    } else if (res && res.ok === false) {
      ElMessage.warning('索引重试未成功，请稍后再试')
    }
    await loadKnowledgeIndex(row)
  } catch (e: any) {
    indexLoadError.value = apiErrorDetail(e, '重试索引失败，请稍后再试')
    ElMessage.error(indexLoadError.value)
  } finally {
    indexRetrying.value = false
  }
}

/** 详情区关闭后清空，避免下次打开先闪上一份内容 */
function onViewClosed() {
  current.value = null
  viewLoading.value = false
  indexLoading.value = false
  indexLoadError.value = ''
  justConvertedSampleId.value = null
}

// ── 编辑 ───────────────────────────────────────────
const editVisible = ref(false)
const editForm = ref<any>(null)

function openEdit(row: ReviewItem) {
  editForm.value = {
    id: row.id,
    type_code: row.type_code || 'not_helpful',
    question: row.question || '',
    content: row.content || '',
  }
  editVisible.value = true
}

async function submitEdit() {
  if (!editForm.value) return
  saving.value = true
  try {
    const { id, ...rest } = editForm.value
    await updateReviewItem(id, rest)
    ElMessage.success('已保存')
    editVisible.value = false
    await fetchItems()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '保存失败')
  } finally {
    saving.value = false
  }
}

// ── 通过（知识库路径 + 格式校验） ────────────────────
const approveVisible = ref(false)
const approveForm = reactive({
  ids: [] as string[],
  doc_type: 'case',
  parent_id: null as number | null,
  path_label: '',
})
const checkResult = ref<ApprovalCheck | null>(null)
const pathTree = ref<KnowledgePathNode[]>([])
const pathMap = new Map<number, string>()

function flattenPaths(nodes: KnowledgePathNode[], prefix: string[] = []) {
  for (const node of nodes) {
    const trail = [...prefix, node.title]
    pathMap.set(node.id, trail.join(' / '))
    if (node.children?.length) flattenPaths(node.children, trail)
  }
}

async function loadPaths() {
  try {
    const res = await listKnowledgePaths()
    pathTree.value = res.tree || []
    pathMap.clear()
    flattenPaths(pathTree.value)
  } catch (e: any) {
    pathTree.value = []
    console.warn('[Audit] load knowledge paths failed:', e?.message || e)
  }
}

function onPathSelect(node: KnowledgePathNode) {
  approveForm.parent_id = node.id
  approveForm.path_label = pathMap.get(node.id) || node.title
  runCheck()
}

async function runCheck() {
  const id = approveForm.ids[0]
  if (!id || approveForm.ids.length > 1) {
    checkResult.value = null
    return
  }
  try {
    checkResult.value = await checkApproval(id, {
      parent_id: approveForm.parent_id,
      doc_type: approveForm.doc_type,
    })
  } catch (e: any) {
    checkResult.value = null
    console.warn('[Audit] check failed:', e?.message || e)
  }
}

async function openApprove(row: ReviewItem) {
  approveForm.ids = [row.id]
  approveForm.doc_type = row.doc_type || 'case'
  approveForm.parent_id = null
  approveForm.path_label = ''
  checkResult.value = null
  approveVisible.value = true
  await loadPaths()
  runCheck()
}

function openBatchApprove() {
  approveForm.ids = selection.value.map(r => r.id)
  approveForm.doc_type = 'case'
  approveForm.parent_id = null
  approveForm.path_label = ''
  checkResult.value = null
  approveVisible.value = true
  loadPaths()
}

async function submitApprove() {
  if (pathTree.value.length > 0 && approveForm.parent_id == null) {
    // 有文件夹时要求明确选择入库位置
    const anyFolder = pathTree.value.length > 0
    if (anyFolder) {
      ElMessage.warning('请选择知识库路径')
      return
    }
  }
  saving.value = true
  try {
    if (approveForm.ids.length > 1) {
      const res = await batchReviewItems('approve', {
        ids: approveForm.ids,
        parent_id: approveForm.parent_id,
        doc_type: approveForm.doc_type,
        path_label: approveForm.path_label || null,
      })
      if (res.ok) {
        ElMessage.success(`已通过 ${res.succeeded.length} 条`)
      } else {
        ElMessage.warning(`通过 ${res.succeeded.length} 条，${res.failed.length} 条未通过校验`)
      }
    } else {
      const res = await approveReviewItem(approveForm.ids[0], {
        parent_id: approveForm.parent_id,
        doc_type: approveForm.doc_type,
        path_label: approveForm.path_label || null,
      })
      if (res.ok) {
        // ok=true 只代表已通过且内容已写入知识库；只有 index_state==='indexed' 才可承诺可检索
        if (res.index_state === 'failed') {
          ElMessage.warning(`已通过，内容已入库，但索引失败：${res.index_error || '未返回失败原因'}。请在反馈详情中重试索引。`)
        } else if (res.index_state === 'pending') {
          ElMessage.success('已通过，内容已写入知识库，索引处理中（待索引）')
        } else if (res.index_state === 'indexed') {
          ElMessage.success('已通过，内容已写入知识库并已生效，可被检索')
        } else {
          ElMessage.success('已通过，内容已写入知识库')
        }
      }
    }
    approveVisible.value = false
    await fetchItems()
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    if (detail && typeof detail === 'object') {
      checkResult.value = detail
      ElMessage.error(detail.message || '内容格式不符合要求，不能通过')
    } else {
      ElMessage.error(detail || '操作失败')
    }
  } finally {
    saving.value = false
  }
}

// ── 驳回 ───────────────────────────────────────────
const rejectVisible = ref(false)
const rejectForm = reactive({ ids: [] as string[], reason: '' })

function openReject(row: ReviewItem) {
  rejectForm.ids = [row.id]
  rejectForm.reason = ''
  rejectVisible.value = true
}

function openBatchReject() {
  rejectForm.ids = selection.value.map(r => r.id)
  rejectForm.reason = ''
  rejectVisible.value = true
}

async function submitReject() {
  saving.value = true
  try {
    if (rejectForm.ids.length > 1) {
      await batchReviewItems('reject', { ids: rejectForm.ids, reason: rejectForm.reason || null })
      ElMessage.success('已驳回')
    } else {
      await rejectReviewItem(rejectForm.ids[0], rejectForm.reason || undefined)
      ElMessage.success('已驳回')
    }
    rejectVisible.value = false
    // 驳回是软状态变更（记录保留在列表，状态转「已驳回」）。
    // 若当前正处于「待审核」筛选下，切到「已驳回」视图以便立即看到结果；
    // 默认「全部状态」下记录本就不会消失，只刷新当前页。
    if (filters.status === 'pending') {
      filters.status = 'rejected'
      page.value = 1
    }
    await fetchItems()
    ElMessage.info('已驳回，记录保留在列表中（状态：已驳回）')
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '操作失败')
  } finally {
    saving.value = false
  }
}

// ── 处置（工作流） ──────────────────────────────────
const workflowVisible = ref(false)
const workflowSaving = ref(false)
const workflowError = ref('')
const workflowTarget = ref<AuditRow | null>(null)
const workflowForm = reactive<{
  process_status: ProcessStatus
  assigned_to: number | null | undefined
  resolution_type: string
  resolution_note: string
}>({
  process_status: 'open',
  assigned_to: null,
  resolution_type: '',
  resolution_note: '',
})

const workflowSubmitLabel = computed(() => (
  workflowForm.process_status === 'closed' ? '确认关闭' : '保存处置'
))

function openWorkflow(row: AuditRow) {
  workflowTarget.value = row
  workflowForm.process_status = (normalizeProcessKey(row.process_status) || 'open') as ProcessStatus
  workflowForm.assigned_to = row.assigned_to ?? null
  workflowForm.resolution_type = row.resolution_type || ''
  workflowForm.resolution_note = row.resolution_note || ''
  workflowError.value = ''
  workflowVisible.value = true
}

const GOLDEN_PATCH_KEYS: Array<keyof FeedbackLoopFields> = [
  'source', 'feedback_source', 'is_active', 'answer_version', 'model', 'process_status', 'assigned_to',
  'resolution_type', 'resolution_note', 'regression_evidence', 'golden_sample_id', 'resolved_at',
  'receipt_no', 'age_days', 'golden_sample_status',
]

function extractLoopPatch(source: Record<string, unknown> | null | undefined): Partial<AuditRow> {
  if (!source || typeof source !== 'object') return {}
  const out: Record<string, unknown> = {}
  for (const key of GOLDEN_PATCH_KEYS) {
    if (Object.prototype.hasOwnProperty.call(source, key) && source[key] !== undefined) {
      out[key] = source[key]
    }
  }
  return out as Partial<AuditRow>
}

/** 从工作流响应中提取最新反馈（可能包在 item / feedback 中，也可能直接返回反馈）。 */
function extractWorkflowFeedback(res: WorkflowResponse | null | undefined): Partial<AuditRow> {
  if (!res || typeof res !== 'object') return {}
  const anyRes = res as Record<string, any>
  if (anyRes.item && typeof anyRes.item === 'object') return extractLoopPatch(anyRes.item)
  if (anyRes.feedback && typeof anyRes.feedback === 'object') return extractLoopPatch(anyRes.feedback)
  if ('id' in anyRes || 'process_status' in anyRes) return extractLoopPatch(anyRes)
  return {}
}

function applyFeedbackPatch(id: string, patch: Partial<AuditRow>) {
  if (!patch || Object.keys(patch).length === 0) return
  for (const row of items.value) {
    if (row.id === id) Object.assign(row, patch)
  }
  if (current.value?.id === id) Object.assign(current.value, patch)
  if (workflowTarget.value?.id === id) Object.assign(workflowTarget.value, patch)
  if (goldenTarget.value?.id === id) Object.assign(goldenTarget.value, patch)
}

async function submitWorkflow() {
  if (workflowSaving.value || !workflowTarget.value) return
  const target = workflowTarget.value
  workflowError.value = ''

  const status = workflowForm.process_status
  if (!PROCESS_STATUS_KEYS.includes(status)) {
    workflowError.value = '请选择有效的处置状态'
    return
  }
  let assignedTo: number | null = null
  const rawAssignee = workflowForm.assigned_to
  if (rawAssignee !== null && rawAssignee !== undefined && String(rawAssignee) !== '') {
    const n = Number(rawAssignee)
    if (!Number.isInteger(n) || n <= 0) {
      workflowError.value = '负责人无效，请从下拉列表重新选择，或清空负责人'
      return
    }
    assignedTo = n
  }
  const note = workflowForm.resolution_note.trim()
  const resolutionType = workflowForm.resolution_type ? workflowForm.resolution_type.trim() || null : null
  const previousStatus = normalizeProcessKey(target.process_status)
  const previousResolutionType = target.resolution_type || null
  const hadNote = !!String(target.resolution_note || '').trim()
  const enteringClosed = status === 'closed' && previousStatus !== 'closed'

  if (status === 'ignored' && !note) {
    workflowError.value = '选择「暂不处理」时必须填写处置说明作为原因'
    return
  }
  if (status === 'closed' && !resolutionType) {
    workflowError.value = '关闭反馈必须选择有效的处置类型'
    return
  }
  if (status === 'closed' && resolutionType && !RESOLUTION_TYPE_OPTIONS.some(opt => opt.value === resolutionType)) {
    workflowError.value = '关闭反馈必须选择有效的处置类型'
    return
  }
  if (status === 'closed' && resolutionType && resolutionType !== 'regression_passed') {
    // 人工关闭：新进入 closed、改换处置类型或清空原有说明时，必须填写非空处置说明。
    const assertingManualClose = enteringClosed || resolutionType !== previousResolutionType || (hadNote && !note)
    if (assertingManualClose && !note) {
      workflowError.value = '人工关闭反馈必须填写处置说明'
      return
    }
  }

  const payload: WorkflowPayload = {
    process_status: status,
    assigned_to: assignedTo,
    resolution_type: resolutionType,
    resolution_note: note || null,
  }

  workflowSaving.value = true
  try {
    const res = await updateFeedbackWorkflow(target.id, payload)
    if (res && res.ok === false) {
      workflowError.value = res.detail || res.message || '保存处置失败'
      return
    }
    const patch: Partial<AuditRow> = {
      process_status: status,
      assigned_to: assignedTo,
      resolution_type: resolutionType,
      resolution_note: payload.resolution_note ?? null,
      ...extractWorkflowFeedback(res),
    }
    applyFeedbackPatch(target.id, patch)
    workflowVisible.value = false
    ElMessage.success(status === 'closed' ? '反馈已关闭，处置信息已保存' : '处置信息已保存')
    void loadClusters()
  } catch (e: any) {
    // 失败保留弹窗与已填写内容，显示后端 detail
    workflowError.value = apiErrorDetail(e, '保存处置失败，请重试')
    ElMessage.error(workflowError.value)
  } finally {
    workflowSaving.value = false
  }
}

// ── 转黄金样本 ──────────────────────────────────────
const goldenVisible = ref(false)
const goldenSaving = ref(false)
const goldenError = ref('')
const goldenTarget = ref<AuditRow | null>(null)
/** 刚由反馈转出的样本 id：用于在详情区给出「继续完善样本」直达按钮 */
const justConvertedSampleId = ref<number | null>(null)
const goldenForm = reactive({
  expected_answer: '',
  category: '',
  device_model: '',
})

function openGolden(row: AuditRow) {
  if (row.golden_sample_id) {
    ElMessage.info(`该反馈已关联黄金样本 #${row.golden_sample_id}`)
    return
  }
  if (!canConvertGolden(row)) {
    ElMessage.warning('仅有效的「无帮助」反馈可转黄金样本')
    return
  }
  goldenTarget.value = row
  goldenForm.expected_answer = ''
  goldenForm.category = ''
  goldenForm.device_model = ''
  goldenError.value = ''
  justConvertedSampleId.value = null
  goldenVisible.value = true
}

/** 反馈的数字 id（用于回跳 `/admin/audit?feedback_id=`）：优先 raw_id，其次解析 fb-<n>。 */
function rawFeedbackIdOf(row: Partial<AuditRow> | null | undefined): number | null {
  if (!row) return null
  const rawId = (row as Record<string, any>).raw_id
  if (typeof rawId === 'number' && Number.isFinite(rawId)) return rawId
  const match = /^fb-(\d+)$/i.exec(String(row.id ?? '').trim())
  return match ? Number(match[1]) : null
}

/** 跳转黄金集并带样本定位参数（sample_id 必需；feedback_id 供样本页展示来源与返回原反馈）。 */
function goCompleteSample(row: AuditRow | null | undefined) {
  if (!row || row.golden_sample_id === null || row.golden_sample_id === undefined) return
  const query: Record<string, string> = { sample_id: String(row.golden_sample_id) }
  const feedbackId = rawFeedbackIdOf(row)
  if (feedbackId !== null) query.feedback_id = String(feedbackId)
  void router?.push({ path: '/admin/quality', query })
}

async function submitGolden() {
  if (goldenSaving.value || !goldenTarget.value) return
  const target = goldenTarget.value
  goldenError.value = ''
  const payload: GoldenSamplePayload = {
    // 默认显式发送空串，绝不预填或复制 AI 的错误回答
    expected_answer: goldenForm.expected_answer.trim(),
  }
  const category = goldenForm.category.trim()
  const deviceModel = goldenForm.device_model.trim()
  if (category) payload.category = category
  if (deviceModel) payload.device_model = deviceModel

  goldenSaving.value = true
  try {
    const res: GoldenSampleConvertResponse = await createGoldenSampleFromFeedback(target.id, payload)
    if (res && res.ok === false) {
      goldenError.value = res.detail || res.message || '转黄金样本失败'
      return
    }
    const feedbackRaw = res?.feedback as Record<string, any> | undefined
    const sampleId = res?.sample?.id ?? feedbackRaw?.golden_sample_id
    if (sampleId === null || sampleId === undefined) {
      goldenError.value = res?.detail || res?.message || '接口未返回样本编号，请刷新后重试'
      return
    }
    const patch: Partial<AuditRow> = {
      ...extractLoopPatch(feedbackRaw),
      golden_sample_id: sampleId,
    }
    if (res?.sample?.status) patch.golden_sample_status = res.sample.status
    applyFeedbackPatch(target.id, patch)
    goldenVisible.value = false
    justConvertedSampleId.value = Number(sampleId)
    if (res?.created === false) {
      ElMessage.info(`该反馈已关联样本 #${sampleId}，未重复创建`)
    } else {
      const statusText = res?.sample?.status ? `（${sampleStatusLabel(res.sample.status)}）` : ''
      ElMessage.success(`已创建黄金样本 #${sampleId}${statusText}，可在黄金集中继续完善期望答案`)
    }
    void loadClusters()
  } catch (e: any) {
    // 失败保留弹窗与已填写内容，显示后端 detail
    goldenError.value = apiErrorDetail(e, '转黄金样本失败，请重试')
    ElMessage.error(goldenError.value)
  } finally {
    goldenSaving.value = false
  }
}

// ── 路由 query 定位：/admin/audit?feedback_id=<fb-id|数字 id|FB-收据号> ──
function firstQueryValue(raw: unknown): string {
  if (Array.isArray(raw)) return raw.length ? String(raw[0] ?? '') : ''
  return raw === null || raw === undefined ? '' : String(raw)
}

/** 统一为反馈项 id：纯数字补成 `fb-<n>`（后端 _parse_item_id 同时接受 fb-n / 数字 / 收据号）。 */
function normalizeFeedbackQueryId(raw: unknown): string {
  const text = firstQueryValue(raw).trim()
  if (!text) return ''
  return /^\d+$/.test(text) ? `fb-${text}` : text
}

async function locateFeedbackFromQuery(): Promise<boolean> {
  const itemId = normalizeFeedbackQueryId(route?.query?.feedback_id)
  if (!itemId) return false
  viewVisible.value = true
  viewLoading.value = true
  indexLoadError.value = ''
  justConvertedSampleId.value = null
  current.value = items.value.find(r => r.id === itemId) || null
  try {
    const detail = await getReviewItem(itemId) as AuditRow
    if (!detail) throw new Error('empty feedback detail')
    current.value = detail
    void loadKnowledgeIndex(detail)
    // 「返回原反馈」/feedback_id query 只打开详情（保持原状态），不预填关闭表单、不自动提交。
    return true
  } catch (e: any) {
    current.value = null
    viewVisible.value = false
    ElMessage.warning(apiErrorDetail(e, `未找到反馈 ${itemId}`))
    return false
  } finally {
    viewLoading.value = false
  }
}

watch(() => normalizeFeedbackQueryId(route?.query?.feedback_id), (next, prev) => {
  if (!next || next === prev) return
  void locateFeedbackFromQuery()
})

onMounted(() => {
  void fetchItems()
  void loadClusters()
  void locateFeedbackFromQuery()
})
</script>

<style scoped>
.feedback-view-switch {
  display: inline-flex;
  gap: 4px;
  padding: 3px;
  margin-bottom: 14px;
  border: 1px solid var(--chat-popup-border);
  border-radius: 8px;
  background: var(--chat-popup-bg);
}

.feedback-view-tab {
  border: 0;
  border-radius: 6px;
  padding: 6px 14px;
  font-size: 13px;
  color: var(--chat-source-muted);
  background: transparent;
  cursor: pointer;
}

.feedback-view-tab:hover {
  color: var(--chat-layout-text);
}

.feedback-view-tab.active {
  color: var(--chat-layout-text);
  background: var(--chat-sidebar-nav-hover);
  font-weight: 600;
}

.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.audit-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
  flex-wrap: wrap;
}

/* 分页：与「日志与任务」页面同一套右下角布局 */
.conv-pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}

.conv-pager .pager-total {
  margin-right: 12px;
  font-size: 13px;
  color: var(--chat-source-muted);
  line-height: 32px;
}

/* 与「运行监控」页脚快照时间保持一致 */
.foot {
  margin-top: 16px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.audit-table-wrap {
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  overflow: hidden;
  min-height: 200px;
}

.empty-hint {
  text-align: center;
  padding: 40px 0;
  color: var(--chat-copy-text);
  font-size: 14px;
}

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

.detail-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  font-size: 13px;
  color: var(--chat-popup-text);
  margin-bottom: 14px;
}

.detail-block {
  margin-bottom: 14px;
}

.detail-label {
  font-size: 12px;
  color: var(--chat-source-muted);
  margin-bottom: 6px;
}

.detail-text {
  font-size: 13px;
  line-height: 1.7;
  color: var(--chat-popup-text);
  white-space: pre-wrap;
}

.detail-pre {
  max-height: 40vh;
  overflow: auto;
  background: var(--chat-source-bg);
  border: 1px solid var(--chat-source-border);
  border-radius: 8px;
  padding: 12px;
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  margin: 0;
}

/* 「当时的回答」按 Markdown 渲染 —— 样式与对话界面回答一致，避免同一段内容
   在审核页和会话页呈现两套排版 */
.md-body {
  max-height: 46vh;
  overflow: auto;
  background: var(--chat-source-bg);
  border: 1px solid var(--chat-source-border);
  border-radius: 8px;
  padding: 14px 16px;
  font-size: 13px;
  line-height: 1.75;
  color: var(--chat-msg-text);
  word-break: break-word;
}

.md-body :deep(h1),
.md-body :deep(h2) {
  font-size: 17px;
  font-weight: 600;
  margin: 16px 0 8px;
  line-height: 1.4;
}

.md-body :deep(h1:first-child),
.md-body :deep(h2:first-child) {
  margin-top: 0;
}

.md-body :deep(h3) {
  font-size: 15px;
  font-weight: 600;
  margin: 14px 0 6px;
}

.md-body :deep(h4),
.md-body :deep(h5),
.md-body :deep(h6) {
  font-size: 14px;
  font-weight: 600;
  margin: 12px 0 6px;
}

.md-body :deep(p) {
  margin: 6px 0;
}

.md-body :deep(ul),
.md-body :deep(ol) {
  margin: 6px 0;
  padding-left: 22px;
}

.md-body :deep(li) {
  margin: 3px 0;
}

.md-body :deep(strong) {
  font-weight: 600;
}

.md-body :deep(em) {
  font-style: italic;
}

.md-body :deep(a) {
  color: var(--chat-source-link);
  text-decoration: none;
}

.md-body :deep(a:hover) {
  text-decoration: underline;
}

.md-body :deep(hr) {
  border: none;
  border-top: 1px solid var(--chat-msg-table-border);
  margin: 14px 0;
}

.md-body :deep(code) {
  background: var(--chat-msg-code-bg);
  padding: 2px 6px;
  border-radius: 4px;
  font-family: Consolas, Monaco, 'Courier New', monospace;
  font-size: 12px;
}

.md-body :deep(.code-block-wrapper) {
  margin: 10px 0;
  border-radius: 8px;
  overflow: hidden;
  border: 1px solid var(--chat-msg-pre-border);
  background: var(--chat-msg-pre-bg);
}

.md-body :deep(.code-block-header) {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 12px;
  background: rgba(255, 255, 255, 0.06);
  border-bottom: 1px solid var(--chat-msg-pre-border);
}

.md-body :deep(.code-block-lang) {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.4px;
  text-transform: uppercase;
  color: var(--chat-msg-pre-text);
  opacity: 0.7;
}

.md-body :deep(.code-block-copy) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
  cursor: pointer;
  color: var(--chat-msg-pre-text);
  opacity: 0.6;
  padding: 4px;
  border-radius: 4px;
  transition: opacity 0.15s, background 0.15s;
}

.md-body :deep(.code-block-copy:hover) {
  opacity: 1;
  background: rgba(255, 255, 255, 0.1);
}

.md-body :deep(.code-block-copy.copied) {
  color: #10b981;
  opacity: 1;
}

.md-body :deep(.code-block-wrapper pre) {
  margin: 0;
  padding: 14px 16px;
  overflow-x: auto;
  background: transparent;
  color: var(--chat-msg-pre-text);
}

.md-body :deep(.code-block-wrapper pre code) {
  background: transparent;
  padding: 0;
  border-radius: 0;
  font-size: 12.5px;
  line-height: 1.6;
  color: inherit;
}

.md-body :deep(.table-wrapper) {
  margin: 10px 0;
  overflow-x: auto;
  border: 1px solid var(--chat-msg-table-border);
  border-radius: 6px;
}

.md-body :deep(table) {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
}

.md-body :deep(thead) {
  background: var(--chat-msg-table-head-bg);
}

.md-body :deep(th) {
  padding: 8px 12px;
  text-align: left;
  font-weight: 600;
  color: var(--chat-msg-text);
  white-space: nowrap;
  border-bottom: 1px solid var(--chat-msg-table-border);
}

.md-body :deep(td) {
  padding: 7px 12px;
  border-bottom: 1px solid var(--chat-msg-table-border);
}

.md-body :deep(tr:last-child td) {
  border-bottom: none;
}

.md-body :deep(blockquote) {
  margin: 10px 0;
  padding: 4px 0 4px 12px;
  border-left: 3px solid var(--chat-msg-blockquote-border);
  color: var(--chat-msg-blockquote-text);
}

.md-body :deep(img.kb-image) {
  max-width: 100%;
  border-radius: 6px;
  margin: 8px 0;
}

.approve-hint {
  font-size: 12px;
  color: var(--chat-source-muted);
  margin-bottom: 12px;
  line-height: 1.7;
}

.path-picker {
  width: 100%;
  max-height: 220px;
  overflow: auto;
  padding: 8px;
  border: 1px solid var(--chat-popup-border);
  border-radius: 8px;
  background: var(--chat-source-bg);
}

.path-empty {
  font-size: 12px;
  color: var(--chat-source-muted);
  padding: 8px;
}

.path-label {
  font-size: 13px;
  color: var(--chat-popup-text);
}

.check-score {
  font-size: 13px;
  color: var(--chat-popup-text);
  margin-bottom: 6px;
}

.check-issues {
  max-height: 160px;
  overflow: auto;
}

.check-issue {
  font-size: 12px;
  line-height: 1.7;
}

.check-issue.error {
  color: var(--adm-draft-danger);
}

.check-issue.warn {
  color: var(--adm-draft-warn);
}

.check-block {
  margin-top: 8px;
  font-size: 12px;
  color: var(--adm-draft-danger);
  line-height: 1.7;
}

/* ── 反馈聚类与处置时效 ───────────────────────────── */
.feedback-ops {
  margin-bottom: 16px;
  padding: 14px 16px;
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 12px;
  color: var(--chat-popup-text);
}

.ops-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.ops-title {
  margin: 0 0 4px;
  font-size: 15px;
  font-weight: 600;
  color: var(--chat-popup-text);
}

.ops-desc {
  margin: 0;
  font-size: 12px;
  line-height: 1.65;
  color: var(--chat-source-muted);
}

.ops-controls {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.range-switch {
  display: inline-flex;
  border: 1px solid var(--chat-popup-border);
  border-radius: 8px;
  overflow: hidden;
  background: var(--chat-source-bg);
}

.range-btn {
  border: none;
  background: transparent;
  padding: 5px 10px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--chat-source-muted);
  cursor: pointer;
  transition: background 0.12s, color 0.12s;
}

.range-btn:hover:not(:disabled) {
  color: var(--chat-popup-text);
}

.range-btn.active {
  background: var(--el-color-primary, #2563eb);
  color: #fff;
  font-weight: 600;
}

.range-btn:disabled {
  opacity: 0.65;
  cursor: not-allowed;
}

.ops-loading {
  margin-top: 12px;
  padding: 16px 0;
  text-align: center;
  font-size: 12.5px;
  color: var(--chat-source-muted);
}

.ops-unavailable {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 12px;
  padding: 10px 12px;
  border: 1px dashed var(--adm-tone-yellow-bd);
  border-radius: 10px;
  background: var(--adm-tone-yellow-bg);
}

.ops-unavailable-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--chat-source-muted);
  min-width: 0;
}

.ops-unavailable-text strong {
  font-size: 13px;
  color: var(--chat-popup-text);
}

.ops-stale-warning {
  margin-top: 10px;
  padding: 6px 10px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--adm-tone-yellow-fg);
  background: var(--adm-tone-yellow-bg);
}

.ops-summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin-top: 12px;
}

.summary-card {
  min-width: 0;
  padding: 10px 12px;
  background: var(--chat-source-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
}

.summary-card.warn {
  border-left: 3px solid var(--adm-draft-warn);
}

.summary-card.danger {
  border-left: 3px solid var(--adm-draft-danger);
}

.summary-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--chat-source-muted);
  line-height: 1.5;
}

.summary-value {
  margin: 3px 0 5px;
  font-size: 24px;
  font-weight: 700;
  line-height: 1.2;
  color: var(--chat-popup-text);
  font-variant-numeric: tabular-nums;
}

.summary-card.warn .summary-value {
  color: var(--adm-draft-warn);
}

.summary-card.danger .summary-value {
  color: var(--adm-draft-danger);
}

.summary-note {
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--chat-source-muted);
}

.ops-body {
  display: grid;
  grid-template-columns: minmax(0, 1.3fr) minmax(280px, 1fr);
  gap: 12px;
  margin-top: 12px;
  align-items: start;
}

.ops-side {
  display: grid;
  gap: 12px;
  min-width: 0;
}

.ops-panel {
  min-width: 0;
  padding: 10px 12px;
  background: var(--chat-source-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
}

.ops-panel-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 4px 10px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}

.ops-panel-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--chat-popup-text);
}

.ops-panel-hint {
  font-size: 11.5px;
  line-height: 1.55;
  color: var(--chat-source-muted);
}

.ops-empty {
  padding: 12px 0;
  text-align: center;
  font-size: 12px;
  color: var(--chat-source-muted);
}

.cluster-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 330px;
  overflow-y: auto;
  padding-right: 2px;
}

.cluster-item {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  grid-template-areas:
    'name count'
    'bar bar'
    'metrics metrics';
  gap: 5px 8px;
  width: 100%;
  padding: 7px 9px;
  text-align: left;
  font: inherit;
  color: var(--chat-popup-text);
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 8px;
  cursor: pointer;
  transition: border-color 0.12s, background 0.12s;
}

.cluster-item:hover {
  border-color: var(--el-color-primary, #2563eb);
}

.cluster-item.active {
  border-color: var(--el-color-primary, #2563eb);
  box-shadow: inset 0 0 0 1px var(--el-color-primary, #2563eb);
  background: var(--chat-source-bg);
}

.cluster-name {
  grid-area: name;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--chat-popup-text);
}

.cluster-count {
  grid-area: count;
  font-size: 12px;
  font-weight: 700;
  color: var(--chat-popup-text);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.cluster-bar {
  grid-area: bar;
  display: block;
  height: 6px;
  border-radius: 999px;
  background: var(--chat-source-border);
  overflow: hidden;
}

.cluster-bar-fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--el-color-primary, #2563eb), var(--adm-tone-purple-fg));
  transition: width 0.2s;
}

.cluster-metrics {
  grid-area: metrics;
  display: flex;
  flex-wrap: wrap;
  gap: 2px 10px;
  font-size: 11.5px;
  line-height: 1.55;
  color: var(--chat-source-muted);
  font-variant-numeric: tabular-nums;
}

.cluster-extra {
  color: var(--chat-popup-text);
  opacity: 0.86;
}

.model-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.model-row {
  min-width: 0;
  padding-bottom: 6px;
  border-bottom: 1px dashed var(--chat-popup-border);
}

.model-row:last-child {
  padding-bottom: 0;
  border-bottom: none;
}

.model-name {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--chat-popup-text);
  overflow-wrap: anywhere;
  line-height: 1.5;
}

.model-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 10px;
  margin-top: 2px;
  font-size: 11.5px;
  line-height: 1.55;
  color: var(--chat-source-muted);
  font-variant-numeric: tabular-nums;
}

.model-metrics b {
  font-weight: 600;
  color: var(--chat-popup-text);
}

.process-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}

.process-dist-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 8px;
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 8px;
  font-size: 12px;
}

.process-dist-count {
  font-weight: 700;
  color: var(--chat-popup-text);
  font-variant-numeric: tabular-nums;
}

.process-badge {
  display: inline-flex;
  align-items: center;
  width: fit-content;
  padding: 1px 7px;
  border: 1px solid transparent;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 500;
  line-height: 1.6;
  white-space: nowrap;
}

.tone-purple {
  color: var(--adm-tone-purple-fg);
  background: var(--adm-tone-purple-bg);
  border-color: var(--adm-tone-purple-bd);
}

.tone-yellow {
  color: var(--adm-tone-yellow-fg);
  background: var(--adm-tone-yellow-bg);
  border-color: var(--adm-tone-yellow-bd);
}

.tone-green {
  color: var(--adm-tone-green-fg);
  background: var(--adm-tone-green-bg);
  border-color: var(--adm-tone-green-bd);
}

.tone-gray {
  color: var(--adm-tone-gray-fg);
  background: var(--adm-tone-gray-bg);
  border-color: var(--adm-tone-gray-bd);
}

.aging-panel {
  margin-top: 12px;
}

.aging-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.aging-item {
  min-width: 0;
  padding: 7px 10px;
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 8px;
}

.aging-item.overdue {
  border-color: var(--adm-tone-yellow-bd);
}

.aging-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 6px;
}

.aging-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--chat-popup-text);
}

.aging-count {
  font-size: 12px;
  font-weight: 700;
  white-space: nowrap;
  color: var(--chat-popup-text);
  font-variant-numeric: tabular-nums;
}

.aging-item.overdue .aging-count {
  color: var(--adm-tone-yellow-fg);
}

.aging-bar {
  display: block;
  height: 6px;
  border-radius: 999px;
  background: var(--chat-source-border);
  overflow: hidden;
}

.aging-fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--adm-tone-purple-fg);
  transition: width 0.2s;
}

.aging-item.overdue .aging-fill {
  background: var(--adm-draft-warn);
}

/* ── 表格状态 / 证据链 ─────────────────────────────── */
.status-stack {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.evidence-cell {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--chat-popup-text);
}

.ev-line {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 3px 4px;
  min-width: 0;
}

.ev-k {
  flex-shrink: 0;
  font-size: 11px;
  color: var(--chat-source-muted);
}

.ev-v {
  min-width: 0;
  overflow-wrap: anywhere;
  color: var(--chat-popup-text);
}

.ev-sep {
  color: var(--chat-source-muted);
  opacity: 0.75;
}

.ev-golden {
  color: var(--adm-tone-green-fg);
  font-weight: 600;
  white-space: nowrap;
}

/* ── 详情抽屉内证据链与处置入口 ───────────────────── */
.detail-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.linked-sample {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border: 1px solid var(--adm-tone-green-bd);
  border-radius: 999px;
  background: var(--adm-tone-green-bg);
  color: var(--adm-tone-green-fg);
  font-size: 12px;
  font-weight: 500;
  line-height: 1.6;
}

.inactive-note {
  font-size: 12px;
  color: var(--adm-draft-warn);
}

.evidence-block {
  padding: 10px 12px;
  background: var(--chat-source-bg);
  border: 1px solid var(--chat-source-border);
  border-radius: 8px;
  margin-bottom: 14px;
}

.evidence-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 14px;
}

.evidence-item {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.evidence-key {
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--chat-source-muted);
}

.evidence-val {
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--chat-popup-text);
  overflow-wrap: anywhere;
}

.evidence-mono {
  font-family: ui-monospace, SFMono-Regular, Consolas, 'Liberation Mono', monospace;
  font-size: 12px;
}

.resolution-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 6px;
}

.resolution-row:last-child {
  margin-bottom: 0;
}

.resolution-row .evidence-key {
  flex: 0 0 64px;
  font-size: 12px;
  color: var(--chat-source-muted);
}

.resolution-row .detail-text {
  min-width: 0;
  flex: 1;
  overflow-wrap: anywhere;
}

/* ── 处置 / 转黄金样本弹窗 ────────────────────────── */
.workflow-question,
.golden-question {
  width: 100%;
  max-height: 110px;
  overflow: auto;
  padding: 8px 10px;
  background: var(--chat-source-bg);
  border: 1px solid var(--chat-source-border);
  border-radius: 8px;
  font-size: 13px;
  line-height: 1.65;
  color: var(--chat-popup-text);
  white-space: pre-wrap;
  word-break: break-word;
}

.golden-info {
  margin-bottom: 14px;
  padding: 9px 12px;
  background: var(--chat-source-bg);
  border: 1px solid var(--chat-source-border);
  border-radius: 8px;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--chat-popup-text);
}

.field-hint {
  width: 100%;
  margin-top: 4px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--chat-source-muted);
}

.warn-text {
  color: var(--adm-draft-warn);
}

.dialog-error {
  margin-top: 4px;
  padding: 8px 10px;
  border: 1px solid var(--adm-draft-danger);
  border-radius: 8px;
  background: var(--adm-tone-red-bg);
  color: var(--adm-draft-danger);
  font-size: 12.5px;
  line-height: 1.6;
  word-break: break-word;
}

@media (max-width: 1100px) {
  .ops-body {
    grid-template-columns: 1fr;
  }

  .ops-side {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 768px) {
  .feedback-ops {
    padding: 12px;
  }

  .ops-summary {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .ops-side {
    grid-template-columns: 1fr;
  }

  .aging-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .evidence-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 480px) {
  .ops-summary {
    grid-template-columns: 1fr;
  }
}

/* P1：状态独立说明、黄金样本下一步与索引状态 */
.status-independence-hint {
  margin: 8px 0 10px;
  padding: 8px 10px;
  border-left: 3px solid #409eff;
  border-radius: 4px;
  background: #ecf5ff;
  color: #337ecc;
  font-size: 12px;
  line-height: 1.6;
}

.golden-next-steps {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin: 0 0 12px;
  padding: 10px 12px;
  border: 1px solid #b3e19d;
  border-radius: 6px;
  background: #f0f9eb;
  color: #3c7a25;
  font-size: 13px;
  line-height: 1.6;
}

.index-status-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
}

.index-status-block .warn-text {
  color: #b88230;
}
</style>

<style>
:root {
  --adm-draft-danger: #dc2626;
  --adm-draft-warn: #d97706;
  --adm-tone-purple-fg: #6d28d9;
  --adm-tone-purple-bg: rgba(139, 92, 246, 0.13);
  --adm-tone-purple-bd: rgba(139, 92, 246, 0.35);
  --adm-tone-yellow-fg: #b45309;
  --adm-tone-yellow-bg: rgba(245, 158, 11, 0.14);
  --adm-tone-yellow-bd: rgba(217, 119, 6, 0.38);
  --adm-tone-green-fg: #047857;
  --adm-tone-green-bg: rgba(16, 185, 129, 0.14);
  --adm-tone-green-bd: rgba(5, 150, 105, 0.35);
  --adm-tone-gray-fg: #475569;
  --adm-tone-gray-bg: rgba(148, 163, 184, 0.16);
  --adm-tone-gray-bd: rgba(100, 116, 139, 0.32);
  --adm-tone-red-bg: rgba(220, 38, 38, 0.08);
}

[data-theme='dark'] {
  --adm-draft-danger: #f87171;
  --adm-draft-warn: #fbbf24;
  --adm-tone-purple-fg: #c4b5fd;
  --adm-tone-purple-bg: rgba(139, 92, 246, 0.22);
  --adm-tone-purple-bd: rgba(167, 139, 250, 0.45);
  --adm-tone-yellow-fg: #fcd34d;
  --adm-tone-yellow-bg: rgba(245, 158, 11, 0.18);
  --adm-tone-yellow-bd: rgba(251, 191, 36, 0.42);
  --adm-tone-green-fg: #6ee7b7;
  --adm-tone-green-bg: rgba(16, 185, 129, 0.18);
  --adm-tone-green-bd: rgba(52, 211, 153, 0.42);
  --adm-tone-gray-fg: #cbd5e1;
  --adm-tone-gray-bg: rgba(148, 163, 184, 0.18);
  --adm-tone-gray-bd: rgba(148, 163, 184, 0.4);
  --adm-tone-red-bg: rgba(248, 113, 113, 0.12);
}
</style>
