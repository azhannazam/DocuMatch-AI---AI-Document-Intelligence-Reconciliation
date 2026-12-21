import { Camera, FolderOpen } from "lucide-react";
import { useEffect, useState, type ChangeEvent } from "react";
import { buttonClass } from "../../components/buttonStyles";
import { cx } from "../../components/cx";
import { EXTENSIONS } from "./uploadQueue";

type FilePickerProps = { maxMb?: number; onFiles: (files: Iterable<File>) => void };

export function FilePicker({ maxMb, onFiles }: FilePickerProps) {
  const [over, setOver] = useState(false);

  // A file dropped beside the zone would otherwise replace the app in this tab.
  useEffect(() => {
    const ignore = (event: Event) => event.preventDefault();
    window.addEventListener("dragover", ignore);
    window.addEventListener("drop", ignore);
    return () => {
      window.removeEventListener("dragover", ignore);
      window.removeEventListener("drop", ignore);
    };
  }, []);

  const inputProps = {
    type: "file",
    className: "peer sr-only",
    onChange: (event: ChangeEvent<HTMLInputElement>) => {
      onFiles(event.target.files ?? []);
      // Lets the same file be chosen again after it was removed.
      event.target.value = "";
    },
  };
  const labelClass = buttonClass(
    "secondary",
    "flex-1 cursor-pointer peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-accent",
  );

  return (
    <div
      data-testid="drop-zone"
      onDragOver={() => setOver(true)}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(false);
      }}
      onDrop={(event) => {
        setOver(false);
        onFiles(event.dataTransfer.files);
      }}
      className={cx(
        "flex flex-col items-center gap-3 rounded-lg border border-dashed px-4 py-8 text-center max-md:py-4",
        over ? "border-accent bg-accent-soft" : "border-line-strong bg-surface",
      )}
    >
      <p className="font-medium max-md:hidden">Drop files here, or</p>
      <div className="flex flex-wrap justify-center gap-2 max-md:w-full max-md:*:flex-1">
        <span className="relative flex">
          <input id="choose-files" multiple accept={EXTENSIONS.join(",")} {...inputProps} />
          <label htmlFor="choose-files" className={labelClass}>
            <FolderOpen aria-hidden className="size-4" />
            Choose files
          </label>
        </span>
        <span className="relative hidden max-lg:flex pointer-coarse:flex">
          <input id="take-photo" accept="image/*" capture="environment" {...inputProps} />
          <label htmlFor="take-photo" className={labelClass}>
            <Camera aria-hidden className="size-4" />
            Take photo
          </label>
        </span>
      </div>
      <p className="text-sm text-muted">
        PDF, PNG, JPG, XLSX or CSV{maxMb ? `, up to ${maxMb} MB each` : ""}. Files are read
        automatically after the upload.
      </p>
    </div>
  );
}
