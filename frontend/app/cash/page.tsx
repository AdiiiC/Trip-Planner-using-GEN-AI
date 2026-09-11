import type { Metadata } from "next";
import { CashFxPlanner } from "@/components/cash/CashFxPlanner";

export const metadata: Metadata = {
  title: "Cash & FX Planner",
  description: "Plan physical travel cash with destination money-changer rates, note denominations, country ledgers, and currency rollover.",
};

export default function CashPage() {
  return <CashFxPlanner />;
}