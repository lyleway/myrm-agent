/**
 * Stand-ins for what a polymorphic-card suite does not exercise: the translator, Monaco and the
 * heavier approval children. A `vi.mock` factory loads them lazily with `import()`.
 */
import type { ReactElement } from 'react';
import type { RuleOffer } from '@/lib/approval/externalAgentPermission';

type TranslationValues = Record<string, string | number>;

type Translator = (key: string, values?: TranslationValues) => string;

const translators = new Map<string, Translator>();

/** `ns.key` or `ns.key:{values}`, one stable translator per namespace like next-intl's memoised hook. */
const translatorFor = (namespace: string): Translator => {
  const existing = translators.get(namespace);
  if (existing) {
    return existing;
  }
  const translator: Translator = (key, values) =>
    values === undefined ? `${namespace}.${key}` : `${namespace}.${key}:${JSON.stringify(values)}`;
  translators.set(namespace, translator);
  return translator;
};

export const nextIntlModule = { useTranslations: translatorFor, useLocale: () => 'en' };

interface EditorStubProps {
  value?: string;
  original?: string;
  modified?: string;
  language?: string;
  height?: string;
  onChange?: (value: string | undefined) => void;
}

/** A textarea for the editor and a data-carrying div for the diff editor; `clear` reports an empty editor as `undefined`. */
export const monacoModule = {
  LazyMonacoEditor: ({ value, language, height, onChange }: EditorStubProps) => (
    <div>
      <textarea
        data-testid="editor"
        data-language={language}
        data-height={height}
        value={value}
        onChange={(e) => onChange?.(e.target.value)}
      />
      <button
        type="button"
        aria-label="clear editor"
        data-testid="editor-clear"
        onClick={() => onChange?.(undefined)}
      />
    </div>
  ),
  LazyMonacoDiffEditor: ({ original, modified, language }: EditorStubProps) => (
    <div data-testid="diff-editor" data-language={language} data-original={original} data-modified={modified} />
  ),
};

/** Marks which stand-in rendered, with the props it got (functions dropped by the JSON encoding). */
const propsStub = (name: string) =>
  function PropsStub(props: object): ReactElement {
    return <div data-testid={name} data-props={JSON.stringify(props)} />;
  };

/** The decoded props of a stand-in made by `propsStub`. */
export const propsOf = (element: HTMLElement): Record<string, unknown> =>
  JSON.parse(element.getAttribute('data-props') ?? '{}') as Record<string, unknown>;

export const skillContentModule = { SkillApprovalContent: propsStub('SkillApprovalContent') };
export const knowledgePatchModule = { KnowledgePatchContent: propsStub('KnowledgePatchContent') };
export const batchCostModule = { BatchCostApprovalContent: propsStub('BatchCostApprovalContent') };
export const highRiskModule = { HighRiskDomActionContent: propsStub('HighRiskDomActionContent') };
export const mcpElicitationModule = { McpElicitationContent: propsStub('McpElicitationContent') };
export const externalAgentPermissionModule = {
  ExternalAgentPermissionContent: propsStub('ExternalAgentPermissionContent'),
};
export const outboundDraftModule = { OutboundDraftApprovalBody: propsStub('OutboundDraftApprovalBody') };

/** Reports the editor text it was given and lets a test change it. */
export const toolClarificationModule = {
  ToolClarificationContent: ({
    editedArgs,
    onEditedArgsChange,
  }: {
    editedArgs: string;
    onEditedArgsChange: (value: string) => void;
  }) => (
    <div data-testid="ToolClarificationContent" data-edited-args={editedArgs}>
      <button type="button" onClick={() => onEditedArgsChange('{"fixed":true}')}>
        edit clarification
      </button>
    </div>
  ),
};

export const evidenceScreenshotModule = { default: propsStub('HighRiskEvidenceScreenshot') };

interface RuleDialogStubProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  agent: string;
  offer: RuleOffer;
  onConfirm: () => void;
  isLoading: boolean;
}

/** Reports what the card hands the standing-rule dialog; its buttons confirm or close. */
export const externalAgentRuleDialogModule = {
  ExternalAgentRuleDialog: (props: RuleDialogStubProps) => (
    <div
      data-testid="ExternalAgentRuleDialog"
      data-open={String(props.open)}
      data-agent={props.agent}
      data-offer={JSON.stringify(props.offer)}
      data-loading={String(props.isLoading)}
    >
      <button type="button" onClick={props.onConfirm}>
        confirm rule
      </button>
      <button type="button" onClick={() => props.onOpenChange(false)}>
        close rule dialog
      </button>
    </div>
  ),
};
