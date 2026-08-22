"use client";

import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import Link from "next/link";
import toast from "react-hot-toast";
import { Plus, Search, Filter, Upload } from "lucide-react";
import { useAuth } from "@/lib/api";
import { formatCurrency, formatDate, statusColor, riskColor } from "@/lib/utils";

export default function ContractsPage() {
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [type, setType] = useState("");
  const [showNew, setShowNew] = useState(false);
  const { user } = useAuth();
  const qc = useQueryClient();

  const { data: contracts, isLoading } = useQuery({
    queryKey: ["contracts", q, status, type],
    queryFn: async () => (await api.get("/contracts", {
      params: { q, status, contract_type: type, limit: 100 }
    })).data,
  });

  const { data: templates } = useQuery({
    queryKey: ["templates"],
    queryFn: async () => (await api.get("/templates")).data,
  });

  const create = useMutation({
    mutationFn: async (payload: any) => (await api.post("/contracts", payload)).data,
    onSuccess: (c) => {
      toast.success("Contract created");
      qc.invalidateQueries({ queryKey: ["contracts"] });
      qc.invalidateQueries({ queryKey: ["analytics-overview"] });
      setShowNew(false);
      window.location.href = `/contracts/${c.id}`;
    },
    onError: (e: any) => toast.error(e?.response?.data?.detail || "Failed"),
  });

  return (
    <div className="p-8 max-w-screen-2xl mx-auto">
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Contracts</h1>
          <p className="text-slate-500 text-sm mt-1">Repository of all contracts you can access.</p>
        </div>
        <button className="btn btn-primary" onClick={() => setShowNew(true)}>
          <Plus className="h-4 w-4" />
          New contract
        </button>
      </div>

      <div className="card p-4 mb-4">
        <div className="flex flex-wrap gap-3">
          <div className="flex-1 min-w-[240px] relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
            <input
              className="input pl-9"
              placeholder="Search title, counterparty, number..."
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          <select className="input w-auto" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All statuses</option>
            <option value="draft">Draft</option>
            <option value="in_review">In review</option>
            <option value="approved">Approved</option>
            <option value="active">Active</option>
            <option value="renewed">Renewed</option>
            <option value="expired">Expired</option>
            <option value="archived">Archived</option>
            <option value="rejected">Rejected</option>
          </select>
          <select className="input w-auto" value={type} onChange={(e) => setType(e.target.value)}>
            <option value="">All types</option>
            <option value="nda">NDA</option>
            <option value="msa">MSA</option>
            <option value="sow">SOW</option>
            <option value="vendor">Vendor</option>
            <option value="employment">Employment</option>
            <option value="lease">Lease</option>
            <option value="license">License</option>
            <option value="partnership">Partnership</option>
            <option value="service">Service</option>
            <option value="other">Other</option>
          </select>
        </div>
      </div>

      <div className="card overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-slate-600 text-xs uppercase">
            <tr>
              <th className="text-left px-5 py-3 font-semibold">Contract</th>
              <th className="text-left px-5 py-3 font-semibold">Type</th>
              <th className="text-left px-5 py-3 font-semibold">Counterparty</th>
              <th className="text-right px-5 py-3 font-semibold">Value</th>
              <th className="text-left px-5 py-3 font-semibold">Status</th>
              <th className="text-left px-5 py-3 font-semibold">Risk</th>
              <th className="text-left px-5 py-3 font-semibold">Expires</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {(contracts ?? []).map((c: any) => (
              <tr key={c.id} className="hover:bg-slate-50">
                <td className="px-5 py-3">
                  <Link href={`/contracts/${c.id}`} className="font-medium text-slate-900 hover:text-brand-600">
                    {c.title}
                  </Link>
                  <div className="text-xs text-slate-500 mt-0.5">{c.contract_number}</div>
                </td>
                <td className="px-5 py-3 uppercase text-xs text-slate-600">{c.contract_type}</td>
                <td className="px-5 py-3 text-slate-700">{c.counterparty || "—"}</td>
                <td className="px-5 py-3 text-right text-slate-700">
                  {formatCurrency(c.value_amount, c.value_currency)}
                </td>
                <td className="px-5 py-3">
                  <span className={`badge ${statusColor(c.status)}`}>{c.status.replace("_", " ")}</span>
                </td>
                <td className="px-5 py-3">
                  <span className={`badge ${riskColor(c.risk_level)}`}>
                    {c.risk_level} · {Math.round(c.risk_score)}
                  </span>
                </td>
                <td className="px-5 py-3 text-slate-700">{formatDate(c.expiration_date)}</td>
              </tr>
            ))}
            {(!contracts || contracts.length === 0) && !isLoading && (
              <tr><td colSpan={7} className="text-center text-slate-500 py-12">No contracts match.</td></tr>
            )}
          </tbody>
        </table>
      </div>

      {showNew && (
        <NewContractDialog
          templates={templates ?? []}
          onClose={() => setShowNew(false)}
          onCreate={(payload) => create.mutate(payload)}
        />
      )}
    </div>
  );
}

function NewContractDialog({
  templates, onClose, onCreate,
}: { templates: any[]; onClose: () => void; onCreate: (p: any) => void }) {
  const [form, setForm] = useState<any>({
    title: "", contract_type: "nda", counterparty: "",
    value_amount: "", value_currency: "USD",
    description: "", template_id: "",
  });
  return (
    <div className="fixed inset-0 bg-slate-900/40 flex items-center justify-center p-4 z-50">
      <div className="card w-full max-w-xl p-6">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold">New contract</h2>
          <button onClick={onClose} className="text-slate-500 hover:text-slate-900">×</button>
        </div>
        <div className="space-y-3">
          <div>
            <label className="label">Title</label>
            <input className="input" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="label">Type</label>
              <select className="input" value={form.contract_type}
                      onChange={(e) => setForm({ ...form, contract_type: e.target.value })}>
                {["nda", "msa", "sow", "vendor", "employment", "lease", "license", "partnership", "service", "other"]
                  .map((t) => <option key={t}>{t}</option>)}
              </select>
            </div>
            <div>
              <label className="label">Counterparty</label>
              <input className="input" value={form.counterparty}
                     onChange={(e) => setForm({ ...form, counterparty: e.target.value })} />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="label">Value (USD)</label>
              <input className="input" type="number" value={form.value_amount}
                     onChange={(e) => setForm({ ...form, value_amount: e.target.value })} />
            </div>
            <div>
              <label className="label">Template (optional)</label>
              <select className="input" value={form.template_id}
                      onChange={(e) => setForm({ ...form, template_id: e.target.value })}>
                <option value="">No template</option>
                {templates.map((t: any) => <option key={t.id} value={t.id}>{t.name}</option>)}
              </select>
            </div>
          </div>
          <div>
            <label className="label">Description</label>
            <textarea className="input" rows={3} value={form.description}
                      onChange={(e) => setForm({ ...form, description: e.target.value })} />
          </div>
        </div>
        <div className="mt-5 flex justify-end gap-2">
          <button className="btn btn-secondary" onClick={onClose}>Cancel</button>
          <button className="btn btn-primary" onClick={() => onCreate({
            ...form,
            value_amount: form.value_amount === "" ? null : Number(form.value_amount),
            template_id: form.template_id || null,
          })}>Create & continue</button>
        </div>
      </div>
    </div>
  );
}
