import { FormEvent, useEffect, useState } from "react";
import {
  BarChart3,
  Bot,
  CloudCog,
  Lock,
  LogOut,
  MessageSquareText,
  Plus,
  RefreshCw,
  ShieldCheck,
  Sliders,
} from "lucide-react";
import { api, UnauthorizedError } from "./api";
import { BrandConfigPanel } from "./components/BrandConfigPanel";
import { ConversationWorkspace } from "./components/ConversationWorkspace";
import { EvalAndSafetyPanel } from "./components/EvalAndSafetyPanel";
import { MetricsOverview } from "./components/MetricsOverview";
import type { DashboardMetrics } from "./types";

type Tab = "workspace" | "dashboard" | "brands" | "eval";
type AuthState = "checking" | "unauthenticated" | "authenticated";

export function App() {
  const [authState, setAuthState] = useState<AuthState>("checking");
  const [operatorName, setOperatorName] = useState("");
  const [loginEmail, setLoginEmail] = useState("");
  const [loginPass, setLoginPass] = useState("");
  const [loginErr, setLoginErr] = useState<string | null>(null);
  const [loginBusy, setLoginBusy] = useState(false);

  const [tab, setTab] = useState<Tab>("workspace");
  const [metrics, setMetrics] = useState<DashboardMetrics | null>(null);
  const [health, setHealth] = useState<{ status: string; tms_configured: boolean; llm_mode: string } | null>(null);
  const [tmsConnected, setTmsConnected] = useState(false);

  const [showNewNdr, setShowNewNdr] = useState(false);
  const [newReason, setNewReason] = useState("CUSTOMER_NOT_REACHABLE");
  const [newLang, setNewLang] = useState("hinglish");
  const [newName, setNewName] = useState("Aarav Mehta");

  const [toast, setToast] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [workspaceKey, setWorkspaceKey] = useState(0);

  const loadTop = async () => {
    try {
      const [h, m] = await Promise.all([api.health(), api.metrics()]);
      setHealth(h);
      setTmsConnected((prev) => prev || h.tms_configured);
      setMetrics(m);
    } catch (e) {
      if (e instanceof UnauthorizedError) {
        setAuthState("unauthenticated");
        setOperatorName("");
      } else {
        setToast(`API unreachable: ${String(e)}`);
      }
    }
  };

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [h, me] = await Promise.all([api.health(), api.me()]);
        if (!active) return;
        setHealth(h);
        setTmsConnected(h.tms_configured);
        setOperatorName(me.operator_name);
        setAuthState("authenticated");
        const m = await api.metrics();
        if (active) setMetrics(m);
      } catch (e) {
        if (!active) return;
        if (e instanceof UnauthorizedError) {
          setAuthState("unauthenticated");
        } else {
          setAuthState("unauthenticated");
          setToast(`Unable to reach backend: ${String(e)}`);
        }
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const handleLogin = async (e: FormEvent) => {
    e.preventDefault();
    setLoginErr(null);
    setLoginBusy(true);
    try {
      const res = await api.login(loginEmail.trim(), loginPass);
      setOperatorName(res.operator_name);
      setLoginPass("");
      setAuthState("authenticated");
      await loadTop();
    } catch (err) {
      setLoginErr(err instanceof Error ? err.message : String(err));
    } finally {
      setLoginBusy(false);
    }
  };

  const handleLogout = async () => {
    try {
      await api.logout();
    } finally {
      setAuthState("unauthenticated");
      setOperatorName("");
      setMetrics(null);
      setToast(null);
    }
  };

  const handleProvisionSandbox = async () => {
    setBusy(true);
    setToast(null);
    try {
      const res = await api.provisionSandbox();
      setTmsConnected(true);
      setToast(`Connected TMS Sandbox tenant ${res.tenant_id}; ingested ${res.ingested} live NDR events.`);
      setWorkspaceKey((k) => k + 1);
      await loadTop();
    } catch (e) {
      setToast(`Sandbox connection error: ${String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleSyncTms = async () => {
    setBusy(true);
    setToast(null);
    try {
      const res = await api.syncTms();
      setToast(`Synced ${res.fetched} TMS NDRs across ${res.pages_fetched} pages (${res.ingested_new} new, ${res.conversations_started} started, reached_end=${res.reached_end}).`);
      setWorkspaceKey((k) => k + 1);
      await loadTop();
    } catch (e) {
      setToast(String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleCreateSandboxNdr = async () => {
    setBusy(true);
    setToast(null);
    try {
      const res = await api.createSandboxNdr(newReason, newLang, newName);
      setShowNewNdr(false);
      setToast(`Created live TMS NDR ${res.ndr_id} (${res.awb}) and started WhatsApp outreach.`);
      setWorkspaceKey((k) => k + 1);
      await loadTop();
    } catch (e) {
      setToast(String(e));
    } finally {
      setBusy(false);
    }
  };

  if (authState === "checking") {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-300 flex items-center justify-center text-sm">
        Verifying operator session...
      </div>
    );
  }

  if (authState === "unauthenticated") {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-100 flex items-center justify-center p-4">
        <div className="w-full max-w-md rounded-2xl bg-slate-900 border border-slate-800 p-6 shadow-2xl space-y-5">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-emerald-600/20 border border-emerald-500/40 flex items-center justify-center">
              <Lock className="w-5 h-5 text-emerald-400" />
            </div>
            <div>
              <h1 className="text-base font-bold text-white">Dellivery NDR Rescue</h1>
              <p className="text-xs text-slate-400">Operations Console · Operator Sign-In Required</p>
            </div>
          </div>

          {toast && (
            <div className="rounded-lg bg-amber-950/60 border border-amber-800 px-3 py-2 text-xs text-amber-200">
              {toast}
            </div>
          )}
          {loginErr && (
            <div className="rounded-lg bg-rose-950/70 border border-rose-800 px-3 py-2 text-xs text-rose-200">
              {loginErr}
            </div>
          )}

          <form onSubmit={handleLogin} className="space-y-3 text-xs">
            <div>
              <label className="block text-slate-400 mb-1">Operator Email</label>
              <input
                type="email"
                required
                value={loginEmail}
                onChange={(e) => setLoginEmail(e.target.value)}
                placeholder="Enter operator email"
                autoComplete="username"
                className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white focus:outline-none focus:border-emerald-500"
              />
            </div>
            <div>
              <label className="block text-slate-400 mb-1">Password</label>
              <input
                type="password"
                required
                value={loginPass}
                onChange={(e) => setLoginPass(e.target.value)}
                placeholder="Enter operator password"
                autoComplete="current-password"
                className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white focus:outline-none focus:border-emerald-500"
              />
            </div>
            <button
              type="submit"
              disabled={loginBusy}
              className="w-full py-2.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-xs font-semibold text-white transition-colors"
            >
              {loginBusy ? "Signing In..." : "Sign In to Ops Console"}
            </button>
          </form>

          <div className="pt-3 border-t border-slate-800 text-[11px] text-slate-400 leading-relaxed">
            Authenticated via HttpOnly session cookie with login rate limiting. Reviewers can find shared demo credentials (for sandbox evaluation only, not production operator identities) in <code>README.md</code>. Public evaluation endpoints remain active at <code>/api/eval/*</code>.
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      {/* Top Navbar */}
      <header className="border-b border-slate-800 bg-slate-900/95 sticky top-0 z-30 backdrop-blur">
        <div className="max-w-[1440px] mx-auto px-4 py-3 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-emerald-600/20 border border-emerald-500/40 flex items-center justify-center">
              <Bot className="w-5 h-5 text-emerald-400" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-sm font-bold tracking-tight text-white">Dellivery NDR Rescue</h1>
                <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-950 text-emerald-300 border border-emerald-800 font-mono">
                  {health?.llm_mode === "llm" ? "LLM + GUARDRAILS" : "DETERMINISTIC NLU"}
                </span>
              </div>
              <p className="text-[11px] text-slate-400">Multilingual Sandbox Recovery · Idempotent TMS Sync</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {!tmsConnected ? (
              <button
                type="button"
                onClick={handleProvisionSandbox}
                disabled={busy}
                className="px-3 py-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-xs font-medium text-white flex items-center gap-1.5"
              >
                <CloudCog className="w-3.5 h-3.5" /> Connect Live TMS Sandbox
              </button>
            ) : (
              <>
                <button
                  type="button"
                  onClick={handleSyncTms}
                  disabled={busy}
                  className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs text-slate-200 flex items-center gap-1.5"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${busy ? "animate-spin" : ""}`} /> Sync TMS
                </button>
                <button
                  type="button"
                  onClick={() => setShowNewNdr(true)}
                  disabled={busy}
                  className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-medium text-white flex items-center gap-1.5"
                >
                  <Plus className="w-3.5 h-3.5" /> New Live NDR
                </button>
              </>
            )}

            <span className="px-3 py-1.5 rounded-lg bg-slate-800/80 border border-slate-700 text-xs text-slate-200">
              {operatorName}
            </span>
            <button
              type="button"
              onClick={handleLogout}
              className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-rose-900/60 border border-slate-700 text-xs text-slate-200 flex items-center gap-1.5"
            >
              <LogOut className="w-3.5 h-3.5 text-rose-400" /> Sign Out
            </button>
          </div>
        </div>

        {/* Tab Strip */}
        <div className="max-w-[1440px] mx-auto px-4 flex gap-1 border-t border-slate-800/70">
          {[
            { id: "workspace" as Tab, label: "Ops Queue & Live Chat", icon: MessageSquareText },
            { id: "dashboard" as Tab, label: "Metrics & Analytics", icon: BarChart3 },
            { id: "brands" as Tab, label: "Brand Configs", icon: Sliders },
            { id: "eval" as Tab, label: "300-Case Eval & Safety", icon: ShieldCheck },
          ].map((t) => {
            const Icon = t.icon;
            const active = tab === t.id;
            return (
              <button
                type="button"
                key={t.id}
                onClick={() => setTab(t.id)}
                className={`px-3.5 py-2.5 text-xs font-medium flex items-center gap-1.5 border-b-2 transition-colors ${
                  active
                    ? "border-emerald-400 text-emerald-300"
                    : "border-transparent text-slate-400 hover:text-slate-200"
                }`}
              >
                <Icon className="w-3.5 h-3.5" /> {t.label}
              </button>
            );
          })}
        </div>
      </header>

      <main className="flex-1 max-w-[1440px] w-full mx-auto px-4 py-4 space-y-4">
        {toast && (
          <div className="rounded-xl bg-slate-900 border border-sky-700/60 px-4 py-2.5 text-xs text-sky-200 flex items-center justify-between">
            <span>{toast}</span>
            <button type="button" onClick={() => setToast(null)} className="text-slate-400 hover:text-white ml-4">
              Close
            </button>
          </div>
        )}

        {tab === "workspace" && (
          <ConversationWorkspace
            key={workspaceKey}
            operatorName={operatorName}
            onRefreshMetrics={loadTop}
          />
        )}
        {tab === "dashboard" && <MetricsOverview metrics={metrics} />}
        {tab === "brands" && <BrandConfigPanel />}
        {tab === "eval" && <EvalAndSafetyPanel />}
      </main>

      {/* Modal: Create Live Sandbox NDR */}
      {showNewNdr && (
        <div className="fixed inset-0 bg-black/70 flex items-center justify-center z-50 p-4">
          <div className="w-full max-w-md rounded-2xl bg-slate-900 border border-slate-700 p-5 space-y-4">
            <h2 className="text-sm font-bold text-white">Create Fresh Sandbox NDR</h2>
            <div className="space-y-3 text-xs">
              <div>
                <label className="block text-slate-400 mb-1">Failure Reason</label>
                <select
                  value={newReason}
                  onChange={(e) => setNewReason(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                >
                  <option value="CUSTOMER_NOT_REACHABLE">CUSTOMER_NOT_REACHABLE</option>
                  <option value="ADDRESS_ISSUE">ADDRESS_ISSUE</option>
                  <option value="FUTURE_DELIVERY_REQUESTED">FUTURE_DELIVERY_REQUESTED</option>
                  <option value="COD_NOT_READY">COD_NOT_READY</option>
                  <option value="CUSTOMER_REFUSED">CUSTOMER_REFUSED</option>
                </select>
              </div>
              <div>
                <label className="block text-slate-400 mb-1">Preferred Language</label>
                <select
                  value={newLang}
                  onChange={(e) => setNewLang(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                >
                  <option value="en">English (en)</option>
                  <option value="hinglish">Hinglish (hinglish)</option>
                  <option value="hi">Hindi Devanagari (hi)</option>
                  <option value="ta">Tamil Script (ta)</option>
                </select>
              </div>
              <div>
                <label className="block text-slate-400 mb-1">Customer Name</label>
                <input
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setShowNewNdr(false)} className="px-3 py-1.5 rounded-lg bg-slate-800 text-xs text-slate-300">
                Cancel
              </button>
              <button
                type="button"
                onClick={handleCreateSandboxNdr}
                disabled={busy}
                className="px-4 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-medium text-white"
              >
                {busy ? "Creating..." : "Create & Start Chat"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default App;
