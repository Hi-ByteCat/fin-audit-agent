<script setup lang="ts">
// 新建报销单：填基本信息 → 上传票据（自动识别、生成费用明细）→ 核对明细 → 提交（可直接开始初审）。
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Loading } from '@element-plus/icons-vue'
import { api, type AttachmentInfo, type Employee, type Line } from '../api'
import { CATEGORIES, SUBTYPES, money, today } from '../utils'

const router = useRouter()
const route = useRoute()
const form = reactive({
  emp_no: '',
  subtype: 'office',
  title: '',
  submit_date: today(),
  destination: '',
  range: [] as string[],
  purpose: '',
})
const emps = ref<Employee[]>([])
const empLoading = ref(false)
interface Up { id: number; name: string; state: 'reading' | 'done' | 'error'; att?: AttachmentInfo; error?: string }
const ups = ref<Up[]>([])
const lines = ref<Line[]>([])
const busy = ref(false)
const samples = ref<{ key: string; title: string; count: number }[]>([])
let seq = 0

onMounted(async () => {
  searchEmp('')
  // 从票据快检转过来：带上已识别的票据
  const atts = String(route.query.att || '').split(',').filter(Boolean)
  atts.forEach((no, i) => addUpload(`快检票据 ${i + 1}`, () => api.uploadInfo(no)))
  try { samples.value = (await api.samples()).claims } catch { /* 没有示例 */ }
})

async function searchEmp(q: string) {
  empLoading.value = true
  try { emps.value = await api.employees(q) } finally { empLoading.value = false }
}
const emp = computed(() => emps.value.find((e) => e.emp_no === form.emp_no))
const subtypes = SUBTYPES.filter((s) => s.value !== 'payment')
const isTravel = computed(() => form.subtype === 'travel')
const total = computed(() => lines.value.reduce((s, l) => s + (Number(l.amount) || 0), 0))
const reading = computed(() => ups.value.some((u) => u.state === 'reading'))
const done = computed(() => ups.value.filter((u) => u.state === 'done' && u.att))

async function addUpload(name: string, fn: () => Promise<AttachmentInfo>) {
  const u = reactive<Up>({ id: ++seq, name, state: 'reading' })
  ups.value.push(u)
  try {
    u.att = await fn()
    u.state = 'done'
    const { line } = await api.suggestLine(u.att.att_no, form.subtype)
    if (line) lines.value.push(line)
  } catch (e) {
    u.state = 'error'
    u.error = (e as Error).message
  }
}

function onFile(f: { raw: File }) {
  addUpload(f.raw.name, () => api.upload(f.raw))
  return false
}

function removeUpload(u: Up) {
  ups.value = ups.value.filter((x) => x !== u)
  if (u.att) lines.value = lines.value.filter((l) => l.attachment_no !== u.att!.att_no)
}

function addLine() {
  lines.value.push({ category: CATEGORIES[form.subtype]?.[0] || '其他', description: '', amount: null, date: null, attachment_no: null })
}

function addAllowance() {
  if (form.range.length !== 2) return ElMessage.warning('请先填写出差日期')
  const days = Math.round((new Date(form.range[1]).getTime() - new Date(form.range[0]).getTime()) / 86400000) + 1
  lines.value.push({ category: '伙食补助', description: `${days}天×100元`, amount: days * 100, date: form.range[1], days, attachment_no: null })
}

async function useSample(key: string) {
  busy.value = true
  try {
    const s = await api.sampleClaim(key)
    if (!emps.value.some((e) => e.emp_no === s.emp_no)) emps.value = [...(await api.employees(s.emp_no)), ...emps.value]
    Object.assign(form, { emp_no: s.emp_no, subtype: s.subtype, title: s.title, submit_date: s.submit_date })
    if (s.trip) Object.assign(form, { destination: s.trip.destination, range: [s.trip.start, s.trip.end], purpose: s.trip.purpose || '' })
    ups.value = []
    lines.value = []
    await Promise.all(s.attachments.map((a, i) => addUpload(`示例附件 ${i + 1}`, () => api.sampleAttachment(a))))
    lines.value.push(...s.allowance)
    ElMessage.success('已填入示例，核对一下明细后就可以提交')
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    busy.value = false
  }
}

async function submit(review: boolean) {
  if (!form.emp_no) return ElMessage.warning('请选择报销人')
  if (form.title.trim().length < 2) return ElMessage.warning('请填写报销事由')
  if (isTravel.value && (!form.destination || form.range.length !== 2)) return ElMessage.warning('请填写出差地点和日期')
  if (!done.value.length) return ElMessage.warning('请上传至少一张票据')
  if (!lines.value.length) return ElMessage.warning('请填写费用明细')
  if (lines.value.some((l) => !l.category || l.amount === null || l.amount === undefined)) return ElMessage.warning('有明细没填金额')
  busy.value = true
  try {
    const r = await api.createClaim({
      emp_no: form.emp_no, subtype: form.subtype, title: form.title.trim(), submit_date: form.submit_date,
      trip: isTravel.value ? { destination: form.destination, start: form.range[0], end: form.range[1], purpose: form.purpose } : null,
      lines: lines.value.map((l) => ({ ...l, amount: Number(l.amount) })),
      attachments: done.value.map((u) => u.att!.att_no),
    })
    ElMessage.success(`已提交，单号 ${r.claim_no}`)
    router.push(review ? `/claims/${r.claim_no}?start=agent` : `/claims/${r.claim_no}`)
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    busy.value = false
  }
}
const keyOf = (a: AttachmentInfo) => a.fields.filter((f) => ['total', 'issue_date', 'seller_name', 'depart_date', 'form_type', 'hotel_name'].includes(f.name)).slice(0, 3)
</script>

<template>
  <div class="page narrow">
    <div class="row" style="margin-bottom: 16px">
      <span class="muted">填写基本信息，上传票据后会自动识别并生成费用明细</span>
      <span class="spacer" />
      <el-dropdown v-if="samples.length" trigger="click" :disabled="busy" @command="useSample">
        <el-button size="small">用示例材料填写 ▾</el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item v-for="s in samples" :key="s.key" :command="s.key">{{ s.title }}（{{ s.count }} 张票据）</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </div>

    <div class="card">
      <div class="card-title"><span class="step">1</span>基本信息</div>
      <el-form label-width="90px">
        <el-form-item label="报销人" required>
          <el-select v-model="form.emp_no" filterable remote :remote-method="searchEmp" :loading="empLoading" placeholder="输入姓名或工号" style="width: 320px">
            <el-option v-for="e in emps" :key="e.emp_no" :value="e.emp_no" :label="`${e.name}（${e.emp_no}）`">
              {{ e.name }} <span class="muted small">{{ e.emp_no }} · {{ e.department }} · {{ e.title }}</span>
            </el-option>
          </el-select>
          <span v-if="emp" class="muted small" style="margin-left: 10px">{{ emp.department }} · {{ emp.title }} · {{ emp.grade }} 级 · 常驻{{ emp.base_city }}</span>
        </el-form-item>
        <el-form-item label="报销类型" required>
          <el-radio-group v-model="form.subtype">
            <el-radio-button v-for="s in subtypes" :key="s.value" :value="s.value">{{ s.label }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="报销事由" required>
          <el-input v-model="form.title" maxlength="60" placeholder="例如：深圳出差（客户回访）/ 办公用品采购" style="width: 420px" />
        </el-form-item>
        <el-form-item label="提交日期">
          <el-date-picker v-model="form.submit_date" type="date" value-format="YYYY-MM-DD" :clearable="false" />
          <span class="muted small" style="margin-left: 10px">票据是否超过 180 天按这一天计算</span>
        </el-form-item>
        <template v-if="isTravel">
          <el-form-item label="出差地点" required><el-input v-model="form.destination" placeholder="如 深圳" style="width: 200px" /></el-form-item>
          <el-form-item label="出差日期" required>
            <el-date-picker v-model="form.range" type="daterange" value-format="YYYY-MM-DD" start-placeholder="开始" end-placeholder="结束" style="max-width: 360px" />
          </el-form-item>
          <el-form-item label="出差事由"><el-input v-model="form.purpose" style="width: 420px" /></el-form-item>
        </template>
      </el-form>
    </div>

    <div class="card">
      <div class="card-title"><span class="step">2</span>上传票据和附件
        <span class="muted small" style="font-weight: 400">发票、车票、水单、审批单等，系统会自动识别类型和内容</span></div>
      <el-upload drag multiple :show-file-list="false" accept="image/jpeg,image/png,image/webp" :auto-upload="false" :on-change="onFile">
        <div style="line-height: 1.9"><b>把票据照片拖到这里</b>，或点击选择文件<div class="muted small">支持 JPG、PNG，可一次多张</div></div>
      </el-upload>
      <div class="ups">
        <div v-for="u in ups" :key="u.id" class="up">
          <div class="thumb">
            <img v-if="u.att" :src="u.att.url" alt="" />
            <el-icon v-else-if="u.state === 'reading'" class="is-loading" :size="22"><Loading /></el-icon>
          </div>
          <div class="info">
            <div class="row"><b>{{ u.att ? u.att.kind_label : u.name }}</b>
              <span class="spacer" /><el-button text size="small" @click="removeUpload(u)">移除</el-button></div>
            <div v-if="u.state === 'reading'" class="muted small">正在识别…</div>
            <div v-else-if="u.state === 'error'" class="err small">{{ u.error }}</div>
            <div v-else-if="u.att" class="muted small">
              <div v-for="f in keyOf(u.att)" :key="f.name">{{ f.label }}：{{ f.value }}</div>
            </div>
          </div>
        </div>
      </div>
      <el-alert type="info" :closable="false" show-icon style="margin-top: 12px"
                title="识别时票面内容会发送给识别模型，请不要上传含敏感信息的票据。" />
    </div>

    <div class="card">
      <div class="card-title"><span class="step">3</span>费用明细
        <span class="muted small" style="font-weight: 400">按票据自动生成，可以修改</span>
        <span class="spacer" />
        <el-button v-if="isTravel" size="small" @click="addAllowance">+ 伙食补助</el-button>
        <el-button size="small" @click="addLine">+ 添加一行</el-button>
      </div>
      <el-table :data="lines" size="small" empty-text="上传票据后自动生成">
        <el-table-column label="费用项目" width="140">
          <template #default="{ row }">
            <el-select v-model="row.category" size="small" filterable allow-create>
              <el-option v-for="c in CATEGORIES[form.subtype] || ['其他']" :key="c" :value="c" />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="说明" min-width="180"><template #default="{ row }"><el-input v-model="row.description" size="small" /></template></el-table-column>
        <el-table-column label="日期" width="150"><template #default="{ row }"><el-date-picker v-model="row.date" size="small" type="date" value-format="YYYY-MM-DD" style="width: 130px" /></template></el-table-column>
        <el-table-column label="金额" width="140"><template #default="{ row }"><el-input-number v-model="row.amount" size="small" :min="0" :precision="2" :controls="false" style="width: 120px" /></template></el-table-column>
        <el-table-column label="对应票据" width="140">
          <template #default="{ row }">
            <el-select v-model="row.attachment_no" size="small" clearable placeholder="无">
              <el-option v-for="u in done" :key="u.att!.att_no" :value="u.att!.att_no" :label="u.att!.kind_label + ' ' + u.att!.att_no.slice(-3)" />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column width="76"><template #default="{ $index }"><el-button text size="small" @click="lines.splice($index, 1)">删除</el-button></template></el-table-column>
      </el-table>
      <div class="row foot">
        <span class="spacer" />
        <span>合计 <b class="num total">{{ money(total) }}</b></span>
      </div>
    </div>

    <div class="row submit">
      <span class="spacer" />
      <el-button :loading="busy" :disabled="reading" @click="submit(false)">提交</el-button>
      <el-button type="primary" :loading="busy" :disabled="reading" @click="submit(true)">提交并开始初审</el-button>
    </div>
  </div>
</template>

<style scoped>
.narrow { max-width: 1100px; }
.small { font-size: 12px; }
.step { display: inline-grid; place-items: center; width: 22px; height: 22px; border-radius: 50%; background: #409eff; color: #fff; font-size: 13px; }
.ups { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 10px; margin-top: 12px; }
.up { display: flex; gap: 10px; border: 1px solid var(--fa-border); border-radius: 6px; padding: 8px; }
.thumb { width: 64px; height: 80px; flex: none; display: grid; place-items: center; background: #f5f7fa; border-radius: 4px; overflow: hidden; }
.thumb img { width: 100%; height: 100%; object-fit: cover; }
.info { flex: 1; min-width: 0; line-height: 1.6; }
.err { color: #f56c6c; }
.foot { margin-top: 10px; }
.total { font-size: 18px; margin-left: 6px; }
.submit { margin-top: 16px; }
</style>
