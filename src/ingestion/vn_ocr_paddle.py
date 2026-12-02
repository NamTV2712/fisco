"""Local CPU PaddleOCR + PDFium engine for Vietnamese financial statements.

Implements the `VnOcrEngine` protocol (`read_page()` and `read_region()`) strictly
offline against SHA-256-verified `PP-OCRv5_mobile_det` and `latin_PP-OCRv5_mobile_rec`
models cached under `<cache_root>/models/`.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.ingestion.vn_pdf_parser import (
    VnOcrBox,
    VnOcrCellHypothesis,
    VnOcrPageResult,
    image_bbox_to_pdf_bbox,
    parse_vietnamese_number,
    pdf_bbox_to_image_bbox,
)
from src.ingestion.vn_pdf_store import (
    DEFAULT_VN_CACHE_ROOT,
    VN_OCR_MODEL_FINGERPRINT,
    verify_vn_ocr_models,
)


@dataclass
class VnOcrTelemetry:
    """Mutable runtime telemetry counter for OCR pages, probes, and re-OCR crops."""

    pages_ocred: int = 0
    header_probes: int = 0
    region_reocrs: int = 0
    total_ocr_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "pages_ocred": self.pages_ocred,
            "header_probes": self.header_probes,
            "region_reocrs": self.region_reocrs,
            "total_ocr_ms": round(self.total_ocr_ms, 2),
        }


def _detect_dark_occlusion(pil_crop: Any) -> bool:
    """Detect artificial dark redaction / masking blocks covering digits in a cell crop.

    Returns True when a large contiguous block of very dark pixels (e.g., black marker
    redaction covering >= 22% of a cell crop's inner area, or a wide dark solid rectangle)
    obscures printed digits.
    """
    import numpy as np

    gray = np.asarray(pil_crop.convert("L"), dtype=np.uint8)
    if gray.size == 0 or gray.shape[0] < 6 or gray.shape[1] < 10:
        return False
    # Inspect the inner band excluding small borders
    h, w = gray.shape
    inner = gray[max(0, h // 6) : max(1, h - h // 6), max(0, w // 12) : max(1, w - w // 12)]
    if inner.size == 0:
        return False
    # Check for contiguous solid dark columns (e.g. a blacked-out digit patch >= 14px wide)
    col_dark_ratio = (inner < 40).mean(axis=0)
    run = 0
    max_run = 0
    for r in col_dark_ratio:
        if r >= 0.72:
            run += 1
            if run > max_run:
                max_run = run
        else:
            run = 0
    if max_run >= max(10, int(w * 0.08)):
        return True
    # Also flag heavy dark coverage across the whole inner cell
    if float((inner < 35).mean()) >= 0.35:
        return True
    return False


class PaddleVnOcrEngine:
    """Offline-capable CPU PaddleOCR 3.7 engine backed by PDFium rendering."""

    engine_id: str = "paddle_ocr_v5_cpu"
    is_local: bool = True

    def __init__(
        self,
        *,
        models_root: Path | None = None,
        cpu_threads: int = 8,
        det_limit_side_len: int = 1280,
    ) -> None:
        self.models_root = Path(models_root) if models_root is not None else (DEFAULT_VN_CACHE_ROOT / "models")
        self.cpu_threads = max(1, int(cpu_threads))
        self.det_limit_side_len = max(640, int(det_limit_side_len))
        self.model_fingerprint = VN_OCR_MODEL_FINGERPRINT
        self.telemetry = VnOcrTelemetry()
        self._init_lock = threading.Lock()
        self._predict_lock = threading.Lock()
        self._ocr: Any | None = None
        self._verified_models: dict[str, dict[str, Any]] | None = None

    def verified_models(self) -> dict[str, dict[str, Any]]:
        if self._verified_models is None:
            self._verified_models = verify_vn_ocr_models(self.models_root)
        return self._verified_models

    def _ensure_ocr(self) -> Any:
        if self._ocr is not None:
            return self._ocr
        with self._init_lock:
            if self._ocr is not None:
                return self._ocr
            models = self.verified_models()
            os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
            os.environ["FLAGS_use_mkldnn"] = "0"
            from paddleocr import PaddleOCR

            self._ocr = PaddleOCR(
                text_detection_model_name="PP-OCRv5_mobile_det",
                text_detection_model_dir=models["PP-OCRv5_mobile_det"]["model_dir"],
                text_recognition_model_name="latin_PP-OCRv5_mobile_rec",
                text_recognition_model_dir=models["latin_PP-OCRv5_mobile_rec"]["model_dir"],
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
                text_det_limit_side_len=self.det_limit_side_len,
                text_det_limit_type="max",
                text_recognition_batch_size=4,
                device="cpu",
                enable_mkldnn=False,
                cpu_threads=self.cpu_threads,
            )
            return self._ocr

    @staticmethod
    def render_page_image(
        pdf_path: Path,
        *,
        page_1based: int,
        dpi: float = 180.0,
    ) -> tuple[Any, float, float, int]:
        """Render a single PDF page to a PIL RGB image, returning `(pil_img, width_pt, height_pt, rotation)`."""
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(str(pdf_path))
        try:
            page = pdf[page_1based - 1]
            w_pt, h_pt = page.get_size()
            rot = int(page.get_rotation())
            scale = float(dpi) / 72.0
            pil_img = page.render(scale=scale).to_pil().convert("RGB")
            return pil_img, float(w_pt), float(h_pt), rot
        finally:
            pdf.close()

    def read_pil_image(
        self,
        pil_img: Any,
        *,
        page_1based: int,
        page_width_pt: float,
        page_height_pt: float,
        rotation: int = 0,
        dpi: float = 180.0,
        crop_offset_px: tuple[float, float] = (0.0, 0.0),
        full_image_size: tuple[int, int] | None = None,
        save_debug_overlay_path: Path | None = None,
        is_header_probe: bool = False,
    ) -> VnOcrPageResult:
        """Run PaddleOCR directly on an in-memory PIL RGB image (full page or cropped region)."""
        import numpy as np
        from PIL import ImageDraw

        ocr = self._ensure_ocr()
        img_arr = np.asarray(pil_img.convert("RGB"))
        img_h, img_w = int(img_arr.shape[0]), int(img_arr.shape[1])
        full_w, full_h = full_image_size or (img_w, img_h)

        t0 = time.perf_counter()
        with self._predict_lock:
            results = ocr.predict(img_arr)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.telemetry.total_ocr_ms += elapsed_ms
        if is_header_probe:
            self.telemetry.header_probes += 1
        else:
            self.telemetry.pages_ocred += 1

        boxes: list[VnOcrBox] = []
        if results:
            r0 = results[0]
            rec_texts = r0.get("rec_texts") or []
            rec_scores = r0.get("rec_scores") or []
            rec_boxes = r0.get("rec_boxes")
            if rec_boxes is None:
                rec_boxes = []
            for txt, score, raw_box in zip(rec_texts, rec_scores, rec_boxes):
                text_s = str(txt or "").strip()
                if not text_s:
                    continue
                x0, y0, x1, y1 = [float(v) for v in raw_box]
                bbox_px = (x0, y0, x1, y1)
                bbox_pdf = image_bbox_to_pdf_bbox(
                    bbox_px,
                    image_width=img_w,
                    image_height=img_h,
                    page_width_pt=page_width_pt,
                    page_height_pt=page_height_pt,
                    crop_offset_px=crop_offset_px,
                    full_image_width=full_w,
                    full_image_height=full_h,
                )
                boxes.append(
                    VnOcrBox(
                        text=text_s,
                        bbox_px=bbox_px,
                        bbox_pdf=bbox_pdf,
                        confidence=float(score),
                    )
                )

        overlay_saved: str | None = None
        if save_debug_overlay_path is not None:
            overlay = pil_img.convert("RGB").copy()
            draw = ImageDraw.Draw(overlay)
            for b in boxes:
                color = (22, 163, 74) if b.confidence >= 0.92 else (234, 88, 12)
                draw.rectangle([b.bbox_px[0], b.bbox_px[1], b.bbox_px[2], b.bbox_px[3]], outline=color, width=2)
            save_debug_overlay_path.parent.mkdir(parents=True, exist_ok=True)
            overlay.save(save_debug_overlay_path, format="PNG")
            overlay_saved = str(save_debug_overlay_path)

        return VnOcrPageResult(
            engine_id=self.engine_id,
            page_1based=page_1based,
            page_width_pt=page_width_pt,
            page_height_pt=page_height_pt,
            rotation=rotation,
            image_width=img_w,
            image_height=img_h,
            dpi=dpi,
            boxes=tuple(boxes),
            latency_ms=elapsed_ms,
            model_fingerprint=self.model_fingerprint,
            debug_overlay_path=overlay_saved,
        )

    def read_page(
        self,
        pdf_path: Path,
        *,
        page_1based: int,
        dpi: float = 180.0,
        crop_pdf_bbox: tuple[float, float, float, float] | None = None,
        save_debug_overlay_path: Path | None = None,
    ) -> VnOcrPageResult:
        """Render a PDF page (or sub-region) via PDFium and run local PaddleOCR."""
        pil_img, w_pt, h_pt, rot = self.render_page_image(pdf_path, page_1based=page_1based, dpi=dpi)
        full_w, full_h = pil_img.size
        crop_offset = (0.0, 0.0)
        is_probe = False
        if crop_pdf_bbox is not None:
            cx0, cy0, cx1, cy1 = pdf_bbox_to_image_bbox(
                crop_pdf_bbox,
                image_width=full_w,
                image_height=full_h,
                page_width_pt=w_pt,
                page_height_pt=h_pt,
            )
            pil_img = pil_img.crop((cx0, cy0, max(cx0 + 4, cx1), max(cy0 + 4, cy1)))
            crop_offset = (float(cx0), float(cy0))
            is_probe = True

        return self.read_pil_image(
            pil_img,
            page_1based=page_1based,
            page_width_pt=w_pt,
            page_height_pt=h_pt,
            rotation=rot,
            dpi=dpi,
            crop_offset_px=crop_offset,
            full_image_size=(full_w, full_h),
            save_debug_overlay_path=save_debug_overlay_path,
            is_header_probe=is_probe,
        )

    def read_region_from_image(
        self,
        full_pil_img: Any,
        *,
        page_1based: int,
        page_width_pt: float,
        page_height_pt: float,
        bbox: tuple[float, float, float, float],
        unit_label: str = "VND",
        period_label: str = "",
        pad_px: int = 8,
    ) -> VnOcrCellHypothesis:
        """Crop a single cell bbox from an already-rendered page image and run focused PaddleOCR."""
        import numpy as np
        from PIL import ImageOps

        ocr = self._ensure_ocr()
        full_w, full_h = full_pil_img.size
        bx0, by0, bx1, by1 = pdf_bbox_to_image_bbox(
            bbox,
            image_width=full_w,
            image_height=full_h,
            page_width_pt=page_width_pt,
            page_height_pt=page_height_pt,
        )
        cx0 = max(0, bx0 - pad_px)
        cy0 = max(0, by0 - pad_px)
        cx1 = min(full_w, bx1 + pad_px)
        cy1 = min(full_h, by1 + pad_px)
        crop = full_pil_img.crop((cx0, cy0, max(cx0 + 6, cx1), max(cy0 + 6, cy1))).convert("RGB")
        occluded = _detect_dark_occlusion(crop)

        # Add clean white border so text detector never clips edge digits on tight cell crops
        padded = ImageOps.expand(crop, border=16, fill=(255, 255, 255))
        img_arr = np.asarray(padded)

        t0 = time.perf_counter()
        with self._predict_lock:
            results = ocr.predict(img_arr)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.telemetry.region_reocrs += 1
        self.telemetry.total_ocr_ms += elapsed_ms

        texts: list[str] = []
        scores: list[float] = []
        if results:
            r0 = results[0]
            for txt, sc in zip(r0.get("rec_texts") or [], r0.get("rec_scores") or []):
                s = str(txt or "").strip()
                if s:
                    texts.append(s)
                    scores.append(float(sc))

        raw_text = " ".join(texts).strip()
        conf = min(scores) if scores else 0.0
        parsed = parse_vietnamese_number(raw_text, convention="vi_dot_thousands") if raw_text else None
        val = parsed.value if (parsed is not None and not occluded) else None

        return VnOcrCellHypothesis(
            engine_id=self.engine_id,
            raw_text=raw_text,
            parsed_value=val,
            unit_label=unit_label,
            period_label=period_label,
            page_1based=page_1based,
            bbox=bbox,
            confidence=conf if not occluded else min(conf, 0.4),
            latency_ms=elapsed_ms,
            cost_usd=Decimal("0"),
            blurred_or_occluded=occluded or (not raw_text) or (conf < 0.85),
        )

    def read_region(
        self,
        pdf_path: Path,
        *,
        page_1based: int,
        bbox: tuple[float, float, float, float] | None = None,
        context_hint: str | None = None,
        dpi: float = 220.0,
    ) -> VnOcrCellHypothesis:
        """Render the PDF page and run focused crop OCR on `bbox` (single-cell verification)."""
        pil_img, w_pt, h_pt, _ = self.render_page_image(pdf_path, page_1based=page_1based, dpi=dpi)
        target_bbox = bbox or (0.0, 0.0, w_pt, h_pt)
        return self.read_region_from_image(
            pil_img,
            page_1based=page_1based,
            page_width_pt=w_pt,
            page_height_pt=h_pt,
            bbox=target_bbox,
            unit_label="VND",
            period_label=context_hint or "",
        )
