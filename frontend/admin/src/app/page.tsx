"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

import { getToken } from "@/lib/api";

/**
 * Root route: the app keeps the session token client-side, so the redirect
 * happens in the browser — authenticated users land on /dashboard, everyone
 * else on /login (previously / was a bare 404).
 */
export default function RootPage() {
  const router = useRouter();

  useEffect(() => {
    router.replace(getToken() ? "/dashboard" : "/login");
  }, [router]);

  return null;
}
