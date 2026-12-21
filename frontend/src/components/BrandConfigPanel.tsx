import { useEffect, useState } from "react";
import { Save } from "lucide-react";
import { api } from "../api";
import type { BrandConfigItem } from "../types";

const ALL_LANGUAGES = ["en", "hinglish", "hi", "ta"];
const ALL_ACTIONS = ["reattempt", "address_update", "prepaid", "rto"];

export function BrandConfigPanel() {
  const [brands, setBrands] = useState<BrandConfigItem[]>([]);
  const [saving, setSaving] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  const load = async () => {
    const data = await api.listBrands();
    setBrands(data);
  };

  useEffect(() => {
    load();
  }, []);

  const updateLocal = (brand: string, patch: Partial<BrandConfigItem>) => {
    setBrands((prev) => prev.map((b) => (b.brand === brand ? { ...b, ...patch } : b)));
  };

  const toggleItem = (arr: string[], val: string) =>
    arr.includes(val) ? arr.filter((x) => x !== val) : [...arr, val];

  const handleSave = async (b: BrandConfigItem) => {
    setSaving(b.brand);
    setMsg(null);
    try {
      await api.updateBrand(b.brand, {
        tone: b.tone,
        supported_languages: b.supported_languages,
        allowed_actions: b.allowed_actions,
        custom_greeting: b.custom_greeting,
        escalation_contact: b.escalation_contact,
      });
      setMsg(`Saved configuration for ${b.brand}`);
    } catch (e) {
      setMsg(`Error saving ${b.brand}: ${String(e)}`);
    } finally {
      setSaving(null);
    }
  };

  return (
    <div className="space-y-4">
      {msg && (
        <div className="rounded-lg bg-emerald-950/70 border border-emerald-800 px-3 py-2 text-xs text-emerald-200">
          {msg}
        </div>
      )}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {brands.map((b) => (
          <div key={b.brand} className="rounded-xl bg-slate-900/90 border border-slate-800 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="font-semibold text-white text-sm">{b.brand}</h3>
              <button
                onClick={() => handleSave(b)}
                disabled={saving === b.brand}
                className="px-3 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-medium text-white flex items-center gap-1"
              >
                <Save className="w-3.5 h-3.5" /> {saving === b.brand ? "Saving..." : "Save"}
              </button>
            </div>

            <div className="grid grid-cols-2 gap-3 text-xs">
              <div>
                <label className="text-slate-400 block mb-1">Tone</label>
                <select
                  value={b.tone}
                  onChange={(e) => updateLocal(b.brand, { tone: e.target.value as BrandConfigItem["tone"] })}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-slate-200"
                >
                  <option value="warm">Warm</option>
                  <option value="concise">Concise</option>
                  <option value="professional">Professional</option>
                </select>
              </div>
              <div>
                <label className="text-slate-400 block mb-1">Escalation Email</label>
                <input
                  value={b.escalation_contact}
                  onChange={(e) => updateLocal(b.brand, { escalation_contact: e.target.value })}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-slate-200"
                />
              </div>
            </div>

            <div className="text-xs">
              <div className="text-slate-400 mb-1">Supported Languages</div>
              <div className="flex flex-wrap gap-1.5">
                {ALL_LANGUAGES.map((lang) => {
                  const active = b.supported_languages.includes(lang);
                  return (
                    <button
                      key={lang}
                      onClick={() => updateLocal(b.brand, { supported_languages: toggleItem(b.supported_languages, lang) })}
                      className={`px-2 py-0.5 rounded border uppercase font-mono ${
                        active ? "bg-sky-900/70 border-sky-600 text-sky-200" : "bg-slate-950 border-slate-800 text-slate-500"
                      }`}
                    >
                      {lang}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="text-xs">
              <div className="text-slate-400 mb-1">Allowed Actions</div>
              <div className="flex flex-wrap gap-1.5">
                {ALL_ACTIONS.map((act) => {
                  const active = b.allowed_actions.includes(act);
                  return (
                    <button
                      key={act}
                      onClick={() => updateLocal(b.brand, { allowed_actions: toggleItem(b.allowed_actions, act) })}
                      className={`px-2 py-0.5 rounded border font-mono ${
                        active ? "bg-emerald-900/70 border-emerald-600 text-emerald-200" : "bg-slate-950 border-slate-800 text-slate-500"
                      }`}
                    >
                      {act}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
