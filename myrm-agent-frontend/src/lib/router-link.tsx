/**
 * [INPUT]
 * - react-router-dom::Link (POS: SPA client-side navigation)
 * - ./router::NextNavigationOptions (POS: option shape previously passed to next/link)
 *
 * [OUTPUT]
 * - Link: drop-in client-side link accepting next/link href/replace/scroll/prefetch props
 *
 * [POS]
 * Thin replacement for next/link over React Router so anchors stay real links (middle-click, copy address, focus
 * behaviour) while same-origin navigation never reloads the document.
 */

import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { Link as ReactRouterLink, useInRouterContext } from 'react-router-dom';

export interface RouterLinkProps extends Omit<AnchorHTMLAttributes<HTMLAnchorElement>, 'href'> {
  href: string;
  replace?: boolean;
  scroll?: boolean;
  prefetch?: boolean;
  children?: ReactNode;
}

function isExternalHref(href: string): boolean {
  return /^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(href) || href.startsWith('//') || href.startsWith('#');
}

export default function Link({ href, replace, scroll: _scroll, prefetch: _prefetch, children, ...rest }: RouterLinkProps) {
  const inRouter = useInRouterContext();
  if (!inRouter || isExternalHref(href)) {
    return (
      <a href={href} {...rest}>
        {children}
      </a>
    );
  }
  return (
    <ReactRouterLink to={href} replace={replace} {...rest}>
      {children}
    </ReactRouterLink>
  );
}
