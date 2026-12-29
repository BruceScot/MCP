// The design assistant's conversation lives here, outside the page, so it survives switching pages (and an answer
// that arrives after the designer left the page still lands in it); it is also kept in the browser across reloads.
import { ref, watch } from "vue";

const KEY = "kbe.assistant.v1";
const MAX = 200; // messages kept

function restore(): any[] {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) || "[]");
    return Array.isArray(v) ? v : [];
  } catch {
    return [];
  }
}

export const assistantMsgs = ref<any[]>(restore());
export const assistantBusy = ref(false);
export const assistantMode = ref("");

watch(
  assistantMsgs,
  (msgs) => {
    try {
      // screenshots are large: they stay in this session only; a plan still waiting is not carried into a reload
      const keep = msgs.slice(-MAX).map(({ images, ...m }) => (m.pending?.state === "waiting" ? { ...m, pending: { ...m.pending, state: "cancelled" } } : m));
      localStorage.setItem(KEY, JSON.stringify(keep));
    } catch {
      /* storage full or blocked: the conversation still lives in this tab */
    }
  },
  { deep: true },
);

// When the conversation was last cleared: the exported log only holds model / tool calls after it.
const CLEARED_KEY = "kbe.assistant.clearedAt";
function restoreCleared(): string {
  try {
    return localStorage.getItem(CLEARED_KEY) || "";
  } catch {
    return "";
  }
}
export const assistantClearedAt = ref(restoreCleared());
watch(assistantClearedAt, (v) => {
  try {
    localStorage.setItem(CLEARED_KEY, v);
  } catch {
    /* blocked storage: kept for this tab */
  }
});
