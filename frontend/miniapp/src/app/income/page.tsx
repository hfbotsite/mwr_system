"use client";

import { useApp } from "@/components/app-provider";
import { PendingSection } from "@/components/pending-section";

export default function IncomePage() {
  const { t } = useApp();
  return (
    <PendingSection title={t("income_title")} body={t("section_pending_body")} />
  );
}
