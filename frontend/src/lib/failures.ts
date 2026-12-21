import type { Health } from "../api/types";

export type FailureHelp = {
  title: string;
  /** What the user can do, in plain words. */
  advice: string;
  /** A command to run on the host computer. */
  command?: string;
  /** The same file would fail in the same way again. */
  permanent?: true;
};

const START_OLLAMA =
  "Start the Ollama app on the computer that runs DocuMatch, and wait until the status at the top of the page says Ready.";

/** Says what went wrong with a document and what to do, by its error code. */
export function explainFailure(
  code: string | null,
  health: Health | null | undefined,
): FailureHelp {
  const model = health?.model ?? "qwen2.5:7b";
  switch (code) {
    case "LLM_UNAVAILABLE":
      return { title: "Ollama could not be reached", advice: START_OLLAMA };
    case "MODEL_NOT_FOUND":
      return {
        title: "The AI model is not installed",
        advice:
          "On the computer that runs DocuMatch, install the model with this command. Then process the document again.",
        command: `ollama pull ${model}`,
      };
    case "LLM_TIMEOUT":
      return {
        title: "The AI model took too long",
        advice:
          "Close other heavy programs on the computer that runs DocuMatch, then process the document again. Very long documents work better split into parts.",
      };
    case "SCHEMA_ERROR":
      return {
        title: "The AI model gave no usable answer",
        advice:
          "Process the document again. If it fails again, check that the type is right and that the page is readable.",
      };
    case "OCR_NO_TEXT":
      return {
        permanent: true,
        title: "No readable text was found",
        advice:
          "The page may be blank, blurred or too dark. Scan or photograph it again in good light and upload the new file.",
      };
    case "OCR_UNAVAILABLE":
      return {
        title: "Text recognition is not working",
        advice:
          "Scans and photos need a text recognition engine on the computer that runs DocuMatch. Check that PaddleOCR or Tesseract is installed and working there, then process the document again.",
      };
    case "PDF_ENCRYPTED":
      return {
        permanent: true,
        title: "The PDF is protected by a password",
        advice: "Save a copy without the password and upload that copy.",
      };
    case "CORRUPT_FILE":
      return {
        permanent: true,
        title: "The file is damaged",
        advice: "Open it on your computer to check it, save it again and upload the new copy.",
      };
    case "NO_TABLE_FOUND":
      return {
        permanent: true,
        title: "No table of transactions was found",
        advice:
          "Check that the type is right, and that the file has a row of column names above the transactions.",
      };
    case "EMPTY_FILE":
      return {
        permanent: true,
        title: "The file has no rows",
        advice: "Check the file on your computer and upload one that contains data.",
      };
    case "CANCELLED":
      return {
        title: "Processing was cancelled",
        advice: "Process the document again when you are ready.",
      };
    default:
      return {
        title: "The document could not be processed",
        advice: "Process it again. If it keeps failing, check the server’s log.",
      };
  }
}
