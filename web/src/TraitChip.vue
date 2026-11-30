<script setup lang="ts">
import MediaIcon from './MediaIcon.vue'
import type { Trait } from './api'

withDefaults(defineProps<{
  trait?: Trait | null
  name?: string
  level?: number | null
  previous?: number
}>(), { level: null })
</script>

<template>
  <span class="trait-chip">
    <MediaIcon :source="trait?.image" :alt="trait?.name ?? name ?? ''" :size="18" />
    <span>{{ trait?.name ?? name }}</span>
    <b v-if="level !== null">{{ previous === undefined ? level : previous + '→' + level }}</b>
  </span>
</template>
