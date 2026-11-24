"use client";

import { useApp } from "@/components/app-provider";
import { PendingSection } from "@/components/pending-section";

export default function BusinessPage() {
  const { t } = useApp();
  return (
    <PendingSection title={t("business_title")} body={t("section_pending_body")} />
  );
}
