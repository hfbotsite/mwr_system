"use client";

// Consultation request: summary textarea → POST /me/consultations;
// the acknowledgement notification is delivered by the bot's outbox.
import { useState } from "react";

import { useApp } from "@/components/app-provider";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { requestConsultation } from "@/lib/api";

export default function ConsultationPage() {
  const { t } = useApp();
  const [summary, setSummary] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "done" | "error" | "empty">(
    "idle"
  );

  async function submit() {
    if (!summary.trim()) {
      setState("empty");
      return;
    }
    setState("sending");
    try {
      await requestConsultation(summary.trim());
      setState("done");
      setSummary("");
    } catch {
      setState("error");
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">{t("consultation_title")}</CardTitle>
        <CardDescription>{t("consultation_description")}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {state === "done" ? (
          <p className="text-sm text-primary">{t("consultation_success")}</p>
        ) : (
          <>
            <Label htmlFor="consultation-summary" className="text-sm">
              {t("consultation_summary_label")}
            </Label>
            <Textarea
              id="consultation-summary"
              value={summary}
              maxLength={500}
              rows={4}
              placeholder={t("consultation_summary_placeholder")}
              onChange={(event) => {
                setSummary(event.target.value);
                if (state !== "idle") setState("idle");
              }}
            />
            {state === "empty" ? (
              <p className="text-sm text-destructive">{t("consultation_empty_error")}</p>
            ) : null}
            {state === "error" ? (
              <p className="text-sm text-destructive">{t("common_error")}</p>
            ) : null}
            <Button onClick={submit} disabled={state === "sending"} className="w-fit">
              {t("consultation_submit")}
            </Button>
          </>
        )}
      </CardContent>
    </Card>
  );
}
