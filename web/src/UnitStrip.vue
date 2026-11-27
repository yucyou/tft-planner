<script setup lang="ts">
import type { Unit } from './api'
defineProps<{ ids: string[]; units: Record<string, Unit> }>()
</script>

<template>
  <div class="unit-strip">
    <span v-for="id in ids" :key="id" class="unit" :data-cost="units[id]?.cost ?? 0">
      {{ units[id]?.name ?? id }}
    </span>
  </div>
</template>
