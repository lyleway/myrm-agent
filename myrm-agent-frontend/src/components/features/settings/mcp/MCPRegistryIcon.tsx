import { memo, useState } from 'react';
import { IconPlug } from '@/components/features/icons/PremiumIcons';
import { cn } from '@/lib/utils/classnameUtils';

const SIZES = {
  sm: { box: 'h-8 w-8', glyph: 'h-4 w-4' },
  md: { box: 'h-10 w-10', glyph: 'h-5 w-5' },
} as const;

interface MCPRegistryIconProps {
  src: string | null;
  size: keyof typeof SIZES;
}

/**
 * A publisher's icon. Their host can answer 404 or refuse the request, so a failed load falls back to the placeholder
 * instead of leaving a broken image in the row. The request carries no referrer: the Settings page is not disclosed.
 */
export const MCPRegistryIcon = memo(function MCPRegistryIcon({ src, size }: MCPRegistryIconProps) {
  // Keyed by the address that failed, so a different icon is tried again.
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const { box, glyph } = SIZES[size];

  if (!src || failedSrc === src) {
    return (
      <div className={cn('flex shrink-0 items-center justify-center rounded-lg bg-primary/10', box)}>
        <IconPlug className={cn('text-primary', glyph)} />
      </div>
    );
  }
  return (
    // The address is a publisher's own host, which the image optimizer's allow-list cannot know: the browser fetches it directly.
    // oxlint-disable-next-line next/no-img-element
    <img
      src={src}
      alt=""
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setFailedSrc(src)}
      className={cn('shrink-0 rounded-lg bg-muted object-contain', box)}
    />
  );
});
