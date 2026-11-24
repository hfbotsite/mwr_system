"use client";

import { useApp } from "@/components/app-provider";
import { PendingSection } from "@/components/pending-section";

export default function TravelAdvantagePage() {
  const { t } = useApp();
  return (
    <PendingSection
      title={t("travel_advantage_title")}
      body={t("section_pending_body")}
    />
  );
}
