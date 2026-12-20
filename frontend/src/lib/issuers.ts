import type { VnTop50Company, WorkspaceInfo } from "./api";

// Navigation shortcuts only. A shortcut does not establish local coverage or the availability of a fact.
export const CURATED_US_SEC_ISSUERS: { ticker: string; name: string; sector: string }[] = [
  { ticker: "AAPL", name: "Apple Inc.", sector: "Technology" },
  { ticker: "MSFT", name: "Microsoft Corporation", sector: "Technology" },
  { ticker: "NVDA", name: "NVIDIA Corporation", sector: "Semiconductors" },
  { ticker: "GOOGL", name: "Alphabet Inc.", sector: "Communication Services" },
  { ticker: "AMZN", name: "Amazon.com, Inc.", sector: "Consumer Discretionary" },
  { ticker: "META", name: "Meta Platforms, Inc.", sector: "Communication Services" },
  { ticker: "TSLA", name: "Tesla, Inc.", sector: "Automotive & Energy" },
  { ticker: "CSCO", name: "Cisco Systems, Inc.", sector: "Networking & Security" },
  { ticker: "PG", name: "The Procter & Gamble Company", sector: "Consumer Staples" },
  { ticker: "PEP", name: "PepsiCo, Inc.", sector: "Consumer Staples" },
  { ticker: "KO", name: "The Coca-Cola Company", sector: "Consumer Staples" },
  { ticker: "JPM", name: "JPMorgan Chase & Co.", sector: "Financials" },
  { ticker: "V", name: "Visa Inc.", sector: "Financials" },
  { ticker: "MA", name: "Mastercard Incorporated", sector: "Financials" },
  { ticker: "WMT", name: "Walmart Inc.", sector: "Consumer Staples" },
  { ticker: "COST", name: "Costco Wholesale Corporation", sector: "Consumer Staples" },
  { ticker: "JNJ", name: "Johnson & Johnson", sector: "Healthcare" },
  { ticker: "UNH", name: "UnitedHealth Group Incorporated", sector: "Healthcare" },
  { ticker: "HD", name: "The Home Depot, Inc.", sector: "Retail" },
  { ticker: "AMD", name: "Advanced Micro Devices, Inc.", sector: "Semiconductors" },
  { ticker: "AVGO", name: "Broadcom Inc.", sector: "Semiconductors" },
  { ticker: "ORCL", name: "Oracle Corporation", sector: "Enterprise Software" },
  { ticker: "CRM", name: "Salesforce, Inc.", sector: "Enterprise Software" },
  { ticker: "NFLX", name: "Netflix, Inc.", sector: "Media & Entertainment" },
  { ticker: "INTC", name: "Intel Corporation", sector: "Semiconductors" },
  { ticker: "XOM", name: "Exxon Mobil Corporation", sector: "Energy" },
  { ticker: "CVX", name: "Chevron Corporation", sector: "Energy" },
  { ticker: "DIS", name: "The Walt Disney Company", sector: "Media & Entertainment" },
  { ticker: "NKE", name: "NIKE, Inc.", sector: "Consumer Discretionary" },
  { ticker: "PFE", name: "Pfizer Inc.", sector: "Healthcare" },
];

export function latestFiling(workspace: WorkspaceInfo | null, ticker: string) {
  return workspace?.filings?.filter(f => f.ticker === ticker)
    .sort((a, b) => b.period.localeCompare(a.period) || b.filed.localeCompare(a.filed))[0];
}

export function annualYears(co?: VnTop50Company) {
  return [...new Set((co?.filings || []).filter(f => !f.document_kind || /annual|full.?year/i.test(f.document_kind))
    .map(f => String(f.fiscal_year)).filter(y => /^\d{4}$/.test(y)))].sort().reverse();
}

export function livePeriods() {
  const year = new Date().getFullYear();
  return Array.from({length: 10}, (_, i) => "FY" + (year - i));
}

export function vnReportQuestion(ticker: string, period: string, bank: boolean, vi: boolean) {
  const metric = bank ? (vi ? "Lợi nhuận trước thuế" : "profit before tax") : (vi ? "Doanh thu thuần" : "net revenue");
  return vi ? metric + " của " + ticker + " trong báo cáo " + period + " là bao nhiêu?"
            : "What was " + ticker + "'s " + metric + " in " + period + "?";
}
