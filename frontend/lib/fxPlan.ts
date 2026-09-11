export type FxQuoteKind = "mid_market" | "destination_cash";
export type FxQuoteConfidence = "official" | "aggregator" | "survey";

export interface FxQuote {
  base_currency: string;
  quote_currency: string;
  rate: number;
  quote_kind: FxQuoteKind;
  customer_action: "sell_base";
  provider: string;
  location: string;
  denominations: string[];
  observed_at: string;
  source_url: string;
  confidence: FxQuoteConfidence;
  is_stale: boolean;
  note: string;
}

export interface FxQuotesResponse {
  fetched_at: string;
  quotes: FxQuote[];
  planning_quotes: Record<string, FxQuote>;
  warnings: string[];
  india_retail: {
    rates: Record<string, number>;
    provider: string;
  };
}

export interface FxPlanLegInput {
  destination: string;
  currency: "VND" | "MYR" | "THB";
  usd_amount: number;
  arrival_cash: number;
  expenses: number;
  rate_per_usd: number;
}

export interface MyrRolloverInput {
  enabled: boolean;
  mode: "all" | "fixed";
  amount: number;
  rate: number;
  denomination_band: "50-100" | "5-20" | "1-2";
}

export interface FxPlannerInput {
  physical_usd_cash: number;
  forex_card_usd: number;
  usd_notes_100: number;
  usd_notes_50: number;
  india_rates: Record<string, number>;
  legs: FxPlanLegInput[];
  myr_rollover: MyrRolloverInput;
}

export interface FxPlanLegResult extends FxPlanLegInput {
  local_from_usd: number;
  local_total: number;
  balance_before_rollover: number;
  final_balance: number;
  break_even_rate: number;
  projected_saving_inr: number;
  usd_notes_100: number;
  usd_notes_50: number;
  notes_cover_exchange: boolean;
}

export interface FxPlanResult {
  legs: FxPlanLegResult[];
  allocated_usd: number;
  reserve_usd: number;
  note_value_usd: number;
  projected_saving_inr: number;
  rollover_myr: number;
  rollover_thb: number;
  warnings: string[];
}

export interface FxScenarioTargets {
  VND: number;
  MYR: number;
  THB: number;
}

export interface FxScenarioResult {
  id: string;
  label: string;
  route: string;
  destination_currencies: FxPlanLegInput["currency"][];
  total_inr: number;
  savings_vs_india: number;
  usd_required: number;
  usd_to_pack: number;
}

export const DEFAULT_FX_SCENARIO_TARGETS: FxScenarioTargets = {
  VND: 6_969_000,
  MYR: 700,
  THB: 20_000,
};

const FX_SCENARIO_STARTER_CASH: FxScenarioTargets = {
  VND: 500_000,
  MYR: 100,
  THB: 2_000,
};

const FX_SCENARIO_CURRENCIES: FxPlanLegInput["currency"][] = ["VND", "MYR", "THB"];

const FX_SCENARIO_OPTIONS: Array<Pick<FxScenarioResult, "id" | "label" | "route" | "destination_currencies">> = [
  { id: "india", label: "Case 1", route: "Buy VND, MYR, and THB in India", destination_currencies: [] },
  { id: "vietnam", label: "Case 2", route: "USD to VND; buy MYR and THB in India", destination_currencies: ["VND"] },
  { id: "vietnam-malaysia", label: "Case 3", route: "USD to VND and MYR; buy THB in India", destination_currencies: ["VND", "MYR"] },
  { id: "vietnam-thailand", label: "Case 4", route: "USD to VND and THB; buy MYR in India", destination_currencies: ["VND", "THB"] },
  { id: "destination", label: "Case 5", route: "Use USD at all three destinations", destination_currencies: ["VND", "MYR", "THB"] },
];

export const DEFAULT_FX_PLAN: FxPlannerInput = {
  physical_usd_cash: 250,
  forex_card_usd: 0,
  usd_notes_100: 2,
  usd_notes_50: 1,
  india_rates: {
    INR: 1,
    USD: 96.48,
    VND: 0.00395,
    MYR: 24.3,
    THB: 2.961,
  },
  legs: [
    { destination: "Vietnam", currency: "VND", usd_amount: 250, arrival_cash: 500_000, expenses: 0, rate_per_usd: 25_876 },
    { destination: "Malaysia", currency: "MYR", usd_amount: 0, arrival_cash: 700, expenses: 0, rate_per_usd: 4.03 },
    { destination: "Thailand", currency: "THB", usd_amount: 0, arrival_cash: 20_000, expenses: 0, rate_per_usd: 32.93 },
  ],
  myr_rollover: {
    enabled: false,
    mode: "fixed",
    amount: 50,
    rate: 8.05,
    denomination_band: "50-100",
  },
};

const positive = (value: number) => Number.isFinite(value) ? Math.max(value, 0) : 0;

function takeNotes(amount: number, available: { hundreds: number; fifties: number }) {
  let remaining = positive(amount);
  const hundreds = Math.min(Math.floor(remaining / 100), available.hundreds);
  remaining -= hundreds * 100;
  const fifties = Math.min(Math.floor(remaining / 50), available.fifties);
  remaining -= fifties * 50;
  available.hundreds -= hundreds;
  available.fifties -= fifties;
  return { hundreds, fifties, covered: remaining < 0.01 };
}

export function buildFxPlan(input: FxPlannerInput): FxPlanResult {
  const usdRate = positive(input.india_rates.USD);
  const physicalUsd = positive(input.physical_usd_cash);
  const allocatedUsd = input.legs.reduce((sum, leg) => sum + positive(leg.usd_amount), 0);
  const reserveUsd = physicalUsd - allocatedUsd;
  const noteValue = Math.floor(positive(input.usd_notes_100)) * 100
    + Math.floor(positive(input.usd_notes_50)) * 50;
  const availableNotes = {
    hundreds: Math.floor(positive(input.usd_notes_100)),
    fifties: Math.floor(positive(input.usd_notes_50)),
  };
  const reserveNotes = takeNotes(Math.max(reserveUsd, 0), availableNotes);

  const legs = input.legs.map((leg): FxPlanLegResult => {
    const usdAmount = positive(leg.usd_amount);
    const rate = positive(leg.rate_per_usd);
    const arrivalCash = positive(leg.arrival_cash);
    const expenses = positive(leg.expenses);
    const localRate = positive(input.india_rates[leg.currency]);
    const localFromUsd = usdAmount * rate;
    const notes = takeNotes(usdAmount, availableNotes);
    return {
      ...leg,
      usd_amount: usdAmount,
      rate_per_usd: rate,
      arrival_cash: arrivalCash,
      expenses,
      local_from_usd: localFromUsd,
      local_total: arrivalCash + localFromUsd,
      balance_before_rollover: arrivalCash + localFromUsd - expenses,
      final_balance: arrivalCash + localFromUsd - expenses,
      break_even_rate: localRate > 0 ? usdRate / localRate : 0,
      projected_saving_inr: localFromUsd * localRate - usdAmount * usdRate,
      usd_notes_100: notes.hundreds,
      usd_notes_50: notes.fifties,
      notes_cover_exchange: notes.covered,
    };
  });

  const malaysia = legs.find((leg) => leg.currency === "MYR");
  const thailand = legs.find((leg) => leg.currency === "THB");
  let rolloverMyr = 0;
  let rolloverThb = 0;
  if (input.myr_rollover.enabled && malaysia && thailand) {
    const availableMyr = Math.max(malaysia.balance_before_rollover, 0);
    rolloverMyr = input.myr_rollover.mode === "all"
      ? availableMyr
      : Math.min(positive(input.myr_rollover.amount), availableMyr);
    rolloverThb = rolloverMyr * positive(input.myr_rollover.rate);
    malaysia.final_balance -= rolloverMyr;
    thailand.final_balance += rolloverThb;
  }

  const warnings: string[] = [];
  if (Math.abs(noteValue - physicalUsd) >= 0.01) {
    warnings.push(`Listed notes total $${noteValue.toFixed(0)}, not $${physicalUsd.toFixed(0)}.`);
  }
  if (reserveUsd < 0) {
    warnings.push(`Country allocations exceed physical USD by $${Math.abs(reserveUsd).toFixed(0)}.`);
  }
  if (!reserveNotes.covered) {
    warnings.push("The USD reserve cannot be protected exactly with the listed notes.");
  }
  legs.forEach((leg) => {
    if (!leg.notes_cover_exchange) {
      warnings.push(`${leg.destination}'s $${leg.usd_amount.toFixed(0)} allocation cannot be made with the remaining notes.`);
    }
    if (leg.final_balance < 0) {
      warnings.push(`${leg.destination} is short ${Math.ceil(Math.abs(leg.final_balance)).toLocaleString("en-IN")} ${leg.currency}.`);
    }
    if (leg.break_even_rate > 0 && leg.rate_per_usd < leg.break_even_rate) {
      warnings.push(`${leg.destination}'s rate is below the ${leg.break_even_rate.toFixed(2)} ${leg.currency}/USD break-even rate.`);
    }
  });

  return {
    legs,
    allocated_usd: allocatedUsd,
    reserve_usd: reserveUsd,
    note_value_usd: noteValue,
    projected_saving_inr: legs.reduce((sum, leg) => sum + leg.projected_saving_inr, 0),
    rollover_myr: rolloverMyr,
    rollover_thb: rolloverThb,
    warnings,
  };
}

export function buildFxScenarios(input: FxPlannerInput, targets: FxScenarioTargets): FxScenarioResult[] {
  const usdRate = positive(input.india_rates.USD);
  const legs = new Map(input.legs.map((leg) => [leg.currency, leg]));

  const scenarios = FX_SCENARIO_OPTIONS.map((scenario) => {
    let totalInr = 0;
    let usdRequired = 0;

    for (const currency of FX_SCENARIO_CURRENCIES) {
      const target = positive(targets[currency]);
      const indiaRate = positive(input.india_rates[currency]);
      if (!scenario.destination_currencies.includes(currency)) {
        totalInr += target * indiaRate;
        continue;
      }

      const starterCash = Math.min(target, FX_SCENARIO_STARTER_CASH[currency]);
      const destinationRate = positive(legs.get(currency)?.rate_per_usd ?? 0);
      const required = destinationRate > 0 ? (target - starterCash) / destinationRate : 0;
      usdRequired += required;
      totalInr += starterCash * indiaRate + required * usdRate;
    }

    return {
      ...scenario,
      total_inr: totalInr,
      savings_vs_india: 0,
      usd_required: usdRequired,
      usd_to_pack: Math.ceil(usdRequired / 50) * 50,
    };
  });

  const allIndiaCost = scenarios[0]?.total_inr ?? 0;
  return scenarios.map((scenario) => ({
    ...scenario,
    savings_vs_india: allIndiaCost - scenario.total_inr,
  }));
}

export function quoteForBand(
  quotes: FxQuote[],
  base: string,
  quote: string,
  denominationBand?: MyrRolloverInput["denomination_band"],
): FxQuote | undefined {
  const denominations = denominationBand?.split("-") ?? [];
  return quotes
    .filter((item) => item.base_currency === base && item.quote_currency === quote && item.quote_kind === "destination_cash")
    .find((item) => denominations.length === 0 || denominations.every((note) => item.denominations.includes(note)));
}