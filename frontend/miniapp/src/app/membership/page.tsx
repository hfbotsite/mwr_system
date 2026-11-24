"use client";

import { useApp } from "@/components/app-provider";
import { PendingSection } from "@/components/pending-section";

export default function MembershipPage() {
  const { t } = useApp();
  return (
    <PendingSection title={t("membership_title")} body={t("section_pending_body")} />
  );
}
