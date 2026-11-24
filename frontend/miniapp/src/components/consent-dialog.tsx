"use client";

// First-entry consent dialog: both consents OFF by default; the choice is
// stored append-only via POST /me/consents. Withdrawal stays available in
// Settings (acceptance scenario ТЗ §7.2-16).
import { useState } from "react";

import { useApp } from "@/components/app-provider";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { setConsent } from "@/lib/api";

const CONSENT_TYPES = ["marketing_messages", "data_processing"] as const;
const CONSENT_LABEL_KEYS = {
  marketing_messages: "consent_marketing_messages",
  data_processing: "consent_data_processing",
} as const;

export function ConsentDialog() {
  const { profile, refreshProfile, t } = useApp();
  const [choices, setChoices] = useState<Record<string, boolean>>({
    marketing_messages: false,
    data_processing: false,
  });
  const [saving, setSaving] = useState(false);

  // "First entry" = no consent records at all (every changed_at is null).
  // The dialog stays open until the choice is saved; once consents are
  // recorded, `firstEntry` turns false and the dialog closes — derived
  // state, no effect needed.
  const consents = profile?.consents ?? {};
  const types = Object.keys(consents);
  const open =
    types.length > 0 && types.every((code) => !consents[code]?.changed_at);

  async function save() {
    setSaving(true);
    try {
      for (const consentType of CONSENT_TYPES) {
        await setConsent(consentType, choices[consentType]);
      }
      await refreshProfile();
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog open={open}>
      <DialogContent showCloseButton={false}>
        <DialogHeader>
          <DialogTitle>{t("consent_dialog_title")}</DialogTitle>
          <DialogDescription>{t("consent_dialog_body")}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-4 py-2">
          {CONSENT_TYPES.map((consentType) => (
            <div key={consentType} className="flex items-center justify-between gap-4">
              <Label htmlFor={`consent-${consentType}`} className="text-sm">
                {t(CONSENT_LABEL_KEYS[consentType])}
              </Label>
              <Switch
                id={`consent-${consentType}`}
                checked={choices[consentType]}
                onCheckedChange={(checked) =>
                  setChoices((current) => ({ ...current, [consentType]: checked }))
                }
              />
            </div>
          ))}
        </div>
        <DialogFooter>
          <Button onClick={save} disabled={saving}>
            {t("consent_dialog_save")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
