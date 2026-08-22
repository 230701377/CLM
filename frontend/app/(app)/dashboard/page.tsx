"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import Link from "next/link";
import {
  FileText, CheckSquare, AlertCircle, Calendar, Shield, BarChart3,
} from "lucide-react";
import { formatCurrency, formatDate, statusColor, riskColor } from "@/lib/utils";

export default function DashboardPage() {
  const { data: overview } = useQuery({
    queryKey: ["analytics-overview"],
    queryFn: async () => (await api.get("/analytics/overview")).data,
  });
  const { data: recent } = useQuery({
    queryKey: ["recent-contracts"],
    queryFn: async () => (await api.get("/contracts", { params: { limit: 8 } })).data,
  });
  const { data: inbox } = useQuery({
    queryKey: ["inbox"],
    queryFn: async () => (await api.get("/approvals/inbox")).data,
  });
  const { data: renewals } = useQuery({
    queryKey: ["renewals"],
    queryFn: async () => (await api.get("/obligations/renewals")).data,
  });

  const stats = [
    { label: "Total contracts", value: overview?.total_contracts ?? 0, icon: FileText, color: "brand" },
    { label: "Active", value: overview?.active_contracts ?? 0, icon: Shield, color: "emerald" },
    { label: "Pending approvals", value: overview?.pending_approvals ?? 0, icon: CheckSquare, color: "amber" },
    { label: "High risk", value: overview?.high_risk_count ?? 0, icon: AlertCircle, color: "rose" },
    { label: "Obligations (30d)", value: overview?.obligations_due_30d ?? 0, icon: BarChart3, color: "indigo" },
    { label: "Renewals (60d)", value: overview?.renewals_due_60d ?? 0, icon: Calendar, color: "orange" },
  ];

  return (
    <div className="p-8 max-w-screen-2xl mx-auto">
      <div className="mb-6">
        <h1 className="text-2xl font-semibold text-slate-900">Dashboard</h1>
        <p className="text-slate-500 text-sm mt-1">
          Real-time overview of your contract portfolio.
        </p>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4 mb-8">
        {stats.map((s) => {
          const Icon = s.icon;
          return (
            <div key={s.label} className="card p-4">
              <div className="flex items-center justify-between mb-2">
                <div className={`h-8 w-8 rounded-lg flex items-center justify-center bg-${s.color}-100 text-${s.color}-600`}>
                  <Icon className="h-4 w-4" />
                </div>
              </div>
              <div className="text-2xl font-bold text-slate-900">{s.value}</div>
              <div className="text-xs text-slate-500">{s.label}</div>
            </div>
          );
        })}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="card lg:col-span-2 overflow-hidden">
          <div className="px-5 py-3 border-b border-slate-200 flex items-center justify-between">
            <div className="font-semibold">Recent contracts</div>
            <Link href="/contracts" className="text-xs text-brand-600 hover:underline">View all</Link>
          </div>
          <div className="divide-y divide-slate-100">
            {(recent ?? []).map((c: any) => (
              <Link key={c.id} href={`/contracts/${c.id}`}
                    className="flex items-center justify-between px-5 py-3 hover:bg-slate-50">
                <div className="min-w-0">
                  <div className="font-medium text-slate-900 truncate">{c.title}</div>
                  <div className="text-xs text-slate-500 mt-0.5">
                    {c.contract_number} · {c.counterparty || "—"}
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <span className={`badge ${riskColor(c.risk_level)}`}>{c.risk_level}</span>
                  <span className={`badge ${statusColor(c.status)}`}>{c.status.replace("_", " ")}</span>
                  <div className="text-sm text-slate-600 w-24 text-right">
                    {formatCurrency(c.value_amount, c.value_currency)}
                  </div>
                </div>
              </Link>
            ))}
            {(!recent || recent.length === 0) && (
              <div className="px-5 py-10 text-center text-slate-500 text-sm">No contracts yet</div>
            )}
          </div>
        </div>

        <div className="space-y-6">
          <div className="card overflow-hidden">
            <div className="px-5 py-3 border-b border-slate-200 flex items-center justify-between">
              <div className="font-semibold">Approval inbox</div>
              <Link href="/approvals" className="text-xs text-brand-600 hover:underline">View all</Link>
            </div>
            <div className="divide-y divide-slate-100">
              {(inbox ?? []).slice(0, 6).map((a: any) => (
                <Link key={a.id} href={`/contracts/${a.contract_id}`}
                      className="block px-5 py-3 hover:bg-slate-50">
                  <div className="text-sm font-medium text-slate-900 truncate">
                    {a.step_name} · step {a.step_index + 1}
                  </div>
                  <div className="text-xs text-slate-500 mt-0.5">
                    SLA by {formatDate(a.due_at)}
                  </div>
                </Link>
              ))}
              {(!inbox || inbox.length === 0) && (
                <div className="px-5 py-6 text-center text-slate-500 text-sm">All clear</div>
              )}
            </div>
          </div>

          <div className="card overflow-hidden">
            <div className="px-5 py-3 border-b border-slate-200 flex items-center justify-between">
              <div className="font-semibold">Upcoming renewals</div>
              <Link href="/renewals" className="text-xs text-brand-600 hover:underline">View all</Link>
            </div>
            <div className="divide-y divide-slate-100">
              {(renewals ?? []).slice(0, 6).map((r: any) => (
                <Link key={r.contract_id} href={`/contracts/${r.contract_id}`}
                      className="block px-5 py-3 hover:bg-slate-50">
                  <div className="text-sm font-medium text-slate-900 truncate">{r.title}</div>
                  <div className="text-xs text-slate-500 mt-0.5">
                    Expires {formatDate(r.expiration_date)}
                    {r.action_required && (
                      <span className="ml-2 text-rose-600 font-medium">action required</span>
                    )}
                  </div>
                </Link>
              ))}
              {(!renewals || renewals.length === 0) && (
                <div className="px-5 py-6 text-center text-slate-500 text-sm">Nothing imminent</div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
