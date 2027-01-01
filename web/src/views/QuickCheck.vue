<script setup lang="ts">
// 票据快检：拖进发票照片，马上识别并检查抬头、查验、查重、报销时限。
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Loading } from '@element-plus/icons-vue'
import { api, type AttachmentInfo, type QuickCheck } from '../api'
import AttachmentViewer from '../components/AttachmentViewer.vue'
import { CHECK_TYPE, CHECK_LABEL, tech, today } from '../utils'

interface Result {
  id: number
  name: string
  state: 'reading' | 'done' | 'error'
  att?: AttachmentInfo
  checks?: QuickCheck[]
  isInvoice?: boolean
  error?: string
  hl: string[]
}

const router = useRouter()
const date = ref(today())
const results = ref<Result[]>([])
// 最近快检记录：只记票据编号，回来时重新读取识别结果
const RECENT_KEY = 'fa-quick-recent'
interface Recent { att_no: string; name: string; at: string; verdict: string }
const recent = ref<Recent[]>(JSON.parse(localStorage.getItem(RECENT_KEY) || '[]'))
function remember(r: Result) {
  const v = r.isInvoice ? verdict(r).text : '只识别内容'
  recent.value = [{ att_no: r.att!.att_no, name: r.name, at: new Date().toLocaleString('zh-CN', { hour12: false }), verdict: v },
    ...recent.value.filter((x) => x.att_no !== r.att!.att_no)].slice(0, 10)
  localStorage.setItem(RECENT_KEY, JSON.stringify(recent.value))
}
function reopen(x: Recent) {
  run(x.name, () => api.uploadInfo(x.att_no))
}
function clearRecent() {
  recent.value = []
  localStorage.removeItem(RECENT_KEY)
}
const okAtts = computed(() => results.value.filter((r) => r.state === 'done' && r.att).map((r) => r.att!.att_no))
function toClaim(nos: string[]) {
  router.push({ path: '/new', query: { att: nos.join(',') } })
}
const CHECKS = [
  { t: '发票抬头为本公司', d: '购买方名称和税号与本公司一致' },
  { t: '发票查验', d: '到发票查验平台核对票面金额、日期，确认不是作废或红冲的发票' },
  { t: '未重复报销', d: '这张发票没有在其他单据里报销过' },
  { t: '在报销时限内', d: '开票日期距报销日期不超过制度规定的期限' },
]
const samples = ref<{ key: string; title: string; desc: string; date: string }[]>([])
let seq = 0

onMounted(async () => {
  try { samples.value = (await api.samples()).quick } catch { /* 没有示例 */ }
})

const KEY_FIELDS = ['invoice_no', 'issue_date', 'buyer_name', 'buyer_tax_id', 'seller_name', 'total', 'passenger_name', 'depart_date']

async function check(r: Result) {
  const k = await api.quickcheck(r.att!.att_no, date.value)
  r.checks = k.checks
  r.isInvoice = k.is_invoice
}

async function run(name: string, fn: () => Promise<AttachmentInfo>, day?: string) {
  if (day) date.value = day
  const r = reactive<Result>({ id: ++seq, name, state: 'reading', hl: [] })
  results.value.unshift(r)
  try {
    r.att = await fn()
    await check(r)
    r.state = 'done'
    remember(r)
  } catch (e) {
    r.state = 'error'
    r.error = (e as Error).message
  }
}

function onFile(f: { raw: File }) {
  run(f.raw.name, () => api.upload(f.raw))
  return false
}

async function recheckAll() {
  for (const r of results.value) if (r.state === 'done') await check(r)
}

const keyFields = (a: AttachmentInfo) => a.fields.filter((f) => KEY_FIELDS.includes(f.name))
const verdict = (r: Result) => {
  const c = r.checks || []
  if (c.some((x) => x.status === 'fail')) return { type: 'danger', text: '有问题，不能直接报销' }
  if (c.some((x) => x.status === 'uncertain')) return { type: 'warning', text: '有内容需要核对原票' }
  return { type: 'success', text: '检查通过' }
}
</script>

<template>
  <div class="page">
    <div class="card">
      <div class="top">
        <el-upload drag multiple :show-file-list="false" accept="image/jpeg,image/png,image/webp" :auto-upload="false"
                   :on-change="onFile" class="drop">
          <div class="drop-inner">
            <div class="drop-icon">🧾</div>
            <div><b>把发票照片或截图拖到这里</b>，或点击选择文件</div>
            <div class="muted small">支持 JPG、PNG，可一次多张。增值税发票、火车票、机票行程单会做全部检查，其他单据只识别内容</div>
          </div>
        </el-upload>
        <div class="side">
          <div class="muted small">按哪天报销来判断时限</div>
          <el-date-picker v-model="date" type="date" value-format="YYYY-MM-DD" :clearable="false" style="width: 100%" @change="recheckAll" />
          <div class="muted small" style="margin-top: 14px">没有票据？用示例试试</div>
          <div class="samples">
            <el-button v-for="s in samples" :key="s.key" size="small" @click="run(`示例：${s.title}`, () => api.sampleQuick(s.key), s.date)">{{ s.title }}</el-button>
          </div>
        </div>
      </div>
    </div>

    <div v-if="!results.length" class="grid2">
      <div class="card">
        <div class="card-title">会检查什么</div>
        <div v-for="c in CHECKS" :key="c.t" class="ck"><b>{{ c.t }}</b><span class="muted">{{ c.d }}</span></div>
        <div class="muted small" style="margin-top: 8px">识别时票面内容会发送给识别模型，请不要上传含敏感信息的票据。</div>
      </div>
      <div class="card">
        <div class="row"><div class="card-title" style="margin: 0">最近快检</div><span class="spacer" />
          <el-button v-if="recent.length" link size="small" @click="clearRecent">清空</el-button></div>
        <div v-if="!recent.length" class="muted small" style="margin-top: 10px">还没有快检记录</div>
        <div v-for="x in recent" :key="x.att_no" class="rec clickable" @click="reopen(x)">
          <span class="mono small">{{ x.att_no }}</span><span class="rn">{{ x.name }}</span>
          <span class="spacer" /><span class="muted small">{{ x.verdict }}</span><span class="muted small">{{ x.at }}</span>
        </div>
      </div>
    </div>
    <div v-else class="row actions">
      <span class="muted small">已检查 {{ results.length }} 张</span>
      <span class="spacer" />
      <el-button :disabled="!okAtts.length" @click="toClaim(okAtts)">用这 {{ okAtts.length }} 张票据新建报销单</el-button>
      <el-button @click="results = []">清空结果</el-button>
    </div>

    <div v-for="r in results" :key="r.id" class="card result">
      <div class="row head">
        <b>{{ r.name }}</b>
        <template v-if="r.state === 'done' && r.att">
          <el-tag effect="plain">{{ r.att.kind_label }}</el-tag>
          <span class="muted small">识别用时 {{ r.att.seconds }} 秒<template v-if="tech"> · {{ r.att.method }}</template></span>
          <span class="spacer" />
          <el-tag v-if="r.isInvoice" :type="verdict(r).type as any" effect="dark" size="large">{{ verdict(r).text }}</el-tag>
          <el-button size="small" @click="toClaim([r.att.att_no])">转为新建报销单</el-button>
        </template>
        <span v-else-if="r.state === 'reading'" class="muted"><el-icon class="is-loading"><Loading /></el-icon> 正在识别…</span>
        <el-tag v-else type="danger">{{ r.error }}</el-tag>
      </div>
      <div v-if="r.state === 'done' && r.att" class="body">
        <AttachmentViewer :att="r.att" :highlight="r.hl" :show-all="true" @pick="(n: string) => (r.hl = [n])" />
        <div>
          <template v-if="r.isInvoice">
            <div v-for="c in r.checks" :key="c.title" class="check" :class="`s-${c.status}`">
              <div class="row"><el-tag :type="CHECK_TYPE[c.status]" size="small" effect="dark">{{ CHECK_LABEL[c.status] }}</el-tag><b>{{ c.title }}</b></div>
              <div class="detail">{{ c.detail }}</div>
            </div>
          </template>
          <el-alert v-else type="info" :closable="false" title="这不是发票类票据，只显示识别内容。" />
          <div class="card-title" style="margin-top: 14px">识别内容</div>
          <div v-for="f in (r.isInvoice ? keyFields(r.att) : r.att.fields)" :key="f.name" class="field clickable" :class="{ on: r.hl.includes(f.name) }" @click="r.hl = [f.name]">
            <span class="muted">{{ f.label }}</span><span class="val">{{ f.value }}</span>
            <el-tag v-if="f.conf === 'low'" size="small" type="warning" effect="plain">请核对</el-tag>
          </div>
          <el-collapse v-if="r.isInvoice" class="more">
            <el-collapse-item title="全部识别内容">
              <div v-for="f in r.att.fields" :key="f.name" class="field clickable" @click="r.hl = [f.name]">
                <span class="muted">{{ f.label }}</span><span class="val">{{ f.value }}</span>
              </div>
            </el-collapse-item>
          </el-collapse>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.small { font-size: 12px; }
.tiny { font-size: 11px; margin-top: 6px; line-height: 1.5; }
.top { display: grid; grid-template-columns: 1fr 260px; gap: 20px; }
.drop :deep(.el-upload-dragger) { padding: 28px 20px; }
.drop-inner { line-height: 1.9; }
.drop-icon { font-size: 34px; }
.side .samples { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
.side .samples .el-button { margin: 0; }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.grid2 .card + .card { margin-top: 0; }
.ck { display: flex; flex-direction: column; padding: 7px 0; border-bottom: 1px dashed var(--fa-border); font-size: 13px; line-height: 1.6; }
.ck:last-of-type { border-bottom: 0; }
.rec { display: flex; gap: 10px; align-items: center; padding: 7px 4px; border-bottom: 1px solid #f2f3f5; font-size: 13px; }
.rec:hover { background: #f7f9fc; }
.rn { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 220px; }
.actions { margin: 4px 0 12px; }
.small { font-size: 12px; }
.result .head { gap: 10px; margin-bottom: 12px; }
.body { display: grid; grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr); gap: 20px; align-items: start; }
.check { border-left: 4px solid #67c23a; background: #f6fbf3; border-radius: 6px; padding: 8px 12px; margin-bottom: 8px; }
.check.s-fail { border-left-color: #f56c6c; background: #fef6f6; }
.check.s-uncertain { border-left-color: #e6a23c; background: #fdf9f2; }
.check .row { gap: 8px; }
.check .detail { margin-top: 4px; color: var(--fa-text-2); line-height: 1.6; }
.field { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; padding: 4px 8px; border-radius: 4px; }
.field:hover { background: #f5f7fa; }
.field.on { background: #fef0f0; }
.field .val { font-weight: 500; word-break: break-all; }
.more { margin-top: 8px; }
</style>
