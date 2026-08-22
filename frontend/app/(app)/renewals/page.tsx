"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import Link from "next/link";
import { Calendar } from "lucide-react";
import { formatDate } from "@/lib/utils";

export default function RenewalsPage() {
  const { data: renewals } = useQuery({
    queryKey: ["renewals-60"],
    queryFn: async () => (await api.get("/obligations/renewals", { params: { days: 180 } })).data,
  });

  return (
    <div className="p-8 max-w-screen-2xl mx-auto">
      <div className="mb-6">
        <h1 className="text-2xl font-semibold text-slate-900">Renewals</h1>
        <p className="text-slate-500 text-sm mt-1">
          Contracts with upcoming expiration dates and notice deadlines.
        </p>
      </div>

      <div className="card overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-slate-600 text-xs uppercase">
            <tr>
              <th className="text-left px-5 py-3 font-semibold">Contract</th>
              <th className="text-left px-5 py-3 font-semibold">Expiration</th>
              <th className="text-left px-5 py-3 font-semibold">Days left</th>
              <th className="text-left px-5 py-3 font-semibold">Notice deadline</th>
              <th className="text-left px-5 py-3 font-semibold">Auto-renew</th>
              <th className="text-left px-5 py-3 font-semibold">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {(renewals ?? []).map((r: any) => (
              <tr key={r.contract_id} className="hover:bg-slate-50">
                <td className="px-5 py-3">
                  <Link href={`/contracts/${r.contract_id}`} className="font-medium text-slate-900 hover:text-brand-600">
                    {r.title}
                  </Link>
                </td>
                <td className="px-5 py-3 text-slate-700">{formatDate(r.expiration_date)}</td>
                <td className="px-5 py-3">
                  <span className={r.days_until_expiry < 0 ? "text-rose-600 font-medium" : "text-slate-700"}>
                    {r.days_until_expiry}
                  </span>
                </td>
                <td className="px-5 py-3 text-slate-700">{formatDate(r.notice_deadline)}</td>
                <td className="px-5 py-3 text-slate-700">{r.auto_renew ? "yes" : "no"}</td>
                <td className="px-5 py-3">
                  {r.action_required ? (
                    <span className="badge bg-rose-100 text-rose-800 border-rose-200">Action required</span>
                  ) : (
                    <span className="badge bg-emerald-100 text-emerald-800 border-emerald-200">On track</span>
                  )}
                </td>
              </tr>
            ))}
            {(!renewals || renewals.length === 0) && (
              <tr><td colSpan={6} className="text-center text-slate-500 py-12">No upcoming renewals.</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
