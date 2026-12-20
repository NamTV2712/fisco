# FiSco English & Vietnamese Localization Guide

Centralized translation resources live in [i18n.ts](file:///D:/Project/fisco/frontend/src/lib/i18n.ts) (`DICT.en`, `DICT.vi`, `STAGE_LABELS`, `FRIENDLY_REASONS`) and [content.ts](file:///D:/Project/fisco/frontend/src/data/content.ts) (bilingual templates, 13 guides, 15 glossary entries, 12 synthetic examples, architecture inspector, changelog).

## Terminology Standard

| English | Vietnamese |
|---|---|
| Research | Nghiên cứu |
| Financial reports | Báo cáo tài chính |
| Companies | Doanh nghiệp |
| Documents | Tài liệu |
| Compare | So sánh |
| Analysis Studio | Phân tích chuyên sâu |
| Watchlists | Danh sách theo dõi |
| Saved research / Library | Thư viện lưu trữ |
| Reporting period | Kỳ báo cáo |
| Information available through | Dữ liệu tính đến ngày |
| Filing evidence | Bằng chứng từ báo cáo |
| Calculation & methodology | Cách tính & phương pháp |
| Supporting sources | Nguồn trích dẫn |
| Evidence checked | Đã kiểm tra nguồn |
| Some information is unavailable | Một phần thông tin chưa đầy đủ |
| Insufficient evidence | Chưa đủ bằng chứng |
| Consolidated / Standalone | Hợp nhất / Riêng lẻ |

## Typography, Numbers & Input Safety

- **Vietnamese Diacritics:** `--font-serif` uses `"Cambria", "Times New Roman", "Segoe UI", serif` (explicitly avoiding Windows `Georgia` glyph distortion on precomposed Vietnamese vowels like `thuần`, `thuế`, `bằng`).
- **Locale-Aware Number Formatting:** `formatLocaleNumber()` formats English (`1,234,567.89`) and Vietnamese (`1.234.567,89`) without mutating raw financial values, units, or signs.
- **Vietnamese IME Protection (`UI-33`):** The Research Composer and global keyboard shortcuts inspect `composingRef.current`, `e.nativeEvent.isComposing`, and `keyCode === 229` so Telex/VNI diacritic composition never triggers accidental submission or modal shortcuts.
- **Auto Language Passthrough:** Default answer language `"auto"` is passed unchanged to `/api/research` so Vietnamese questions asked while the UI chrome is in English still receive natural Vietnamese answers.
