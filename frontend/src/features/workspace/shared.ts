import { type VnSourceItem } from "@/lib/api";

export interface WatchlistEntry {
  ticker: string;
  name: string;
  market: "US" | "VN";
}


export function reportPeriod(doc: VnSourceItem) {
  const year = doc.period_end.slice(0, 4);
  const quarter = doc.document_kind.match(/(?:^|_)q([1-4])(?:_|$)/i);
  return quarter ? "Q" + quarter[1] + " FY" + year : doc.period_end;
}
