// Number of learned knowledge documents waiting for an administrator (sidebar badge).
import { ref } from "vue";
import { api } from "./api";

export const pendingReviews = ref(0);

export async function refreshReviewCount() {
  try {
    pendingReviews.value = (await api<{ pending: number }>("/api/kb/review/count")).pending;
  } catch {
    /* server not reachable: keep the last value */
  }
}
