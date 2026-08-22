"use client";

import { useEffect } from "react";
import { useRouter, usePathname } from "next/navigation";
import { useAuth, fetchMe } from "@/lib/api";

export default function RequireAuth({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const { accessToken, user, setSession, logout } = useAuth();

  useEffect(() => {
    if (pathname === "/login") return;
    if (!accessToken) {
      router.replace("/login");
      return;
    }
    if (!user) {
      fetchMe().then((u) => setSession(u, accessToken, useAuth.getState().refreshToken || ""))
        .catch(() => {
          logout();
          router.replace("/login");
        });
    }
  }, [accessToken, user, pathname, router, setSession, logout]);

  if (!accessToken && pathname !== "/login") {
    return (
      <div className="min-h-screen flex items-center justify-center text-slate-500">
        Loading...
      </div>
    );
  }
  return <>{children}</>;
}
