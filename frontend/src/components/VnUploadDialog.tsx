import { useEffect, useRef, useState, type FormEvent } from "react";
import { Button, Input, Select } from "@/components/ui/primitives";
import { Api } from "@/lib/api";
import { convertImageFileToPdf, isSupportedImageFile, isSupportedUploadFile } from "@/lib/imageToPdf";

const maxBytes = 38 * 1024 * 1024;

interface Props {
  file: File;
  isVi: boolean;
  onDismiss: () => void;
  onUploaded: (sourceId: string) => void;
}

export function VnUploadDialog({ file, isVi, onDismiss, onUploaded }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const tooLarge = isVi ? "Tệp PDF tối đa 38 MiB." : "The PDF must be 38 MiB or smaller.";
  const invalid = !isSupportedUploadFile(file)
    ? (isVi ? "Chọn PDF, PNG, JPEG hoặc WebP." : "Choose a PDF, PNG, JPEG or WebP file.")
    : file.size > maxBytes ? tooLarge : "";

  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    return () => node.close();
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || invalid) return;
    const form = new FormData(event.currentTarget);
    const scope = form.get("scope");
    if (scope !== "consolidated" && scope !== "parent") return;
    setError("");
    setBusy(true);
    try {
      const pdf = isSupportedImageFile(file) ? await convertImageFileToPdf(file) : file;
      if (pdf.size > maxBytes) throw new Error(tooLarge);
      const result = await Api.uploadVnPdf(pdf, {
        issuer: String(form.get("issuer")).trim().toUpperCase(),
        period_end: String(form.get("period_end")),
        scope,
      });
      if (!result?.version?.source_id) throw new Error(isVi ? "Thiếu mã tài liệu." : "Missing document ID.");
      onUploaded(result.version.source_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : (isVi ? "Tải lên thất bại." : "Upload failed."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog ref={dialog} aria-labelledby="vn-upload-title"
      onCancel={(event) => { event.preventDefault(); if (!busy) onDismiss(); }}
      className="m-auto w-[min(92vw,440px)] rounded-[14px] bg-[var(--bg-elevated)] text-[var(--ink-primary)] border border-[var(--border-strong)] p-6 shadow-2xl backdrop:bg-black/50">
      <form onSubmit={submit} className="grid gap-4 text-sm">
        <div>
          <h2 id="vn-upload-title" className="font-semibold text-lg">{isVi ? "Thông tin báo cáo" : "Report details"}</h2>
          <p className="break-all text-xs text-[var(--ink-muted)]">{file.name}</p>
        </div>
        {!invalid && <fieldset disabled={busy} className="grid gap-3">
          <label className="grid gap-1">{isVi ? "Mã doanh nghiệp" : "Issuer code"}
            <Input name="issuer" required maxLength={64} pattern="[A-Za-z0-9][A-Za-z0-9._\-]*" placeholder="FPT" />
          </label>
          <label className="grid gap-1">{isVi ? "Ngày kết thúc kỳ báo cáo" : "Reporting period end"}
            <Input name="period_end" required type="date" />
          </label>
          <label className="grid gap-1">{isVi ? "Phạm vi báo cáo" : "Reporting scope"}
            <Select name="scope" required defaultValue="">
              <option value="" disabled>{isVi ? "Chọn phạm vi" : "Select scope"}</option>
              <option value="consolidated">{isVi ? "Hợp nhất" : "Consolidated"}</option>
              <option value="parent">{isVi ? "Riêng lẻ" : "Separate"}</option>
            </Select>
          </label>
        </fieldset>}
        {(invalid || error) && <p role="alert" className="text-[var(--negative)]">{invalid || error}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" disabled={busy} onClick={onDismiss}>{isVi ? "Hủy" : "Cancel"}</Button>
          {!invalid && <Button type="submit" variant="primary" disabled={busy}>
            {busy ? (isVi ? "Đang tải…" : "Uploading…") : (isVi ? "Tải lên" : "Upload")}
          </Button>}
        </div>
      </form>
    </dialog>
  );
}
