# M10 | Exact disclosure citations and original-PDF recovery

SEC FinanceBench Dev reached **31/60 strict** with the frozen grader. The warm run measured **47/60 VERIFIED**, a p50 of **18.26 ms**, and a p95 of **170.69 ms**. All 30 prior strict passes were retained.

The new strict pass is American Express Section 12(b) for FY2022. The stored layout extraction for page 1 was empty. PDFium read the original PDF with SHA-256 `d3bbc7ab23d6160e07eab50a359e4d68c40efff9fde3baa168e7c40e06f568e6`. The Section 12(b) block contains the column headings and a single common-share row. The citation ends before Section 12(g) and includes the PDF crop in top-left points, approximately `[60.21, 370.04, 550.88, 399.22]`. A local PaddleOCR diagnostic separately located the same heading and share row. It took 38.6 seconds on CPU. The serving replay recovered the native text.

The cover reader checks every displayed debt instrument against the cited passage. A positive result about legal materiality requires an explicit qualifier, and a two-year answer stays partial if one year is missing. The numeric quick ratio remains available when the evidence falls short of a qualitative liquidity assessment. The acquisition route checks annual subsections and the closing boundary of the note before presenting a complete list.

The qualification used the same PDF bytes and grader as M6. No alternate HTML or hosted model output enters the score.
