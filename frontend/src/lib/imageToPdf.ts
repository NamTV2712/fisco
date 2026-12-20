/**
 * Pure client-side Image (PNG/JPEG/WebP) to standards-compliant single-page PDF 1.4 packager.
 * Enables users to drop financial statement photos or screenshots directly into the existing
 * `/api/vn/upload` endpoint (zero backend changes), where PyMuPDF classifies the page as
 * `scanned_image` and invokes offline PaddleOCR v5 + VAS table extraction.
 */

function encodeAscii(str: string): Uint8Array {
  const out = new Uint8Array(str.length);
  for (let i = 0; i < str.length; i++) {
    out[i] = str.charCodeAt(i) & 0xff;
  }
  return out;
}

function concatBytes(parts: Uint8Array[]): Uint8Array {
  const total = parts.reduce((sum, p) => sum + p.length, 0);
  const res = new Uint8Array(total);
  let offset = 0;
  for (const p of parts) {
    res.set(p, offset);
    offset += p.length;
  }
  return res;
}

function pad10(n: number): string {
  return String(n).padStart(10, "0");
}

function dataUrlToBytes(dataUrl: string): Uint8Array {
  const comma = dataUrl.indexOf(",");
  const b64 = comma >= 0 ? dataUrl.slice(comma + 1) : dataUrl;
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) {
    bytes[i] = bin.charCodeAt(i);
  }
  return bytes;
}

function loadImageElement(file: File): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      resolve(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("Could not decode image file. Please use PNG, JPG, or WebP."));
    };
    img.src = url;
  });
}

export function isSupportedImageFile(file: File): boolean {
  const name = file.name.toLowerCase();
  return (
    file.type === "image/png" ||
    file.type === "image/jpeg" ||
    file.type === "image/webp" ||
    name.endsWith(".png") ||
    name.endsWith(".jpg") ||
    name.endsWith(".jpeg") ||
    name.endsWith(".webp")
  );
}

export function isSupportedUploadFile(file: File): boolean {
  return file.name.toLowerCase().endsWith(".pdf") || isSupportedImageFile(file);
}

/**
 * Converts a PNG/JPEG/WebP image into a valid 1-page PDF 1.4 File suitable for
 * PyMuPDF + PaddleOCR v5 ingestion. Keeps crisp contrast on a pure white canvas.
 */
export async function convertImageFileToPdf(file: File): Promise<File> {
  const img = await loadImageElement(file);
  const naturalW = Math.max(1, img.naturalWidth || img.width);
  const naturalH = Math.max(1, img.naturalHeight || img.height);

  // Preserve high resolution for OCR while capping extreme images cleanly
  const maxDim = 2600;
  const scale = Math.min(1, maxDim / Math.max(naturalW, naturalH));
  const pxW = Math.max(1, Math.round(naturalW * scale));
  const pxH = Math.max(1, Math.round(naturalH * scale));

  const canvas = document.createElement("canvas");
  canvas.width = pxW;
  canvas.height = pxH;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    throw new Error("Browser 2D canvas unavailable for image-to-PDF conversion.");
  }

  // Paint white background so transparent PNG tables scan cleanly under PaddleOCR
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, pxW, pxH);
  ctx.drawImage(img, 0, 0, pxW, pxH);

  const jpegDataUrl = canvas.toDataURL("image/jpeg", 0.94);
  const jpegBytes = dataUrlToBytes(jpegDataUrl);

  // Map image to standard PDF point space (150 DPI equivalent -> crisp A4-like dimensions)
  const ptW = Number(((pxW * 72) / 150).toFixed(2));
  const ptH = Number(((pxH * 72) / 150).toFixed(2));

  const header = new Uint8Array([
    0x25, 0x50, 0x44, 0x46, 0x2d, 0x31, 0x2e, 0x34, 0x0a, // %PDF-1.4\n
    0x25, 0xe2, 0xe3, 0xcf, 0xd3, 0x0a,                   // binary hint comment
  ]);

  const obj1 = encodeAscii("1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n");
  const obj2 = encodeAscii("2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n");
  const obj3 = encodeAscii(
    `3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${ptW} ${ptH}] /Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>\nendobj\n`,
  );

  const obj4Head = encodeAscii(
    `4 0 obj\n<< /Type /XObject /Subtype /Image /Width ${pxW} /Height ${pxH} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${jpegBytes.length} >>\nstream\n`,
  );
  const obj4Tail = encodeAscii("\nendstream\nendobj\n");
  const obj4 = concatBytes([obj4Head, jpegBytes, obj4Tail]);

  const drawStream = `q\n${ptW} 0 0 ${ptH} 0 0 cm\n/Im0 Do\nQ\n`;
  const drawBytes = encodeAscii(drawStream);
  const obj5 = concatBytes([
    encodeAscii(`5 0 obj\n<< /Length ${drawBytes.length} >>\nstream\n`),
    drawBytes,
    encodeAscii("endstream\nendobj\n"),
  ]);

  const offsets: number[] = [];
  let cursor = header.length;
  for (const obj of [obj1, obj2, obj3, obj4, obj5]) {
    offsets.push(cursor);
    cursor += obj.length;
  }

  const xrefOffset = cursor;
  const xrefLines = [
    "xref",
    "0 6",
    "0000000000 65535 f ",
    ...offsets.map((off) => `${pad10(off)} 00000 n `),
    "trailer",
    "<< /Size 6 /Root 1 0 R >>",
    "startxref",
    String(xrefOffset),
    "%%EOF",
    "",
  ];
  const xrefBytes = encodeAscii(xrefLines.join("\n"));

  const pdfBytes = concatBytes([header, obj1, obj2, obj3, obj4, obj5, xrefBytes]);
  const baseName = file.name.replace(/\.(png|jpe?g|webp)$/i, "") || "uploaded_statement";
  const pdfBuffer = pdfBytes.buffer.slice(pdfBytes.byteOffset, pdfBytes.byteOffset + pdfBytes.byteLength) as ArrayBuffer;
  return new File([pdfBuffer], `${baseName}.pdf`, { type: "application/pdf" });
}
