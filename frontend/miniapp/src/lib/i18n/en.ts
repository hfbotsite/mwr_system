// EN strings — must mirror the RU keys exactly (type Dictionary from ru.ts).
// Compliance: neutral texts only — no company mentions, no income promises.
import type { Dictionary } from "./ru";

const en: Dictionary = {
  brand: "World Travel Insider",
  tagline: "A platform about travel and opportunities",

  nav_home: "Home",
  nav_travel: "Travel",
  nav_interests: "Interests",
  nav_faq: "FAQ",
  nav_settings: "Settings",

  common_loading: "Loading…",
  common_error: "Something went wrong. Please try again.",
  common_retry: "Retry",
  common_back: "Back",
  common_save: "Save",
  common_close: "Close",

  telegram_required_title: "Open via Telegram",
  telegram_required_body:
    "This section is available inside Telegram. Open the app from the bot menu.",

  home_greeting: "Hi, {name}!",
  home_greeting_generic: "Welcome!",
  home_intents_title: "Your current interests",
  home_intents_empty: "No interests selected yet.",
  home_intents_hint: "Choose interests",
  home_status_title: "Registration status",
  home_sections_title: "All sections",

  section_materials_pending: "Materials are being prepared",
  section_pending_body:
    "We are preparing the materials for this section. Check back later or ask a question via a personal consultation.",
  section_consult_cta: "Ask a question",

  travel_title: "Travel",
  travel_body:
    "Travel planning materials will appear here: destinations, trip ideas and practical notes.",

  travel_advantage_title: "Travel Advantage",
  membership_title: "Membership",
  income_title: "Income Opportunity",
  business_title: "Business",

  faq_title: "Frequently asked questions",
  faq_q1: "What is World Travel Insider?",
  faq_a1:
    "It is a platform about travel and opportunities: materials, curated picks and personal consultations.",
  faq_q2: "How do I change the interface language?",
  faq_a2:
    "Open “Settings” and pick a language — Russian or English. The choice is stored in your profile.",
  faq_q3: "How do I set my country?",
  faq_a3:
    "In “Settings”, choose a country from the available list. The list reflects the platform's working geography.",
  faq_q4: "What are interests?",
  faq_a4:
    "Interests reflect what is relevant to you right now: travel, membership, income, business or a consultation. You can change them at any time.",
  faq_q5: "How do I request a consultation?",
  faq_a5:
    "Open the “Consultation” section and describe your question — the request goes to the team and we will contact you.",
  faq_q6: "Who provides the registration link?",
  faq_a6:
    "The personal link is provided by the bot as part of the registration scenario. Registration confirmation is done manually by the platform team.",
  faq_q7: "How do I manage consents?",
  faq_a7:
    "The “Privacy” block in “Settings” lets you withdraw any consent at any time.",

  consultation_title: "Request a consultation",
  consultation_description:
    "Describe your question — the platform team will contact you.",
  consultation_summary_label: "Your question",
  consultation_summary_placeholder: "For example: interested in autumn holiday destinations",
  consultation_submit: "Send request",
  consultation_success:
    "Request received. We will contact you — the notification will arrive in the bot.",
  consultation_empty_error: "Please describe your question before sending.",

  interests_title: "My interests",
  interests_description:
    "Mark what is relevant to you right now. You can change the selection at any time.",
  interests_selected_badge: "Selected",
  interests_mark: "Select",
  interests_unmark: "Remove",

  settings_title: "Language & country",
  settings_language_label: "Interface language",
  settings_country_label: "Country",
  settings_country_placeholder: "Choose a country",
  settings_country_saved: "Country updated",
  settings_privacy_title: "Privacy",
  settings_privacy_hint:
    "Consents can be withdrawn at any time; the change history is preserved.",
  consent_marketing_messages: "Marketing messages",
  consent_data_processing: "Data processing",
  consent_changed_at: "Changed: {time}",
  consent_not_set: "Not set",
  settings_locale_saved: "Language updated",

  consent_dialog_title: "Consents",
  consent_dialog_body:
    "Please choose which consents you provide. Both options are off by default.",
  consent_dialog_save: "Save choices",
  consents_save_error:
    "Failed to save your consents. Please try again.",

  status_not_started: "Not started",
  status_link_sent: "Link sent",
  status_awaiting_confirmation: "Awaiting confirmation",
  status_registration_confirmed: "Registration confirmed",
  status_active_membership_confirmed: "Active membership confirmed",
  status_rejected: "Rejected",
  status_needs_review: "Needs review",
};

export default en;
