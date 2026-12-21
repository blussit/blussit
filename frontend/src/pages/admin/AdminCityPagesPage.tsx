import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, Plus, Save, Trash2 } from "lucide-react";
import { adminCityPagesApi } from "../../api/admin";
import { Button, Card, CardBody, EmptyState, ErrorState, Input, PageLoader, Switch } from "../../components/ui";
import { CityChipsInput } from "../../components/admin/CityChipsInput";
import { useToast } from "../../context/ToastContext";
import { getErrorMessage } from "../../lib/api-client";
import type { CityPageContent } from "../../lib/cityPages";

const INTRO_MAX = 800;
const FAQ_MAX = 6;
const TEXTAREA =
  "w-full rounded-[12px] border border-[var(--color-card-border)] bg-white px-3.5 py-2.5 text-sm text-[#0E1A33] placeholder:text-gray-400 transition-colors focus:border-black focus:outline-none";

interface Draft {
  enabled: boolean;
  intro: string;
  areas: string[];
  faqs: { q: string; a: string }[];
}

const fromPage = (p: CityPageContent): Draft => ({ enabled: p.enabled, intro: p.custom_intro ? p.intro : "", areas: p.areas, faqs: p.extra_faqs });

function CityCard({ page }: { page: CityPageContent }) {
  const queryClient = useQueryClient();
  const toast = useToast();
  const [draft, setDraft] = useState<Draft>(() => fromPage(page));
  const dirty = JSON.stringify(draft) !== JSON.stringify(fromPage(page));
  const save = useMutation({
    mutationFn: () =>
      adminCityPagesApi.save(page.slug, {
        enabled: draft.enabled,
        intro: draft.intro,
        areas: draft.areas,
        extra_faqs: draft.faqs.filter((f) => f.q.trim() && f.a.trim()),
      }),
    onSuccess: (saved) => {
      setDraft(fromPage(saved));
      queryClient.setQueryData<CityPageContent[]>(["admin-city-pages"], (rows) => rows?.map((r) => (r.slug === saved.slug ? saved : r)));
      toast.push({ tone: "success", title: `${page.name} Page Saved`, message: "It goes live with the next website update." });
    },
    onError: (err) => toast.push({ tone: "error", title: "Couldn't Save", message: getErrorMessage(err) }),
  });
  const setFaq = (i: number, field: "q" | "a", value: string) => setDraft((d) => ({ ...d, faqs: d.faqs.map((f, j) => (j === i ? { ...f, [field]: value } : f)) }));

  return (
    <Card>
      <CardBody className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-lg font-semibold text-[var(--color-text-primary)]">{page.name}</h2>
            <a href={page.path} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-xs text-[var(--color-text-secondary)] hover:underline">
              {page.path} <ExternalLink className="h-3 w-3" aria-hidden="true" />
            </a>
          </div>
        </div>

        <Switch
          checked={draft.enabled}
          onChange={(enabled) => setDraft((d) => ({ ...d, enabled }))}
          label="Page Is On"
          description="Off removes this city's page and its sitemap entry at the next website update."
        />

        <div>
          <label htmlFor={`intro-${page.slug}`} className="mb-1.5 block text-sm font-medium text-[var(--color-text-primary)]">
            Intro
          </label>
          <textarea
            id={`intro-${page.slug}`}
            rows={4}
            maxLength={INTRO_MAX}
            value={draft.intro}
            onChange={(e) => setDraft((d) => ({ ...d, intro: e.target.value }))}
            placeholder={page.intro}
            className={TEXTAREA}
          />
          <p className="mt-1 flex justify-between gap-3 text-xs text-[var(--color-text-secondary)]">
            <span>Write what is true for this city — landmarks, societies, typical parking. Unique text helps this page rank. Empty uses the standard intro shown here.</span>
            <span className="shrink-0">
              {draft.intro.length}/{INTRO_MAX}
            </span>
          </p>
        </div>

        <CityChipsInput
          label="Areas Covered"
          value={draft.areas}
          onChange={(areas) => setDraft((d) => ({ ...d, areas }))}
          placeholder="Add An Area"
          hint="Colonies, sectors or societies you really serve in this city. Shown on the page; leave empty to show none."
        />

        <div>
          <p className="mb-1.5 text-sm font-medium text-[var(--color-text-primary)]">Extra Questions</p>
          <div className="space-y-3">
            {draft.faqs.map((f, i) => (
              <div key={i} className="space-y-2 rounded-xl border border-gray-200 p-3">
                <Input label="Question" value={f.q} maxLength={140} onChange={(e) => setFaq(i, "q", e.target.value)} />
                <div>
                  <label className="mb-1.5 block text-sm font-medium text-[var(--color-text-primary)]">Answer</label>
                  <textarea rows={2} maxLength={500} value={f.a} onChange={(e) => setFaq(i, "a", e.target.value)} className={TEXTAREA} />
                </div>
                <Button variant="ghost" size="sm" onClick={() => setDraft((d) => ({ ...d, faqs: d.faqs.filter((_, j) => j !== i) }))}>
                  <Trash2 className="h-4 w-4" /> Remove
                </Button>
              </div>
            ))}
          </div>
          {draft.faqs.length < FAQ_MAX && (
            <Button variant="outline" size="sm" className="mt-2" onClick={() => setDraft((d) => ({ ...d, faqs: [...d.faqs, { q: "", a: "" }] }))}>
              <Plus className="h-4 w-4" /> Add A Question
            </Button>
          )}
        </div>

        <Button isLoading={save.isPending} disabled={!dirty} onClick={() => save.mutate()}>
          <Save className="h-4 w-4" /> Save {page.name}
        </Button>
      </CardBody>
    </Card>
  );
}

/** Admin → Website → City Pages: the words on each city's landing page. Prices, hours and the cancellation answer come from live data. */
export default function AdminCityPagesPage() {
  const { data, isLoading, isError, isFetching, refetch } = useQuery({ queryKey: ["admin-city-pages"], queryFn: adminCityPagesApi.list });

  if (isLoading) return <PageLoader />;
  if (isError && !data) {
    return (
      <div className="space-y-6">
        <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">City Pages</h1>
        <ErrorState message="Couldn't load the city pages." onRetry={() => void refetch()} busy={isFetching} />
      </div>
    );
  }
  const pages = data ?? [];
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">City Pages</h1>
        <p className="mt-1 max-w-2xl text-sm text-[var(--color-text-secondary)]">
          Each city you serve has its own page for people searching "car wash in" that city. Prices, hours and the cancellation answer come from your live settings. Changes appear
          after the next website update.
        </p>
      </div>
      {pages.length === 0 ? (
        <EmptyState title="No Cities Yet" description="Add the cities a center covers under Service Centers → Cities Covered, and each one gets a page here." />
      ) : (
        <div className="grid gap-5 xl:grid-cols-2">
          {pages.map((p) => (
            <CityCard key={p.slug} page={p} />
          ))}
        </div>
      )}
    </div>
  );
}
