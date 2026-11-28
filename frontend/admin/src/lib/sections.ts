export const RESERVED_SECTIONS = [
  "Audience",
  "Geo Analytics",
  "Campaigns",
  "Content Intelligence",
  "Content Studio",
  "Scheduler",
  "Translations",
  "Compliance",
  "AI Analytics",
  "Reports",
] as const;

export const SECTIONS = [
  { href: "/dashboard", key: "nav_dashboard" },
  { href: "/leads", key: "nav_leads" },
  { href: "/users", key: "nav_users" },
  { href: "/teams", key: "nav_teams" },
  { href: "/funnels?type=customer", key: "nav_customer_funnel" },
  { href: "/funnels?type=partner", key: "nav_partner_funnel" },
  { href: "/countries", key: "nav_countries" },
  { href: "/links", key: "nav_links" },
  { href: "/content", key: "nav_content" },
  { href: "/studio", key: "nav_studio" },
] as const;
