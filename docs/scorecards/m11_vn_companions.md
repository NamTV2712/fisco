# M11 | Vietnam companion disclosures through the serving API

FiSco replayed eight previously exposed variance questions through Vietnamese and English Chat, HTTP, MCP, and direct execution. The paths agreed for **16/16** language–question pairs. Both languages returned the same **3/8** complete consolidated explanations. The six companion links reopened the correct PDF bytes and physical pages.

| Issuer and metric | Eligible PDF available | Passages retrieved per language | Explanation | Evidence |
|---|---|---:|---|---|
| MSN net revenue | Yes | 7 | Verified | Annual report p51 explains the consolidated FY2024 change |
| MSN gross margin | Yes | 5 | Verified | Annual report p69 links margin improvement to operating and cost efficiency |
| MSN net income | Yes | 8 | Verified | Annual report p70 links the consolidated result to retail profitability, lower financial expense, and a one-off gain |
| GAS net revenue | No | 0 | Partial | The exchange announcement is a link notice |
| GAS gross margin | No | 0 | Partial | The issuer’s candidate AGM downloads returned HTTP 403 |
| DGC net revenue | Yes | 0 | Partial | The FY2024 annual report yielded no supporting passage. The separate explanation addresses parent-company profit |
| BID net interest income | Yes | 4 | Partial | The annual report identifies the amount. The retrieved passages give no consolidated causal explanation |
| BID CIR | Yes | 4 | Partial | The commercial-bank division’s CIR has different scope and direction |

The catalog has five locally hash-verified sources. Source selection uses issuer, market, period, reported scope, and public date. The normal PDF endpoint verifies the companion file’s SHA-256 before serving it. The verifier rejects CAGR offered for a single-period change and parent-attributable profit offered for consolidated net income. In the first expanded run, the English route incorrectly selected a subsidiary CAGR. The final run confirmed the fix and reproduced the three cited excerpts in both languages.

A second issuer remains unqualified. The [PV GAS annual-report entry](https://www.pvgas.com.vn/bai-viet/artmid/576/articleid/14138/bao-cao-thuong-nien-nam-2024) points to an e-book. Its [2025 AGM publication](https://www.pvgas.com.vn/quan-he-co-%C4%91ong/thu-moi-va-tai-lieu-dai-hoi-dong-co-dong-thuong-nien-nam-2025) lists the FY2024 production report and consolidated assessment. Three direct attachment attempts returned HTTP 403. A conditional gain requires a verified PDF excerpt that explains the specific consolidated metric.

```powershell
python -m scripts.prepare_vn_companions
python -m scripts.run_vn_companion_qualification --out .local/milestones/m11-expanded-final.json
```
