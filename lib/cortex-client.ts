/**
 * Cortex AI TypeScript client for the external integration API
 * (Jarvis OS, DevForge AI and other service-to-service clients).
 *
 *   const cortex = new CortexClient({ baseUrl, token: "ctx_jarvis_..." });
 *   const answer = await cortex.ask("What does the sync pipeline do?");
 *   const task = await cortex.createResearchTask("Survey our auth design", { idempotencyKey: "run-1" });
 */

export interface CortexOptions {
  baseUrl: string;
  token: string;
  timeoutMs?: number;
}

export class CortexError extends Error {
  status: number;
  requestId: string;

  constructor(message: string, status: number, requestId: string) {
    super(message);
    this.name = "CortexError";
    this.status = status;
    this.requestId = requestId;
  }
}

export interface AskResponse {
  answer: string;
  citations: Array<Record<string, unknown>>;
  mode: string;
  insufficient: boolean;
  note: string;
  timings: Record<string, unknown>;
  request_id: string;
}

export interface IntegrationTask {
  id: string;
  kind: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  progress: number;
  detail: Record<string, unknown>;
  result: Record<string, unknown>;
  error: string | null;
}

const TERMINAL_STATES = new Set(["succeeded", "failed", "cancelled"]);

export class CortexClient {
  private baseUrl: string;
  private token: string;
  private timeoutMs: number;

  constructor(options: CortexOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, "");
    this.token = options.token;
    this.timeoutMs = options.timeoutMs ?? 30_000;
  }

  private async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const requestId = crypto.randomUUID();
    const response = await fetch(`${this.baseUrl}${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${this.token}`,
        "X-Request-Id": requestId,
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: AbortSignal.timeout(this.timeoutMs),
    });
    if (!response.ok) {
      const detail = await response.text().catch(() => response.statusText);
      let message = detail;
      try {
        message = JSON.parse(detail).detail ?? detail;
      } catch {
        /* keep raw text */
      }
      throw new CortexError(String(message), response.status, response.headers.get("x-request-id") ?? "");
    }
    const text = await response.text();
    return (text ? JSON.parse(text) : {}) as T;
  }

  health(): Promise<{ status: string; client: string; workspace: string }> {
    return this.request("GET", "/integration/v1/health");
  }

  ask(
    question: string,
    options: { spaceIds?: string[]; limit?: number; mode?: "grounded" | "balanced" | "broad" } = {},
  ): Promise<AskResponse> {
    return this.request("POST", "/integration/v1/ask", {
      question,
      space_ids: options.spaceIds ?? [],
      limit: options.limit ?? 8,
      mode: options.mode ?? "grounded",
    });
  }

  createResearchTask(
    question: string,
    options: {
      depth?: "quick" | "standard" | "deep";
      idempotencyKey?: string;
      webhookUrl?: string;
      spaceIds?: string[];
    } = {},
  ): Promise<{ task_id: string; project_id: string; status: string; reused: boolean }> {
    return this.request("POST", "/integration/v1/research/tasks", {
      question,
      depth: options.depth ?? "standard",
      idempotency_key: options.idempotencyKey ?? "",
      webhook_url: options.webhookUrl ?? "",
      space_ids: options.spaceIds ?? [],
    });
  }

  getTask(taskId: string): Promise<IntegrationTask> {
    return this.request("GET", `/integration/v1/tasks/${taskId}`);
  }

  listTasks(status?: string, limit = 20): Promise<{ tasks: IntegrationTask[] }> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (status) params.set("status", status);
    return this.request("GET", `/integration/v1/tasks?${params.toString()}`);
  }

  cancelTask(taskId: string): Promise<{ task_id: string; status: string; cancel_requested: boolean }> {
    return this.request("POST", `/integration/v1/tasks/${taskId}/cancel`);
  }

  async waitForTask(taskId: string, pollMs = 1000, timeoutMs = 900_000): Promise<IntegrationTask> {
    const deadline = Date.now() + timeoutMs;
    for (;;) {
      const task = await this.getTask(taskId);
      if (TERMINAL_STATES.has(task.status)) return task;
      if (Date.now() > deadline) throw new CortexError(`task ${taskId} timed out`, 0, "");
      await new Promise((resolve) => setTimeout(resolve, pollMs));
    }
  }

  static verifyWebhook(payload: string, timestamp: string, signature: string, secret: string): boolean {
    if (Math.abs(Date.now() / 1000 - Number(timestamp)) > 300) return false;
    const digest = createHmac("sha256", secret).update(`${timestamp}.${payload}`).digest("hex");
    return timingSafeEqual(Buffer.from(`sha256=${digest}`), Buffer.from(signature));
  }
}

import { createHmac, timingSafeEqual } from "node:crypto";
import { Buffer } from "node:buffer";
