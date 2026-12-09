// Mirrors backend/app/schemas.py. Regenerate from /openapi.json with openapi-typescript if preferred.
export type Role = "requester" | "legal" | "finance" | "executive" | "admin";
export type ContractStatus =
  | "draft"
  | "pending_approval"
  | "approved"
  | "out_for_signature"
  | "active"
  | "expired"
  | "terminated";
export type ContractType = "nda" | "msa" | "sow" | "vendor" | "employment" | "other";
export type StepStatus = "pending" | "approved" | "rejected" | "cancelled";

export interface User {
  id: number;
  email: string;
  full_name: string;
  role: Role;
}

export interface Counterparty {
  id: number;
  name: string;
  registration_no: string | null;
  address: string | null;
  contact_email: string | null;
}

export interface Version {
  id: number;
  version_no: number;
  filename: string;
  content_type: string;
  size_bytes: number;
  created_at: string;
  uploaded_by: User;
}

export interface ApprovalStep {
  id: number;
  round: number;
  step_order: number;
  role: Role;
  status: StepStatus;
  approver: User | null;
  comments: string | null;
  decided_at: string | null;
}

export interface ContractListItem {
  id: number;
  title: string;
  contract_type: ContractType;
  status: ContractStatus;
  value: string | null;
  currency: string;
  start_date: string | null;
  end_date: string | null;
  owner: User;
  counterparty: Counterparty | null;
}

export interface Contract extends ContractListItem {
  auto_renew: boolean;
  renewal_term_months: number;
  notice_period_days: number;
  payment_terms?: string | null;
  approval_round: number;
  esign_envelope_id: string | null;
  signed_at: string | null;
  created_at: string;
  updated_at: string;
  versions: Version[];
  approval_steps: ApprovalStep[];
}

export interface ContractInput {
  title: string;
  contract_type: ContractType;
  counterparty_id?: number | null;
  value?: string | null;
  currency?: string;
  start_date?: string | null;
  end_date?: string | null;
  auto_renew?: boolean;
  renewal_term_months?: number;
  notice_period_days?: number;
  payment_terms?: string | null;
}

export interface PendingStep extends ApprovalStep {
  contract: ContractListItem;
}

export interface Obligation {
  id: number;
  contract_id: number;
  description: string;
  due_date: string | null;
  status: "open" | "completed";
  responsible: User | null;
}

export interface AuditEntry {
  id: number;
  action: string;
  details: Record<string, unknown> | null;
  created_at: string;
  user: User | null;
}

export interface Summary {
  total: number;
  by_status: Record<ContractStatus, number>;
  expiring_90_days: number;
  my_pending_approvals: number;
}

// --- AI assistant ---------------------------------------------------------------
export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
}

export interface ChatSource {
  contract_id: number;
  title: string;
}

export interface ChatReply {
  answer: string;
  refused: boolean;
  mode: "generative" | "search" | "refused";
  sources: ChatSource[];
}

export interface AssistantStatus {
  mode: "generative" | "search";
  provider: string | null;
}

// --- SOW import ------------------------------------------------------------------
export type SowFieldName =
  | "title" | "counterparty_name" | "client_name" | "start_date" | "end_date"
  | "value" | "currency" | "payment_terms" | "notice_period_days";

export interface ExtractedField {
  value: string | number | null;
  evidence: string | null;
}

export interface SowDraft {
  filename: string;
  method: string;
  pages: number;
  fields: Record<SowFieldName, ExtractedField>;
  deliverables: string[];
  missing: string[];
  text_preview: string;
  warning: string | null;
}

export interface SowConfirmInput {
  title: string;
  counterparty_name: string | null;
  value: string | null;
  currency: string;
  start_date: string | null;
  end_date: string | null;
  notice_period_days: number;
  payment_terms: string | null;
  deliverables: string[];
  edited_fields: string[];
  reviewed: boolean;
}
