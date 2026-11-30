<script setup lang="ts">
import UnitHex from './UnitHex.vue'
import type { Unit } from './api'

withDefaults(defineProps<{
  ids: string[]
  units: Record<string, Unit>
  size?: 'sm' | 'md'
  added?: string[]
  removed?: string[]
}>(), { size: 'sm', added: () => [], removed: () => [] })
</script>

<template>
  <div class="unit-strip">
    <UnitHex v-for="id in ids" :key="id" :unit="units[id] ?? null" :size="size" :fallback-name="id"
      :dim="removed.includes(id)" :data-added="added.includes(id) ? 'true' : undefined" />
  </div>
</template>
