export const RESERVED_SECTIONS = [] as const;

export const SECTIONS = [
  { href: "/dashboard", key: "nav_dashboard" },
  { href: "/leads", key: "nav_leads" },
  { href: "/consultations", key: "nav_consultations" },
  { href: "/users", key: "nav_users" },
  { href: "/teams", key: "nav_teams" },
  { href: "/funnels?type=customer", key: "nav_customer_funnel" },
  { href: "/funnels?type=partner", key: "nav_partner_funnel" },
  { href: "/countries", key: "nav_countries" },
  { href: "/geo", key: "nav_geo" },
  { href: "/links", key: "nav_links" },
  { href: "/content", key: "nav_content" },
  { href: "/studio", key: "nav_studio" },
  { href: "/scheduler", key: "nav_scheduler" },
  { href: "/translations", key: "nav_translations" },
  { href: "/reports", key: "nav_reports" },
  { href: "/audience", key: "nav_audience" },
  { href: "/campaigns", key: "nav_campaigns" },
  { href: "/compliance", key: "nav_compliance" },
] as const;
