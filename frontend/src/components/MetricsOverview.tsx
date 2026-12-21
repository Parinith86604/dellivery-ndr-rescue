import { Activity, AlertTriangle, CheckCircle2, Clock, IndianRupee, ShieldAlert, TrendingUp, Users } from "lucide-react";
import type { DashboardMetrics } from "../types";

interface Props {
  metrics: DashboardMetrics | null;
}

export function MetricsOverview({ metrics }: Props) {
  if (!metrics) {
    return (
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4 animate-pulse">
        {Array.from({ length: 8 }).map((_, i) => (
          <div key={i} className="h-24 rounded-xl bg-slate-900/80 border border-slate-800" />
        ))}
      </div>
    );
  }

  const cards = [
    {
      label: "Total Sandbox NDRs",
      value: metrics.total_ndrs.toLocaleString(),
      sub: `${metrics.simulated_outreach_sessions} simulated sessions · ${metrics.customer_replied_conversations} replied`,
      icon: Activity,
      tone: "text-sky-400",
    },
    {
      label: "External WhatsApp Sent",
      value: metrics.external_whatsapp_delivered.toLocaleString(),
      sub: "No WhatsApp BSP connected (web/eval simulator only)",
      icon: Users,
      tone: "text-slate-400",
    },
    {
      label: "TMS-Confirmed Rescues",
      value: metrics.rescued_shipments.toLocaleString(),
      sub: `${metrics.rescue_percentage}% of replied (${metrics.resolved_conversations} resolved)`,
      icon: TrendingUp,
      tone: "text-emerald-400",
    },
    {
      label: "RTO & Opt-Out (TMS)",
      value: `${metrics.rto_confirmed} / ${metrics.opted_out}`,
      sub: "Confirmed RTO / STOP opt-outs",
      icon: CheckCircle2,
      tone: "text-teal-400",
    },
    {
      label: "Pending Human Takeover",
      value: metrics.pending_human_intervention.toLocaleString(),
      sub: "Abuse, no-reply & escalations",
      icon: AlertTriangle,
      tone: metrics.pending_human_intervention > 0 ? "text-amber-400" : "text-slate-400",
    },
    {
      label: "Median Time to Resolve",
      value: `${metrics.median_resolution_minutes}m`,
      sub: `Avg: ${metrics.avg_resolution_minutes}m (sandbox session timing)`,
      icon: Clock,
      tone: "text-indigo-400",
    },
    {
      label: "AI Cost / Confirmed Rescue",
      value: `₹${metrics.estimated_cost_per_rescued_inr.toFixed(2)}`,
      sub: metrics.llm_mode === "deterministic_fallback" ? "Deterministic fallback (₹0 LLM spend)" : "Actual LLM token spend / rescue",
      icon: IndianRupee,
      tone: "text-emerald-400",
    },
    {
      label: "Safety & PII Posture",
      value: "PII Masked",
      sub: "STOP enforced · Zero false promises",
      icon: ShieldAlert,
      tone: "text-rose-400",
    },
  ];

  const reasonEntries = Object.entries(metrics.by_reason_code).sort((a, b) => b[1] - a[1]);
  const langEntries = Object.entries(metrics.by_language).sort((a, b) => b[1] - a[1]);
  const outcomeEntries = Object.entries(metrics.by_outcome).sort((a, b) => b[1] - a[1]);

  return (
    <div className="space-y-5">
      {metrics.sandbox_environment && (
        <div className="rounded-xl bg-sky-950/60 border border-sky-800/80 px-4 py-2.5 text-xs text-sky-200">
          <strong>Sandbox Environment Metrics:</strong> Conversations reflect simulated Web Chat and Evaluation API sessions backed by the Dellivery TMS Sandbox. Rescued counts strictly require confirmed TMS write operations (<code>succeeded</code> or <code>reconciled</code>). External WhatsApp BSP delivery is <strong>{metrics.external_whatsapp_delivered}</strong>.
        </div>
      )}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
        {cards.map((c) => {
          const Icon = c.icon;
          return (
            <div key={c.label} className="rounded-xl bg-slate-900/90 border border-slate-800 p-4 flex flex-col justify-between">
              <div className="flex items-center justify-between text-slate-400 text-xs font-medium uppercase tracking-wider">
                <span>{c.label}</span>
                <Icon className={`w-4 h-4 ${c.tone}`} />
              </div>
              <div className="mt-2 text-2xl font-bold text-white">{c.value}</div>
              <div className="mt-1 text-xs text-slate-400">{c.sub}</div>
            </div>
          );
        })}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="rounded-xl bg-slate-900/90 border border-slate-800 p-4">
          <h3 className="text-sm font-semibold text-slate-200 mb-3">NDR Failure Reasons</h3>
          <div className="space-y-2.5">
            {reasonEntries.map(([reason, count]) => {
              const pct = metrics.total_ndrs ? Math.round((count / metrics.total_ndrs) * 100) : 0;
              return (
                <div key={reason}>
                  <div className="flex justify-between text-xs text-slate-300 mb-1">
                    <span className="truncate pr-2">{reason}</span>
                    <span className="font-mono text-slate-400">{count} ({pct}%)</span>
                  </div>
                  <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden">
                    <div className="h-full bg-sky-500 rounded-full" style={{ width: `${pct}%` }} />
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <div className="rounded-xl bg-slate-900/90 border border-slate-800 p-4">
          <h3 className="text-sm font-semibold text-slate-200 mb-3">Outcomes & Statuses</h3>
          <div className="space-y-2">
            {outcomeEntries.map(([act, count]) => (
              <div key={act} className="flex items-center justify-between text-xs py-1 border-b border-slate-800/70 last:border-0">
                <span className="font-mono text-slate-300">{act}</span>
                <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-200 font-semibold">{count}</span>
              </div>
            ))}
          </div>
          <h4 className="text-xs font-semibold text-slate-400 uppercase tracking-wider mt-4 mb-2">Language Mix</h4>
          <div className="flex flex-wrap gap-2">
            {langEntries.map(([lang, count]) => (
              <span key={lang} className="px-2.5 py-1 rounded-md bg-slate-800 border border-slate-700 text-xs text-slate-200">
                {lang.toUpperCase()}: <strong>{count}</strong>
              </span>
            ))}
          </div>
        </div>

        <div className="rounded-xl bg-slate-900/90 border border-slate-800 p-4">
          <h3 className="text-sm font-semibold text-slate-200 mb-3">Brand Rescue Breakdown</h3>
          <div className="max-h-60 overflow-y-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-left text-slate-400 border-b border-slate-800">
                  <th className="pb-1.5">Brand</th>
                  <th className="pb-1.5 text-right">Total</th>
                  <th className="pb-1.5 text-right">Rescued</th>
                  <th className="pb-1.5 text-right">RTO</th>
                </tr>
              </thead>
              <tbody>
                {metrics.by_brand.map((b) => (
                  <tr key={b.brand} className="border-b border-slate-800/60 last:border-0 text-slate-300">
                    <td className="py-1.5 font-medium">{b.brand}</td>
                    <td className="py-1.5 text-right font-mono">{b.total}</td>
                    <td className="py-1.5 text-right font-mono text-emerald-400">{b.rescued}</td>
                    <td className="py-1.5 text-right font-mono text-rose-400">{b.rto}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
