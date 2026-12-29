// A task discussion's in-flight state lives here, outside the page, so switching pages and coming back keeps the
// message just sent, "thinking…", the draft and an unsent conclusion (the request goes on while the page is away).
import { reactive } from "vue";

export type ChatBusy = "" | "chat" | "conclude" | "send" | "action";
export type ChatState = { busy: ChatBusy; sent: any | null; input: string; conclusion: string | null };

const states = reactive<Record<string, ChatState>>({});

export function taskChatState(taskId: string | number): ChatState {
  const key = String(taskId);
  if (!states[key]) states[key] = { busy: "", sent: null, input: "", conclusion: null };
  return states[key];
}
