import type {
  AssistantStatus,
  AuditEntry,
  ChatReply,
  ChatTurn,
  SowConfirmInput,
  SowDraft,
  Contract,
  ContractInput,
  ContractListItem,
  ContractStatus,
  ContractType,
  Counterparty,
  Obligation,
  PendingStep,
  ApprovalStep,
  Summary,
  User,
  Version,
} from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
    this.name = "ApiError";
  }
}

export interface TokenStore {
  get(): string | null;
  set(token: string): void;
  clear(): void;
}

export const memoryTokenStore = (): TokenStore => {
  let token: string | null = null;
  return { get: () => token, set: (t) => (token = t) as unknown as void, clear: () => (token = null) as unknown as void };
};

export const localTokenStore = (key = "clm_token"): TokenStore => ({
  get: () => localStorage.getItem(key),
  set: (t) => localStorage.setItem(key, t),
  clear: () => localStorage.removeItem(key),
});

interface ApiOptions {
  baseUrl?: string;
  fetchFn?: typeof fetch;
  tokens?: TokenStore;
  onUnauthorized?: () => void;
}

export interface ContractFilters {
  status?: ContractStatus | "";
  contract_type?: ContractType | "";
  q?: string;
}

async function errorMessage(res: Response): Promise<string> {
  try {
    const body = await res.json();
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail
        .map((d: { loc?: (string | number)[]; msg: string }) => {
          const field = d.loc?.filter((p) => p !== "body").join(".");
          const msg = d.msg.replace(/^Value error, /, "");
          return field ? `${field}: ${msg}` : msg;
        })
        .join("; ");
    }
  } catch {
    /* non-JSON error body */
  }
  return res.statusText || `Request failed (${res.status})`;
}

export function createApi(options: ApiOptions = {}) {
  const baseUrl = options.baseUrl ?? "";
  const fetchFn = options.fetchFn ?? ((input, init) => fetch(input, init));
  const tokens = options.tokens ?? memoryTokenStore();

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(init.headers);
    const token = tokens.get();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const isJsonBody = typeof init.body === "string";
    if (isJsonBody && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");

    const res = await fetchFn(baseUrl + path, { ...init, headers });
    if (res.status === 401) {
      tokens.clear();
      options.onUnauthorized?.();
    }
    if (!res.ok) throw new ApiError(res.status, await errorMessage(res));
    if (res.status === 204) return undefined as T;
    const contentType = res.headers.get("Content-Type") ?? "";
    return (contentType.includes("application/json") ? res.json() : res.blob()) as Promise<T>;
  }

  const post = <T>(path: string, body?: unknown) =>
    request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
  const patch = <T>(path: string, body: unknown) => request<T>(path, { method: "PATCH", body: JSON.stringify(body) });

  return {
    tokens,
    async login(email: string, password: string): Promise<void> {
      const body = new URLSearchParams({ username: email, password });
      const res = await request<{ access_token: string }>("/api/auth/token", { method: "POST", body });
      tokens.set(res.access_token);
    },
    logout: () => tokens.clear(),
    me: () => request<User>("/api/auth/me"),
    listUsers: () => request<User[]>("/api/users"),

    listCounterparties: () => request<Counterparty[]>("/api/counterparties"),
    createCounterparty: (body: Partial<Counterparty> & { name: string }) =>
      post<Counterparty>("/api/counterparties", body),

    listContracts(filters: ContractFilters = {}) {
      const params = new URLSearchParams();
      Object.entries(filters).forEach(([k, v]) => v && params.set(k, String(v)));
      const qs = params.toString();
      return request<ContractListItem[]>(`/api/contracts${qs ? `?${qs}` : ""}`);
    },
    getContract: (id: number) => request<Contract>(`/api/contracts/${id}`),
    createContract: (body: ContractInput) => post<Contract>("/api/contracts", body),
    updateContract: (id: number, body: Partial<ContractInput>) => patch<Contract>(`/api/contracts/${id}`, body),

    uploadVersion(contractId: number, file: File) {
      const form = new FormData();
      form.append("file", file);
      return request<Version>(`/api/contracts/${contractId}/versions`, { method: "POST", body: form });
    },
    downloadVersion: (contractId: number, versionId: number) =>
      request<Blob>(`/api/contracts/${contractId}/versions/${versionId}/download`),

    submit: (id: number) => post<Contract>(`/api/contracts/${id}/submit`),
    sendForSignature: (id: number) => post<Contract>(`/api/contracts/${id}/sign`),
    terminate: (id: number) => post<Contract>(`/api/contracts/${id}/terminate`),

    pendingApprovals: () => request<PendingStep[]>("/api/approvals/pending"),
    decide: (stepId: number, decision: "approve" | "reject", comments?: string) =>
      post<ApprovalStep>(`/api/approvals/${stepId}/decision`, { decision, comments: comments || null }),

    listObligations: (contractId: number) => request<Obligation[]>(`/api/contracts/${contractId}/obligations`),
    createObligation: (contractId: number, body: { description: string; due_date?: string | null; responsible_id?: number | null }) =>
      post<Obligation>(`/api/contracts/${contractId}/obligations`, body),
    updateObligation: (id: number, body: Partial<Pick<Obligation, "status" | "description" | "due_date">>) =>
      patch<Obligation>(`/api/obligations/${id}`, body),

    audit: (contractId: number) => request<AuditEntry[]>(`/api/contracts/${contractId}/audit`),
    summary: () => request<Summary>("/api/dashboard/summary"),

    assistantStatus: () => request<AssistantStatus>("/api/assistant/status"),
    chat: (message: string, history: ChatTurn[] = []) =>
      post<ChatReply>("/api/assistant/chat", { message, history }),

    extractSow(file: File) {
      const form = new FormData();
      form.append("file", file);
      return request<SowDraft>("/api/sow/extract", { method: "POST", body: form });
    },
    confirmSow(file: File, data: SowConfirmInput) {
      const form = new FormData();
      form.append("file", file);
      form.append("data", JSON.stringify(data));
      return request<Contract>("/api/sow/confirm", { method: "POST", body: form });
    },
    expiring: (days = 90) => request<ContractListItem[]>(`/api/dashboard/expiring?days=${days}`),
  };
}

export type Api = ReturnType<typeof createApi>;
