import type { StepReport } from "./types";

export interface Source {
  name: string;
  path?: string;
  file?: File;
  sha256?: string;
  text: string;
  page: number;
  truncated?: boolean;
}

export function documentFrom(step: StepReport): Source | null {
  if (!step.verification?.passed || step.tool_result?.status !== "success") return null;
  const output = step.tool_result.output as Record<string, unknown> | undefined;
  if (!output || typeof output.path !== "string") return null;
  const pdf = step.plan?.tool_name === "read_file_contents" && output.file_type === "pdf";
  if (!pdf && step.plan?.tool_name !== "mcp_office_read") return null;
  return {
    name: output.path.split(/[\\/]/).pop() || output.path,
    path: output.path,
    sha256: pdf ? String(output.sha256) : undefined,
    text: String(output.content ?? output.text ?? ""),
    page: Number(output.page_number) || 1,
    truncated: !!output.truncated,
  };
}

export interface DocumentControls {
  id: number;
  source: Source | null;
  open: (source: Source) => void;
  attach: (file: File) => void;
  detach: () => void;
  excerpt: string;
  page: number;
  goToPage: (page: number) => void;
}
