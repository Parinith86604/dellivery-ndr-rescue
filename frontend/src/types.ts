export interface DashboardMetrics {
  sandbox_environment: boolean;
  total_ndrs: number;
  simulated_outreach_sessions: number;
  external_whatsapp_delivered: number;
  customer_replied_conversations: number;
  contacted_customers: number;
  resolved_conversations: number;
  rescued_shipments: number;
  rto_confirmed: number;
  opted_out: number;
  pending_human_intervention: number;
  rescue_percentage: number;
  avg_resolution_minutes: number;
  median_resolution_minutes: number;
  estimated_cost_per_rescued_inr: number;
  llm_mode: string;
  by_reason_code: Record<string, number>;
  by_outcome: Record<string, number>;
  by_language: Record<string, number>;
  by_brand: Array<{
    brand: string;
    total: number;
    rescued: number;
    rto: number;
    pending_human: number;
  }>;
}

export interface NdrListItem {
  ndr_id: string;
  awb: string;
  brand: string;
  reason_code: string;
  courier_remark: string;
  attempt_no: number;
  attempted_at: string | null;
  shipment_status: string;
  payment_mode: string;
  cod_amount: number;
  customer_name: string;
  phone_masked: string;
  city: string;
  pincode: string;
  conversation_id: string | null;
  conversation_status: string;
  language: string;
  outcome_action: string | null;
  needs_human: boolean;
  human_takeover: boolean;
  opted_out: boolean;
  next_attempt: { date: string; slot: string } | null;
}

export interface MessageItem {
  id: string;
  sender: "agent" | "customer" | "operator" | "system";
  text: string;
  language: string;
  intent: string | null;
  is_reminder: boolean;
  created_at: string;
}

export interface TmsWriteOp {
  id: string;
  action_type: string;
  idempotency_key: string;
  status: string;
  attempts: number;
  http_status: number | null;
  reconciled_from_timeline: boolean;
  last_error: string | null;
  request_payload: Record<string, unknown>;
  response_payload: Record<string, unknown> | null;
  updated_at: string;
}

export interface TimelineEvent {
  id: string;
  source: "tms" | "agent" | "ops";
  event_type: string;
  detail: string;
  event_at: string;
}

export interface ConversationDetail {
  conversation: {
    id: string;
    awb: string;
    ndr_id: string | null;
    brand: string;
    reason_code: string;
    language: string;
    status: string;
    state: string;
    collected_data: Record<string, unknown>;
    outcome_action: string | null;
    human_takeover: boolean;
    taken_over_by: string | null;
    needs_human: boolean;
    escalation_reason: string | null;
    reminder_sent: boolean;
    opted_out: boolean;
    llm_mode: string;
    estimated_cost_inr: number;
    voice_call_triggered: boolean;
    started_at: string;
    resolved_at: string | null;
  };
  shipment: {
    awb: string;
    brand: string;
    status: string;
    payment_mode: string;
    cod_amount: number;
    payment_link: string | null;
    address: {
      line1: string;
      landmark: string | null;
      city: string;
      pincode: string;
    };
    next_attempt: { date: string; slot: string } | null;
    opted_out: boolean;
    items: Array<{ sku: string; name: string; qty: number }>;
  } | null;
  customer: {
    name: string;
    phone_masked: string;
    preferred_language: string | null;
    opted_out: boolean;
  } | null;
  messages: MessageItem[];
  extracted_outcome: {
    action: string;
    payload: Record<string, unknown>;
    confirmed_by_customer: boolean;
  } | null;
  tms_writes: TmsWriteOp[];
  timeline: TimelineEvent[];
  operator_actions: Array<{
    id: string;
    operator_name: string;
    action_type: string;
    detail: string;
    created_at: string;
  }>;
}

export interface BrandConfigItem {
  brand: string;
  tone: "warm" | "concise" | "professional";
  supported_languages: string[];
  allowed_actions: string[];
  custom_greeting: string | null;
  escalation_contact: string;
  updated_at: string;
}
