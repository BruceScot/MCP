// Sidebar badges: learned knowledge waiting for an administrator, and unread notifications.
import { ref } from "vue";
import { api } from "./api";

export const pendingReviews = ref(0);
export const unreadNotes = ref(0);

export async function refreshReviewCount() {
  try {
    pendingReviews.value = (await api<{ pending: number }>("/api/kb/review/count")).pending;
  } catch {
    /* server not reachable: keep the last value */
  }
  try {
    unreadNotes.value = (await api<{ unread: number }>("/api/notifications")).unread;
  } catch {
    /* keep the last value */
  }
}
