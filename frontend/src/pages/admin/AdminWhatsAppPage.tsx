/**
 * WhatsApp CRM & Messaging panel — an ADDITION to the admin dashboard,
 * reusing its shell/theme. One sidebar entry, six internal sections:
 * Inbox (default) / Contacts / Templates / Campaigns / Analytics / Settings.
 */
import { useSearchParams } from "react-router-dom";
import { SegmentedTabs } from "../../components/ui";
import { InboxView } from "../../components/admin/whatsapp/InboxView";
import { CampaignsView } from "../../components/admin/whatsapp/CampaignsPanel";
import { AnalyticsView, ContactsView, TemplatesView, WhatsAppSettingsView } from "../../components/admin/whatsapp/panels";

const TABS = [
  { key: "inbox", label: "Inbox" },
  { key: "contacts", label: "Contacts" },
  { key: "templates", label: "Templates" },
  { key: "campaigns", label: "Campaigns" },
  { key: "analytics", label: "Analytics" },
  { key: "settings", label: "Settings" },
] as const;

export default function AdminWhatsAppPage() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") || "inbox") as (typeof TABS)[number]["key"];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">WhatsApp</h1>
          <p className="mt-1 text-sm text-[var(--color-text-secondary)]">Customer conversations, templates and messaging health.</p>
        </div>
        <SegmentedTabs tabs={TABS} value={tab} onChange={(key) => setParams(key === "inbox" ? {} : { tab: key })} label="WhatsApp sections" />
      </div>

      {tab === "inbox" && <InboxView key={params.get("chat") || "inbox"} initialActive={params.get("chat")} />}
      {tab === "contacts" && <ContactsView onOpenChat={(waId) => setParams({ chat: waId })} />}
      {tab === "templates" && <TemplatesView />}
      {tab === "campaigns" && <CampaignsView />}
      {tab === "analytics" && <AnalyticsView />}
      {tab === "settings" && <WhatsAppSettingsView />}
    </div>
  );
}
