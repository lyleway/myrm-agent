/** @vitest-environment jsdom */
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render } from '@testing-library/react';

import { MCPRegistryIcon } from '../mcp/MCPRegistryIcon';

const image = (container: HTMLElement) => container.querySelector('img');

describe('MCPRegistryIcon', () => {
  afterEach(cleanup);

  it('发布者的图标不带来源页地址、懒加载', () => {
    const { container } = render(<MCPRegistryIcon src="https://cdn.acme.dev/icon.png" size="sm" />);

    const icon = image(container);
    expect(icon?.getAttribute('src')).toBe('https://cdn.acme.dev/icon.png');
    expect(icon?.getAttribute('referrerpolicy')).toBe('no-referrer');
    expect(icon?.getAttribute('loading')).toBe('lazy');
  });

  it('没有图标地址时直接显示占位', () => {
    const { container } = render(<MCPRegistryIcon src={null} size="md" />);

    expect(image(container)).toBeNull();
    expect(container.querySelector('svg')).not.toBeNull();
  });

  it('图标加载失败（404、被拦截）后换成占位，不留破图', () => {
    const { container } = render(<MCPRegistryIcon src="https://cdn.acme.dev/gone.png" size="sm" />);

    fireEvent.error(image(container) as HTMLImageElement);

    expect(image(container)).toBeNull();
    expect(container.querySelector('svg')).not.toBeNull();
  });

  it('换成另一个地址的图标会重新尝试，而不是继承上一个的失败', () => {
    const { container, rerender } = render(<MCPRegistryIcon src="https://cdn.acme.dev/gone.png" size="sm" />);
    fireEvent.error(image(container) as HTMLImageElement);

    rerender(<MCPRegistryIcon src="https://cdn.acme.dev/other.png" size="sm" />);

    expect(image(container)?.getAttribute('src')).toBe('https://cdn.acme.dev/other.png');
  });
});
