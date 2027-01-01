/**
 * [INPUT]
 * - xlsxWorkbook::readWorkbookCatalog / readSheetPreview (POS: XLSX 目录与目标表有界解析)
 *
 * [OUTPUT]
 * - 接收 workbook ArrayBuffer，先只读工作表目录，再按请求只解析指定工作表并回传有界预览数据。
 *
 * [POS]
 * 大表格解析从主线程移到 Web Worker：Worker 只保留原始 ArrayBuffer，点哪张表才解析哪张表，
 * 行/列/单元格总数均有硬上限，配合虚拟表格渲染，不把整本工作簿或整张宽表常驻 React 状态。
 */
import { readSheetPreview, readWorkbookCatalog } from './xlsxWorkbook';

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
  truncated?: boolean;
}

interface ErrorResponse {
  id: number;
  ok: false;
  error: string;
}

type WorkerResponse = SuccessResponse | ErrorResponse;

let workbookBuffer: ArrayBuffer | null = null;

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

self.onmessage = (event: MessageEvent<WorkerRequest>) => {
  const request = event.data;
  try {
    if (request.kind === 'parse') {
      workbookBuffer = request.buffer;
      const response: WorkerResponse = {
        id: request.id,
        ok: true,
        kind: 'names',
        names: readWorkbookCatalog(request.buffer),
      };
      postMessage(response);
      return;
    }

    if (!workbookBuffer) {
      throw new Error('Workbook is not loaded');
    }
    const preview = readSheetPreview(workbookBuffer, request.sheetName, request.maxRows);
    const response: WorkerResponse = {
      id: request.id,
      ok: true,
      kind: 'sheet',
      ...preview,
    };
    postMessage(response);
  } catch (error) {
    postMessage({ id: request.id, ok: false, error: errorMessage(error) } satisfies ErrorResponse);
  }
};
