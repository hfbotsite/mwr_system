"use client";

import { useApp } from "@/components/app-provider";
import { PendingSection } from "@/components/pending-section";

export default function TravelPage() {
  const { t } = useApp();
  return <PendingSection title={t("travel_title")} body={t("travel_body")} />;
}
