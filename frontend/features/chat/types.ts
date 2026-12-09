export type PartStatus =
  | "pending"
  | "running"
  | "succeeded"
  | "failed"
  | "rejected"
  | "waiting_approval";

export type MessagePart =
  | { type: "text"; id: string; text: string }
  | { type: "reasoning-summary"; id: string; text: string }
  | { type: "tool"; id: string; toolCallId: string }
  | { type: "artifact"; id: string; artifactId: string; name?: string }
  | { type: "plan-review"; id: string; interruptId: string }
  | { type: "status"; id: string; label: string; status: PartStatus }
  | { type: "error"; id: string; title: string; detail: string };

export type ConversationMessage = {
  id: string;
  role: "user" | "assistant" | "system";
  agentId?: string;
  parts: MessagePart[];
  status: "streaming" | "completed" | "failed";
  createdAt?: string;
};
