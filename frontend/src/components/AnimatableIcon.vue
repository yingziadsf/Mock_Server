<template>
  <span ref="iconRef" class="icon-animatable" :class="{ 'icon-spinning': spinning }">
    <slot />
  </span>
</template>

<script setup>
import { ref } from 'vue';
import { triggerIconClick } from '@/utils/icon-anim';

defineProps({
  spinning: { type: Boolean, default: false },
});

const iconRef = ref(null);
const handleClick = () => {
  if (iconRef.value) triggerIconClick(iconRef.value);
};
defineExpose({ handleClick });
</script>
