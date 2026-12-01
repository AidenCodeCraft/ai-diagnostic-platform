<template>
  <div class="admin-page pipeline-page">
    <div class="page-head">
      <h2 class="page-title">运行监控</h2>
      <div class="head-actions">
        <el-select v-model="windowHours" size="small" style="width: 120px" @change="load">
          <el-option :value="24" label="近 24 小时" />
          <el-option :value="72" label="近 3 天" />
          <el-option :value="168" label="近 7 天" />
          <el-option :value="720" label="近 30 天" />
          <el-option :value="0" label="全部" />
        </el-select>
        <el-button size="small" @click="load">刷新</el-button>
      </div>
    </div>

    <p class="page-hint">
      本页只读数据库与进程状态，不访问消息队列——队列故障时本页仍应可打开。
      「估算费用」按高峰单价计算（宁高估不低估），真实账单以服务商为准。
      Token 统计来自本服务记账（`token_usage` 表），服务商未返回用量时按字符数估算并单独标注。
    </p>

    <!-- 全局异常汇总：需要人立刻处理的问题集中在这里，避免在卡片里翻找 -->
    <div v-if="alerts.length" class="alert-stack">
      <div v-for="alert in alerts" :key="alert.text" class="alert-line" :class="`level-${alert.level}`">
        <span class="alert-dot" />
        <span class="alert-text">{{ alert.text }}</span>
        <el-button v-if="alert.action" link size="small" @click="alert.action.run()">
          {{ alert.action.label }}
        </el-button>
      </div>
    </div>

    <div class="cards">
      <!-- ============================ 预处理链 ============================ -->
      <el-card shadow="never" class="card">
        <template #header>
          <div class="card-head">
            <span>预处理链</span>
            <el-tag size="small" :type="health?.ingest?.healthy ? 'success' : 'danger'">
              {{ health?.ingest?.healthy ? '正常' : '有失败任务' }}
            </el-tag>
          </div>
        </template>

        <div class="metrics">
          <div class="metric"><span class="k">任务总数</span><span class="v">{{ health?.ingest?.total ?? '—' }}</span></div>
          <div class="metric">
            <span class="k">运行最久</span>
            <span class="v" :class="runningLevel">
              {{ formatSeconds(health?.ingest?.running_oldest_seconds) }}
            </span>
          </div>
          <div class="metric">
            <span class="k">失败任务</span>
            <span class="v" :class="failedCountLevel">{{ health?.ingest?.failed_total ?? failedTasks.length }}</span>
          </div>
        </div>

        <!-- 状态构成条：一眼看出积压在哪一类状态 -->
        <div v-if="statusSlices.length" class="stack-wrap">
          <div class="stack">
            <div
              v-for="slice in statusSlices"
              :key="slice.status"
              class="stack-seg"
              :class="`seg-${slice.status}`"
              :style="{ width: stackWidth(slice.share) }"
              :title="`${slice.label} ${slice.count}`"
            />
          </div>
          <div class="stack-legend">
            <span v-for="slice in statusSlices" :key="slice.status" class="legend-item">
              <i class="legend-dot" :class="`seg-${slice.status}`" />{{ slice.label }}
              <b>{{ slice.count }}</b>
            </span>
          </div>
        </div>

        <el-table
          :data="stageRows"
          size="small"
          stripe
          :row-class-name="stageRowClass"
          class="stage-table"
        >
          <el-table-column prop="label" label="阶段" width="100" />
          <el-table-column prop="succeeded" label="成功" width="70" />
          <el-table-column prop="failed" label="失败" width="70" />
          <el-table-column prop="running" label="运行中" width="80" />
          <el-table-column label="失败率" width="90">
            <template #default="{ row }">
              <span :class="rateLevel(row.failure_rate, 0.2)">{{ formatRate(row.failure_rate) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="平均耗时" width="100">
            <template #default="{ row }">{{ formatSeconds(row.avg_duration_seconds) }}</template>
          </el-table-column>
          <el-table-column label="P95 耗时" width="100">
            <template #default="{ row }">{{ formatSeconds(row.p95_duration_seconds) }}</template>
          </el-table-column>
        </el-table>
        <div v-if="!stageRows.length" class="empty-hint">此时间窗内没有预处理任务。</div>

        <!-- 失败任务下钻：带日志文件名、阶段、尝试次数与重试入口 -->
        <div v-if="failedTasks.length" class="sub-block">
          <div class="sub-head">
            <span class="sub-title level-danger-text">失败任务</span>
            <span class="sub-meta">
              共 {{ failedTotal }} 条<template v-if="failedTruncated">，仅展示最近 {{ failedTasks.length }} 条</template>
            </span>
            <el-button v-if="failedTruncated" link size="small" @click="openFailedDrill">
              查看全部
            </el-button>
          </div>
          <div
            v-for="task in failedTasks"
            :key="task.task_id"
            class="failed-item"
          >
            <div class="failed-main">
              <code class="failed-task">{{ task.task_id }}</code>
              <span v-if="task.stage_label" class="pill pill-neutral">{{ task.stage_label }}</span>
              <span
                v-if="task.attempts"
                class="pill"
                :class="attemptsClass(task.attempts, task.max_attempts)"
              >尝试 {{ task.attempts }}/{{ task.max_attempts ?? 3 }}</span>
              <span v-if="task.log_filename" class="failed-file" :title="task.log_filename">
                {{ task.log_filename }}
              </span>
            </div>
            <div class="failed-error">{{ task.error || '无错误信息' }}</div>
            <div v-if="task.log_id" class="failed-actions">
              <el-button link size="small" @click="retryIngest(task.log_id)">
                重试此日志
              </el-button>
            </div>
          </div>
        </div>

        <!-- 失败趋势：只有按时间看才能区分「偶发」和「正在恶化」 -->
        <div v-if="ingestTrend.length" class="sub-block">
          <div class="sub-head"><span class="sub-title">失败趋势（{{ granularityLabel(health?.ingest?.trend_granularity) }}）</span></div>
          <div class="trend">
            <div
              v-for="point in ingestTrend"
              :key="point.bucket"
              class="trend-col"
              :title="`${point.bucket} 共 ${point.total} 个任务，失败 ${point.failed} 个`"
            >
              <div class="trend-bar" :class="{ 'bar-danger': point.failed > 0 }" :style="{ height: trendHeight(point.failed, ingestTrendMax) }" />
              <span class="trend-label">{{ point.bucket }}</span>
            </div>
          </div>
        </div>
      </el-card>

      <!-- ============================ 检索质量 ============================ -->
      <el-card shadow="never" class="card">
        <template #header>
          <div class="card-head">
            <span>检索质量</span>
            <el-tag v-if="health?.retrieval?.sampled" size="small" type="info">已采样</el-tag>
          </div>
        </template>

        <div class="metrics">
          <div class="metric"><span class="k">提问数</span><span class="v">{{ health?.retrieval?.count ?? '—' }}</span></div>
          <div class="metric">
            <span class="k">零命中率</span>
            <span class="v" :class="zeroHitLevel">{{ formatRate(health?.retrieval?.zero_hit_rate) }}</span>
          </div>
          <div class="metric">
            <span class="k">未有效回答率</span>
            <span class="v" :class="rateLevel(health?.retrieval?.ineffective_rate, 0.3)">
              {{ formatRate(health?.retrieval?.ineffective_rate) }}
            </span>
          </div>
          <div class="metric"><span class="k">P50</span><span class="v">{{ health?.retrieval?.latency_ms?.p50 ?? '—' }} ms</span></div>
          <div class="metric"><span class="k">P95</span><span class="v">{{ health?.retrieval?.latency_ms?.p95 ?? '—' }} ms</span></div>
          <div class="metric"><span class="k">P99</span><span class="v">{{ health?.retrieval?.latency_ms?.p99 ?? '—' }} ms</span></div>
          <div class="metric"><span class="k">最大值</span><span class="v">{{ health?.retrieval?.latency_ms?.max ?? '—' }} ms</span></div>
        </div>

        <p v-if="health?.retrieval?.sampled" class="inline-note level-warn-text">
          提问数已达采样上限 {{ health?.retrieval?.sample_limit }} 条，以上比率基于最近 {{ health?.retrieval?.sample_limit }} 条样本，
          不是该时间窗的完整总量。
        </p>

        <el-table :data="conclusionRows" size="small" stripe :row-class-name="conclusionRowClass">
          <el-table-column prop="label" label="结论分支" />
          <el-table-column prop="count" label="次数" width="80" />
          <el-table-column label="占比" width="90">
            <template #default="{ row }">{{ formatRate(row.share) }}</template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <span v-if="row.ineffective" class="pill pill-danger">未有效</span>
              <span v-else class="pill pill-ok">有效</span>
            </template>
          </el-table-column>
        </el-table>
        <div v-if="!conclusionRows.length" class="empty-hint">此时间窗内没有检索记录。</div>

        <!-- 耗时构成：定位慢在槽位、检索还是日志定位 -->
        <div v-if="timingRows.length" class="sub-block">
          <div class="sub-head"><span class="sub-title">耗时构成（平均）</span></div>
          <div class="timing-grid">
            <div v-for="item in timingRows" :key="item.key" class="timing-cell">
              <span class="k">{{ item.label }}</span>
              <span class="v">{{ item.value }} ms</span>
            </div>
          </div>
        </div>

        <!-- 零命中样本：直接给出可读的问题原文，点开看完整列表 -->
        <div v-if="zeroHitSamples.length" class="sub-block">
          <div class="sub-head">
            <span class="sub-title level-warn-text">零命中提问</span>
            <el-button link size="small" @click="openQuestionDrill('zero_hit', '零命中提问')">
              查看全部
            </el-button>
          </div>
          <div v-for="sample in zeroHitSamples" :key="sample.id" class="sample-item">
            <span class="sample-q">{{ sample.question }}</span>
          </div>
        </div>

        <div v-if="retrievalTrend.length" class="sub-block">
          <div class="sub-head"><span class="sub-title">零命中趋势（{{ granularityLabel(health?.retrieval?.trend_granularity) }}）</span></div>
          <div class="trend">
            <div
              v-for="point in retrievalTrend"
              :key="point.bucket"
              class="trend-col"
              :title="`${point.bucket} 提问 ${point.count} 次，零命中 ${point.zero_hits} 次`"
            >
              <div
                class="trend-bar"
                :class="{ 'bar-warn': (point.zero_hit_rate || 0) >= 0.2, 'bar-danger': (point.zero_hit_rate || 0) >= 0.35 }"
                :style="{ height: trendHeight((point.zero_hit_rate || 0) * 100, 100) }"
              />
              <span class="trend-label">{{ point.bucket }}</span>
            </div>
          </div>
        </div>
      </el-card>

      <!-- ============================ 截图识别成本 ============================ -->
      <el-card shadow="never" class="card">
        <template #header>
          <div class="card-head">
            <span>截图识别成本</span>
            <el-tag v-if="imageFailed" size="small" type="danger">有失败图片</el-tag>
          </div>
        </template>

        <div class="metrics">
          <div class="metric"><span class="k">图片数</span><span class="v">{{ health?.image_cost?.images ?? '—' }}</span></div>
          <div class="metric"><span class="k">OCR 页数</span><span class="v">{{ health?.image_cost?.ocr_pages ?? '—' }}</span></div>
          <div class="metric">
            <span class="k">视觉 tokens</span>
            <span class="v">{{ (health?.image_cost?.vision_input_tokens ?? 0) + (health?.image_cost?.vision_output_tokens ?? 0) }}</span>
          </div>
          <div class="metric highlight">
            <span class="k">估算费用</span>
            <span class="v">¥{{ (health?.image_cost?.estimated_cost_yuan ?? 0).toFixed(4) }}</span>
          </div>
          <div class="metric">
            <span class="k">成功率</span>
            <span class="v" :class="imageSuccessLevel">{{ formatRate(health?.image_cost?.success_rate) }}</span>
          </div>
          <div class="metric">
            <span class="k">平均每张</span>
            <span class="v">¥{{ (health?.image_cost?.avg_cost_yuan ?? 0).toFixed(6) }}</span>
          </div>
        </div>

        <!-- 输入/输出单价 1:4，必须拆开看，否则成本结构被合计抹平 -->
        <div class="split-row">
          <span class="split-item">
            <span class="k">输入 tokens</span>
            <b>{{ formatNumber(health?.image_cost?.vision_input_tokens) }}</b>
          </span>
          <span class="split-item">
            <span class="k">输出 tokens</span>
            <b>{{ formatNumber(health?.image_cost?.vision_output_tokens) }}</b>
          </span>
          <span class="split-item">
            <span class="k">缓存复用</span>
            <b>{{ health?.image_cost?.cached_reuses ?? 0 }} 张（{{ formatRate(health?.image_cost?.cache_reuse_rate) }}）</b>
          </span>
        </div>

        <p v-if="imageFailed" class="inline-note level-danger-text">
          {{ health?.image_cost?.failed_images }} 张图片识别失败，这些不会产生有效内容但仍可能已计费，请核对。
        </p>

        <el-table :data="pathRows" size="small" stripe>
          <el-table-column prop="label" label="识别路径" />
          <el-table-column prop="count" label="数量" width="70" />
          <el-table-column label="平均 token" width="100">
            <template #default="{ row }">{{ formatNumber(row.avg_tokens) }}</template>
          </el-table-column>
          <el-table-column label="费用" width="90">
            <template #default="{ row }">¥{{ (row.cost_yuan ?? 0).toFixed(4) }}</template>
          </el-table-column>
          <el-table-column label="费用占比" width="90">
            <template #default="{ row }">{{ formatRate(row.cost_share) }}</template>
          </el-table-column>
          <el-table-column prop="path" label="原始值" width="110" />
        </el-table>
        <div v-if="!pathRows.length" class="empty-hint">此时间窗内没有截图识别记录。</div>

        <div v-if="imageAccounts.length" class="sub-block">
          <div class="sub-head"><span class="sub-title">账号维度成本</span></div>
          <el-table :data="imageAccounts" size="small">
            <el-table-column prop="username" label="账号" />
            <el-table-column prop="images" label="图片数" width="90" />
            <el-table-column label="tokens" width="110">
              <template #default="{ row }">{{ formatNumber(row.tokens) }}</template>
            </el-table-column>
            <el-table-column label="费用" width="100">
              <template #default="{ row }">¥{{ (row.cost_yuan ?? 0).toFixed(4) }}</template>
            </el-table-column>
          </el-table>
        </div>

        <div v-if="imageDailyTrend.length" class="sub-block">
          <div class="sub-head"><span class="sub-title">每日费用（{{ granularityLabel(health?.image_cost?.trend_granularity) }}）</span></div>
          <div class="trend">
            <div
              v-for="point in imageDailyTrend"
              :key="point.bucket"
              class="trend-col"
              :title="`${point.bucket} ${point.images} 张，¥${(point.cost_yuan || 0).toFixed(4)}`"
            >
              <div class="trend-bar bar-cost" :style="{ height: trendHeight(point.cost_yuan, imageDailyMax) }" />
              <span class="trend-label">{{ point.bucket }}</span>
            </div>
          </div>
        </div>

        <p class="unit-price">
          单价：OCR ¥{{ (health?.image_cost?.unit_prices?.ocr_per_page ?? 0).toFixed(4) }}/页 ·
          视觉输入 ¥{{ ((health?.image_cost?.unit_prices?.vision_input_per_token ?? 0) * 1_000_000).toFixed(2) }}/百万 token ·
          视觉输出 ¥{{ ((health?.image_cost?.unit_prices?.vision_output_per_token ?? 0) * 1_000_000).toFixed(2) }}/百万 token
        </p>
      </el-card>
    </div>

    <!-- 下钻面板：失败任务完整列表 / 提问样本 -->
    <el-card v-if="drill.open" shadow="never" class="drill-card">
      <template #header>
        <div class="card-head">
          <span>{{ drill.title }}</span>
          <el-button link size="small" @click="closeDrill">关闭</el-button>
        </div>
      </template>
      <p class="sub-meta">共 {{ drill.total }} 条 · 第 {{ drill.page }} 页</p>
      <el-table :data="drill.items" size="small" stripe>
        <el-table-column
          v-for="column in drillColumns"
          :key="column.prop"
          :prop="column.prop"
          :label="column.label"
          :width="column.width"
        />
      </el-table>
      <div class="drill-pager">
        <el-button size="small" :disabled="drill.page <= 1" @click="gotoDrillPage(drill.page - 1)">上一页</el-button>
        <el-button
          size="small"
          :disabled="drill.page * drill.pageSize >= drill.total"
          @click="gotoDrillPage(drill.page + 1)"
        >下一页</el-button>
      </div>
    </el-card>

    <!-- ============================ Token 消耗统计 ============================ -->
    <el-card shadow="never" class="token-card">
      <template #header>
        <div class="card-head">
          <span>Token 消耗统计</span>
          <span class="card-sub">
            {{ tokenWindowLabel }} · {{ tokenSummary?.calls ?? 0 }} 次调用
            <template v-if="tokenSummary?.estimated_calls">
              （其中 {{ tokenSummary.estimated_calls }} 次为估算）
            </template>
          </span>
        </div>
      </template>

      <p v-if="estimatedAlert" class="inline-note level-warn-text">{{ estimatedAlert }}</p>

      <div class="metrics">
        <div class="metric"><span class="k">总 tokens</span><span class="v">{{ formatNumber(tokenSummary?.total_tokens) }}</span></div>
        <div class="metric"><span class="k">输入 tokens</span><span class="v">{{ formatNumber(tokenSummary?.prompt_tokens) }}</span></div>
        <div class="metric"><span class="k">输出 tokens</span><span class="v">{{ formatNumber(tokenSummary?.completion_tokens) }}</span></div>
        <div class="metric"><span class="k">缓存命中 tokens</span><span class="v">{{ formatNumber(tokenSummary?.cached_tokens) }}</span></div>
        <div class="metric">
          <span class="k">缓存命中率</span>
          <span class="v">{{ formatRate(tokenSummary?.cache_hit_rate) }}</span>
        </div>
        <div class="metric highlight">
          <span class="k">估算费用</span>
          <span class="v">¥{{ (tokenSummary?.estimated_cost_yuan ?? 0).toFixed(4) }}</span>
        </div>
        <div class="metric">
          <span class="k">平均每次</span>
          <span class="v">¥{{ (tokenSummary?.avg_cost_yuan ?? 0).toFixed(6) }}</span>
        </div>
        <div class="metric">
          <span class="k">账号数</span>
          <span class="v">{{ tokenSummary?.account_total ?? tokenSummary?.accounts?.length ?? 0 }}</span>
        </div>
      </div>

      <p v-if="tokenSummary?.account_truncated" class="inline-note level-warn-text">
        账号共 {{ tokenSummary?.account_total }} 个，下表只显示消耗最高的 {{ tokenSummary?.account_limit }} 个。
      </p>

      <div class="section-title">账号维度消耗（点击展开该账号的消耗位置分布）</div>
      <el-table
        :data="accountRows"
        size="small"
        stripe
        row-key="rowKey"
        :expand-row-keys="expandedAccounts"
        :row-class-name="accountRowClass"
        @row-click="toggleAccount"
      >
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="expand-inner">
              <div v-if="!row.scenes?.length" class="empty-hint">该账号在此时间窗内没有可归类的消耗记录。</div>
              <el-table v-else :data="row.scenes" size="small">
                <el-table-column prop="label" label="消耗位置" />
                <el-table-column label="tokens" width="120">
                  <template #default="{ row: scene }">{{ formatNumber(scene.tokens) }}</template>
                </el-table-column>
                <el-table-column prop="calls" label="调用次数" width="100" />
                <el-table-column label="费用" width="100">
                  <template #default="{ row: scene }">¥{{ (scene.cost_yuan ?? 0).toFixed(6) }}</template>
                </el-table-column>
                <el-table-column label="占比" width="110">
                  <template #default="{ row: scene }">{{ formatShare(scene.tokens, row.tokens) }}</template>
                </el-table-column>
              </el-table>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="username" label="账号" min-width="160" />
        <el-table-column prop="tokens" label="消耗总量" width="140">
          <template #default="{ row }">{{ formatNumber(row.tokens) }}</template>
        </el-table-column>
        <el-table-column prop="calls" label="调用次数" width="110" />
        <el-table-column label="费用" width="110">
          <template #default="{ row }">¥{{ (row.cost_yuan ?? 0).toFixed(6) }}</template>
        </el-table-column>
        <el-table-column label="占比" width="110">
          <template #default="{ row }">{{ formatShare(row.tokens, tokenSummary?.total_tokens) }}</template>
        </el-table-column>
      </el-table>
      <div v-if="!accountRows.length" class="empty-hint">此时间窗内暂无 token 记账数据。</div>

      <div class="section-title">全平台消耗位置分布</div>
      <el-table :data="sceneRows" size="small" stripe>
        <el-table-column prop="label" label="消耗位置" />
        <el-table-column prop="tokens" label="tokens" width="140">
          <template #default="{ row }">{{ formatNumber(row.tokens) }}</template>
        </el-table-column>
        <el-table-column prop="calls" label="调用次数" width="110" />
        <el-table-column label="费用" width="110">
          <template #default="{ row }">¥{{ (row.cost_yuan ?? 0).toFixed(6) }}</template>
        </el-table-column>
        <el-table-column label="占比" width="110">
          <template #default="{ row }">{{ formatShare(row.tokens, tokenSummary?.total_tokens) }}</template>
        </el-table-column>
      </el-table>
      <div v-if="!sceneRows.length" class="empty-hint">此时间窗内暂无 token 记账数据。</div>

      <div v-if="providerRows.length" class="sub-block">
        <div class="sub-head"><span class="sub-title">供应商分布</span></div>
        <el-table :data="providerRows" size="small">
          <el-table-column prop="provider_label" label="供应商" />
          <el-table-column prop="provider" label="原始值" width="170" />
          <el-table-column label="tokens" width="130">
            <template #default="{ row }">{{ formatNumber(row.tokens) }}</template>
          </el-table-column>
          <el-table-column prop="calls" label="调用次数" width="110" />
          <el-table-column label="占比" width="110">
            <template #default="{ row }">{{ formatRate(row.share) }}</template>
          </el-table-column>
        </el-table>
      </div>

      <div v-if="sessionRows.length" class="sub-block">
        <div class="sub-head">
          <span class="sub-title">消耗最高的会话 Top {{ tokenSummary?.session_limit ?? sessionRows.length }}</span>
        </div>
        <el-table :data="sessionRows" size="small">
          <el-table-column label="会话 ID" width="140">
            <template #default="{ row }">{{ row.session_id ?? '（未归属会话）' }}</template>
          </el-table-column>
          <el-table-column label="tokens" width="140">
            <template #default="{ row }">{{ formatNumber(row.tokens) }}</template>
          </el-table-column>
          <el-table-column prop="calls" label="调用次数" width="110" />
          <el-table-column label="费用" width="110">
            <template #default="{ row }">¥{{ (row.cost_yuan ?? 0).toFixed(6) }}</template>
          </el-table-column>
        </el-table>
      </div>

      <div v-if="tokenTrend.length" class="sub-block">
        <div class="sub-head"><span class="sub-title">消耗趋势（{{ granularityLabel(tokenSummary?.trend_granularity) }}）</span></div>
        <div class="trend">
          <div
            v-for="point in tokenTrend"
            :key="point.bucket"
            class="trend-col"
            :title="`${point.bucket} ${formatNumber(point.tokens)} tokens，¥${(point.cost_yuan || 0).toFixed(6)}`"
          >
            <div class="trend-bar bar-token" :style="{ height: trendHeight(point.tokens, tokenTrendMax) }" />
            <span class="trend-label">{{ point.bucket }}</span>
          </div>
        </div>
      </div>

      <p class="unit-price">
        估算单价：输入 ¥{{ (tokenSummary?.unit_prices?.input_per_million ?? 0).toFixed(2) }}/百万 token ·
        输出 ¥{{ (tokenSummary?.unit_prices?.output_per_million ?? 0).toFixed(2) }}/百万 token
        （可在「系统配置 → 系统参数」调整）
      </p>
    </el-card>

    <p class="foot">快照时间：{{ formatUtcDateTime(health?.generated_at) }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  pipelineApi,
  type IngestFailedTask,
  type PipelineHealth,
  type PipelineQuestionSample,
} from '@/api/pipeline'
import { formatNumber, formatUtcDateTime } from '@/utils/format'

const health = ref<PipelineHealth | null>(null)
const windowHours = ref(24)
const expandedAccounts = ref<string[]>([])

/* ------------------------------------------------------------------ */
/* 数据行                                                              */
/* ------------------------------------------------------------------ */

const failedTasks = computed(() => health.value?.ingest?.failed || [])
const failedTotal = computed(() => health.value?.ingest?.failed_total ?? failedTasks.value.length)
const failedTruncated = computed(
  () => health.value?.ingest?.failed_truncated ?? failedTotal.value > failedTasks.value.length,
)

const statusSlices = computed(() => health.value?.ingest?.status_breakdown || [])

const stageRows = computed(() => health.value?.ingest?.stage_details || [])

const conclusionRows = computed(() => health.value?.retrieval?.conclusion_breakdown || [])

/** 耗时构成：把 timings_ms 的英文键翻成中文，只保留后端确实给出的项 */
const TIMING_LABELS: Record<string, string> = {
  slot: '槽位识别',
  kb: '知识检索',
  locate: '日志定位',
  first_token: '首字延迟',
}
const timingRows = computed(() =>
  Object.entries(health.value?.retrieval?.timings_ms || {})
    .filter(([, value]) => value != null)
    .map(([key, value]) => ({
      key,
      label: TIMING_LABELS[key] || key,
      value: Math.round(Number(value)),
    })),
)

const zeroHitSamples = computed(() => health.value?.retrieval?.zero_hit_samples || [])

const pathRows = computed(() => health.value?.image_cost?.path_details || [])
const imageAccounts = computed(() => health.value?.image_cost?.accounts || [])
const imageDailyTrend = computed(() => health.value?.image_cost?.daily_trend || [])
const imageFailed = computed(() => (health.value?.image_cost?.failed_images ?? 0) > 0)

const ingestTrend = computed(() => health.value?.ingest?.trend || [])
const ingestTrendMax = computed(() =>
  Math.max(0, ...ingestTrend.value.map((point) => point.failed)),
)
const retrievalTrend = computed(() => health.value?.retrieval?.trend || [])
const imageDailyMax = computed(() =>
  Math.max(0, ...imageDailyTrend.value.map((point) => point.cost_yuan || 0)),
)
const tokenTrend = computed(() => health.value?.token_usage?.trend || [])
const tokenTrendMax = computed(() =>
  Math.max(0, ...tokenTrend.value.map((point) => point.tokens)),
)

const tokenSummary = computed(() => health.value?.token_usage)

const accountRows = computed(() =>
  (tokenSummary.value?.accounts || []).map((account) => ({
    ...account,
    rowKey: account.user_id == null ? 'system' : String(account.user_id),
  })),
)

const sceneRows = computed(() => tokenSummary.value?.scenes || [])
const providerRows = computed(() => tokenSummary.value?.providers || [])
const sessionRows = computed(() => tokenSummary.value?.sessions || [])

/** 时间窗文案：0 表示全部时间 */
const tokenWindowLabel = computed(() => {
  const hours = windowHours.value
  if (!hours) return '全部时间'
  if (hours % 24 === 0) return `近 ${hours / 24} 天`
  return `近 ${hours} 小时`
})

function granularityLabel(value: string | undefined): string {
  return value === 'day' ? '按天' : '按小时'
}

/* ------------------------------------------------------------------ */
/* 异常状态标识：颜色 / 文字 一致                                       */
/*   红 = 需立即处理；黄 = 需关注；绿 = 正常                            */
/* ------------------------------------------------------------------ */

const alertTextMax = 3

const runningLevel = computed(() => {
  const seconds = health.value?.ingest?.running_oldest_seconds ?? 0
  if (seconds >= 1800) return 'level-danger-text'
  if (seconds >= 600) return 'level-warn-text'
  return ''
})

const failedCountLevel = computed(() =>
  (health.value?.ingest?.failed_total ?? 0) > 0 ? 'level-danger-text' : '',
)

const zeroHitLevel = computed(() => {
  const rate = health.value?.retrieval?.zero_hit_rate
  if (rate == null) return ''
  if (rate >= 0.35) return 'level-danger-text'
  if (rate >= 0.2) return 'level-warn-text'
  return ''
})

const imageSuccessLevel = computed(() => {
  const rate = health.value?.image_cost?.success_rate
  if (rate == null) return ''
  if (rate < 0.9) return 'level-danger-text'
  if (rate < 0.98) return 'level-warn-text'
  return ''
})

const estimatedAlert = computed(() => {
  const share = tokenSummary.value?.estimated_share
  if (share == null || share <= 0.5) return ''
  return `本次统计中 ${tokenSummary.value?.estimated_calls} 次调用没有拿到服务商用量，按字符数估算得出（占 ${formatRate(share)}），费用仅供参考。`
})

/** 顶部异常汇总：只在真的有事时出现 */
const alerts = computed(() => {
  const items: Array<{ level: 'danger' | 'warn'; text: string; action?: { label: string; run: () => void } }> = []
  const vector = health.value?.vector
  if (vector?.error) {
    items.push({ level: 'danger', text: `向量服务不可用：${vector.error}` })
  } else if (vector?.schema_error) {
    items.push({ level: 'danger', text: `向量集合与配置不兼容：${vector.schema_error}` })
  } else if (vector?.is_semantic === false) {
    items.push({ level: 'warn', text: '当前 embedding 是哈希兜底（非语义），检索质量不可信' })
  } else if (vector?.milvus_available === false) {
    items.push({ level: 'warn', text: 'Milvus 未连通，检索已退化为关键词' })
  }

  const failed = health.value?.ingest?.failed_total ?? 0
  if (failed > 0) {
    items.push({
      level: 'danger',
      text: `预处理链有 ${failed} 个失败任务${failedTruncated.value ? '（列表中仅显示最近 ' + failedTasks.value.length + ' 条）' : ''}`,
      action: { label: '查看', run: openFailedDrill },
    })
  }

  const oldest = health.value?.ingest?.running_oldest_seconds ?? 0
  if (oldest >= 1800) {
    items.push({ level: 'warn', text: `有任务已运行 ${formatSeconds(oldest)}，疑似卡住` })
  }

  if (imageFailed.value) {
    items.push({
      level: 'warn',
      text: `${health.value?.image_cost?.failed_images} 张截图识别失败`,
    })
  }

  if (health.value?.retrieval?.sampled) {
    items.push({
      level: 'warn',
      text: `检索统计已达采样上限 ${health.value?.retrieval?.sample_limit} 条，比率不代表完整时间窗`,
    })
  }

  return items.slice(0, alertTextMax + 2)
})

function rateLevel(rate: number | null | undefined, danger: number): string {
  if (rate == null) return ''
  if (rate >= danger) return 'level-danger-text'
  if (rate > 0) return 'level-warn-text'
  return ''
}

function attemptsClass(attempts: number, max: number | undefined): string {
  const limit = max ?? 3
  if (attempts >= limit) return 'pill-danger'
  if (attempts > 1) return 'pill-warn'
  return 'pill-neutral'
}

/** 阶段行：失败率 > 0 的整行标红，便于扫视 */
function stageRowClass({ row }: { row: { failed: number } }): string {
  return row.failed > 0 ? 'row-danger' : ''
}

function conclusionRowClass({ row }: { row: { ineffective?: boolean } }): string {
  return row.ineffective ? 'row-warn' : ''
}

function stackWidth(share: number | null): string {
  if (!share) return '0%'
  return `${Math.max(2, share * 100)}%`
}

function trendHeight(value: number | null | undefined, max: number | null | undefined): string {
  const peak = max || 0
  if (!value || !peak) return '2px'
  return `${Math.max(3, Math.round((value / peak) * 100))}%`
}

function formatSeconds(value: number | null | undefined): string {
  if (value == null) return '—'
  if (value < 60) return `${Math.round(value)} 秒`
  if (value < 3600) return `${Math.round(value / 60)} 分钟`
  return `${(value / 3600).toFixed(1)} 小时`
}

function formatRate(value: number | null | undefined): string {
  if (value == null) return '—'
  return `${(value * 100).toFixed(1)}%`
}

/** 占比：分母为 0 时显示破折号，避免出现 NaN% */
function formatShare(value: number | null | undefined, total: number | null | undefined): string {
  if (!total) return '—'
  return `${(((value || 0) / total) * 100).toFixed(1)}%`
}

/** 让整行可点：点击表格行即展开该账号的消耗分布 */
function accountRowClass({ row }: { row: { rowKey: string } }): string {
  return expandedAccounts.value.includes(row.rowKey) ? 'is-expanded-account' : 'is-clickable'
}

function toggleAccount(row: { rowKey: string }) {
  const key = row.rowKey
  expandedAccounts.value = expandedAccounts.value.includes(key)
    ? expandedAccounts.value.filter((item) => item !== key)
    : [...expandedAccounts.value, key]
}

/* ------------------------------------------------------------------ */
/* 下钻                                                                */
/* ------------------------------------------------------------------ */

interface DrillColumn {
  prop: string
  label: string
  width?: number
}

const drill = reactive({
  open: false,
  kind: 'failed' as 'failed' | 'questions',
  filter: 'all',
  title: '',
  page: 1,
  pageSize: 10,
  total: 0,
  items: [] as Array<Record<string, unknown>>,
})

const drillColumns = computed<DrillColumn[]>(() =>
  drill.kind === 'failed'
    ? [
        { prop: 'task_id', label: '任务', width: 150 },
        { prop: 'log_filename', label: '日志文件', width: 180 },
        { prop: 'stage_label', label: '阶段', width: 100 },
        { prop: 'attempts', label: '尝试', width: 80 },
        { prop: 'error', label: '错误' },
      ]
    : [
        { prop: 'question', label: '提问' },
        { prop: 'conclusion_label', label: '结论', width: 120 },
        { prop: 'candidate_count', label: '候选数', width: 90 },
        { prop: 'latency_ms', label: '耗时(ms)', width: 100 },
        { prop: 'created_at', label: '时间', width: 200 },
      ],
)

function failedRow(task: IngestFailedTask): Record<string, unknown> {
  return {
    task_id: task.task_id,
    log_filename: task.log_filename || '—',
    stage_label: task.stage_label || task.stage,
    attempts: `${task.attempts ?? 0}/${task.max_attempts ?? 3}`,
    error: task.error || '无错误信息',
  }
}

function questionRow(sample: PipelineQuestionSample): Record<string, unknown> {
  return {
    question: sample.question,
    conclusion_label: sample.conclusion_label,
    candidate_count: sample.candidate_count,
    latency_ms: sample.latency_ms ?? '—',
    created_at: formatUtcDateTime(sample.created_at),
  }
}

async function loadDrillPage(page: number) {
  drill.page = Math.max(1, page)
  try {
    if (drill.kind === 'failed') {
      const { data } = await pipelineApi.failedTasks(windowHours.value, drill.page, drill.pageSize)
      drill.total = data.total
      drill.items = data.items.map(failedRow)
    } else {
      const { data } = await pipelineApi.questions(
        windowHours.value, drill.filter, drill.page, drill.pageSize,
      )
      drill.total = data.total
      drill.items = data.items.map(questionRow)
    }
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '加载明细失败')
  }
}

function openFailedDrill() {
  drill.open = true
  drill.kind = 'failed'
  drill.filter = 'all'
  drill.title = '全部失败任务'
  void loadDrillPage(1)
}

function openQuestionDrill(filterKind: string, title: string) {
  drill.open = true
  drill.kind = 'questions'
  drill.filter = filterKind
  drill.title = title
  void loadDrillPage(1)
}

function gotoDrillPage(page: number) {
  void loadDrillPage(page)
}

function closeDrill() {
  drill.open = false
}

/* ------------------------------------------------------------------ */
/* 动作                                                                */
/* ------------------------------------------------------------------ */

async function retryIngest(logId: number) {
  try {
    await pipelineApi.retryIngest(logId)
    ElMessage.success(`已重新入队日志 #${logId} 的预处理链`)
    await load()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '重试失败')
  }
}

async function load() {
  try {
    const { data } = await pipelineApi.health(windowHours.value)
    health.value = data
    expandedAccounts.value = []
    if (drill.open) {
      await loadDrillPage(drill.page)
    }
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '加载运行监控失败')
  }
}

onMounted(load)
</script>

<style scoped>
/* ============================== 全局提示 ============================== */
.page-hint {
  margin: 0 0 12px;
}
.alert-stack {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 14px;
}
.alert-line {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 8px;
  font-size: 13px;
  border: 1px solid transparent;
}
.alert-line.level-danger {
  background: var(--adm-danger-bg);
  border-color: var(--adm-danger-border);
  color: var(--adm-danger-text);
}
.alert-line.level-warn {
  background: var(--adm-warn-bg);
  border-color: var(--adm-warn-border);
  color: var(--adm-warn-text);
}
.alert-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
  background: currentColor;
}
.alert-text {
  flex: 1;
  line-height: 1.5;
}

/* 文本级异常标识，与上面的背景块共用同一套颜色语义 */
.level-danger-text {
  color: var(--adm-danger-text);
}
.level-warn-text {
  color: var(--adm-warn-text);
}
.level-ok-text {
  color: var(--adm-ok-text);
}

/* ============================== 布局 ============================== */
.cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
  gap: 16px;
  align-items: start;
}
.token-card,
.drill-card {
  margin-top: 16px;
}
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.card-sub {
  font-size: 12px;
  font-weight: 400;
  color: var(--chat-source-muted);
}

/* 指标块：k 为标签，v 为数值 */
.metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  margin-bottom: 12px;
}
.metric {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.metric .k {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.metric .v {
  font-size: 16px;
  font-weight: 600;
}
.metric.highlight .v {
  color: var(--el-color-danger);
}

.section-title {
  margin: 16px 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--chat-layout-text);
}
.sub-block {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--chat-popup-border);
}
.sub-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}
.sub-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--chat-layout-text);
}
.sub-meta {
  font-size: 12px;
  color: var(--chat-source-muted);
  margin-left: auto;
}
.inline-note {
  margin: 0 0 10px;
  font-size: 12px;
  line-height: 1.6;
}

/* ============================== 状态构成条 ============================== */
.stack-wrap {
  margin-bottom: 12px;
}
.stack {
  display: flex;
  height: 8px;
  border-radius: 4px;
  overflow: hidden;
  background: var(--chat-source-bg);
}
.stack-seg {
  height: 100%;
}
.seg-pending {
  background: var(--el-color-info-light-3, #c8c9cc);
}
.seg-running {
  background: var(--el-color-primary);
}
.seg-succeeded,
.seg-ok {
  background: var(--adm-ok-text);
}
.seg-failed,
.seg-danger {
  background: var(--adm-danger-text);
}
.seg-skipped {
  background: var(--el-color-warning-light-3, #e6a23c);
}
.stack-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 6px;
  font-size: 12px;
  color: var(--chat-source-muted);
}
.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.legend-dot {
  width: 8px;
  height: 8px;
  border-radius: 2px;
  display: inline-block;
}

/* ============================== 标签 pill ============================== */
.pill {
  display: inline-block;
  padding: 0 6px;
  border-radius: 4px;
  font-size: 11px;
  line-height: 18px;
  border: 1px solid transparent;
}
.pill-neutral {
  background: var(--chat-source-bg);
  color: var(--chat-source-muted);
  border-color: var(--chat-popup-border);
}
.pill-danger {
  background: var(--adm-danger-bg);
  color: var(--adm-danger-text);
  border-color: var(--adm-danger-border);
}
.pill-warn {
  background: var(--adm-warn-bg);
  color: var(--adm-warn-text);
  border-color: var(--adm-warn-border);
}
.pill-ok {
  background: var(--adm-ok-bg);
  color: var(--adm-ok-text);
  border-color: var(--adm-ok-border);
}

/* ============================== 失败任务 ============================== */
.failed-item {
  padding: 8px 0;
  border-bottom: 1px dashed var(--chat-popup-border);
  font-size: 12px;
}
.failed-item:last-child {
  border-bottom: none;
}
.failed-main {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.failed-task {
  font-family: ui-monospace, Menlo, Consolas, monospace;
  color: var(--adm-danger-text);
}
.failed-file {
  color: var(--chat-source-muted);
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.failed-error {
  margin-top: 4px;
  color: var(--el-text-color-regular);
  line-height: 1.6;
  word-break: break-all;
}
.failed-actions {
  margin-top: 2px;
}

/* 表格行级高亮：失败/未有效整行标色 */
:deep(.row-danger) {
  background: var(--adm-danger-bg);
}
:deep(.row-warn) {
  background: var(--adm-warn-bg);
}
:deep(.is-clickable) {
  cursor: pointer;
}
:deep(.is-expanded-account) {
  cursor: pointer;
  background: var(--chat-source-bg);
}

/* ============================== 拆分指标 ============================== */
.split-row {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding: 8px 10px;
  margin-bottom: 10px;
  border-radius: 8px;
  background: var(--chat-source-bg);
  font-size: 12px;
}
.split-item {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
}
.split-item .k {
  color: var(--el-text-color-secondary);
}

.timing-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
  gap: 8px;
}
.timing-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--chat-source-bg);
  font-size: 12px;
}
.timing-cell .k {
  color: var(--el-text-color-secondary);
}
.timing-cell .v {
  font-weight: 600;
}

.sample-item {
  padding: 4px 0;
  font-size: 12px;
  border-bottom: 1px dashed var(--chat-popup-border);
}
.sample-item:last-child {
  border-bottom: none;
}
.sample-q {
  color: var(--el-text-color-regular);
  word-break: break-all;
}

.unit-price {
  margin: 12px 0 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--chat-source-muted);
}

/* ============================== 趋势条 ============================== */
.trend {
  display: flex;
  align-items: flex-end;
  gap: 2px;
  height: 72px;
  padding-top: 4px;
}
.trend-col {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  align-items: center;
  height: 100%;
}
.trend-bar {
  width: 100%;
  max-width: 18px;
  border-radius: 2px 2px 0 0;
  background: var(--el-color-info-light-3, #c8c9cc);
  transition: height 0.2s;
}
.trend-bar.bar-warn {
  background: var(--el-color-warning, #e6a23c);
}
.trend-bar.bar-danger {
  background: var(--adm-danger-text);
}
.trend-bar.bar-cost {
  background: var(--el-color-primary-light-3, #79bbff);
}
.trend-bar.bar-token {
  background: var(--el-color-primary-light-5, #a0cfff);
}
.trend-label {
  margin-top: 4px;
  font-size: 10px;
  color: var(--chat-source-muted);
  white-space: nowrap;
  transform: scale(0.9);
}

/* ============================== 其它 ============================== */
.expand-inner {
  padding: 4px 16px 8px 32px;
}
.empty-hint {
  padding: 16px 0;
  text-align: center;
  font-size: 13px;
  color: var(--chat-source-muted);
}
.drill-pager {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 10px;
}
.stage-table {
  margin-bottom: 4px;
}
.foot {
  margin-top: 16px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
</style>
