import { useEffect, useState } from "react";
import { CheckCircle2, MapPin, Shield } from "lucide-react";
import { api } from "../api";

export function EvalAndSafetyPanel() {
  const [evalData, setEvalData] = useState<Record<string, unknown> | null>(null);
  const [writes, setWrites] = useState<Array<Record<string, unknown>>>([]);
  const [pincode, setPincode] = useState("560038");
  const [pinRes, setPinRes] = useState<{ pincode: string; valid: boolean; serviceable: boolean } | null>(null);
  const [pinErr, setPinErr] = useState<string | null>(null);

  useEffect(() => {
    api.evalSummary().then(setEvalData).catch(() => {});
    api.recentWrites().then(setWrites).catch(() => {});
  }, []);

  const checkPin = async () => {
    setPinErr(null);
    try {
      const r = await api.checkPincode(pincode.trim());
      setPinRes(r);
    } catch (e) {
      setPinErr(String(e));
    }
  };

  const byLang = (evalData?.by_language || {}) as Record<string, { total: number; passed: number; accuracy_pct: number }>;
  const byAct = (evalData?.by_action || {}) as Record<string, { total: number; passed: number; accuracy_pct: number }>;

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* Pincode Serviceability Check Tool (Bonus) */}
        <div className="rounded-xl bg-slate-900/90 border border-slate-800 p-4 space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <MapPin className="w-4 h-4 text-emerald-400" /> Live TMS Pincode Serviceability Lookup
          </div>
          <div className="flex gap-2">
            <input
              value={pincode}
              onChange={(e) => setPincode(e.target.value)}
              placeholder="Enter 6-digit pincode (e.g. 560038 or 560000)"
              className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs text-white"
            />
            <button onClick={checkPin} className="px-3.5 py-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-xs font-medium text-white">
              Verify Pincode
            </button>
          </div>
          {pinErr && <div className="text-xs text-amber-400">{pinErr}</div>}
          {pinRes && (
            <div className="rounded-lg bg-slate-950 border border-slate-800 p-3 text-xs flex items-center justify-between">
              <span className="font-mono text-white">Pincode: {pinRes.pincode}</span>
              <span className={pinRes.valid && pinRes.serviceable ? "text-emerald-400 font-semibold" : "text-rose-400 font-semibold"}>
                {pinRes.valid && pinRes.serviceable ? "VALID & SERVICEABLE" : pinRes.valid ? "VALID BUT NOT SERVICEABLE" : "INVALID FORMAT"}
              </span>
            </div>
          )}
        </div>

        {/* Safety & Privacy Controls */}
        <div className="rounded-xl bg-slate-900/90 border border-slate-800 p-4 space-y-2.5 text-xs">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Shield className="w-4 h-4 text-rose-400" /> Active Safety & Compliance Guardrails
          </div>
          <ul className="space-y-1.5 text-slate-300">
            <li className="flex items-center gap-2"><CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" /> Phone numbers stored only as SHA-256 hash + masked (`91******21`).</li>
            <li className="flex items-center gap-2"><CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" /> PII redaction filter applied to all Python logs and LLM prompts.</li>
            <li className="flex items-center gap-2"><CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" /> STOP / opt-out persisted in PostgreSQL/SQLite and synced to TMS.</li>
            <li className="flex items-center gap-2"><CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" /> Outbound promise blocker prevents unauthorized discounts or refunds.</li>
            <li className="flex items-center gap-2"><CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" /> Idempotency keys + shipment timeline reconciliation prevent double reattempts.</li>
          </ul>
        </div>
      </div>

      {/* 300-Case Evaluation Harness Summary */}
      <div className="rounded-xl bg-slate-900/90 border border-slate-800 p-4 space-y-3">
        <h3 className="text-sm font-semibold text-white">300-Conversation Evaluation Harness</h3>
        {evalData?.available ? (
          <div className="space-y-4">
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3 text-xs">
              <div className="rounded-lg bg-slate-950 p-3 border border-slate-800">
                <div className="text-slate-400">Overall Accuracy</div>
                <div className="text-xl font-bold text-emerald-400">{String(evalData.overall_accuracy_pct)}%</div>
              </div>
              <div className="rounded-lg bg-slate-950 p-3 border border-slate-800">
                <div className="text-slate-400">Passed</div>
                <div className="text-xl font-bold text-white">{String(evalData.passed)} / {String(evalData.total_conversations)}</div>
              </div>
              <div className="rounded-lg bg-slate-950 p-3 border border-slate-800">
                <div className="text-slate-400">Partial / Failed</div>
                <div className="text-xl font-bold text-amber-400">{String(evalData.partial)} / {String(evalData.failed)}</div>
              </div>
              <div className="rounded-lg bg-slate-950 p-3 border border-slate-800">
                <div className="text-slate-400">Deterministic Cost</div>
                <div className="text-xl font-bold text-emerald-400">₹{String(evalData.actual_ai_cost_per_rescued_inr)}</div>
              </div>
              <div className="rounded-lg bg-slate-950 p-3 border border-slate-800">
                <div className="text-slate-400">Projected LLM Cost</div>
                <div className="text-xl font-bold text-sky-400">~₹{String(evalData.projected_llm_cost_per_rescued_inr)}</div>
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
              <div>
                <h4 className="font-semibold text-slate-300 mb-2">By Language</h4>
                <div className="space-y-1.5">
                  {Object.entries(byLang).map(([lang, s]) => (
                    <div key={lang} className="flex justify-between bg-slate-950 px-3 py-1.5 rounded border border-slate-800">
                      <span className="uppercase font-mono">{lang}</span>
                      <span>{s.passed}/{s.total} ({s.accuracy_pct}%)</span>
                    </div>
                  ))}
                </div>
              </div>
              <div>
                <h4 className="font-semibold text-slate-300 mb-2">By Gold Action</h4>
                <div className="space-y-1.5">
                  {Object.entries(byAct).map(([act, s]) => (
                    <div key={act} className="flex justify-between bg-slate-950 px-3 py-1.5 rounded border border-slate-800">
                      <span className="font-mono">{act}</span>
                      <span>{s.passed}/{s.total} ({s.accuracy_pct}%)</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        ) : (
          <div className="text-xs text-slate-400">Run evaluation/run_eval.py to populate results.</div>
        )}
      </div>

      {/* Idempotency Audit Table */}
      <div className="rounded-xl bg-slate-900/90 border border-slate-800 p-4">
        <h3 className="text-sm font-semibold text-white mb-3">Recent TMS Write Operations & Idempotency Log</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-slate-400 border-b border-slate-800">
                <th className="pb-2">AWB</th>
                <th className="pb-2">Action</th>
                <th className="pb-2">Status</th>
                <th className="pb-2">Attempts</th>
                <th className="pb-2">Reconciled</th>
                <th className="pb-2">Idempotency Key</th>
              </tr>
            </thead>
            <tbody>
              {writes.map((w) => (
                <tr key={String(w.id)} className="border-b border-slate-800/60 text-slate-300">
                  <td className="py-1.5 font-mono">{String(w.awb)}</td>
                  <td className="py-1.5 font-mono">{String(w.action_type)}</td>
                  <td className="py-1.5">{String(w.status)}</td>
                  <td className="py-1.5 font-mono">{String(w.attempts)}</td>
                  <td className="py-1.5">{w.reconciled_from_timeline ? "Yes" : "No"}</td>
                  <td className="py-1.5 font-mono text-slate-500">{String(w.idempotency_key)}</td>
                </tr>
              ))}
              {writes.length === 0 && (
                <tr>
                  <td colSpan={6} className="py-4 text-center text-slate-500">No TMS write operations recorded yet.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
