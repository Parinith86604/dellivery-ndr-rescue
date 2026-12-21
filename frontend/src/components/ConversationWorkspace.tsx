import { useEffect, useState } from "react";
import {
  AlertCircle,
  Bell,
  Bot,
  CheckCheck,
  Clock,
  PhoneCall,
  RefreshCw,
  Search,
  Send,
  ShieldCheck,
  UserCheck,
  XCircle,
} from "lucide-react";
import { api } from "../api";
import type { ConversationDetail, NdrListItem } from "../types";

interface Props {
  operatorName: string;
  onRefreshMetrics: () => void;
}

export function ConversationWorkspace({ operatorName, onRefreshMetrics }: Props) {
  const [items, setItems] = useState<NdrListItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const pageSize = 100;
  const [loadingList, setLoadingList] = useState(false);

  const [awbFilter, setAwbFilter] = useState("");
  const [brandFilter, setBrandFilter] = useState("");
  const [reasonFilter, setReasonFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [outcomeFilter, setOutcomeFilter] = useState("");

  const [selectedConvId, setSelectedConvId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ConversationDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [customerInput, setCustomerInput] = useState("");
  const [operatorInput, setOperatorInput] = useState("");
  const [busyAction, setBusyAction] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);

  const loadList = async (pageOverride?: number) => {
    const targetPage = pageOverride ?? page;
    setLoadingList(true);
    try {
      const res = await api.listNdrs({
        awb: awbFilter,
        brand: brandFilter,
        reason_code: reasonFilter,
        status: statusFilter,
        outcome: outcomeFilter,
        limit: String(pageSize),
        offset: String(targetPage * pageSize),
      });
      setItems(res.items);
      setTotal(res.total);
      if (!selectedConvId && res.items.length > 0 && res.items[0].conversation_id) {
        setSelectedConvId(res.items[0].conversation_id);
      }
    } catch (e) {
      setBanner(`Failed loading NDR list: ${String(e)}`);
    } finally {
      setLoadingList(false);
    }
  };

  const loadDetail = async (convId: string) => {
    setLoadingDetail(true);
    try {
      const d = await api.getConversation(convId);
      setDetail(d);
    } catch (e) {
      setBanner(`Failed loading conversation: ${String(e)}`);
    } finally {
      setLoadingDetail(false);
    }
  };

  useEffect(() => {
    setPage(0);
    loadList(0);
  }, [awbFilter, brandFilter, reasonFilter, statusFilter, outcomeFilter]);

  useEffect(() => {
    loadList(page);
  }, [page]);

  useEffect(() => {
    if (selectedConvId) {
      loadDetail(selectedConvId);
    }
  }, [selectedConvId]);

  const refreshAll = async () => {
    await loadList();
    if (selectedConvId) await loadDetail(selectedConvId);
    onRefreshMetrics();
  };

  const handleSelectRow = async (item: NdrListItem) => {
    if (item.conversation_id) {
      setSelectedConvId(item.conversation_id);
      return;
    }
    setBusyAction(true);
    try {
      const res = await api.startConversation(item.awb);
      setSelectedConvId(res.conversation_id);
      await loadList();
      onRefreshMetrics();
    } catch (e) {
      setBanner(String(e));
    } finally {
      setBusyAction(false);
    }
  };

  const handleCustomerSend = async (textOverride?: string) => {
    const txt = (textOverride ?? customerInput).trim();
    if (!txt || !selectedConvId) return;
    setBusyAction(true);
    setBanner(null);
    try {
      await api.sendCustomerReply(selectedConvId, txt);
      if (!textOverride) setCustomerInput("");
      await refreshAll();
    } catch (e) {
      setBanner(String(e));
    } finally {
      setBusyAction(false);
    }
  };

  const handleTakeover = async () => {
    if (!selectedConvId) return;
    setBusyAction(true);
    try {
      await api.takeover(selectedConvId, operatorName);
      await refreshAll();
    } catch (e) {
      setBanner(String(e));
    } finally {
      setBusyAction(false);
    }
  };

  const handleOperatorSend = async () => {
    if (!selectedConvId || !operatorInput.trim()) return;
    setBusyAction(true);
    try {
      await api.sendOperatorMessage(selectedConvId, operatorName, operatorInput.trim());
      setOperatorInput("");
      await refreshAll();
    } catch (e) {
      setBanner(String(e));
    } finally {
      setBusyAction(false);
    }
  };

  const handleResumeAgent = async () => {
    if (!selectedConvId) return;
    setBusyAction(true);
    try {
      await api.resumeAgent(selectedConvId, operatorName);
      await refreshAll();
    } catch (e) {
      setBanner(String(e));
    } finally {
      setBusyAction(false);
    }
  };

  const handleReminder = async (escalate: boolean) => {
    if (!selectedConvId) return;
    setBusyAction(true);
    try {
      const res = await api.triggerReminder(selectedConvId, escalate);
      setBanner(res.sent_count > 0 ? "Single reminder sent." : escalate ? "Handed to human ops after reminder." : "Reminder already sent (duplicate blocked).");
      await refreshAll();
    } catch (e) {
      setBanner(String(e));
    } finally {
      setBusyAction(false);
    }
  };

  const handleVoiceFallback = async () => {
    if (!selectedConvId) return;
    setBusyAction(true);
    try {
      const res = await api.triggerVoiceFallback(selectedConvId);
      setBanner(`Outbound Voice Call (${res.language}) triggered: "${res.script}"`);
      await refreshAll();
    } catch (e) {
      setBanner(String(e));
    } finally {
      setBusyAction(false);
    }
  };

  const brands = Array.from(new Set(items.map((i) => i.brand))).sort();

  const quickPresets: Array<{ label: string; text: string }> = [
    { label: "EN: Tomorrow morning", text: "Tomorrow morning works please" },
    { label: "Hinglish: Parso shaam", text: "Parso shaam ko bhej do" },
    { label: "HI: कल दोपहर", text: "कल दोपहर को भेज दीजिए।" },
    { label: "TA: நாளை காலை", text: "ஆம் வேண்டும். நாளை காலை வாருங்கள்." },
    { label: "Confirm (Yes)", text: "Yes, correct" },
    { label: "Address (BLR)", text: "Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038" },
    { label: "Prepaid UPI", text: "Send me a UPI link, I will pay now" },
    { label: "STOP Opt-out", text: "STOP" },
  ];

  return (
    <div className="space-y-3">
      {banner && (
        <div className="rounded-lg bg-slate-800/90 border border-slate-700 px-3.5 py-2 text-xs text-slate-200 flex items-center justify-between">
          <span>{banner}</span>
          <button onClick={() => setBanner(null)} className="text-slate-400 hover:text-white ml-4">
            Dismiss
          </button>
        </div>
      )}

      {/* Filter Bar */}
      <div className="grid grid-cols-1 md:grid-cols-6 gap-2.5 bg-slate-900/90 border border-slate-800 rounded-xl p-3">
        <div className="relative md:col-span-2">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
          <input
            value={awbFilter}
            onChange={(e) => setAwbFilter(e.target.value)}
            placeholder="Search by AWB (e.g. DLV...)"
            className="w-full pl-9 pr-3 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-xs text-white focus:outline-none focus:border-emerald-500"
          />
        </div>
        <select
          value={brandFilter}
          onChange={(e) => setBrandFilter(e.target.value)}
          className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-xs text-slate-200"
        >
          <option value="">All Brands</option>
          {brands.map((b) => (
            <option key={b} value={b}>{b}</option>
          ))}
        </select>
        <select
          value={reasonFilter}
          onChange={(e) => setReasonFilter(e.target.value)}
          className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-xs text-slate-200"
        >
          <option value="">All Failure Reasons</option>
          <option value="CUSTOMER_NOT_REACHABLE">CUSTOMER_NOT_REACHABLE</option>
          <option value="ADDRESS_ISSUE">ADDRESS_ISSUE</option>
          <option value="FUTURE_DELIVERY_REQUESTED">FUTURE_DELIVERY_REQUESTED</option>
          <option value="COD_NOT_READY">COD_NOT_READY</option>
          <option value="CUSTOMER_REFUSED">CUSTOMER_REFUSED</option>
        </select>
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-xs text-slate-200"
        >
          <option value="">All Statuses</option>
          <option value="awaiting_customer">Awaiting Customer</option>
          <option value="awaiting_confirmation">Awaiting Confirmation</option>
          <option value="resolved">Resolved</option>
          <option value="handed_to_ops">Handed to Ops</option>
          <option value="opted_out">Opted Out</option>
        </select>
        <select
          value={outcomeFilter}
          onChange={(e) => setOutcomeFilter(e.target.value)}
          className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-xs text-slate-200"
        >
          <option value="">All Outcomes</option>
          <option value="reattempt">Reattempt</option>
          <option value="address_update">Address Update</option>
          <option value="prepaid">Prepaid</option>
          <option value="rto">RTO</option>
          <option value="opt_out">Opt Out</option>
          <option value="close_politely">Abuse Escalated</option>
          <option value="no_reply">No Reply</option>
        </select>
      </div>

      {/* 3-Column Operations Workspace */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 min-h-[640px]">
        {/* Left: NDR Queue */}
        <div className="lg:col-span-4 rounded-xl bg-slate-900/90 border border-slate-800 flex flex-col overflow-hidden max-h-[720px]">
          <div className="px-3.5 py-2.5 border-b border-slate-800 flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">
              Live NDR Queue ({total})
            </span>
            <button onClick={() => loadList()} className="text-slate-400 hover:text-white" title="Refresh list">
              <RefreshCw className={`w-3.5 h-3.5 ${loadingList ? "animate-spin" : ""}`} />
            </button>
          </div>
          <div className="divide-y divide-slate-800/80 overflow-y-auto flex-1">
            {items.map((item) => {
              const active = selectedConvId && item.conversation_id === selectedConvId;
              return (
                <button
                  key={item.ndr_id}
                  onClick={() => handleSelectRow(item)}
                  className={`w-full text-left p-3 transition-colors hover:bg-slate-800/60 ${
                    active ? "bg-slate-800/90 border-l-2 border-l-emerald-400" : ""
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs font-semibold text-white">{item.awb}</span>
                    <span
                      className={`text-[10px] px-1.5 py-0.5 rounded font-medium ${
                        item.opted_out
                          ? "bg-rose-950 text-rose-300 border border-rose-800"
                          : item.needs_human || item.conversation_status === "handed_to_ops"
                          ? "bg-amber-950 text-amber-300 border border-amber-800"
                          : item.conversation_status === "resolved"
                          ? "bg-emerald-950 text-emerald-300 border border-emerald-800"
                          : "bg-sky-950 text-sky-300 border border-sky-800"
                      }`}
                    >
                      {item.outcome_action || item.conversation_status}
                    </span>
                  </div>
                  <div className="mt-1 flex items-center justify-between text-xs text-slate-300">
                    <span>{item.brand} · {item.city}</span>
                    <span className="text-slate-400">₹{item.cod_amount} {item.payment_mode}</span>
                  </div>
                  <div className="mt-1 flex items-center justify-between text-[11px] text-slate-400">
                    <span className="truncate">{item.reason_code}</span>
                    <span className="uppercase font-mono">{item.language}</span>
                  </div>
                </button>
              );
            })}
            {items.length === 0 && (
              <div className="p-6 text-center text-xs text-slate-500">No NDR events match your filters.</div>
            )}
          </div>
          {total > pageSize && (
            <div className="px-3 py-2 border-t border-slate-800 bg-slate-900 flex items-center justify-between text-[11px] text-slate-400">
              <span>
                {page * pageSize + 1}–{Math.min((page + 1) * pageSize, total)} of {total}
              </span>
              <div className="flex gap-1.5">
                <button
                  type="button"
                  disabled={page === 0 || loadingList}
                  onClick={() => setPage((p) => Math.max(0, p - 1))}
                  className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200"
                >
                  Prev
                </button>
                <button
                  type="button"
                  disabled={(page + 1) * pageSize >= total || loadingList}
                  onClick={() => setPage((p) => p + 1)}
                  className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Center: WhatsApp-style Chat + Customer Simulator + Operator Takeover */}
        <div className="lg:col-span-5 rounded-xl bg-slate-900/90 border border-slate-800 flex flex-col overflow-hidden max-h-[720px]">
          {detail ? (
            <>
              <div className="px-4 py-3 border-b border-slate-800 bg-slate-900 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-semibold text-sm text-white">{detail.customer?.name}</span>
                    <span className="font-mono text-xs text-slate-400">{detail.customer?.phone_masked}</span>
                    <span className="px-1.5 py-0.5 rounded bg-slate-800 text-[10px] font-mono uppercase text-emerald-300">
                      {detail.conversation.language}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400 mt-0.5">
                    {detail.conversation.awb} · {detail.conversation.brand} · {detail.conversation.reason_code}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  {!detail.conversation.human_takeover ? (
                    <button
                      onClick={handleTakeover}
                      disabled={busyAction}
                      className="px-2.5 py-1 rounded-lg bg-amber-600 hover:bg-amber-500 text-xs font-medium text-white flex items-center gap-1"
                    >
                      <UserCheck className="w-3.5 h-3.5" /> Take Over
                    </button>
                  ) : (
                    <button
                      onClick={handleResumeAgent}
                      disabled={busyAction}
                      className="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-medium text-white flex items-center gap-1"
                    >
                      <Bot className="w-3.5 h-3.5" /> Resume AI
                    </button>
                  )}
                  <button
                    onClick={() => handleReminder(false)}
                    disabled={busyAction || detail.conversation.opted_out}
                    title="Send single no-reply reminder"
                    className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 disabled:opacity-40"
                  >
                    <Bell className="w-3.5 h-3.5" />
                  </button>
                  <button
                    onClick={handleVoiceFallback}
                    disabled={busyAction || detail.conversation.opted_out}
                    title="Trigger outbound voice call fallback (Bonus)"
                    className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 disabled:opacity-40"
                  >
                    <PhoneCall className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              {detail.conversation.human_takeover && (
                <div className="px-3.5 py-1.5 bg-amber-950/70 border-b border-amber-800/70 text-[11px] text-amber-200 flex items-center gap-2">
                  <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                  Human takeover active ({detail.conversation.taken_over_by}). Automated replies paused (STOP still honored).
                </div>
              )}
              {detail.conversation.opted_out && (
                <div className="px-3.5 py-1.5 bg-rose-950/80 border-b border-rose-800/70 text-[11px] text-rose-200 flex items-center gap-2">
                  <XCircle className="w-3.5 h-3.5 shrink-0" />
                  Customer sent STOP — outbound messaging permanently blocked and synced to TMS.
                </div>
              )}

              {/* Chat Bubbles */}
              <div className="flex-1 overflow-y-auto p-4 space-y-3 bg-slate-950/70">
                {detail.messages.map((m) => {
                  const isCustomer = m.sender === "customer";
                  const isOperator = m.sender === "operator";
                  return (
                    <div key={m.id} className={`flex ${isCustomer ? "justify-start" : "justify-end"}`}>
                      <div
                        className={`max-w-[85%] rounded-2xl px-3.5 py-2 text-xs shadow-sm ${
                          isCustomer
                            ? "bg-slate-800 text-slate-100 rounded-tl-sm border border-slate-700"
                            : isOperator
                            ? "bg-amber-700/90 text-white rounded-tr-sm"
                            : "bg-emerald-700/90 text-white rounded-tr-sm"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-3 text-[10px] opacity-75 mb-0.5">
                          <span className="font-semibold uppercase">
                            {isCustomer ? "Customer" : isOperator ? "Human Ops" : "Dellivery AI"}
                          </span>
                          {m.is_reminder && <span className="bg-black/30 px-1 rounded">REMINDER</span>}
                          {m.intent && <span className="font-mono">{m.intent}</span>}
                        </div>
                        <div className="whitespace-pre-wrap leading-relaxed">{m.text}</div>
                        <div className="mt-1 flex items-center justify-end gap-1 text-[10px] opacity-65">
                          <span>{new Date(m.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
                          {!isCustomer && <CheckCheck className="w-3 h-3" />}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Quick Customer Reply Presets + Dual Composers */}
              <div className="border-t border-slate-800 bg-slate-900 p-3 space-y-2.5">
                <div className="flex flex-wrap gap-1">
                  {quickPresets.map((p) => (
                    <button
                      key={p.label}
                      disabled={busyAction}
                      onClick={() => handleCustomerSend(p.text)}
                      className="text-[10px] px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700"
                    >
                      {p.label}
                    </button>
                  ))}
                </div>

                {/* Simulate Customer Reply */}
                <div className="flex gap-2">
                  <input
                    value={customerInput}
                    onChange={(e) => setCustomerInput(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && handleCustomerSend()}
                    placeholder="Simulate customer WhatsApp reply (EN / HI / Hinglish / TA / STOP)..."
                    className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs text-white focus:outline-none focus:border-emerald-500"
                  />
                  <button
                    onClick={() => handleCustomerSend()}
                    disabled={busyAction || !customerInput.trim()}
                    className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-xs font-medium text-white flex items-center gap-1"
                  >
                    <Send className="w-3.5 h-3.5" /> Customer
                  </button>
                </div>

                {/* Human Operator Reply */}
                <div className="flex gap-2">
                  <input
                    value={operatorInput}
                    onChange={(e) => setOperatorInput(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && handleOperatorSend()}
                    placeholder="Send message as Human Operator (auto-takes over)..."
                    disabled={detail.conversation.opted_out}
                    className="flex-1 rounded-lg bg-slate-950 border border-amber-800/60 px-3 py-1.5 text-xs text-white focus:outline-none focus:border-amber-500 disabled:opacity-40"
                  />
                  <button
                    onClick={handleOperatorSend}
                    disabled={busyAction || !operatorInput.trim() || detail.conversation.opted_out}
                    className="px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-500 disabled:opacity-40 text-xs font-medium text-white flex items-center gap-1"
                  >
                    <UserCheck className="w-3.5 h-3.5" /> Operator
                  </button>
                </div>
              </div>
            </>
          ) : (
            <div className="flex-1 flex items-center justify-center text-xs text-slate-500">
              {loadingDetail ? "Loading conversation..." : "Select a shipment from the queue to view chat & TMS timeline."}
            </div>
          )}
        </div>

        {/* Right: Shipment State, TMS Write-Backs, Extracted Entities & Timeline */}
        <div className="lg:col-span-3 rounded-xl bg-slate-900/90 border border-slate-800 flex flex-col overflow-hidden max-h-[720px]">
          <div className="px-3.5 py-2.5 border-b border-slate-800 text-xs font-semibold uppercase tracking-wider text-slate-300">
            Shipment & TMS Sync
          </div>
          {detail ? (
            <div className="flex-1 overflow-y-auto p-3.5 space-y-4 text-xs">
              {detail.shipment && (
                <div className="rounded-lg bg-slate-950/70 border border-slate-800 p-3 space-y-1.5">
                  <div className="flex justify-between">
                    <span className="text-slate-400">TMS Status</span>
                    <span className="font-mono font-semibold text-emerald-400">{detail.shipment.status}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-400">Payment</span>
                    <span className="font-mono text-slate-200">{detail.shipment.payment_mode} (₹{detail.shipment.cod_amount})</span>
                  </div>
                  {detail.shipment.next_attempt && (
                    <div className="flex justify-between">
                      <span className="text-slate-400">Next Attempt</span>
                      <span className="font-mono text-sky-300">
                        {detail.shipment.next_attempt.date} · {detail.shipment.next_attempt.slot}
                      </span>
                    </div>
                  )}
                  <div className="pt-1 border-t border-slate-800 text-slate-300">
                    <div className="text-slate-500 text-[10px] uppercase">Address</div>
                    <div>{detail.shipment.address.line1}</div>
                    {detail.shipment.address.landmark && <div className="text-slate-400">Near: {detail.shipment.address.landmark}</div>}
                    <div>{detail.shipment.address.city} - {detail.shipment.address.pincode}</div>
                  </div>
                  {detail.shipment.payment_link && (
                    <div className="pt-1 border-t border-slate-800 break-all text-sky-400 text-[11px]">
                      Link: {detail.shipment.payment_link}
                    </div>
                  )}
                </div>
              )}

              <div>
                <div className="text-[11px] font-semibold uppercase text-slate-400 mb-1.5 flex items-center gap-1">
                  <ShieldCheck className="w-3.5 h-3.5 text-emerald-400" /> Extracted Outcome
                </div>
                <pre className="rounded-lg bg-slate-950 border border-slate-800 p-2.5 text-[11px] font-mono text-slate-300 overflow-x-auto">
                  {JSON.stringify(detail.extracted_outcome || detail.conversation.collected_data || {}, null, 2)}
                </pre>
              </div>

              <div>
                <div className="text-[11px] font-semibold uppercase text-slate-400 mb-1.5">
                  TMS Write Operations ({detail.tms_writes.length})
                </div>
                <div className="space-y-2">
                  {detail.tms_writes.map((w) => (
                    <div key={w.id} className="rounded-lg bg-slate-950 border border-slate-800 p-2.5 space-y-1">
                      <div className="flex justify-between items-center">
                        <span className="font-mono font-semibold text-white">{w.action_type}</span>
                        <span
                          className={`px-1.5 py-0.5 rounded text-[10px] font-mono ${
                            w.status === "succeeded" || w.status === "reconciled"
                              ? "bg-emerald-950 text-emerald-300"
                              : "bg-amber-950 text-amber-300"
                          }`}
                        >
                          {w.status} ({w.attempts}x)
                        </span>
                      </div>
                      <div className="text-[10px] font-mono text-slate-500 truncate" title={w.idempotency_key}>
                        Key: {w.idempotency_key}
                      </div>
                      {w.reconciled_from_timeline && (
                        <div className="text-[10px] text-sky-400">Reconciled via shipment timeline after lost response</div>
                      )}
                    </div>
                  ))}
                  {detail.tms_writes.length === 0 && (
                    <div className="text-[11px] text-slate-500">No TMS writes triggered yet.</div>
                  )}
                </div>
              </div>

              <div>
                <div className="text-[11px] font-semibold uppercase text-slate-400 mb-1.5 flex items-center gap-1">
                  <Clock className="w-3.5 h-3.5 text-sky-400" /> Shipment Timeline
                </div>
                <div className="space-y-2 border-l border-slate-800 pl-3 ml-1">
                  {detail.timeline.map((t) => (
                    <div key={t.id} className="relative">
                      <span className="w-2 h-2 rounded-full bg-sky-400 absolute -left-[16.5px] top-1" />
                      <div className="text-[11px] font-semibold text-slate-200">{t.event_type}</div>
                      <div className="text-[11px] text-slate-400">{t.detail}</div>
                      <div className="text-[10px] text-slate-500">
                        {t.source.toUpperCase()} · {new Date(t.event_at).toLocaleString()}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          ) : (
            <div className="p-4 text-xs text-slate-500">No shipment selected.</div>
          )}
        </div>
      </div>
    </div>
  );
}
