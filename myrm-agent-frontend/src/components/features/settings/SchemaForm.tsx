/**
 * [INPUT] '@/components/primitives/switch'::Switch (POS: UI 基础组件)
 * [INPUT] '@/components/primitives/input'::Input (POS: UI 基础组件)
 * [INPUT] '@/components/primitives/label'::Label (POS: UI 基础组件)
 * [INPUT] '@/components/primitives/select'::Select (POS: UI 基础组件)
 * [INPUT] '@/components/primitives/skeleton'::Skeleton (POS: UI 基础组件)
 * [OUTPUT] SchemaForm: 动态 Schema 表单引擎，根据后端 JSON Schema 自动渲染强类型配置表单。
 * [POS] 设置页通用组件。实现 Schema-Driven UI 架构，解耦前后端配置定义。
 */
import React, { useEffect, useId, useState } from 'react';
import { getApiUrl } from '@/lib/api-url';
import { useLocale, useTranslations } from 'use-intl';
import { Switch } from '@/components/primitives/switch';
import { Input } from '@/components/primitives/input';
import { Label } from '@/components/primitives/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/primitives/select';
import { Skeleton } from '@/components/primitives/skeleton';
import { toast } from 'sonner';
import {
  matchesSchemaFilters,
  matchesSchemaVisibility,
  resolveEnumLabel,
  resolveFieldLabels,
  resolveSchemaPropertyType,
  supportsSchemaControl,
  type SchemaPropertyLike,
  type SchemaVisibilityContext,
} from '@/lib/config/schemaFormUtils';

interface JSONSchema {
  title?: string;
  description?: string;
  type: string;
  properties: Record<string, SchemaPropertyLike>;
  required?: string[];
}

interface SchemaFormProps<T extends object> {
  configKey: string;
  value: T;
  onChange: (newValue: T) => void;
  iconMap?: Record<string, React.ElementType>;
  translationNamespace?: string;
  /** Filter fields by backend `x-ui-section` metadata */
  section?: string;
  /** Filter fields by backend `x-ui-group` metadata (within section) */
  group?: string;
  /** Context for x-ui-visible-if / x-ui-requires-field metadata */
  visibilityContext?: SchemaVisibilityContext;
}

export function SchemaForm<T extends object>({
  configKey,
  value,
  onChange,
  iconMap = {},
  translationNamespace = 'settings',
  section,
  group,
  visibilityContext,
}: SchemaFormProps<T>) {
  const locale = useLocale();
  const t = useTranslations(translationNamespace);
  // One page can show several copies of this form (one per section), so a field id needs a per-copy prefix.
  const idPrefix = useId();
  const loadFailedMessage = t('schemaForm.loadFailed');
  const [schema, setSchema] = useState<JSONSchema | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    // A request left behind by an unmount or a key change is cancelled and neither shows nor reports anything.
    const controller = new AbortController();
    const { signal } = controller;

    const fetchSchema = async () => {
      setLoading(true);
      try {
        const res = await fetch(getApiUrl(`/config/schema/${configKey}`), { signal });
        if (!res.ok) {
          throw new Error('Failed to fetch schema');
        }
        const data = await res.json();
        if (!signal.aborted) {
          setSchema(data);
        }
      } catch (error) {
        if (signal.aborted) {
          return;
        }
        console.error('Schema fetch error:', error);
        toast.error(loadFailedMessage);
      } finally {
        if (!signal.aborted) {
          setLoading(false);
        }
      }
    };

    void fetchSchema();
    return () => controller.abort();
  }, [configKey, loadFailedMessage]);

  if (loading) {
    return (
      <div className="space-y-6">
        {[1, 2, 3, 4].map((i) => (
          <div key={i} className="flex items-center justify-between">
            <div className="space-y-2">
              <Skeleton className="h-4 w-[200px]" />
              <Skeleton className="h-3 w-[300px]" />
            </div>
            <Skeleton className="h-6 w-10" />
          </div>
        ))}
      </div>
    );
  }

  if (!schema || !schema.properties) {
    return <div className="text-sm text-muted-foreground">{t('schemaForm.noSchema')}</div>;
  }

  const handleChange = (key: string, val: unknown) => {
    onChange({ ...value, [key]: val } as T);
  };
  const hasKey = (key: string) => t.has(key as Parameters<typeof t.has>[0]);
  const translate = (key: string) => t(key as Parameters<typeof t>[0]);

  return (
    <div className="space-y-4">
      {Object.entries(schema.properties)
        .filter(([, prop]) => matchesSchemaFilters(prop, { section, group }))
        .filter(([, prop]) => matchesSchemaVisibility(prop, visibilityContext))
        .map(([key, prop]) => {
          const { type, isEnum, enumValues } = resolveSchemaPropertyType(prop);

          if (!supportsSchemaControl(type, isEnum)) {
            return null;
          }

          const recordValue = value as Record<string, unknown>;
          const currentValue = recordValue[key] !== undefined ? recordValue[key] : prop.default;
          const { title: displayTitle, desc: displayDesc } = resolveFieldLabels(
            translate,
            hasKey,
            translationNamespace,
            key,
            prop,
            locale,
          );

          const Icon = iconMap[key];
          const controlId = `${idPrefix}-${key}`;

          return (
            <div
              key={key}
              className="flex flex-col gap-3 border-b border-border/40 py-3 last:border-0 sm:flex-row sm:items-start sm:justify-between sm:gap-4"
            >
              <div className="flex items-start gap-3">
                {Icon && (
                  <div className="mt-0.5 shrink-0 rounded-lg bg-primary/10 p-2 text-primary">
                    <Icon size={18} />
                  </div>
                )}
                <div className="flex flex-col gap-1">
                  <Label htmlFor={controlId} className="text-sm font-medium">
                    {displayTitle}
                  </Label>
                  {displayDesc && <p className="text-[13px] leading-relaxed text-muted-foreground/80">{displayDesc}</p>}
                </div>
              </div>

              <div className="flex w-full items-center justify-end sm:mt-1 sm:min-w-[120px] sm:shrink-0 sm:w-auto">
                {type === 'boolean' && (
                  <Switch
                    id={controlId}
                    checked={!!currentValue}
                    onCheckedChange={(checked) => handleChange(key, checked)}
                    data-testid={`config-${key}`}
                  />
                )}

                {type === 'string' && !isEnum && (
                  <Input
                    id={controlId}
                    type={prop['ui:widget'] === 'password' ? 'password' : 'text'}
                    value={(currentValue as string) || ''}
                    onChange={(e) => handleChange(key, e.target.value)}
                    className="h-8 text-sm"
                    data-testid={`config-${key}`}
                  />
                )}

                {isEnum && enumValues && (
                  <Select value={(currentValue as string) || ''} onValueChange={(val) => handleChange(key, val)}>
                    <SelectTrigger id={controlId} className="h-8 w-[180px] text-sm" data-testid={`config-${key}`}>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {enumValues.map((val) => (
                        <SelectItem key={val} value={val}>
                          {resolveEnumLabel(translate, hasKey, translationNamespace, key, val)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              </div>
            </div>
          );
        })}
    </div>
  );
}
