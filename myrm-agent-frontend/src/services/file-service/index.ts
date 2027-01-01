/**
 * 文件服务入口
 *
 * 根据运行环境自动选择合适的文件服务实现：
 * - Tauri 桌面端：使用本地文件系统
 * - 其他环境：使用 HTTP API
 */

import { isTauriRuntime } from '@/lib/deploy-mode';
import type { UploadOptions } from '@/services/file';
import { sandboxFileService } from './sandbox';
import { tauriFileService } from './tauri';
import { FileService, FileReference, toStoreFile, fromStoreFile } from './types';
import { uploadPickedImages as uploadImagesOf } from './uploadPickedImages';

// 服务单例缓存
let _fileService: FileService | null = null;

/**
 * 获取文件服务实例
 *
 * 使用单例模式，首次调用时根据平台创建对应的服务实例。
 *
 * @returns 文件服务实例
 */
export function getFileService(): FileService {
  if (_fileService) {
    return _fileService;
  }

  // Tauri 桌面端使用本地文件系统，其他环境使用云端文件服务。两个实现都静态导入：调用方要求同步拿到服务
  const service: FileService = isTauriRuntime() ? tauriFileService : sandboxFileService;
  _fileService = service;
  return service;
}

/**
 * 重置文件服务（仅用于测试）
 */
export function resetFileService(): void {
  _fileService = null;
}

// 导出类型和工具函数
export type { FileService, FileReference };
export { toStoreFile, fromStoreFile };

// 导出便捷方法
export const selectFiles = () => getFileService().selectFiles();
export const readFile = (file: FileReference) => getFileService().readFile(file);
export const readFileAsDataURL = (file: FileReference) => getFileService().readFileAsDataURL(file);
export const readFileAsText = (file: FileReference, encoding?: string) =>
  getFileService().readFileAsText(file, encoding);
export const getFileUrl = (file: FileReference) => getFileService().getFileUrl(file);

/** 把选中的本地图片上传到服务器（模型据此拿到可编辑的工作区路径），保留本地路径；非本地图片原样返回 */
export const uploadPickedImages = (refs: FileReference[], options?: UploadOptions, signal?: AbortSignal) =>
  uploadImagesOf(refs, (ref) => getFileService().readFile(ref), options, signal);
