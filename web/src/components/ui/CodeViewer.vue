<script setup lang="ts">
import { computed } from 'vue';

export interface CodeLineItem {
  ln?: number | string;
  text: string;
  highlight?: boolean;
}

const props = withDefaults(
  defineProps<{
    content?: string;
    lines?: CodeLineItem[];
    startLine?: number;
    highlightLines?: number[];
    showLineNumbers?: boolean;
    wrap?: boolean;
    tall?: boolean;
  }>(),
  {
    content: '',
    lines: undefined,
    startLine: 1,
    highlightLines: () => [],
    showLineNumbers: false,
    wrap: false,
    tall: false,
  },
);

const parsedLines = computed<CodeLineItem[]>(() => {
  if (props.lines) return props.lines;
  const raw = props.content ?? '';
  if (!raw) return [];
  const hlSet = new Set(props.highlightLines);
  return raw.split('\n').map((text, idx) => {
    const ln = props.startLine + idx;
    return {
      ln,
      text,
      highlight: hlSet.has(ln),
    };
  });
});

const useLineMode = computed(
  () =>
    Boolean(props.lines) ||
    props.showLineNumbers ||
    props.highlightLines.length > 0,
);
</script>

<template>
  <div
    class="terminal"
    :class="{
      'terminal-wrap': wrap,
      'terminal-tall': tall,
    }"
  >
    <template v-if="useLineMode">
      <span
        v-for="(line, i) in parsedLines"
        :key="i"
        class="code-line"
        :class="{ hl: line.highlight }"
      ><span v-if="showLineNumbers || line.ln !== undefined" class="code-ln num">{{ line.ln }}</span>{{ line.text }}</span>
    </template>
    <template v-else>{{ content }}</template>
  </div>
</template>
