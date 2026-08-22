"use client";

import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import Link from "next/link";
import toast from "react-hot-toast";
import { CheckSquare, X } from "lucide-react";
import { formatDateTime, relativeTime } from "@/lib/utils";

export default function ApprovalsPage() {
  const qc = useQueryClient();
  const { data: inbox, isLoading } = useQuery({
    queryKey: ["inbox"],
    queryFn: async () => (await api.get("/approvals/inbox")).data,
  });

  const decide = useMutation({
    mutationFn: async ({ id, decision, comments }: { id: string; decision: string; comments: string }) =>
      (await api.post(`/approvals/${id}/decide`, { decision, comments })).data,
    onSuccess: () => {
      toast.success("Decision recorded");
      qc.invalidateQueries({ queryKey: ["inbox"] });
    },
    onError: (e: any) => toast.error(e?.response?.data?.detail || "Failed"),
  });

  return (
    <div className="p-8 max-w-screen-2xl mx-auto">
      <div className="mb-6">
        <h1 className="text-2xl font-semibold text-slate-900">Approvals</h1>
        <p className="text-slate-500 text-sm mt-1">Pending items waiting on you or your role.</p>
      </div>

      <div className="card overflow-hidden">
        <div className="px-5 py-3 border-b border-slate-200 flex items-center justify-between">
          <div className="font-semibold">Inbox</div>
          <span className="text-xs text-slate-500">{inbox?.length ?? 0} pending</span>
        </div>
        <div className="divide-y divide-slate-100">
          {(inbox ?? []).map((a: any) => (
            <div key={a.id} className="p-5 flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <CheckSquare className="h-4 w-4 text-brand-600" />
                  <Link href={`/contracts/${a.contract_id}`} className="font-medium text-slate-900 hover:text-brand-600">
                    Step {a.step_index + 1}: {a.step_name}
                  </Link>
                </div>
                <div className="text-xs text-slate-500 mt-1">
                  Role: {a.required_role} · SLA {a.sla_hours}h · Due {formatDateTime(a.due_at)}
                  {" "}<span className={new Date(a.due_at) < new Date() ? "text-rose-600 font-medium" : ""}>
                    ({relativeTime(a.due_at)})
                  </span>
                </div>
              </div>
              <div className="flex gap-2 shrink-0">
                <button
                  className="btn btn-primary text-xs"
                  onClick={() => decide.mutate({ id: a.id, decision: "approved", comments: "OK" })}
                >
                  Approve
                </button>
                <button
                  className="btn btn-secondary text-xs"
                  onClick={() => {
                    const c = prompt("Reason for changes?") || "";
                    decide.mutate({ id: a.id, decision: "changes_requested", comments: c });
                  }}
                >
                  Request changes
                </button>
                <button
                  className="btn btn-danger text-xs"
                  onClick={() => {
                    const c = prompt("Reason for rejection?") || "";
                    decide.mutate({ id: a.id, decision: "rejected", comments: c });
                  }}
                >
                  <X className="h-3 w-3" /> Reject
                </button>
              </div>
            </div>
          ))}
          {(!inbox || inbox.length === 0) && !isLoading && (
            <div className="text-center text-slate-500 text-sm py-12">
              All caught up — no pending approvals.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
