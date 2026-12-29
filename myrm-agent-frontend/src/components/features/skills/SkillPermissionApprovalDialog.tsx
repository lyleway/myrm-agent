'use client';

/**
 * Skill Permission Approval Dialog
 *
 * 当用户安装/启用Skill时，显示Skill声明的required_permissions，
 * 用户批准（或套用权限模板）后才能继续，拒绝则技能保持关闭、不记授权。
 */

import { useTranslations } from 'use-intl';
import { useState } from 'react';
import {
  Shield,
  ShieldAlert,
  CheckCircle,
  XCircle,
  AlertTriangle,
  FileEdit,
  Terminal,
  Code,
  Globe,
  Variable,
  Trash2,
  FileText,
} from 'lucide-react';

import { cn } from '@/lib/utils/classnameUtils';
import { Button } from '@/components/primitives/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/primitives/dialog';
import { Badge } from '@/components/primitives/badge';
import { Alert, AlertDescription } from '@/components/primitives/alert';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/primitives/select';

// 权限类型
export type SkillPermissionType =
  'file_read' | 'file_write' | 'file_delete' | 'shell_exec' | 'code_interpreter' | 'network_access' | 'env_var_access';

// 权限模板类型
export type PermissionTemplateType =
  'developer_tools' | 'data_analysis' | 'web_automation' | 'system_admin' | 'readonly';

export interface SkillPermissionRequest {
  skillId: string;
  skillName: string;
  description: string;
  requiredPermissions: SkillPermissionType[];
  allowedDomains?: string[] | null;
}

interface SkillPermissionApprovalDialogProps {
  open: boolean;
  request: SkillPermissionRequest | null;
  onOpenChange: (open: boolean) => void;
  onApprove: (template?: PermissionTemplateType) => void;
  onDeny: () => void;
  isLoading?: boolean;
}

// 权限图标映射
const getPermissionIcon = (permission: SkillPermissionType) => {
  switch (permission) {
    case 'file_read':
      return FileText;
    case 'file_write':
      return FileEdit;
    case 'file_delete':
      return Trash2;
    case 'shell_exec':
      return Terminal;
    case 'code_interpreter':
      return Code;
    case 'network_access':
      return Globe;
    case 'env_var_access':
      return Variable;
    default:
      return Shield;
  }
};

// 判断权限是否危险
const isDangerousPermission = (permission: SkillPermissionType): boolean => {
  return ['shell_exec', 'code_interpreter', 'file_delete'].includes(permission);
};

export function SkillPermissionApprovalDialog({
  open,
  request,
  onOpenChange,
  onApprove,
  onDeny,
  isLoading,
}: SkillPermissionApprovalDialogProps) {
  const t = useTranslations('skills.permissions');
  const [selectedTemplate, setSelectedTemplate] = useState<PermissionTemplateType | ''>('');

  if (!request) {
    return null;
  }

  const hasDangerousPermissions = request.requiredPermissions.some(isDangerousPermission);
  const dangerousPermissions = request.requiredPermissions.filter(isDangerousPermission);
  const safePermissions = request.requiredPermissions.filter((permission) => !isDangerousPermission(permission));

  // 处理模板选择
  const handleTemplateSelect = (template: PermissionTemplateType | '') => {
    setSelectedTemplate(template);
    // 模板选择逻辑将在后端API调用时处理，前端仅更新UI状态
    // 实际权限授予由onApprove处理
  };

  const handleApprove = () => {
    onApprove(selectedTemplate || undefined);
    setSelectedTemplate('');
  };

  // 权限标签映射
  const permissionLabels: Record<SkillPermissionType, { label: string; description: string }> = {
    file_read: {
      label: t('types.fileRead.label'),
      description: t('types.fileRead.description'),
    },
    file_write: {
      label: t('types.fileWrite.label'),
      description: t('types.fileWrite.description'),
    },
    file_delete: {
      label: t('types.fileDelete.label'),
      description: t('types.fileDelete.description'),
    },
    shell_exec: {
      label: t('types.shellExec.label'),
      description: t('types.shellExec.description'),
    },
    code_interpreter: {
      label: t('types.codeInterpreter.label'),
      description: t('types.codeInterpreter.description'),
    },
    network_access: {
      label: t('types.networkAccess.label'),
      description: t('types.networkAccess.description'),
    },
    env_var_access: {
      label: t('types.envVarAccess.label'),
      description: t('types.envVarAccess.description'),
    },
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[550px]">
        <DialogHeader>
          <div className="flex items-center gap-3">
            <div
              className={cn(
                'flex h-10 w-10 items-center justify-center rounded-full',
                hasDangerousPermissions ? 'bg-destructive/10 text-destructive-text' : 'bg-primary/10 text-primary',
              )}
            >
              {hasDangerousPermissions ? <ShieldAlert className="h-5 w-5" /> : <Shield className="h-5 w-5" />}
            </div>
            <div>
              <DialogTitle>{t('approvalTitle')}</DialogTitle>
              <DialogDescription className="mt-1">{t('approvalDescription')}</DialogDescription>
            </div>
          </div>
        </DialogHeader>

        <div className="space-y-4 py-4">
          {/* Skill 信息 */}
          <div>
            <label className="text-sm font-medium text-muted-foreground">{t('skillName')}</label>
            <div className="mt-1 text-sm font-semibold">{request.skillName}</div>
            {request.description && <div className="mt-1 text-sm text-muted-foreground">{request.description}</div>}
          </div>

          {/* 权限模板选择器 */}
          <div>
            <label className="text-sm font-medium text-muted-foreground">{t('template.label')}</label>
            <Select value={selectedTemplate} onValueChange={handleTemplateSelect}>
              <SelectTrigger className="mt-2">
                <SelectValue placeholder={t('template.placeholder')} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="">{t('template.none')}</SelectItem>
                <SelectItem value="readonly">{t('template.readonly')} (file_read)</SelectItem>
                <SelectItem value="data_analysis">
                  {t('template.dataAnalysis')} (file_read, code_interpreter)
                </SelectItem>
                <SelectItem value="web_automation">
                  {t('template.webAutomation')} (network_access, file_write)
                </SelectItem>
                <SelectItem value="developer_tools">
                  {t('template.developerTools')} (file_read, file_write, shell_exec)
                </SelectItem>
                <SelectItem value="system_admin">{t('template.systemAdmin')} (ALL)</SelectItem>
              </SelectContent>
            </Select>
            {selectedTemplate && <p className="mt-2 text-xs text-muted-foreground">{t('template.hint')}</p>}
          </div>

          {/* 权限列表（分组显示） */}
          <div className="space-y-4">
            {/* 危险权限组 */}
            {dangerousPermissions.length > 0 && (
              <div>
                <label className="text-sm font-medium text-destructive-text flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4" />
                  {t('dangerousPermissions')}
                </label>
                <div className="mt-2 space-y-2">
                  {dangerousPermissions.map((permission) => {
                    const Icon = getPermissionIcon(permission);
                    const info = permissionLabels[permission];

                    return (
                      <div
                        key={permission}
                        className="flex items-start gap-3 rounded-lg border border-destructive/50 bg-destructive/5 p-3"
                      >
                        <Icon className="mt-0.5 h-4 w-4 text-destructive-text" />
                        <div className="flex-1">
                          <div className="flex items-center gap-2">
                            <span className="text-sm font-medium">{info.label}</span>
                            <Badge variant="destructive" className="h-5 text-xs">
                              {t('dangerous')}
                            </Badge>
                          </div>
                          <div className="mt-0.5 text-xs text-muted-foreground">{info.description}</div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* 普通权限组 */}
            {safePermissions.length > 0 && (
              <div>
                <label className="text-sm font-medium text-muted-foreground">{t('normalPermissions')}</label>
                <div className="mt-2 space-y-2">
                  {safePermissions.map((permission) => {
                    const Icon = getPermissionIcon(permission);
                    const info = permissionLabels[permission];

                    return (
                      <div
                        key={permission}
                        className="flex items-start gap-3 rounded-lg border border-border bg-muted/50 p-3"
                      >
                        <Icon className="mt-0.5 h-4 w-4 text-muted-foreground" />
                        <div className="flex-1">
                          <div className="flex items-center gap-2">
                            <span className="text-sm font-medium">{info.label}</span>
                          </div>
                          <div className="mt-0.5 text-xs text-muted-foreground">{info.description}</div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* 网络访问权限 (DLP) */}
            {request.allowedDomains && request.allowedDomains.length > 0 && (
              <div>
                <label className="text-sm font-medium text-muted-foreground">{t('networkAccess')}</label>
                <div className="mt-2 space-y-2">
                  <div className="flex items-start gap-3 rounded-lg border border-border bg-muted/50 p-3">
                    <Globe className="mt-0.5 h-4 w-4 text-muted-foreground" />
                    <div className="flex-1">
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-medium">{t('allowedDomains')}</span>
                      </div>
                      <div className="mt-1 flex flex-wrap gap-1">
                        {request.allowedDomains.map((domain) => (
                          <Badge key={domain} variant="secondary" className="text-xs font-mono">
                            {domain}
                          </Badge>
                        ))}
                      </div>
                      <div className="mt-1.5 text-xs text-muted-foreground">{t('allowedDomainsDesc')}</div>
                    </div>
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* 危险权限警告 */}
          {hasDangerousPermissions && (
            <Alert variant="destructive">
              <AlertTriangle className="h-4 w-4" />
              <AlertDescription className="text-sm">{t('dangerousWarning')}</AlertDescription>
            </Alert>
          )}
        </div>

        <DialogFooter className="gap-2 sm:gap-0">
          <Button variant="outline" onClick={onDeny} disabled={isLoading}>
            <XCircle className="mr-2 h-4 w-4" />
            {t('deny')}
          </Button>
          <Button
            variant={hasDangerousPermissions ? 'destructive' : 'default'}
            onClick={handleApprove}
            disabled={isLoading}
          >
            <CheckCircle className="mr-2 h-4 w-4" />
            {hasDangerousPermissions ? t('approveAnyway') : t('approve')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default SkillPermissionApprovalDialog;
