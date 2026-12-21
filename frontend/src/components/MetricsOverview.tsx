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
      label: "Total NDR Events",
      value: metrics.total_ndrs.toLocaleString(),
      sub: `${metrics.contacted_customers} contacted`,
      icon: Activity,
      tone: "text-sky-400",
    },
    {
      label: "Rescued Shipments",
      value: metrics.rescued_shipments.toLocaleString(),
      sub: `${metrics.rescue_percentage}% rescue rate`,
      icon: TrendingUp,
      tone: "text-emerald-400",
    },
    {
      label: "Resolved Conversations",
      value: metrics.resolved_conversations.toLocaleString(),
      sub: `${metrics.rto_confirmed} RTO · ${metrics.opted_out} opted out`,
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
      sub: `Avg: ${metrics.avg_resolution_minutes}m (SLA <120m)`,
      icon: Clock,
      tone: "text-indigo-400",
    },
    {
      label: "Cost / Rescued Shipment",
      value: `₹${metrics.estimated_cost_per_rescued_inr.toFixed(2)}`,
      sub: metrics.llm_mode === "deterministic_fallback" ? "Deterministic NLU (budget ₹10)" : "LLM + NLU hybrid",
      icon: IndianRupee,
      tone: "text-emerald-400",
    },
    {
      label: "Active Languages",
      value: `${Object.keys(metrics.by_language).length || 4}`,
      sub: "EN · HI · Hinglish · TA",
      icon: Users,
      tone: "text-violet-400",
    },
    {
      label: "Safety Mode",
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
