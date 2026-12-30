/**
 * [INPUT]
 * - xlsx::read / utils::sheet_to_json (POS: XLSX 解析与按表导出)
 *
 * [OUTPUT]
 * - 接收 workbook ArrayBuffer 解析工作表名，按请求只返回指定工作表且有行上限的预览数据。
 *
 * [POS]
 * 大表格解析从主线程移到 Web Worker：主线程只拿当前工作表的前 MAX_PREVIEW_ROWS 行，配合虚拟表格渲染，
 * 避免整本工作簿全部行常驻 React 状态。
 */
import * as XLSX from 'xlsx';

interface ParseRequest {
  id: number;
  kind: 'parse';
  buffer: ArrayBuffer;
}

interface SheetRequest {
  id: number;
  kind: 'sheet';
  sheetName: string;
  maxRows: number;
}

type WorkerRequest = ParseRequest | SheetRequest;

interface SuccessResponse {
  id: number;
  ok: true;
  kind: 'names' | 'sheet';
  names?: string[];
  headers?: string[];
  rows?: string[][];
  totalRows?: number;
}

interface ErrorResponse {
  id: number;
  ok: false;
  error: string;
}

type WorkerResponse = SuccessResponse | ErrorResponse;

let workbook: XLSX.WorkBook | null = null;

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

self.onmessage = (event: MessageEvent<WorkerRequest>) => {
  const request = event.data;
  try {
    if (request.kind === 'parse') {
      workbook = XLSX.read(new Uint8Array(request.buffer), { type: 'array' });
      const response: WorkerResponse = { id: request.id, ok: true, kind: 'names', names: workbook.SheetNames };
      postMessage(response);
      return;
    }

    if (!workbook) {
      throw new Error('Workbook is not loaded');
    }
    const sheet = workbook.Sheets[request.sheetName];
    if (!sheet) {
      throw new Error(`Sheet not found: ${request.sheetName}`);
    }
    const json = XLSX.utils.sheet_to_json<string[]>(sheet, { header: 1, defval: '' }) as string[][];
    const headers = json[0]?.map(String) ?? [];
    const dataRows = json.slice(1);
    const rows = dataRows.slice(0, request.maxRows).map((row) => row.map(String));
    const response: WorkerResponse = {
      id: request.id,
      ok: true,
      kind: 'sheet',
      headers,
      rows,
      totalRows: dataRows.length,
    };
    postMessage(response);
  } catch (error) {
    postMessage({ id: request.id, ok: false, error: errorMessage(error) } satisfies ErrorResponse);
  }
};
