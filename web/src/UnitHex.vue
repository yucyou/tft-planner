<script setup lang="ts">
import { computed } from 'vue'
import MediaIcon from './MediaIcon.vue'
import type { Unit } from './api'

const props = withDefaults(defineProps<{
  unit?: Unit | null
  fallbackName?: string
  badge?: string | number | null
  label?: boolean
  size?: 'sm' | 'md'
  dim?: boolean
}>(), { badge: null, label: true, size: 'md', dim: false })

const name = computed(() => props.unit?.name ?? props.fallbackName ?? '未知棋子')
const cost = computed(() => props.unit?.cost ?? 0)
</script>

<template>
  <span class="unit-hex" :title="name" :data-cost="cost" :data-size="size" :data-dim="dim || undefined">
    <span class="unit-hex__frame">
      <span class="unit-hex__shape">
        <MediaIcon :source="unit?.image" :alt="name" :size="size === 'sm' ? 44 : 74" />
      </span>
      <span v-if="badge !== null && badge !== ''" class="unit-hex__badge">{{ badge }}</span>
    </span>
    <span v-if="label" class="unit-hex__label">{{ name }}</span>
  </span>
</template>
