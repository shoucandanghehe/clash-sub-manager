<script setup lang="ts">
import { storeToRefs } from 'pinia'
import { computed, ref, watch } from 'vue'

import { useManagerStore } from '../stores/manager'

type ConvertMode = 'content' | 'subscription'

const store = useManagerStore()
const {
  busy,
  convertPreview,
  mergePreview,
  mergeProfilePreview,
  mergeProfilePreviewFormat,
  mergeProfilePreviewName,
  subscriptions,
  templates,
} = storeToRefs(store)

const convertMode = ref<ConvertMode>('content')
const convertValue = ref('trojan://secret@example.com:443#Demo')
const selectedSubscriptionId = ref<number | null>(null)
const canConvert = computed(() => convertMode.value === 'content'
  ? Boolean(convertValue.value.trim())
  : selectedSubscriptionId.value !== null)
const selectedTemplateId = ref<number | null>(null)

const enabledSubscriptionCount = computed(() => {
  return subscriptions.value.filter((subscription) => subscription.enabled).length
})
const mihomoTemplates = computed(() => {
  return templates.value.filter((template) => template.target === 'mihomo')
})


watch(
  mihomoTemplates,
  (items) => {
    if (items.length === 0) {
      selectedTemplateId.value = null
      return
    }

    const stillExists = items.some((template) => template.id === selectedTemplateId.value)
    if (!stillExists) {
      selectedTemplateId.value = items.find((template) => template.is_default)?.id ?? items[0].id
    }
  },
  { immediate: true },
)

async function generateConvertPreview(): Promise<void> {
  if (convertMode.value === 'content') {
    if (!convertValue.value.trim()) {
      return
    }
    await store.runConvertPreview({ content: convertValue.value.trim() })
  } else if (selectedSubscriptionId.value !== null) {
    await store.runConvertPreview({ subscription_id: selectedSubscriptionId.value })
  }
}

async function generateMergePreview(): Promise<void> {
  await store.runMergePreview(selectedTemplateId.value)
}
</script>

<template>
  <v-row>
    <v-col cols="12" xl="4">
      <v-card class="fill-height">
        <v-card-item>
          <v-card-title class="px-0">转换预览</v-card-title>
          <v-card-subtitle class="px-0">检查粘贴内容或已保存订阅的缓存，不拉取上游。</v-card-subtitle>
        </v-card-item>
        <v-card-text>
          <div class="d-flex flex-column ga-4">
            <v-btn-toggle v-model="convertMode" color="primary" mandatory>
              <v-btn value="content">内容</v-btn>
              <v-btn value="subscription">已保存订阅</v-btn>
            </v-btn-toggle>
            <v-textarea
              v-if="convertMode === 'content'"
              v-model="convertValue"
              label="分享链接或内联内容"
              rows="8"
            />
            <v-select
              v-else
              v-model="selectedSubscriptionId"
              :items="subscriptions"
              item-title="name"
              item-value="id"
              label="已保存订阅（使用缓存）"
              clearable
            />
            <v-btn color="primary" :disabled="busy || !canConvert" @click="generateConvertPreview">生成转换预览</v-btn>
            <v-sheet class="preview-panel" color="surface-variant" rounded="xl">
              <pre>{{ convertPreview || '尚未生成转换预览。' }}</pre>
            </v-sheet>
          </div>
        </v-card-text>
      </v-card>
    </v-col>

    <v-col cols="12" xl="4">
      <v-card class="fill-height">
        <v-card-item>
          <v-card-title class="px-0">合并预览</v-card-title>
          <v-card-subtitle class="px-0">按当前启用订阅的缓存和指定模板生成临时结果。</v-card-subtitle>
        </v-card-item>
        <v-card-text>
          <div class="d-flex flex-column ga-4">
            <v-select
              v-model="selectedTemplateId"
              :items="mihomoTemplates"
              item-title="name"
              item-value="id"
              label="Mihomo 预览模板"
              clearable
            />
            <v-alert color="primary" density="comfortable" variant="tonal">
              已启用订阅：{{ enabledSubscriptionCount }} 条
            </v-alert>
            <v-btn color="primary" :disabled="busy || enabledSubscriptionCount === 0" @click="generateMergePreview">生成合并预览</v-btn>
            <v-sheet class="preview-panel" color="surface-variant" rounded="xl">
              <pre>{{ mergePreview || '尚未生成合并预览。' }}</pre>
            </v-sheet>
          </div>
        </v-card-text>
      </v-card>
    </v-col>

    <v-col id="merge-profile-preview" cols="12" xl="4" style="scroll-margin-top: var(--v-layout-top)">
      <v-card class="fill-height">
        <v-card-item>
          <v-card-title class="px-0">合并配置生成结果 · {{ mergeProfilePreviewFormat === 'json' ? 'sing-box JSON' : 'Mihomo YAML' }}</v-card-title>
          <v-card-subtitle class="px-0">{{ mergeProfilePreviewName || '从“合并配置”页面点击生成后会显示在这里。' }}</v-card-subtitle>
        </v-card-item>
        <v-card-text>
          <v-sheet class="preview-panel" color="surface-variant" rounded="xl">
            <pre>{{ mergeProfilePreview || '尚未生成合并配置预览。' }}</pre>
          </v-sheet>
        </v-card-text>
      </v-card>
    </v-col>
  </v-row>
</template>
