<script setup lang="ts">
// 附件原图 + 识别字段的位置框。高亮的字段（来自底稿证据或字段列表点击）用醒目颜色标出。
import { computed } from 'vue'
import type { AttachmentInfo } from '../api'
import { CONF_LABEL } from '../utils'

const props = defineProps<{ att: AttachmentInfo; highlight: string[]; showAll: boolean }>()
const emit = defineEmits<{ (e: 'pick', field: string): void }>()

const boxes = computed(() =>
  props.att.fields
    .filter((f) => f.bbox && f.bbox.length === 4 && (props.showAll || props.highlight.includes(f.name)))
    .map((f) => {
      const [x1, y1, x2, y2] = f.bbox as number[]
      return {
        f,
        on: props.highlight.includes(f.name),
        style: {
          left: `${(x1 / props.att.width) * 100}%`,
          top: `${(y1 / props.att.height) * 100}%`,
          width: `${((x2 - x1) / props.att.width) * 100}%`,
          height: `${((y2 - y1) / props.att.height) * 100}%`,
        },
      }
    }),
)
</script>

<template>
  <div class="viewer">
    <img :src="att.url" :alt="att.att_no" draggable="false" />
    <el-tooltip v-for="b in boxes" :key="b.f.name" placement="top" :show-after="150">
      <template #content>
        <div>{{ b.f.label }}：{{ b.f.value }}</div>
        <div style="opacity: 0.75">{{ CONF_LABEL[b.f.conf] || b.f.conf }}</div>
      </template>
      <div class="box" :class="[`c-${b.f.conf}`, { on: b.on }]" :style="b.style" @click="emit('pick', b.f.name)" />
    </el-tooltip>
  </div>
</template>

<style scoped>
.viewer { position: relative; width: 100%; line-height: 0; user-select: none; }
img { width: 100%; border: 1px solid var(--fa-border); border-radius: 4px; }
.box { position: absolute; border: 1.5px solid rgba(64, 158, 255, 0.7); background: rgba(64, 158, 255, 0.06); cursor: pointer; border-radius: 2px; }
.box.c-low, .box.c-missing { border-color: rgba(230, 162, 60, 0.9); background: rgba(230, 162, 60, 0.08); }
.box.c-corrected { border-color: rgba(103, 194, 58, 0.9); }
.box.on { border: 2.5px solid #f56c6c; background: rgba(245, 108, 108, 0.14); box-shadow: 0 0 0 3px rgba(245, 108, 108, 0.25); z-index: 2; }
</style>
