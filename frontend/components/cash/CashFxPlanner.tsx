"use client";

import { useEffect, useState, startTransition } from "react";
import {
  AlertTriangle,
  ArrowDownToLine,
  Banknote,
  CheckCircle2,
  CircleDollarSign,
  CreditCard,
  ExternalLink,
  Landmark,
  Loader2,
  MapPinned,
  RefreshCw,
  Repeat2,
  WalletCards,
} from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { STORAGE_KEYS } from "@/lib/config";
import {
  buildCardComparisons,
  buildFxPlan,
    type ForeignCashNoteInput,
    type FxCardOfferInput,
  buildFxScenarios,
  DEFAULT_FX_PLAN,
  DEFAULT_FX_SCENARIO_TARGETS,
  quoteForBand,
  type FxPlanLegInput,
  type FxPlannerInput,
  type FxQuote,
  type FxQuotesResponse,
  type FxScenarioTargets,
  type MyrRolloverInput,
} from "@/lib/fxPlan";
import { cn, formatINR, formatNumber, formatUSD } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

const CURRENCIES = ["VND", "MYR", "THB"] as const;

function cloneDefault(): FxPlannerInput {
  return structuredClone(DEFAULT_FX_PLAN);
}

function loadDraft(): FxPlannerInput | null {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEYS.cashPlan);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<FxPlannerInput>;
    if (!Array.isArray(parsed.legs) || parsed.legs.length !== 3) return null;
    const defaults = cloneDefault();
    return {
      ...defaults,
      ...parsed,
      legs: defaults.legs.map((leg, index) => ({ ...leg, ...parsed.legs?.[index] })),
      foreign_notes: defaults.foreign_notes.map((note, index) => ({ ...note, ...parsed.foreign_notes?.[index] })),
      card_offers: defaults.card_offers.map((offer, index) => ({ ...offer, ...parsed.card_offers?.[index] })),
    };
  } catch {
    return null;
  }
}

function formatLocal(value: number, currency: string) {
  return `${formatNumber(value, currency === "VND" ? 0 : 2)} ${currency}`;
}

function quotePair(base: string, quote: string) {
  return `${base}/${quote}`;
}

function midMarketQuote(quotes: FxQuote[], base: string, quote: string) {
  return quotes.find((item) =>
    item.base_currency === base
    && item.quote_currency === quote
    && item.quote_kind === "mid_market"
  );
}

function confidenceBadge(confidence: FxQuote["confidence"]) {
  if (confidence === "official") return "success" as const;
  if (confidence === "aggregator") return "warning" as const;
  return "secondary" as const;
}

function RolloverSwitch({ enabled, onChange }: { enabled: boolean; onChange: (enabled: boolean) => void }) {
  return (
    <button
      type="button"
      role="switch"
      aria-label="Convert remaining MYR to THB"
      aria-checked={enabled}
      onClick={() => onChange(!enabled)}
      className={cn(
        "relative h-6 w-11 shrink-0 cursor-pointer overflow-hidden rounded-full border transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/70",
        enabled ? "border-emerald-500 bg-emerald-500/25" : "border-[var(--border-strong)] bg-[var(--surface-2)]",
      )}
    >
      <span
        aria-hidden="true"
        className={cn(
          "pointer-events-none absolute left-0.5 top-0.5 h-4.5 w-4.5 rounded-full bg-white transition-transform",
          enabled ? "translate-x-5" : "translate-x-0",
        )}
      />
    </button>
  );
}

export function CashFxPlanner() {
  const [input, setInput] = useState<FxPlannerInput>(cloneDefault);
  const [quotes, setQuotes] = useState<FxQuotesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [draftReady, setDraftReady] = useState(false);
  const [activeTab, setActiveTab] = useState("setup");
  const result = buildFxPlan(input);
  const usdDestinationCount = result.legs.filter((leg) => leg.usd_amount > 0).length;

  useEffect(() => {
    const timer = window.setTimeout(() => {
      const draft = loadDraft();
      if (draft) startTransition(() => setInput(draft));
      setDraftReady(true);
    }, 0);
    return () => window.clearTimeout(timer);
  }, []);

  useEffect(() => {
    let cancelled = false;
    api.getFxQuotes()
      .then((data) => {
        if (!cancelled) setQuotes(data);
      })
      .catch((error: Error) => {
        if (!cancelled) toast.error(error.message || "Live cash rates are unavailable");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (!draftReady) return;
    try {
      window.localStorage.setItem(STORAGE_KEYS.cashPlan, JSON.stringify(input));
    } catch { /* browser storage is optional */ }
  }, [draftReady, input]);

  const refreshQuotes = async () => {
    setRefreshing(true);
    try {
      const data = await api.getFxQuotes(true);
      setQuotes(data);
      toast.success("Cash-rate sources refreshed");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Could not refresh rates");
    } finally {
      setRefreshing(false);
    }
  };

  const setTopLevel = (key: keyof Pick<FxPlannerInput, "physical_usd_cash" | "forex_card_usd" | "forex_card_thb" | "card_comparison_usd" | "card_withdrawal_myr" | "card_myr_per_usd" | "malaysia_atm_fee_myr" | "usd_notes_100" | "usd_notes_50">, value: number) => {
    setInput((current) => ({ ...current, [key]: value }));
  };

  const setIndiaRate = (currency: string, value: number) => {
    setInput((current) => ({
      ...current,
      india_rates: { ...current.india_rates, [currency]: value },
    }));
  };

  const setLeg = (index: number, patch: Partial<FxPlanLegInput>) => {
    setInput((current) => ({
      ...current,
      legs: current.legs.map((leg, legIndex) => legIndex === index ? { ...leg, ...patch } : leg),
    }));
  };

  const setRollover = (patch: Partial<MyrRolloverInput>) => {
    setInput((current) => ({
      ...current,
      myr_rollover: { ...current.myr_rollover, ...patch },
    }));
  };

  const setForeignNote = (index: number, patch: Partial<ForeignCashNoteInput>) => {
    setInput((current) => ({
      ...current,
      foreign_notes: current.foreign_notes.map((note, noteIndex) => noteIndex === index ? { ...note, ...patch } : note),
    }));
  };

  const setCardOffer = (index: number, patch: Partial<FxCardOfferInput>) => {
    setInput((current) => ({
      ...current,
      card_offers: current.card_offers.map((offer, offerIndex) => offerIndex === index ? { ...offer, ...patch } : offer),
    }));
  };

  const applyLiveRates = () => {
    if (!quotes) return;
    setInput((current) => {
      const india = quotes.india_retail.rates;
      const rolloverQuote = quoteForBand(
        quotes.quotes,
        "MYR",
        "THB",
        current.myr_rollover.denomination_band,
      );
      const foreignNotes = current.foreign_notes.map((note) => {
        const quote = quoteForBand(quotes.quotes, note.currency, "THB", String(note.denomination));
        return quote ? { ...note, rate_to_thb: quote.rate } : note;
      });
      return {
        ...current,
        india_rates: {
          ...current.india_rates,
          ...Object.fromEntries(Object.entries(india).filter(([, value]) => value > 0)),
          INR: 1,
        },
        legs: current.legs.map((leg) => {
          const quote = quotes.planning_quotes[quotePair("USD", leg.currency)];
          return quote ? { ...leg, rate_per_usd: quote.rate } : leg;
        }),
        myr_rollover: rolloverQuote
          ? { ...current.myr_rollover, rate: rolloverQuote.rate }
          : current.myr_rollover,
        foreign_notes: foreignNotes,
      };
    });
    toast.success("Selected cash rates applied to the plan");
  };

  const resetPlan = () => {
    setInput(cloneDefault());
    window.localStorage.removeItem(STORAGE_KEYS.cashPlan);
    toast.success("Cash plan reset");
  };

  return (
    <main className="mx-auto max-w-7xl px-4 py-8 md:px-6 md:py-12">
      <header className="mb-7 flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div className="max-w-3xl">
          <div className="mb-2 flex items-center gap-2 text-xs font-medium uppercase tracking-[0.16em] text-emerald-400">
            <CircleDollarSign className="h-4 w-4" /> Cash execution
          </div>
          <h1 className="font-display text-4xl leading-none md:text-5xl">Cash &amp; FX Planner</h1>
          <p className="mt-3 max-w-2xl text-sm leading-6 text-[var(--fg-muted)]">
            Separate Indian retail cost, mid-market reference, and the cash rate a destination counter actually pays. Plan notes, country balances, and onward currency rollover in one ledger.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={resetPlan}>Reset</Button>
          <Button variant="secondary" onClick={refreshQuotes} disabled={refreshing}>
            {refreshing ? <Loader2 className="animate-spin" /> : <RefreshCw />}
            Refresh sources
          </Button>
          <Button onClick={applyLiveRates} disabled={!quotes}>
            <ArrowDownToLine /> Apply live rates
          </Button>
        </div>
      </header>

      <div className="mb-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <SummaryMetric label="Physical USD" value={formatUSD(input.physical_usd_cash)} detail={`${input.usd_notes_100} x $100 + ${input.usd_notes_50} x $50`} icon={Banknote} />
        <SummaryMetric label="Allocated" value={formatUSD(result.allocated_usd)} detail={`${usdDestinationCount} ${usdDestinationCount === 1 ? "destination" : "destinations"} via USD`} icon={MapPinned} />
        <SummaryMetric label="Card wallets" value={`${formatNumber(input.forex_card_thb, 0)} THB`} detail={`${formatUSD(input.forex_card_usd)} USD · ${formatINR(result.card_cost_inr)} loaded`} icon={CreditCard} />
        <SummaryMetric label="Patong conversion" value={`${formatNumber(result.foreign_note_thb, 0)} THB`} detail="GBP, EUR and AUD notes" icon={WalletCards} accent />
      </div>

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList className="w-full justify-start overflow-x-auto">
          <TabsTrigger value="setup"><Banknote /> Cash setup</TabsTrigger>
          <TabsTrigger value="cards"><CreditCard /> Cards &amp; other cash</TabsTrigger>
          <TabsTrigger value="rates"><RefreshCw /> Live rates</TabsTrigger>
          <TabsTrigger value="countries"><MapPinned /> Country plan</TabsTrigger>
          <TabsTrigger value="compare"><Landmark /> Compare</TabsTrigger>
        </TabsList>

        <TabsContent value="setup">
          <SetupView
            input={input}
            setTopLevel={setTopLevel}
            setIndiaRate={setIndiaRate}
            setLeg={setLeg}
            setRollover={setRollover}
            notesTotal={result.note_value_usd}
          />
        </TabsContent>

        <TabsContent value="rates">
          <RatesView data={quotes} loading={loading} onApply={applyLiveRates} />
        </TabsContent>

        <TabsContent value="cards">
          <CardAssetsView
            input={input}
            result={result}
            setTopLevel={setTopLevel}
            setForeignNote={setForeignNote}
            setCardOffer={setCardOffer}
            setSelectedCard={(selected_card) => setInput((current) => ({ ...current, selected_card }))}
          />
        </TabsContent>

        <TabsContent value="countries">
          <CountryView input={input} result={result} setLeg={setLeg} setRollover={setRollover} />
        </TabsContent>

        <TabsContent value="compare">
          <CompareView input={input} result={result} quotes={quotes} />
        </TabsContent>
      </Tabs>
    </main>
  );
}

function SummaryMetric({ label, value, detail, icon: Icon, accent }: {
  label: string;
  value: string;
  detail: string;
  icon: React.ElementType;
  accent?: boolean;
}) {
  return (
    <div className="surface p-4">
      <div className="flex items-center justify-between">
        <p className="text-[10px] font-medium uppercase tracking-[0.13em] text-[var(--fg-muted)]">{label}</p>
        <Icon className={cn("h-4 w-4", accent ? "text-emerald-400" : "text-[var(--fg-dim)]")} />
      </div>
      <p className={cn("mt-2 text-xl font-semibold", accent && "text-emerald-300")}>{value}</p>
      <p className="mt-1 text-[11px] text-[var(--fg-dim)]">{detail}</p>
    </div>
  );
}

function SetupView({ input, setTopLevel, setIndiaRate, setLeg, setRollover, notesTotal }: {
  input: FxPlannerInput;
  setTopLevel: (key: keyof Pick<FxPlannerInput, "physical_usd_cash" | "forex_card_usd" | "usd_notes_100" | "usd_notes_50">, value: number) => void;
  setIndiaRate: (currency: string, value: number) => void;
  setLeg: (index: number, patch: Partial<FxPlanLegInput>) => void;
  setRollover: (patch: Partial<MyrRolloverInput>) => void;
  notesTotal: number;
}) {
  return (
    <div className="grid gap-4 lg:grid-cols-[0.82fr_1.18fr]">
      <section className="surface p-5">
        <SectionHeading title="Money carried" subtitle="Physical cash and card backup are separate instruments." />
        <div className="mt-5 grid grid-cols-2 gap-3">
          <NumberField label="Physical USD" value={input.physical_usd_cash} onChange={(value) => setTopLevel("physical_usd_cash", value)} prefix="$" />
          <NumberField label="$100 notes" value={input.usd_notes_100} onChange={(value) => setTopLevel("usd_notes_100", value)} />
          <NumberField label="$50 notes" value={input.usd_notes_50} onChange={(value) => setTopLevel("usd_notes_50", value)} />
        </div>
        <div className={cn(
          "mt-4 flex items-center justify-between rounded-md border px-3 py-2 text-xs",
          Math.abs(notesTotal - input.physical_usd_cash) < 0.01
            ? "border-emerald-500/25 bg-emerald-500/8 text-emerald-300"
            : "border-amber-500/25 bg-amber-500/8 text-amber-300",
        )}>
          <span>Denomination total</span>
          <strong>{formatUSD(notesTotal)}</strong>
        </div>

        <div className="my-5 border-t border-[var(--border)]" />
        <SectionHeading title="India retail rates" subtitle="INR paid for one unit of each currency." />
        <div className="mt-4 grid grid-cols-2 gap-3">
          {["USD", "VND", "MYR", "THB"].map((currency) => (
            <NumberField
              key={currency}
              label={`1 ${currency} in INR`}
              value={input.india_rates[currency] ?? 0}
              onChange={(value) => setIndiaRate(currency, value)}
              step={currency === "VND" ? 0.00001 : 0.01}
            />
          ))}
        </div>
      </section>

      <section className="surface p-5">
        <SectionHeading title="Country allocations" subtitle="Enter what you arrive with, exchange, spend, and carry onward." />
        <div className="mt-5 space-y-3">
          {input.legs.map((leg, index) => (
            <div key={leg.currency} className="rounded-lg border border-[var(--border)] bg-[var(--surface-2)] p-4">
              <div className="mb-3 flex items-center gap-2">
                <span className="flex h-6 w-6 items-center justify-center rounded-md bg-emerald-500/10 text-[10px] font-semibold text-emerald-300">{index + 1}</span>
                <p className="text-sm font-semibold">{leg.destination}</p>
                <Badge variant="secondary" className="ml-auto">{leg.currency}</Badge>
              </div>
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
                <NumberField label="USD exchange" value={leg.usd_amount} onChange={(value) => setLeg(index, { usd_amount: value })} prefix="$" />
                <NumberField label={`${leg.currency} bought in India`} value={leg.arrival_cash} onChange={(value) => setLeg(index, { arrival_cash: value })} />
                <NumberField label={`${leg.currency} already owned`} value={leg.existing_cash} onChange={(value) => setLeg(index, { existing_cash: value })} />
                <NumberField label={`Planned ${leg.currency} spend`} value={leg.expenses} onChange={(value) => setLeg(index, { expenses: value })} />
                <NumberField label={`${leg.currency} per $1`} value={leg.rate_per_usd} onChange={(value) => setLeg(index, { rate_per_usd: value })} step={leg.currency === "VND" ? 1 : 0.01} />
              </div>
            </div>
          ))}
        </div>

        <div className="mt-4 rounded-lg border border-[var(--border)] p-4">
          <div className="flex items-center justify-between gap-3">
            <div>
              <p className="flex items-center gap-2 text-sm font-semibold"><Repeat2 className="h-4 w-4 text-amber-400" /> MYR to THB rollover</p>
              <p className="mt-1 text-[11px] text-[var(--fg-muted)]">Move only Malaysia&apos;s remaining balance; denomination changes the Thai rate.</p>
            </div>
            <RolloverSwitch enabled={input.myr_rollover.enabled} onChange={(enabled) => setRollover({ enabled })} />
          </div>
          {input.myr_rollover.enabled && (
            <div className="mt-4 grid gap-3 sm:grid-cols-4">
              <label className="space-y-1 text-xs text-[var(--fg-muted)]">
                <span>Mode</span>
                <select className="input-dark h-9" value={input.myr_rollover.mode} onChange={(event) => setRollover({ mode: event.target.value as "all" | "fixed" })}>
                  <option value="fixed">Fixed amount</option>
                  <option value="all">All remaining MYR</option>
                </select>
              </label>
              <NumberField label="MYR to convert" value={input.myr_rollover.amount} onChange={(value) => setRollover({ amount: value })} disabled={input.myr_rollover.mode === "all"} />
              <label className="space-y-1 text-xs text-[var(--fg-muted)]">
                <span>MYR notes</span>
                <select className="input-dark h-9" value={input.myr_rollover.denomination_band} onChange={(event) => setRollover({ denomination_band: event.target.value as MyrRolloverInput["denomination_band"] })}>
                  <option value="50-100">RM50 / RM100</option>
                  <option value="5-20">RM5 to RM20</option>
                  <option value="1-2">RM1 / RM2</option>
                </select>
              </label>
              <NumberField label="THB per MYR" value={input.myr_rollover.rate} onChange={(value) => setRollover({ rate: value })} step={0.01} />
            </div>
          )}
        </div>
      </section>
    </div>
  );
}

function CardAssetsView({ input, result, setTopLevel, setForeignNote, setCardOffer, setSelectedCard }: {
  input: FxPlannerInput;
  result: ReturnType<typeof buildFxPlan>;
  setTopLevel: (key: keyof Pick<FxPlannerInput, "physical_usd_cash" | "forex_card_usd" | "forex_card_thb" | "card_comparison_usd" | "card_withdrawal_myr" | "card_myr_per_usd" | "malaysia_atm_fee_myr" | "usd_notes_100" | "usd_notes_50">, value: number) => void;
  setForeignNote: (index: number, patch: Partial<ForeignCashNoteInput>) => void;
  setCardOffer: (index: number, patch: Partial<FxCardOfferInput>) => void;
  setSelectedCard: (provider: FxCardOfferInput["id"]) => void;
}) {
  const comparisons = buildCardComparisons(input);
  return (
    <div className="space-y-4">
      <div className="grid gap-4 lg:grid-cols-2">
        <section className="surface p-5">
          <SectionHeading title="Forex card wallets" subtitle="Keep USD and THB balances separate on the selected card." />
          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <label className="block space-y-1 text-xs text-[var(--fg-muted)]">
              <span>Selected card</span>
              <select className="input-dark h-9" value={input.selected_card} onChange={(event) => setSelectedCard(event.target.value as FxCardOfferInput["id"])}>
                {input.card_offers.map((offer) => <option key={offer.id} value={offer.id}>{offer.label}</option>)}
              </select>
            </label>
            <NumberField label="USD wallet" value={input.forex_card_usd} onChange={(value) => setTopLevel("forex_card_usd", value)} prefix="$" />
            <NumberField label="THB wallet" value={input.forex_card_thb} onChange={(value) => setTopLevel("forex_card_thb", value)} step={500} />
            <NumberField label="USD amount to compare" value={input.card_comparison_usd} onChange={(value) => setTopLevel("card_comparison_usd", value)} prefix="$" step={50} />
          </div>
          <div className="mt-4 rounded-md border border-emerald-500/25 bg-emerald-500/8 p-3">
            <p className="text-[10px] uppercase tracking-wide text-emerald-300">Selected card load estimate</p>
            <p className="mt-1 text-xl font-semibold text-emerald-200">{formatINR(result.card_cost_inr)}</p>
            <p className="mt-1 text-[10px] text-[var(--fg-muted)]">Includes issuance and estimated conversion tax; same-day bank quote controls.</p>
          </div>
        </section>

        <section className="surface p-5">
          <SectionHeading title="Patong note conversion" subtitle="Physical notes converted to THB at denomination-matched buying rates." />
          <div className="mt-4 space-y-3">
            {input.foreign_notes.map((note, index) => (
              <div key={`${note.currency}-${note.denomination}`} className="grid grid-cols-[1fr_0.8fr_1fr] items-end gap-2">
                <div className="text-xs"><p className="text-[var(--fg-muted)]">Banknote</p><p className="mt-2 font-semibold">{note.quantity} × {note.denomination} {note.currency}</p></div>
                <NumberField label="Quantity" value={note.quantity} onChange={(value) => setForeignNote(index, { quantity: value })} />
                <NumberField label="THB per unit" value={note.rate_to_thb} onChange={(value) => setForeignNote(index, { rate_to_thb: value })} step={0.01} />
              </div>
            ))}
          </div>
          <div className="mt-4 flex items-center justify-between border-t border-[var(--border)] pt-4 text-sm">
            <span className="text-[var(--fg-muted)]">Expected proceeds</span>
            <strong className="text-emerald-300">{formatLocal(result.foreign_note_thb, "THB")}</strong>
          </div>
        </section>
      </div>

      <section className="surface overflow-hidden">
        <div className="border-b border-[var(--border)] px-5 py-4"><SectionHeading title="Card versus physical USD" subtitle="Compare $450 on the card with $450 cash while keeping the THB wallet unchanged." /></div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[1080px] text-left text-xs">
            <thead className="bg-[var(--surface-2)] text-[10px] uppercase tracking-[0.12em] text-[var(--fg-muted)]">
              <tr><th className="px-5 py-3">Card</th><th className="px-4 py-3">Quote &amp; fees</th><th className="px-4 py-3">$ on card + THB</th><th className="px-4 py-3">After VND/MYR markup</th><th className="px-4 py-3">$ cash + THB card</th><th className="px-4 py-3">Cash-route saving</th></tr>
            </thead>
            <tbody className="divide-y divide-[var(--border)]">
              {comparisons.map((offer, index) => (
                <tr key={offer.id} className={offer.id === input.selected_card ? "bg-emerald-500/[0.04]" : undefined}>
                  <td className="px-5 py-4"><div className="font-semibold">{offer.label}</div><Badge variant={offer.id === input.selected_card ? "success" : "secondary"}>{offer.id === input.selected_card ? "Selected" : "Alternative"}</Badge></td>
                  <td className="min-w-[360px] px-4 py-4">
                    <div className="grid grid-cols-3 gap-2">
                      <NumberField label="USD INR" value={offer.usd_load_rate} onChange={(value) => setCardOffer(index, { usd_load_rate: value })} step={0.01} />
                      <NumberField label="THB INR" value={offer.thb_load_rate} onChange={(value) => setCardOffer(index, { thb_load_rate: value })} step={0.01} />
                      <NumberField label="Issue INR" value={offer.issuance_fee_inr} onChange={(value) => setCardOffer(index, { issuance_fee_inr: value })} />
                      <NumberField label="Markup %" value={offer.cross_currency_markup_percent} onChange={(value) => setCardOffer(index, { cross_currency_markup_percent: value })} step={0.1} />
                      <NumberField label="ATM fee USD" value={offer.atm_fee_usd} onChange={(value) => setCardOffer(index, { atm_fee_usd: value })} step={0.25} />
                    </div>
                  </td>
                  <td className="px-4 py-4 font-semibold">{formatINR(offer.card_route_inr)}</td>
                  <td className="px-4 py-4"><p className="font-semibold">{formatINR(offer.card_route_effective_inr)}</p><p className="text-[10px] text-[var(--fg-muted)]">{offer.cross_currency_markup_percent}% adds {formatINR(offer.card_route_markup_inr)}</p></td>
                  <td className="px-4 py-4 font-semibold text-emerald-300">{formatINR(offer.cash_route_inr)}</td>
                  <td className="px-4 py-4 font-semibold text-emerald-300">{formatINR(offer.cash_route_saving_inr)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="surface overflow-hidden">
        <div className="grid gap-4 border-b border-[var(--border)] px-5 py-4 lg:grid-cols-[1fr_auto] lg:items-end">
          <SectionHeading title="Malaysia ATM fallback" subtitle="Estimate an MYR withdrawal from a USD wallet; use this for emergencies, not the primary plan." />
          <div className="grid grid-cols-3 gap-2 lg:w-[480px]">
            <NumberField label="MYR withdrawn" value={input.card_withdrawal_myr} onChange={(value) => setTopLevel("card_withdrawal_myr", value)} step={100} />
            <NumberField label="MYR per USD" value={input.card_myr_per_usd} onChange={(value) => setTopLevel("card_myr_per_usd", value)} step={0.01} />
            <NumberField label="Local ATM fee" value={input.malaysia_atm_fee_myr} onChange={(value) => setTopLevel("malaysia_atm_fee_myr", value)} step={1} />
          </div>
        </div>
        <div className="grid gap-3 p-5 sm:grid-cols-2">
          {comparisons.map((offer) => (
            <div key={offer.id} className="rounded-lg border border-[var(--border)] bg-[var(--surface-2)] p-4">
              <div className="flex items-center justify-between gap-2"><p className="text-sm font-semibold">{offer.label}</p><Badge variant={offer.id === input.selected_card ? "success" : "secondary"}>{offer.id === input.selected_card ? "Selected" : "Alternative"}</Badge></div>
              <p className="mt-3 text-xl font-semibold">{formatINR(offer.myr_withdrawal_inr)}</p>
              <p className="mt-1 text-[11px] text-[var(--fg-muted)]">Effective {formatINR(offer.myr_withdrawal_effective_rate)} per MYR, including issuance, load tax, markup, issuer fee and entered local ATM fee.</p>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

function RatesView({ data, loading, onApply }: { data: FxQuotesResponse | null; loading: boolean; onApply: () => void }) {
  if (loading) {
    return <div className="surface flex min-h-72 items-center justify-center"><Loader2 className="h-6 w-6 animate-spin text-emerald-400" /></div>;
  }
  if (!data) {
    return <div className="surface p-8 text-center text-sm text-[var(--fg-muted)]">Live rate sources are unavailable. Manual rates remain editable under Cash setup.</div>;
  }

  return (
    <div className="space-y-4">
      {data.warnings.length > 0 && (
        <div className="rounded-lg border border-amber-500/25 bg-amber-500/8 p-3 text-xs text-amber-200">
          {data.warnings.join(" ")}
        </div>
      )}
      <section className="surface overflow-hidden">
        <div className="flex items-center justify-between border-b border-[var(--border)] px-5 py-4">
          <SectionHeading title="Destination cash board" subtitle="What you receive when selling physical notes overseas." />
          <Button size="sm" onClick={onApply}><ArrowDownToLine /> Apply selected</Button>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[900px] text-left text-xs">
            <thead className="bg-[var(--surface-2)] text-[10px] uppercase tracking-[0.12em] text-[var(--fg-muted)]">
              <tr>
                <th className="px-5 py-3">Pair</th>
                <th className="px-4 py-3">Rate</th>
                <th className="px-4 py-3">Provider</th>
                <th className="px-4 py-3">Location</th>
                <th className="px-4 py-3">Notes</th>
                <th className="px-4 py-3">Observed</th>
                <th className="px-4 py-3">Source</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border)]">
              {Object.entries(data.planning_quotes).map(([pair, quote]) => (
                <tr key={pair} className="hover:bg-[var(--surface-2)]/50">
                  <td className="px-5 py-3 font-semibold">{pair}</td>
                  <td className="px-4 py-3 text-base font-semibold text-emerald-300">{formatNumber(quote.rate, quote.quote_currency === "VND" ? 0 : 4)}</td>
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-2"><span>{quote.provider}</span><Badge variant={confidenceBadge(quote.confidence)}>{quote.confidence}</Badge></div>
                  </td>
                  <td className="px-4 py-3 text-[var(--fg-muted)]">{quote.location}</td>
                  <td className="px-4 py-3 text-[var(--fg-muted)]">{quote.denominations.length ? quote.denominations.join(" / ") : "Any"}</td>
                  <td className="px-4 py-3 text-[var(--fg-muted)]">{formatObserved(quote.observed_at)}{quote.is_stale ? " · stale" : ""}</td>
                  <td className="px-4 py-3"><a href={quote.source_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-emerald-400 hover:text-emerald-300">Open <ExternalLink className="h-3 w-3" /></a></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <div className="grid gap-4 lg:grid-cols-3">
        {CURRENCIES.map((currency) => {
          const cash = data.planning_quotes[`USD/${currency}`];
          const mid = midMarketQuote(data.quotes, "USD", currency);
          const spread = cash && mid ? (1 - cash.rate / mid.rate) * 100 : null;
          return (
            <section key={currency} className="surface p-5">
              <div className="flex items-center justify-between">
                <p className="font-semibold">USD → {currency}</p>
                {spread !== null && <Badge variant={spread <= 1 ? "success" : "warning"}>{spread.toFixed(2)}% spread</Badge>}
              </div>
              <div className="mt-4 grid grid-cols-2 gap-4">
                <RateMetric label="Mid-market" value={mid?.rate} currency={currency} />
                <RateMetric label="Cash counter" value={cash?.rate} currency={currency} accent />
              </div>
              <p className="mt-4 text-[11px] leading-5 text-[var(--fg-muted)]">{cash?.note ?? "No destination cash quote was extracted."}</p>
            </section>
          );
        })}
      </div>
    </div>
  );
}

function CountryView({ input, result, setLeg, setRollover }: {
  input: FxPlannerInput;
  result: ReturnType<typeof buildFxPlan>;
  setLeg: (index: number, patch: Partial<FxPlanLegInput>) => void;
  setRollover: (patch: Partial<MyrRolloverInput>) => void;
}) {
  return (
    <div className="grid gap-4 lg:grid-cols-[1.3fr_0.7fr]">
      <section className="surface p-5">
        <SectionHeading title="Country cash ledger" subtitle="Arrival cash plus exchange, less expenses, with rollover applied once." />
        <ol className="mt-5 divide-y divide-[var(--border)] border-y border-[var(--border)]">
          {result.legs.map((leg, index) => (
            <li key={leg.currency} className="py-5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="flex h-6 w-6 items-center justify-center rounded-md bg-emerald-500/10 text-[10px] font-semibold text-emerald-300">{index + 1}</span>
                <p className="font-semibold">{leg.destination}</p>
                <Badge variant={leg.final_balance >= 0 ? "success" : "destructive"}>{leg.currency}</Badge>
                <span className="ml-auto text-[11px] text-[var(--fg-muted)]">
                  {leg.usd_amount > 0
                    ? `Use ${leg.usd_notes_100} x $100${leg.usd_notes_50 ? ` + ${leg.usd_notes_50} x $50` : ""}`
                    : "No physical USD exchange"}
                </span>
              </div>
              <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                <LedgerMetric label="Bought in India" value={formatLocal(leg.arrival_cash, leg.currency)} />
                <LedgerMetric label="Already owned" value={formatLocal(leg.existing_cash, leg.currency)} />
                <LedgerMetric label="Exchange" value={`${formatUSD(leg.usd_amount)} → ${formatLocal(leg.local_from_usd, leg.currency)}`} />
                <LedgerMetric label="Other sources" value={formatLocal(leg.foreign_note_cash + leg.card_wallet, leg.currency)} />
                <LedgerMetric label="Total capacity" value={formatLocal(leg.local_total, leg.currency)} />
                <div>
                  <NumberField label="Planned expenses" value={leg.expenses} onChange={(value) => setLeg(index, { expenses: value })} />
                </div>
                <LedgerMetric label="Spendable after plan" value={formatLocal(leg.final_balance, leg.currency)} accent={leg.final_balance >= 0} danger={leg.final_balance < 0} />
              </div>
              {leg.currency === "MYR" && input.myr_rollover.enabled && (
                <p className="mt-3 flex items-center gap-2 text-xs text-amber-300"><Repeat2 className="h-3.5 w-3.5" /> {formatLocal(result.rollover_myr, "MYR")} moves onward and becomes {formatLocal(result.rollover_thb, "THB")}.</p>
              )}
            </li>
          ))}
        </ol>
      </section>

      <div className="space-y-4">
        <section className="surface p-5">
          <SectionHeading title="Rollover control" subtitle="Preserve large MYR notes for the best Thai quote." />
          <div className="mt-4 flex items-center justify-between rounded-lg border border-[var(--border)] p-3">
            <span className="text-sm">Convert remaining MYR</span>
            <RolloverSwitch enabled={input.myr_rollover.enabled} onChange={(enabled) => setRollover({ enabled })} />
          </div>
          {input.myr_rollover.enabled && (
            <div className="mt-3 space-y-3">
              <label className="block space-y-1 text-xs text-[var(--fg-muted)]">
                <span>Conversion amount</span>
                <select className="input-dark h-9" value={input.myr_rollover.mode} onChange={(event) => setRollover({ mode: event.target.value as "all" | "fixed" })}>
                  <option value="all">All remaining MYR</option>
                  <option value="fixed">Fixed MYR amount</option>
                </select>
              </label>
              {input.myr_rollover.mode === "fixed" && <NumberField label="MYR amount" value={input.myr_rollover.amount} onChange={(value) => setRollover({ amount: value })} />}
              <p className="rounded-md bg-amber-500/8 px-3 py-2 text-xs text-amber-200">{formatLocal(result.rollover_myr, "MYR")} → {formatLocal(result.rollover_thb, "THB")}</p>
            </div>
          )}
        </section>

        <section className="surface p-5">
          <SectionHeading title="Readiness" subtitle="Resolve these before packing cash." />
          <div className="mt-4 space-y-2">
            {result.warnings.length === 0 ? (
              <div className="flex items-start gap-2 rounded-md border border-emerald-500/25 bg-emerald-500/8 p-3 text-xs text-emerald-200"><CheckCircle2 className="h-4 w-4 shrink-0" /> Notes, allocations, balances, and rates are internally consistent.</div>
            ) : result.warnings.map((warning) => (
              <div key={warning} className="flex items-start gap-2 rounded-md border border-amber-500/25 bg-amber-500/8 p-3 text-xs text-amber-200"><AlertTriangle className="h-4 w-4 shrink-0" /> {warning}</div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}

function CompareView({ input, result, quotes }: { input: FxPlannerInput; result: ReturnType<typeof buildFxPlan>; quotes: FxQuotesResponse | null }) {
  const [scenarioTargets, setScenarioTargets] = useState<FxScenarioTargets>(DEFAULT_FX_SCENARIO_TARGETS);
  const scenarios20k = buildFxScenarios(input, { ...scenarioTargets, THB: 20_000 });
  const scenarios21k = buildFxScenarios(input, { ...scenarioTargets, THB: 21_000 });
  const cheapest20k = Math.min(...scenarios20k.map((scenario) => scenario.total_inr));
  const cheapest21k = Math.min(...scenarios21k.map((scenario) => scenario.total_inr));

  return (
    <div className="space-y-4">
      <section className="surface overflow-hidden">
        <div className="grid gap-4 border-b border-[var(--border)] px-5 py-4 lg:grid-cols-[1fr_auto] lg:items-end">
          <SectionHeading title="Conversion scenarios" subtitle="Compare India purchase and destination USD routes against the same cash targets." />
          <div className="grid grid-cols-2 gap-3 sm:w-[360px]">
            <NumberField label="Vietnam target (VND)" value={scenarioTargets.VND} onChange={(value) => setScenarioTargets((current) => ({ ...current, VND: value }))} step={100_000} />
            <NumberField label="Malaysia target (MYR)" value={scenarioTargets.MYR} onChange={(value) => setScenarioTargets((current) => ({ ...current, MYR: value }))} step={50} />
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[920px] text-left text-xs">
            <thead className="bg-[var(--surface-2)] text-[10px] uppercase tracking-[0.12em] text-[var(--fg-muted)]">
              <tr>
                <th className="px-5 py-3">Scenario</th>
                <th className="px-4 py-3">Conversion route</th>
                <th className="px-4 py-3">20,000 THB</th>
                <th className="px-4 py-3">21,000 THB</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border)]">
              {scenarios20k.map((scenario20k, index) => {
                const scenario21k = scenarios21k[index];
                const recommended = scenario20k.id === "vietnam-malaysia";
                return (
                  <tr key={scenario20k.id} className={recommended ? "bg-emerald-500/[0.04]" : undefined}>
                    <td className="px-5 py-4 align-top">
                      <div className="flex items-center gap-2">
                        <span className="font-semibold">{scenario20k.label}</span>
                        {recommended && <Badge variant="success">Balanced</Badge>}
                      </div>
                    </td>
                    <td className="max-w-[300px] px-4 py-4 align-top text-[var(--fg-muted)]">{scenario20k.route}</td>
                    <ScenarioCost scenario={scenario20k} lowest={scenario20k.total_inr === cheapest20k} />
                    <ScenarioCost scenario={scenario21k} lowest={scenario21k.total_inr === cheapest21k} />
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="border-t border-[var(--border)] px-5 py-3 text-[10px] leading-5 text-[var(--fg-muted)]">
          Destination routes retain starter cash of 500,000 VND, 100 MYR, and 2,000 THB. INR totals use exact USD consumed; pack values round USD up to the next $50 note.
        </p>
      </section>

      <div className="grid gap-4 lg:grid-cols-[1.15fr_0.85fr]">
        <section className="surface overflow-hidden">
          <div className="border-b border-[var(--border)] px-5 py-4"><SectionHeading title="USD route versus direct India purchase" subtitle="Positive saving means destination exchange is cheaper at the entered rates." /></div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[760px] text-left text-xs">
              <thead className="bg-[var(--surface-2)] text-[10px] uppercase tracking-[0.12em] text-[var(--fg-muted)]">
                <tr><th className="px-5 py-3">Destination</th><th className="px-4 py-3">Cash rate</th><th className="px-4 py-3">Break-even</th><th className="px-4 py-3">Local received</th><th className="px-4 py-3">Projected saving</th></tr>
              </thead>
              <tbody className="divide-y divide-[var(--border)]">
                {result.legs.map((leg) => (
                  <tr key={leg.currency}>
                    <td className="px-5 py-4 font-semibold">{leg.destination}</td>
                    <td className="px-4 py-4">{formatNumber(leg.rate_per_usd, leg.currency === "VND" ? 0 : 4)} {leg.currency}</td>
                    <td className="px-4 py-4 text-[var(--fg-muted)]">{formatNumber(leg.break_even_rate, leg.currency === "VND" ? 0 : 4)} {leg.currency}</td>
                    <td className="px-4 py-4">{formatLocal(leg.local_from_usd, leg.currency)}</td>
                    <td className={cn("px-4 py-4 font-semibold", leg.projected_saving_inr >= 0 ? "text-emerald-300" : "text-rose-300")}>{formatINR(leg.projected_saving_inr)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <div className="space-y-4">
          <section className="surface p-5">
            <SectionHeading title="Rate quality" subtitle="Destination cash versus market reference." />
            <div className="mt-4 space-y-3">
              {result.legs.map((leg) => {
                const market = quotes ? midMarketQuote(quotes.quotes, "USD", leg.currency) : undefined;
                const spread = market ? (1 - leg.rate_per_usd / market.rate) * 100 : null;
                return (
                  <div key={leg.currency} className="flex items-center justify-between border-b border-[var(--border)] pb-3 last:border-0 last:pb-0">
                    <div><p className="text-sm font-medium">USD/{leg.currency}</p><p className="text-[10px] text-[var(--fg-muted)]">{market ? `Market ${formatNumber(market.rate, leg.currency === "VND" ? 0 : 4)}` : "Reference unavailable"}</p></div>
                    {spread === null ? <Badge variant="secondary">Manual</Badge> : <Badge variant={spread <= 1 ? "success" : spread <= 2 ? "warning" : "destructive"}>{spread.toFixed(2)}% spread</Badge>}
                  </div>
                );
              })}
            </div>
          </section>
          <section className="surface p-5">
            <SectionHeading title="Acquisition summary" subtitle="Cash carried before destination conversion." />
            <div className="mt-4 space-y-2 text-xs">
              <SummaryRow label="Physical USD cost" value={formatINR(input.physical_usd_cash * (input.india_rates.USD ?? 0))} />
              <SummaryRow label="Initial local cash cost" value={formatINR(input.legs.reduce((sum, leg) => sum + leg.arrival_cash * (input.india_rates[leg.currency] ?? 0), 0))} />
              <SummaryRow label="Projected conversion saving" value={formatINR(result.projected_saving_inr)} accent />
              <SummaryRow label="Forex-card backup" value={formatUSD(input.forex_card_usd)} />
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}

function ScenarioCost({ scenario, lowest }: { scenario: ReturnType<typeof buildFxScenarios>[number]; lowest: boolean }) {
  return (
    <td className="px-4 py-4 align-top">
      <div className="flex items-center gap-2">
        <span className="font-semibold">{formatINR(scenario.total_inr)}</span>
        {lowest && <Badge variant="success">Lowest</Badge>}
      </div>
      <p className={cn("mt-1 text-[10px]", scenario.savings_vs_india > 0 ? "text-emerald-300" : "text-[var(--fg-dim)]")}>{scenario.savings_vs_india > 0 ? `Save ${formatINR(scenario.savings_vs_india)}` : "India baseline"}</p>
      <p className="mt-1 text-[10px] text-[var(--fg-muted)]">{scenario.usd_required > 0 ? `${formatUSD(scenario.usd_required)} needed · pack ${formatUSD(scenario.usd_to_pack)}` : "No USD required"}</p>
    </td>
  );
}

function SectionHeading({ title, subtitle }: { title: string; subtitle: string }) {
  return <div><h2 className="text-sm font-semibold">{title}</h2><p className="mt-1 text-[11px] text-[var(--fg-muted)]">{subtitle}</p></div>;
}

function NumberField({ label, value, onChange, prefix, step = 1, disabled }: {
  label: string;
  value: number;
  onChange: (value: number) => void;
  prefix?: string;
  step?: number;
  disabled?: boolean;
}) {
  return (
    <label className="block space-y-1 text-xs text-[var(--fg-muted)]">
      <span>{label}</span>
      <div className="relative">
        {prefix && <span className="absolute left-3 top-1/2 -translate-y-1/2 text-[var(--fg-dim)]">{prefix}</span>}
        <Input type="number" min={0} step={step} value={Number.isFinite(value) ? value : 0} disabled={disabled} onChange={(event) => onChange(Number(event.target.value))} className={prefix ? "pl-7" : undefined} />
      </div>
    </label>
  );
}

function RateMetric({ label, value, currency, accent }: { label: string; value?: number; currency: string; accent?: boolean }) {
  return <div><p className="text-[10px] uppercase tracking-wide text-[var(--fg-muted)]">{label}</p><p className={cn("mt-1 text-lg font-semibold", accent && "text-emerald-300")}>{value ? formatNumber(value, currency === "VND" ? 0 : 4) : "—"}</p></div>;
}

function LedgerMetric({ label, value, accent, danger }: { label: string; value: string; accent?: boolean; danger?: boolean }) {
  return <div><p className="text-[10px] uppercase tracking-wide text-[var(--fg-muted)]">{label}</p><p className={cn("mt-1 text-sm font-semibold", accent && "text-emerald-300", danger && "text-rose-300")}>{value}</p></div>;
}

function SummaryRow({ label, value, accent }: { label: string; value: string; accent?: boolean }) {
  return <div className="flex items-center justify-between border-b border-[var(--border)] py-2 last:border-0"><span className="text-[var(--fg-muted)]">{label}</span><strong className={accent ? "text-emerald-300" : "text-[var(--fg)]"}>{value}</strong></div>;
}

function formatObserved(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}