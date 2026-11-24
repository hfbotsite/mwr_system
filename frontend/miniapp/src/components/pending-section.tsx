"use client";

// Shared neutral placeholder for content sections whose real materials
// are gated by compliance (no company mentions, no income promises).
import Link from "next/link";

import { useApp } from "@/components/app-provider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

export function PendingSection({
  title,
  body,
}: {
  title: string;
  body: string;
}) {
  const { t } = useApp();
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">{title}</CardTitle>
        <CardDescription>{body}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <Badge variant="secondary" className="w-fit">
          {t("section_materials_pending")}
        </Badge>
        <Button asChild variant="outline" className="w-fit">
          <Link href="/consultation">{t("section_consult_cta")}</Link>
        </Button>
      </CardContent>
    </Card>
  );
}
