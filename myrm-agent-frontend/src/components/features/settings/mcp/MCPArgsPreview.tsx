import { useTranslations } from 'next-intl';

/** 把 stdio 命令参数的原始输入（JSON 数组或每行一个）预览成最终传给命令的参数列表。 */
export function MCPArgsPreview({ rawArgsInput }: { rawArgsInput: string }) {
  const t = useTranslations('settings');

  if (!rawArgsInput.trim()) {
    return null;
  }

  const renderPreview = () => {
    try {
      const trimmedInput = rawArgsInput.trim();
      let previewArgs: string[] = [];

      if (trimmedInput.startsWith('[') && trimmedInput.endsWith(']')) {
        const parsedArgs = JSON.parse(trimmedInput);
        if (Array.isArray(parsedArgs)) {
          previewArgs = parsedArgs.map((arg) => String(arg)).filter((arg) => arg.trim() !== '');
        } else {
          return <span className="text-red-500">{t('mcpArgsErrorNotArray')}</span>;
        }
      } else {
        previewArgs = rawArgsInput.split('\n').filter((arg) => arg.trim() !== '');
      }

      return (
        <span className="text-green-600 dark:text-green-400">[{previewArgs.map((arg) => `"${arg}"`).join(', ')}]</span>
      );
    } catch (error) {
      return (
        <span className="text-red-500">
          {t('mcpArgsErrorParse')}: {error instanceof Error ? error.message : ''}
        </span>
      );
    }
  };

  return (
    <div className="p-2 bg-muted/50 rounded-lg border border-border">
      <p className="text-xs text-black/60 dark:text-white/60 mb-1">{t('mcpArgsPreview')}</p>
      <div className="text-xs font-mono text-black/80 dark:text-white/80">{renderPreview()}</div>
    </div>
  );
}
