/** Public-site and legal settings — set these in frontend/.env before launch (see frontend/.env.example). */
const env = (k, d) => (process.env[k] && process.env[k].trim()) || d;

export const SITE = {
  product: "Smart WorkLog AI",
  owner: env("REACT_APP_LEGAL_OWNER", "Bhargavi Badal"),
  // Registered business name, if different from the owner (e.g. a private limited company or LLP).
  entity: env("REACT_APP_LEGAL_ENTITY", "Bhargavi Badal"),
  address: env("REACT_APP_LEGAL_ADDRESS", "[registered address]"),
  jurisdiction: env("REACT_APP_LEGAL_JURISDICTION", "India"),
  courts: env("REACT_APP_LEGAL_COURTS", "[city]"),
  contactEmail: env("REACT_APP_CONTACT_EMAIL", ""),
  salesEmail: env("REACT_APP_SALES_EMAIL", env("REACT_APP_CONTACT_EMAIL", "")),
  grievanceOfficer: env("REACT_APP_GRIEVANCE_OFFICER", "[name of the Grievance Officer]"),
  demoVideoUrl: env("REACT_APP_DEMO_VIDEO_URL", ""), // e.g. a YouTube embed URL for the 2-minute demo
  legalReviewed: env("REACT_APP_LEGAL_REVIEWED", "false") === "true",
  effectiveDate: env("REACT_APP_LEGAL_EFFECTIVE_DATE", "[date]"),
};

export const salesHref = () =>
  SITE.salesEmail ? `mailto:${SITE.salesEmail}?subject=${encodeURIComponent(`${SITE.product} Enterprise`)}` : "/pricing#contact";
