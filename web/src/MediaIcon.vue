<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { mediaUrl, remoteMediaUrl } from './api'

const props = withDefaults(defineProps<{
  source?: string | null
  alt?: string
  size?: number
}>(), { alt: '', size: 32 })

const remote = ref(false)
const failed = ref(false)
watch(() => props.source, () => { remote.value = false; failed.value = false })

const src = computed(() => props.source ? (remote.value ? remoteMediaUrl(props.source) : mediaUrl(props.source)) : '')

function onError() {
  if (remote.value) failed.value = true
  else remote.value = true
}
</script>

<template>
  <span class="media-icon" :style="{ '--icon-size': size + 'px' }">
    <img v-if="src && !failed" :src="src" :alt="alt" loading="lazy" decoding="async" @error="onError" />
    <span v-else class="media-icon__fallback" aria-hidden="true">{{ (alt || '?').slice(0, 1) }}</span>
  </span>
</template>
