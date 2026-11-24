"use client";

// Static neutral FAQ (RU/EN from the i18n dictionaries).
import { useApp } from "@/components/app-provider";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

export default function FaqPage() {
  const { t } = useApp();
  const items = [
    [t("faq_q1"), t("faq_a1")],
    [t("faq_q2"), t("faq_a2")],
    [t("faq_q3"), t("faq_a3")],
    [t("faq_q4"), t("faq_a4")],
    [t("faq_q5"), t("faq_a5")],
    [t("faq_q6"), t("faq_a6")],
    [t("faq_q7"), t("faq_a7")],
  ] as const;

  return (
    <div className="flex flex-col gap-3">
      <h1 className="text-xl font-semibold">{t("faq_title")}</h1>
      {items.map(([question, answer]) => (
        <Card key={question}>
          <CardHeader>
            <CardTitle className="text-sm font-medium">{question}</CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-muted-foreground">{answer}</CardContent>
        </Card>
      ))}
    </div>
  );
}
